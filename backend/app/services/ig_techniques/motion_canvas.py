"""Portrait motion graphics primitives. Layout positions are fractions of the canvas."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import math

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


FONTS = Path(__file__).resolve().parents[2] / "fonts"
FACES = {
    "book": ("times.ttf", "PlayfairDisplay-Italic.ttf"),
    "italic": ("PlayfairDisplay-Italic.ttf",),
    "script": ("DancingScript-Bold.ttf",),
    "bold": ("Montserrat-ExtraBold.ttf",),
    "black": ("impact.ttf", "Montserrat-ExtraBold.ttf"),
    "sans": ("Montserrat-Medium.ttf",),
}


def clamp(x):
    return min(1., max(0., x))


def ease(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def out(x):
    return 1 - (1 - clamp(x)) ** 3


def mix(a, b, alpha):
    if np.isscalar(alpha):
        return cv2.addWeighted(a, 1 - clamp(alpha), b, clamp(alpha), 0)
    alpha = alpha.astype(np.float32, copy=False)
    return cv2.blendLinear(a, b, 1 - alpha, alpha)


def solid(w, h, color):
    return np.full((h, w, 3), color, np.uint8)


def radial(w, h, center, edge, xy=(0.5, 0.45), grain=0):
    y, x = np.ogrid[:h, :w]
    r = np.minimum(1., ((x / w - xy[0]) ** 2 + ((y / h - xy[1]) * 1.35) ** 2) ** .55 * 1.35)
    values = np.array(center) + r[..., None] * (np.array(edge) - center)
    if grain:
        values += np.random.default_rng(17).normal(0, grain, (h, w, 1))
    return np.clip(values, 0, 255).astype(np.uint8)


def crop(image, w, h, zoom=1., focus=(.5, .3), anchor=(.5, .3)):
    """Aspect-fill a panel while keeping the tracked eyes at the chosen position."""
    ih, iw = image.shape[:2]
    scale = max(w / iw, h / ih) * max(1., zoom)
    cw, ch = round(w / scale), round(h / scale)
    l = min(iw - cw, max(0, round(iw * focus[0] - anchor[0] * cw)))
    t = min(ih - ch, max(0, round(ih * focus[1] - anchor[1] * ch)))
    return cv2.resize(image[t:t + ch, l:l + cw], (w, h), interpolation=cv2.INTER_LINEAR)


def paste(dst, source, left, top, alpha=None, color=None):
    h, w = dst.shape[:2]
    sh, sw = source.shape[:2]
    x, y = max(0, left), max(0, top)
    r, b = min(w, left + sw), min(h, top + sh)
    if r <= x or b <= y:
        return
    roi = dst[y:b, x:r]
    section = np.s_[y - top:b - top, x - left:r - left]
    fg = source[section] if color is None else solid(r - x, b - y, color)
    roi[:] = fg if alpha is None else mix(roi, fg, alpha[section])


@lru_cache(maxsize=42)
def _letters(word, face):
    for filename in FACES[face]:
        try:
            path = FONTS / filename
            font = ImageFont.truetype(str(path) if path.exists() else filename, 220)
            break
        except OSError:
            continue
    else:
        raise ValueError(f"Font unavailable: {face}")
    left, top, right, bottom = font.getbbox(word)
    mask = Image.new("L", (right - left + 4, bottom - top + 4))
    ImageDraw.Draw(mask).text((2 - left, 2 - top), word, font=font, fill=255)
    return np.asarray(mask)


def text(dst, word, face, color, x, y, width, height=None, opacity=1., outline=0):
    if not word or width <= .001 or opacity <= 0:
        return
    h, w = dst.shape[:2]
    base = _letters(word, face)
    tw = max(1, round(w * width))
    th = max(1, round(h * height if height else tw * base.shape[0] / base.shape[1]))
    mask = cv2.resize(base, (tw, th), interpolation=cv2.INTER_AREA if th < base.shape[0] else cv2.INTER_LINEAR)
    if outline:
        k = max(1, round(w * outline))
        mask = cv2.subtract(mask, cv2.erode(mask, np.ones((2*k+1, 2*k+1), np.uint8)))
    paste(dst, mask, round(x * w - tw / 2), round(y * h - th / 2), mask.astype(np.float32) * (opacity / 255), color)


def star(dst, x, y, radius, color, stretch=1.25):
    h, w = dst.shape[:2]
    angle = np.linspace(0, math.tau, 48)
    vertices = np.stack([x*w + radius*w*np.cos(angle)**3, y*h + radius*w*stretch*np.sin(angle)**3], axis=1)
    cv2.fillPoly(dst, [np.int32(vertices)], color, cv2.LINE_AA)


def matte(image, mask, red):
    """Keep flowing fabric at the silhouette edge and soften the low-resolution mask."""
    h, w = image.shape[:2]
    small = cv2.resize(mask, (270, 480), interpolation=cv2.INTER_AREA)
    if red:
        # Recover sheer red cloth adjacent to the model that segmentation missed.
        rgb = cv2.resize(image, (270, 480))
        b, g, r = cv2.split(rgb.astype(np.int16))
        hsv = cv2.cvtColor(rgb, cv2.COLOR_BGR2HSV)
        cloth = ((hsv[:,:,0] < 8) | (hsv[:,:,0] > 164)) & (hsv[:,:,1] > 110)
        adjacent = cv2.dilate(small, np.ones((61, 61), np.uint8)) > 128
        small[cloth & adjacent] = 255
        # Follow hands ahead of the sleeves, without including the warm
        # pavement and foliage that overlap the segmenter's uncertain border.
        skin = (r > 135) & (r > g+22) & (g > b+5) & (r > b+31)
        edge = cv2.dilate(small, np.ones((23, 23), np.uint8)) > 128
        small[skin & edge] = 255
        hair = (r+g+b < 135) & (g <= r+2) & (b < r+18)
        hair[204:] = False
        small[hair & edge] = 255
        small[(hsv[:,:,0] > 25) & (hsv[:,:,0] < 90) & (hsv[:,:,1] > 70)] = 0
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    small = cv2.morphologyEx(small, cv2.MORPH_OPEN, kernel)
    small = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(small >= 128))
    for n in range(1, count):
        if stats[n, cv2.CC_STAT_AREA] < 720:
            small[labels == n] = 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(small < 128))
    for n in range(1, count):
        if stats[n, cv2.CC_STAT_AREA] < 900:
            small[labels == n] = 255
    # Edge-aware alpha using luminance as a local guide.
    guide = cv2.cvtColor(cv2.resize(image, (540, 960)), cv2.COLOR_BGR2GRAY).astype(np.float32) / 255
    prob = cv2.resize(small, (540, 960)).astype(np.float32) / 255
    def box(x):
        return cv2.blur(x, (13, 13))
    g, p = box(guide), box(prob)
    slope = (box(guide * prob) - g*p) / (box(guide * guide) - g*g + .0025)
    alpha = box(slope) * guide + box(p - slope*g)
    return cv2.resize(np.clip((alpha - .08) / .84, 0, 1), (w, h))


def project(dst, texture, center, width, yaw=0., tilt=0., pitch=0., radius=0., shadow=0., opacity=1.):
    """Pinhole projection of a textured plane rotated in 3D around its center."""
    h, w = dst.shape[:2]
    ih, iw = texture.shape[:2]
    if width < .02 or opacity <= 0:
        return
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]], np.float32)
    x, y = (corners * (width * w / 2, width * w * ih / iw / 2)).T
    ca, sa = math.cos(yaw), math.sin(yaw)
    cb, sb = math.cos(pitch), math.sin(pitch)
    cc, sc = math.cos(tilt), math.sin(tilt)
    z = -x * sa * cb + y * sb
    x, y = x * ca, x * sa * sb + y * cb
    scale = 1 / np.maximum(.3, 1 + z / (w * 1.65))
    xy = np.stack([w*center[0] + (x*cc - y*sc)*scale,
                   h*center[1] + (x*sc + y*cc)*scale], axis=1).astype(np.float32)
    pad = round(w * shadow * 3) + 3
    l, t = np.maximum([0, 0], np.floor(xy.min(0)).astype(int) - pad)
    r, b = np.minimum([w, h], np.ceil(xy.max(0)).astype(int) + pad)
    if r <= l or b <= t:
        return
    uv = ((corners + 1) * np.array([(iw-1)/2, (ih-1)/2], np.float32))
    matrix = cv2.getPerspectiveTransform(uv, (xy - [l, t]).astype(np.float32))
    size = (int(r-l), int(b-t))
    roi = dst[t:b, l:r]
    mask = np.full((ih, iw), 255, np.uint8)
    if radius:
        k = max(1, round(radius * iw))
        mask[:] = 0
        mask[k:-k] = 255
        mask[:, k:-k] = 255
        for cx in (k, iw-k-1):
            for cy in (k, ih-k-1):
                cv2.circle(mask, (cx, cy), k, 255, -1, cv2.LINE_AA)
    alpha = cv2.warpPerspective(mask, matrix, size)
    if shadow:
        sw, sh = max(2, size[0] // 6), max(2, size[1] // 6)
        shade = cv2.GaussianBlur(cv2.resize(alpha, (sw, sh)), (0, 0), max(1, w*shadow/6))
        shade = cv2.warpAffine(shade, np.float32([[1, 0, 0], [0, 1, w*shadow/6]]), (sw, sh))
        roi[:] = mix(roi, solid(*size, (30, 14, 20)), cv2.resize(shade, size).astype(np.float32) * (.45*opacity/255))
    layer = cv2.warpPerspective(texture, matrix, size, borderMode=cv2.BORDER_REPLICATE)
    roi[:] = mix(roi, layer, alpha.astype(np.float32) * (opacity / 255))
