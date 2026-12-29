"""Plan-driven editor: python engine.py in.mp4 plan.json out.mp4 [--mattes cache.npz]"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
_WIN_FLAGS = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}

try:
    from . import moves, plugins
except ImportError:
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import moves  # type: ignore[no-redef]
    import plugins  # type: ignore[no-redef]

FONT_DIRS = [
    os.path.join(HERE, "fonts"),
    "/usr/share/fonts",
    "C:/Windows/Fonts",
]


def font(name: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for d in FONT_DIRS:
        for root, _, files in os.walk(d):
            for f in files:
                if f.lower().startswith(name.lower()) and ("italic" in f.lower()) == ("italic" in name.lower()):
                    ft = ImageFont.truetype(os.path.join(root, f), size)
                    if "[wght]" in f or "Variable" in f:
                        try:
                            ft.set_variation_by_name("ExtraBold" if "Mont" in name else "Medium")
                        except Exception:
                            pass
                    return ft
    return ImageFont.load_default(size)


def ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


_cache: dict[tuple[Any, ...], np.ndarray] = {}


def text_layer(
    text: str,
    fname: str,
    size: int,
    color: tuple[int, int, int, int],
    max_w: float,
    shadow: bool = True,
    spacing: float = 0.0,
) -> np.ndarray:
    key = (text, fname, size, color, max_w, shadow, spacing)
    if key in _cache:
        return _cache[key]
    while True:
        ft = font(fname, size)
        gap = size * spacing
        w = sum(ft.getlength(c) for c in text) + gap * (len(text) - 1) if spacing else ft.getlength(text)
        if w <= max_w or size <= 24:
            break
        size = int(size * 0.94)
    pad = int(size * 0.45)
    img = Image.new("RGBA", (int(w) + 2 * pad, int(size * 1.45) + 2 * pad), (0, 0, 0, 0))

    def put(layer: Image.Image, fill: tuple[int, int, int, int], off: int = 0) -> None:
        d = ImageDraw.Draw(layer)
        x = float(pad)
        if not spacing:
            d.text((pad, pad + off), text, font=ft, fill=fill)
        else:
            for c in text:
                d.text((x, pad + off), c, font=ft, fill=fill)
                x += ft.getlength(c) + gap

    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        put(sh, (0, 0, 0, 150), int(size * 0.04))
        img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(size * 0.08)))
    top = Image.new("RGBA", img.size, (0, 0, 0, 0))
    put(top, color)
    img.alpha_composite(top)
    a = np.array(img)
    a[:, :, :3] = a[:, :, 2::-1]
    if len(_cache) > 64:
        _cache.clear()
    _cache[key] = a
    return a


def place(
    frame: np.ndarray,
    layer: np.ndarray,
    cx: float,
    cy: float,
    scale: float = 1.0,
    alpha: float = 1.0,
    yaw: float = 0.0,
    pitch: float = 0.0,
) -> np.ndarray:
    """Composite an RGBA layer with a real perspective (3D) rotation, angles in degrees."""
    H, W = frame.shape[:2]
    h, w = layer.shape[:2]
    pts = np.array([[-w / 2, -h / 2, 0], [w / 2, -h / 2, 0], [w / 2, h / 2, 0], [-w / 2, h / 2, 0]], np.float32) * scale
    ya, pa = math.radians(yaw), math.radians(pitch)
    ry = np.array([[math.cos(ya), 0, math.sin(ya)], [0, 1, 0], [-math.sin(ya), 0, math.cos(ya)]])
    rx = np.array([[1, 0, 0], [0, math.cos(pa), -math.sin(pa)], [0, math.sin(pa), math.cos(pa)]])
    p = pts @ (ry @ rx).T
    f = 1.6 * W
    dst = np.float32([[cx + x * f / (f + z), cy + y * f / (f + z)] for x, y, z in p])
    m = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), dst)
    la = layer.astype(np.float32) / 255
    la[:, :, :3] *= la[:, :, 3:]
    out = cv2.warpPerspective(la, m, (W, H), flags=cv2.INTER_LINEAR) * alpha
    res = frame.astype(np.float32) * (1 - out[:, :, 3:]) + out[:, :, :3] * 255
    return np.clip(res, 0, 255).astype(np.uint8)


def hexrgba(s: str) -> tuple[int, int, int, int]:
    s = s.lstrip("#")
    return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4)) + (255,)  # type: ignore[return-value]


class Grade:
    def __init__(self, w: int, h: int, g: dict[str, Any]) -> None:
        contrast = float(g.get("contrast", 0.0))
        warm = float(g.get("warmth", 0.0))
        vig_amt = float(g.get("vignette", 0.0))
        self.identity = abs(contrast) < 1e-4 and abs(warm) < 1e-4 and abs(vig_amt) < 1e-4
        if self.identity:
            self.lut = None
            self.vig = None
            return
        x = np.arange(256, dtype=np.float32) / 255
        curve = x + contrast * x * (1 - x) * (2 * x - 1)
        lut = np.stack(
            [
                curve + warm * (0.06 * (1 - x) ** 2 * x * 4 - 0.045 * x ** 2 * (1 - x) * 4),
                curve + warm * 0.008 * x * (1 - x) * 4,
                curve + warm * (0.055 * x ** 2 * (1 - x) * 4 - 0.030 * (1 - x) ** 2 * x * 4),
            ],
            -1,
        )
        self.lut = np.clip(lut * 255, 0, 255).astype(np.uint8).reshape(256, 1, 3)
        if vig_amt > 1e-4:
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
            r = np.sqrt(((xx / w - 0.5) / 0.75) ** 2 + ((yy / h - 0.5) / 0.75) ** 2)
            self.vig = (1 - vig_amt * np.clip(r - 0.45, 0, 1) ** 1.3 * 1.8)[..., None].astype(np.float32)
        else:
            self.vig = None

    def __call__(self, f: np.ndarray) -> np.ndarray:
        if self.identity or self.lut is None:
            return f
        out = cv2.LUT(f, self.lut)
        if self.vig is not None:
            return np.clip(out.astype(np.float32) * self.vig, 0, 255).astype(np.uint8)
        return out


def _guided_refine(guide_bgr: np.ndarray, alpha: np.ndarray, radius: int = 8, eps: float = 1.5e-3) -> np.ndarray:
    """Fast O(N) edge-aware guided filter that snaps coarse segmentation edges to true hair/shoulder boundaries."""
    I = cv2.cvtColor(guide_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    p = alpha.astype(np.float32)
    ksize = (2 * radius + 1, 2 * radius + 1)
    mean_I = cv2.boxFilter(I, cv2.CV_32F, ksize)
    mean_p = cv2.boxFilter(p, cv2.CV_32F, ksize)
    corr_I = cv2.boxFilter(I * I, cv2.CV_32F, ksize)
    corr_Ip = cv2.boxFilter(I * p, cv2.CV_32F, ksize)
    var_I = np.maximum(0.0, corr_I - mean_I * mean_I)
    cov_Ip = corr_Ip - mean_I * mean_p
    a = cov_Ip / (var_I + eps)
    b = mean_p - a * mean_I
    mean_a = cv2.boxFilter(a, cv2.CV_32F, ksize)
    mean_b = cv2.boxFilter(b, cv2.CV_32F, ksize)
    return np.clip(mean_a * I + mean_b, 0.0, 1.0)


class Mattes:
    def __init__(self, cache: Optional[str] = None) -> None:
        self.m = np.load(cache)["m"] if cache and os.path.exists(cache) else None
        self.fn = None
        self.memo: dict[int, np.ndarray] = {}
        self._prev_idx: int = -99
        self._prev_refined: Optional[np.ndarray] = None

    def raw(self, i: int, frame: np.ndarray) -> np.ndarray:
        if self.m is not None and i < len(self.m):
            return self.m[i]
        if i not in self.memo:
            if self.fn is None:
                try:
                    from .matte import matte
                except ImportError:
                    from matte import matte  # type: ignore[no-redef]

                self.fn = matte
            self.memo[i] = self.fn(frame)
            if len(self.memo) > 300:
                self.memo.pop(next(iter(self.memo)))
        return self.memo[i]

    def get(self, i: int, frame: np.ndarray, cuts: list[float], fps: float) -> np.ndarray:
        m = self.raw(i, frame).astype(np.float32)
        if self.m is not None:
            near = [
                j
                for j in (i - 1, i + 1)
                if 0 <= j < len(self.m) and not any(min(i, j) < c * fps <= max(i, j) for c in cuts)
            ]
            if near:
                m = 0.6 * m + 0.4 * np.mean([self.m[j] for j in near], axis=0)
        m = cv2.resize(m / 255.0, (frame.shape[1], frame.shape[0]), interpolation=cv2.INTER_CUBIC)
        m = np.clip((m - 0.32) / 0.38, 0.0, 1.0)
        r_px = max(4, int(min(frame.shape[:2]) * 0.011))
        m = _guided_refine(frame, m, radius=r_px, eps=1.2e-3)
        # Temporal EMA smoothing within the same shot eliminates frame-to-frame mask shimmer
        crossed_cut = any(min(self._prev_idx, i) < c * fps <= max(self._prev_idx, i) for c in cuts)
        if self._prev_refined is not None and abs(i - self._prev_idx) == 1 and not crossed_cut:
            if self._prev_refined.shape == m.shape:
                m = 0.72 * m + 0.28 * self._prev_refined
        self._prev_idx = i
        self._prev_refined = m
        return m[..., None]


def zoom(f: np.ndarray, z: float, cx: float, cy: float, dx: float = 0) -> np.ndarray:
    if abs(z - 1.0) < 0.002 and abs(dx) < 0.5:
        return f
    H, W = f.shape[:2]
    m = np.float32([[z, 0, (1 - z) * cx * W + dx], [0, z, (1 - z) * cy * H]])
    return cv2.warpAffine(f, m, (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT_101)


def behind_text(frame: np.ndarray, mask: np.ndarray, e: dict[str, Any], t: float) -> np.ndarray:
    H, W = frame.shape[:2]
    u = t - e["start"]
    left = e["end"] - t
    k = ease(u / 0.7)
    a = min(1.0, u / 0.25, max(0.0, left) / 0.25)
    col = hexrgba(e.get("color", "#FFF4D6"))
    big = text_layer(e["text"].upper(), "Anton", int(W * 0.34), col, W * 0.94, shadow=True, spacing=0.03)
    cy = e.get("y", 0.19) * H
    # Dim background slightly behind the giant 3D word so typography pops cleanly
    dim_bg = (frame.astype(np.float32) * (1.0 - 0.16 * a * (1.0 - mask))).astype(np.uint8)
    back = place(
        dim_bg,
        big,
        W / 2,
        cy + (1 - k) * H * 0.06,
        1 + 0.07 * u / max(0.1, e["end"] - e["start"]),
        a,
        yaw=(1 - k) * 34,
        pitch=(1 - k) * -18,
    )
    out = (back * (1 - mask) + frame * mask).astype(np.uint8)
    if e.get("sub"):
        s = text_layer(e["sub"], "Lora-Italic", int(W * 0.082), hexrgba(e.get("sub_color", "#FFF6E6")), W * 0.82)
        out = place(
            out, s, W / 2, H * e.get("sub_y", 0.80) + (1 - ease((u - 0.3) / 0.6)) * 34, 1, a * min(1, max(0, u - 0.3) / 0.35)
        )
    return out


def caption(frame: np.ndarray, e: dict[str, Any], t: float) -> np.ndarray:
    H, W = frame.shape[:2]
    words = e["text"].split()
    u = t - e["start"]
    col = hexrgba(e.get("color", "#FFF6E6"))
    size = int(W * 0.082)
    layers = [text_layer(w, "Lora-Italic" if e.get("style") == "soft" else "Montserrat", size, col, W * 0.8) for w in words]
    widths = [l.shape[1] - 2 * int(size * 0.45) for l in layers]
    space = size * 0.28
    x = (W - sum(widths) - space * (len(words) - 1)) / 2
    y = e.get("y", 0.83) * H
    out_a = min(1, max(0, e["end"] - t) / 0.25)
    for n, (l, wd) in enumerate(zip(layers, widths)):
        k = ease((u - n * 0.14) / 0.4)
        if k > 0:
            frame = place(frame, l, x + wd / 2, y + (1 - k) * 55, 0.85 + 0.15 * k, k * out_a, pitch=(1 - k) * 60)
        x += wd + space
    return frame


def polaroid(snap: np.ndarray, frame: np.ndarray, e: dict[str, Any], t: float) -> np.ndarray:
    H, W = frame.shape[:2]
    u = t - e["start"]
    k = ease(u / 0.45)
    bg = cv2.GaussianBlur(cv2.resize(frame, (W // 4, H // 4)), (0, 0), 7)
    bg = (cv2.resize(bg, (W, H)) * 0.6).astype(np.uint8)
    cw = int(W * 0.80)
    ph = int(cw * 1.25)
    b = int(cw * 0.05)
    card = np.full((ph + b + int(cw * 0.2), cw + 2 * b, 4), (232, 242, 250, 255), np.uint8)
    sw = snap.shape[1]
    sh = int(sw * 1.25)
    top = int(np.clip(e.get("crop_y", 0.08) * H, 0, max(0, H - sh)))
    card[b : b + ph, b : b + cw, :3] = cv2.resize(snap[top : top + sh], (cw, ph), interpolation=cv2.INTER_AREA)
    label = text_layer(e.get("label", "this one"), "Lora-Italic", int(cw * 0.085), (70, 40, 35, 255), cw * 0.9, shadow=False)
    lh, lw = label.shape[:2]
    ly = b + ph + (card.shape[0] - b - ph - lh) // 2
    lx = (card.shape[1] - lw) // 2
    ly = max(0, min(ly, card.shape[0] - lh))
    al = label[:, :, 3:] / 255
    card[ly : ly + lh, lx : lx + lw, :3] = card[ly : ly + lh, lx : lx + lw, :3] * (1 - al) + label[:, :, :3] * al
    out = place(bg, card, W / 2, H * 0.48, 1.18 - 0.18 * k, 1, yaw=(1 - k) * -35 + 4 * u)
    flash = max(0, 1 - u / 0.18)
    return cv2.addWeighted(out, 1 - flash, np.full_like(out, 255), flash, 0)


def bars(frame: np.ndarray, e: dict[str, Any], t: float) -> np.ndarray:
    H, _ = frame.shape[:2]
    k = ease((t - e["start"]) / 0.5) * ease((e["end"] - t) / 0.4)
    n = int(H * 0.085 * k)
    if n:
        frame[:n] = 12
        frame[-n:] = 12
    return frame


def leak(frame: np.ndarray, strength: float, u: float) -> np.ndarray:
    H, W = frame.shape[:2]
    yy, xx = np.mgrid[0 : H // 8, 0 : W // 8].astype(np.float32)
    g = np.exp(-(((xx / (W / 8) - (-0.1 + 1.2 * u)) / 0.38) ** 2 + ((yy / (H / 8) - 0.25) / 0.5) ** 2))
    col = cv2.resize(g[..., None] * np.float32([60, 150, 255]) * strength, (W, H))
    return (255 - (255 - frame.astype(np.float32)) * (1 - col / 255)).astype(np.uint8)


def person_fx(
    f: np.ndarray, mask: np.ndarray, e: dict[str, Any], t: float, past: list[tuple[np.ndarray, np.ndarray]]
) -> np.ndarray:
    H, W = f.shape[:2]
    k = ease((t - e["start"]) / 0.35) * ease((e["end"] - t) / 0.35)
    kind = e["type"]
    if kind == "color_pop":
        # High-contrast selective color: sleek darkened monochrome backdrop, vibrant subject
        gray = cv2.cvtColor(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR).astype(np.float32)
        muted_bg = (gray * 0.92 + f.astype(np.float32) * 0.08) * 0.78
        subj_boost = np.clip(f.astype(np.float32) * 1.04, 0, 255)
        out = muted_bg * (1 - mask) + subj_boost * mask
    elif kind == "depth":
        # Unmistakable creamy cinema lens bokeh + subtle backdrop dim so subject pops forward in 3D
        sigma = max(3.6, W * 0.0075)
        small = cv2.GaussianBlur(cv2.resize(f, (W // 3, H // 3), interpolation=cv2.INTER_AREA), (0, 0), sigma)
        bokeh_bg = cv2.resize(small, (W, H), interpolation=cv2.INTER_CUBIC).astype(np.float32) * 0.86
        out = bokeh_bg * (1 - mask) + np.clip(f.astype(np.float32) * 1.03, 0, 255) * mask
    elif kind == "outline":
        hard = (mask[..., 0] > 0.50).astype(np.uint8)
        ksz = max(13, int(W * 0.024) | 1)
        ring = cv2.dilate(hard, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksz, ksz))) - hard
        ring_soft = np.clip(cv2.GaussianBlur(ring.astype(np.float32), (0, 0), 1.3) * 1.25, 0.0, 1.0)[..., None]
        out = f * (mask + (1 - mask) * 0.52)
        out = out * (1 - ring_soft) + 250.0 * ring_soft
    else:
        out = f.astype(np.float32)
        for n, (old, om) in enumerate(past[::-4][1:3]):
            a = om * (1 - mask) * (0.48 - 0.16 * n)
            out = out * (1 - a) + old * a
    return np.clip(f * (1 - k) + out * k, 0, 255).astype(np.uint8)


def sparkles(f: np.ndarray, e: dict[str, Any], t: float, mask: Optional[np.ndarray] = None) -> np.ndarray:
    H, W = f.shape[:2]
    rng = np.random.default_rng(int(e["start"] * 100))
    layer = np.zeros_like(f)
    x0, y0, x1, y1 = e.get("face", [0.3, 0.15, 0.7, 0.45])
    n = 0
    while n < 14:
        x, y, ph = rng.random(3)
        if x0 - 0.08 < x < x1 + 0.08 and y0 - 0.06 < y < y1 + 0.12:
            continue
        n += 1
        r = int(W * 0.020 * max(0, math.sin((t - e["start"]) * 5 + ph * 6.3)))
        if r > 2:
            c = (int(x * W), int(y * H))
            for ax in ((r, max(1, r // 7)), (max(1, r // 7), r)):
                cv2.ellipse(layer, c, ax, 0, 0, 360, (215, 240, 255), -1, cv2.LINE_AA)
    glow = cv2.add(layer, cv2.GaussianBlur(layer, (0, 0), 6))
    if mask is not None:
        glow = (glow.astype(np.float32) * (1.0 - 0.92 * mask)).astype(np.uint8)
    return cv2.add(f, glow)


def panels(f: np.ndarray, e: dict[str, Any], t: float, face: tuple[float, float]) -> np.ndarray:
    """Three stacked rows, all centred on the face: live, closer, and black and white."""
    H, W = f.shape[:2]
    out = np.full_like(f, 14)
    k = ease((t - e["start"]) / 0.45)
    gap = int(H * 0.006)
    ph = (H - 2 * gap) // 3
    for n, z in enumerate((1.0, 1.3, 1.1)):
        src = zoom(f, z, face[0], face[1])
        y0 = int(np.clip(face[1] * H - ph * 0.45, 0, H - ph))
        row = src[y0 : y0 + ph]
        if n == 2:
            row = cv2.cvtColor(cv2.cvtColor(row, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        dx = int((1 - k) * W * (1 if n % 2 else -1))
        shown = np.full_like(row, 14)
        if dx >= 0:
            shown[:, dx:] = row[:, : W - dx]
        else:
            shown[:, : W + dx] = row[:, -dx:]
        out[n * (ph + gap) : n * (ph + gap) + ph] = shown
    return out


def ref_lab_accent(f: np.ndarray, mask: Optional[np.ndarray], e: dict[str, Any], t: float) -> np.ndarray:
    """Render Reference Lab learned transitions (`ref_mask`, `ref_curve`, `ref_wipe`, `ref_cutout`) at full resolution."""
    H, W = f.shape[:2]
    dur = max(0.05, float(e["end"]) - float(e["start"]))
    u = min(1.0, max(0.0, (t - float(e["start"])) / dur))
    kind = e["type"]
    anchor = e.get("anchor", [0.5, 0.30])
    if kind == "ref_curve" and e.get("keys"):
        keys = np.asarray(e["keys"], dtype=np.float32)
        if keys.ndim == 2 and len(keys) >= 2 and keys.shape[1] >= 6:
            pos = u * (len(keys) - 1)
            left = min(int(pos), len(keys) - 2)
            vec = keys[left] + (keys[left + 1] - keys[left]) * (pos - left)
            # Smooth bell envelope so the frame enters and exits at 1:1 native sharpness
            weight = math.sin(math.pi * u) ** 0.85
            zm, angle, sx, sy, light_d, sat_d = [float(v) * weight for v in vec[:6]]
            out = f
            if max(abs(zm), abs(angle), abs(sx), abs(sy)) > 0.0005:
                rad = math.radians(angle)
                cover = math.cos(rad) + abs(math.sin(rad)) * max(W / H, H / W)
                max_cap = 1.09 if W <= 768 else 1.16
                scale = min(max_cap, max(1.0, cover * math.exp(max(0.0, zm * 0.55))))
                mat = cv2.getRotationMatrix2D((W / 2.0, H / 2.0), angle * 0.75, scale)
                max_shift = max(0.0, (scale - 1.0) * 0.42)
                dx = float(np.clip(sx, -max_shift, max_shift)) * W
                dy = float(np.clip(sy, -max_shift, max_shift)) * H
                mat[:, 2] += [dx, dy]
                out = cv2.warpAffine(f, mat, (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT_101)
            if abs(sat_d) > 0.005:
                mono = cv2.cvtColor(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
                out = cv2.addWeighted(out, 1.0 + sat_d * 0.55, mono, -sat_d * 0.55, 0)
            if abs(light_d) > 0.003:
                out = cv2.addWeighted(out, 1.0, out, 0.0, light_d * 110.0)
            return out
    elif kind == "ref_mask" and e.get("arrival"):
        grid = e.get("_grid_cache")
        if grid is None or grid.shape != (H, W):
            arr = np.asarray(e["arrival"], dtype=np.float32)
            grid = cv2.resize(arr, (W, H), interpolation=cv2.INTER_CUBIC)
            e["_grid_cache"] = grid
        delta = ease(u) - (0.05 + 0.88 * np.clip(grid, 0.0, 1.0))
        alpha = np.clip(0.5 + delta * 11.0, 0.0, 1.0)[..., None]
        edge_glow = np.exp(-((delta / 0.055) ** 2))[..., None] * 0.45
        silver = cv2.cvtColor(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        styled = cv2.addWeighted(silver, 0.72, zoom(f, 1.045, anchor[0], anchor[1]), 0.28, 8)
        blended = styled.astype(np.float32) * (1.0 - alpha) + f.astype(np.float32) * alpha
        blended = blended + edge_glow * np.float32([235, 245, 255]) * (1.0 - u * 0.4)
        return np.clip(blended, 0, 255).astype(np.uint8)
    elif kind == "ref_wipe":
        direction = int(e.get("direction", 1)) or 1
        p = ease(u)
        x = int(round(W * (p if direction > 0 else 1.0 - p)))
        silver = cv2.cvtColor(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        alt = cv2.addWeighted(silver, 0.65, zoom(f, 1.04, anchor[0], anchor[1]), 0.35, 6)
        out = alt.copy()
        if direction > 0:
            out[:, :x] = f[:, :x]
        else:
            out[:, x:] = f[:, x:]
        if 2 < x < W - 2:
            cv2.line(out, (x, 0), (x, H), (252, 252, 255), max(3, int(W * 0.012)), cv2.LINE_AA)
        return out
    elif kind == "ref_cutout" and mask is not None:
        sub_kind = str(e.get("motion", "rise"))
        direction = int(e.get("direction", 1)) or 1
        rem = (1.0 - ease(min(1.0, u / 0.78))) ** 2
        if rem < 0.002:
            return f
        dx = int(round(direction * W * 0.38 * rem)) if sub_kind == "slide" else 0
        dy = int(round(H * 0.36 * rem * (-1 if sub_kind == "drop" else 1))) if sub_kind in ("rise", "drop") else 0
        bg_soft = cv2.GaussianBlur(cv2.resize(f, (W // 3, H // 3), interpolation=cv2.INTER_AREA), (0, 0), 3.0)
        base = cv2.addWeighted(cv2.resize(bg_soft, (W, H), interpolation=cv2.INTER_CUBIC), 0.75, f, 0.25, 0).astype(np.float32)
        mat = np.float32([[1.0, 0.0, float(dx)], [0.0, 1.0, float(dy)]])
        subj = cv2.warpAffine(f, mat, (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        m_shift = cv2.warpAffine(mask[..., 0], mat, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)[..., None]
        hard = (m_shift[..., 0] > 0.48).astype(np.uint8)
        ring = (cv2.dilate(hard, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))) - hard)[..., None].astype(np.float32)
        comp = base * (1.0 - ring * 0.85) + 252.0 * (ring * 0.85)
        comp = comp * (1.0 - m_shift) + subj * m_shift
        settle = ease(max(0.0, (u - 0.72) / 0.28))
        return np.clip(comp * (1.0 - settle) + f.astype(np.float32) * settle, 0, 255).astype(np.uint8)
    return f


def render_plan(
    src: str,
    plan: dict[str, Any],
    out: str,
    mattes_cache: Optional[str] = None,
    *,
    mattes_obj: Optional[Mattes] = None,
    allow_preview: bool = False,
    mirror_horizontal: bool = False,
    hook_text: str = "",
    render_hook_banner: bool = False,
    subscribe_cta: bool = False,
    subscribe_text: str = "Subscribe for more",
) -> str:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg executable not found on PATH.")

    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {src}")

    fps = cap.get(5) or 30.0
    W, H = int(cap.get(3)) // 2 * 2, int(cap.get(4)) // 2 * 2
    ev = plan["events"]
    cuts = plan.get("cuts", [])
    of = lambda kind: [e for e in ev if e["type"] == kind]

    # Identify ONLY frames needed by non-sequential time-remap windows or polaroid snapshots (100% lossless, zero JPEG loss)
    approx_frames = max(1, int(cap.get(7) or 0))
    need_bank: set[int] = set()
    time_spans: list[tuple[int, int]] = []
    for e in ev:
        if e["type"] in moves.TIME:
            i0 = max(0, int(math.floor(float(e["start"]) * fps)) - 1)
            i1 = int(math.ceil(float(e["end"]) * fps)) + 2
            time_spans.append((i0, i1))
            need_bank.update(range(i0, i1 + 1))
        elif e["type"] == "polaroid" and "snap" in e:
            need_bank.add(max(0, int(float(e["snap"]) * fps)))

    def _norm_frame(raw_in: np.ndarray) -> np.ndarray:
        if raw_in.shape[1] != W or raw_in.shape[0] != H:
            raw_in = cv2.resize(raw_in, (W, H), interpolation=cv2.INTER_LANCZOS4)
        if mirror_horizontal:
            raw_in = cv2.flip(raw_in, 1)
        return raw_in

    bank: dict[int, np.ndarray] = {}
    total_frames = 0
    if need_bank:
        try:
            idx_scan = 0
            while True:
                ok, raw_in = cap.read()
                if not ok:
                    break
                if idx_scan in need_bank:
                    bank[idx_scan] = _norm_frame(raw_in)
                idx_scan += 1
            total_frames = idx_scan
        finally:
            cap.release()
        if total_frames == 0:
            raise RuntimeError(f"No readable frames in video: {src}")
        cap = cv2.VideoCapture(src)
        if not cap.isOpened():
            raise RuntimeError(f"Could not reopen video: {src}")
    else:
        total_frames = approx_frames

    grade = Grade(W, H, plan.get("grade", {}))
    mattes = mattes_obj if mattes_obj is not None else Mattes(mattes_cache)

    draw_hook_fn = None
    draw_cta_fn = None
    if (render_hook_banner and hook_text) or subscribe_cta:
        backend_root = str(Path(HERE).resolve().parents[2])
        if backend_root not in sys.path:
            sys.path.insert(0, backend_root)
        from app.services.fx_renderer import _draw_hook_banner, _draw_subscribe_cta

        draw_hook_fn = _draw_hook_banner
        draw_cta_fn = _draw_subscribe_cta

    plug: dict[str, tuple[Any, list[str], dict[str, Any]]] = {}
    history: list[np.ndarray] = []
    for e in of("plugin"):
        card_path = Path(plugins.paths(e["id"])[0])
        card = json.loads(card_path.read_text(encoding="utf-8"))
        plug[e["id"]] = (
            plugins.load_render(e["id"], require_approval=not (allow_preview and e.get("preview"))),
            list(card.get("needs") or []),
            dict(card.get("params") or {}),
        )

    Path(out).parent.mkdir(parents=True, exist_ok=True)
    stderr_tmp = tempfile.TemporaryFile()
    ff = subprocess.Popen(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{W}x{H}",
            "-r",
            f"{fps:.6f}",
            "-i",
            "-",
            "-i",
            src,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0?",
            "-sws_flags",
            "lanczos+accurate_rnd+full_chroma_int+full_chroma_inp",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "14",
            "-profile:v",
            "high",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            out,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=stderr_tmp,
        **_WIN_FLAGS,
    )

    i = 0
    snaps: dict[int, np.ndarray] = {}
    past: list[tuple[np.ndarray, np.ndarray]] = []
    held: Optional[np.ndarray] = None
    total = max(1, total_frames) / fps
    opening_face_top = plan.get("opening_face_top")
    snap_indices = {max(0, int(float(e["snap"]) * fps)) for e in of("polaroid") if "snap" in e}
    try:
        while True:
            ok, seq_in = cap.read()
            if not ok:
                break
            seq_raw = bank.get(i)
            if seq_raw is None:
                seq_raw = _norm_frame(seq_in)
            max_valid = (total_frames - 1) if total_frames > 0 else i
            j = min(max_valid, max(0, moves.source_index(ev, i, fps)))
            raw = seq_raw if j == i else bank.get(j, seq_raw)
            # Free lossless time-window frames once their window has completely passed
            if bank and time_spans:
                for s0, s1 in time_spans:
                    if i == s1 + 1:
                        for dead_k in range(s0, s1 + 1):
                            if dead_k not in snap_indices and not any(a0 <= dead_k <= a1 for a0, a1 in time_spans if a1 > i):
                                bank.pop(dead_k, None)
            t = i / fps
            graded = grade(raw)
            f = graded.copy() if plug else graded

            for e in of("behind_text"):
                if e["start"] <= t < e["end"]:
                    f = behind_text(f, mattes.get(j, raw, cuts, fps), e, t)
            fx = [e for e in ev if e["type"] in ("color_pop", "depth", "outline", "echo") and e["start"] <= t < e["end"]]
            if fx:
                mask = mattes.get(j, raw, cuts, fps)
                past = (past + [(f, mask)])[-11:] if fx[0]["type"] == "echo" else []
                f = person_fx(f, mask, fx[0], t, past)
            for e in of("plugin"):
                if e["start"] <= t < e["end"]:
                    render_fn, needs, params = plug[e["id"]]
                    face = e.get("face")
                    if "face" in needs and face is None:
                        try:
                            from .faces import face as read_face
                        except ImportError:
                            from faces import face as read_face  # type: ignore[no-redef]

                        r = read_face(cv2.resize(raw, (540, int(540 * H / W))))
                        face = r and r["box"]
                    beat = max([math.exp(-(t - b) / 0.15) for b in plan.get("beats", []) if t >= b], default=0.0)
                    dur_ev = max(0.01, float(e["end"]) - float(e["start"]))
                    ctx = {
                        "mask": mattes.get(j, raw, cuts, fps) if "mask" in needs else None,
                        "face": face,
                        "t": t - e["start"],
                        "dur": dur_ev,
                        "past": list(history),
                        "beat": beat,
                        "params": dict(params),
                    }
                    f = plugins.apply(render_fn, f, (t - e["start"]) / dur_ev, ctx)
            if plug:
                history = (history + [graded])[-12:]
            for e in ev:
                if e["type"] in moves.LOOKS and e["start"] <= t < e["end"]:
                    mask = mattes.get(j, raw, cuts, fps) if e["type"] in moves.NEEDS_MASK else None
                    f = moves.apply(f, mask, e, t)
            for e in ev:
                if e["type"] in ("ref_mask", "ref_curve", "ref_wipe", "ref_cutout") and e["start"] <= t < e["end"]:
                    r_mask = mattes.get(j, raw, cuts, fps) if e["type"] == "ref_cutout" else None
                    f = ref_lab_accent(f, r_mask, e, t)
            for e in of("panels"):
                if e["start"] <= t < e["end"]:
                    f = panels(f, e, t, tuple(e.get("anchor", (0.5, 0.3))))  # type: ignore[arg-type]

            z, anchor = 1.0, (0.5, 0.28)
            for e in of("push"):
                if e["start"] <= t < e["end"]:
                    u_cam = (t - e["start"]) / max(0.01, e["end"] - e["start"])
                    if e.get("breathe"):
                        # Smooth zero-jump bell curve inside an uncut shot (1.0 -> 1+amt -> 1.0)
                        z *= 1 + e.get("amount", 0.06) * math.sin(math.pi * u_cam) ** 1.15
                    else:
                        # Shot-spanning push ending cleanly right on a scene cut or video end
                        z *= 1 + e.get("amount", 0.065) * (0.5 - 0.5 * math.cos(math.pi * u_cam))
                    anchor = tuple(e.get("anchor", anchor))  # type: ignore[assignment]
            for e in of("pull"):
                if e["start"] <= t < e["end"]:
                    u_cam = (t - e["start"]) / max(0.01, e["end"] - e["start"])
                    # Smooth S-curve pull starting only at t=0 or on an actual scene cut
                    z *= 1 + e.get("amount", 0.065) * (0.5 + 0.5 * math.cos(math.pi * u_cam))
                    anchor = tuple(e.get("anchor", anchor))  # type: ignore[assignment]
            for e in of("punch"):
                dt_p = t - e["at"]
                if 0 <= dt_p < 0.42:
                    # Smooth attack + decay (0 at dt=0 -> peak at ~0.06s -> 0 at 0.42s, zero hard 1-frame snap)
                    env = math.sin(math.pi * min(1.0, dt_p / 0.12)) if dt_p < 0.12 else math.cos(math.pi / 2 * (dt_p - 0.12) / 0.30) ** 2
                    z *= 1 + e.get("amount", 0.038) * max(0.0, env)

            dx, blur, flash, spin = 0.0, 0, 0.0, 0.0
            through: Optional[float] = None
            for e in of("transition"):
                d = t - e["at"]
                if abs(d) < (0.25 if e.get("style") == "through" else 0.2):
                    p = 1 - abs(d) / 0.2
                    if e.get("style") == "whip":
                        dx += (-1 if d < 0 else 1) * W * 0.08 * p * p
                        blur = max(blur, int(W * 0.08 * p * p))
                        z *= 1 + 0.05 * p
                    elif e.get("style") == "through":
                        through = d
                    elif e.get("style") == "spin":
                        spin = (-1 if d < 0 else 1) * 18 * p ** 3
                        z *= 1 + 0.24 * p * p
                    elif e.get("style") == "zoom":
                        z *= 1 + 0.18 * p ** 3
                        flash = max(flash, 0.18 * p * p)
                    else:
                        flash = max(flash, 0.42 * p ** 3)
            if z != 1 or dx:
                f = zoom(f, z, anchor[0], anchor[1], dx)
            if through is None:
                held = f
            elif through < 0:
                held = f
                f = moves.zoom_through(f, None, through, anchor)
            else:
                f = moves.zoom_through(f, held, through, anchor)
            if spin:
                f = cv2.warpAffine(f, cv2.getRotationMatrix2D((W / 2, H / 2), spin, 1), (W, H), borderMode=cv2.BORDER_REFLECT)
            if blur > 2:
                f = cv2.blur(f, (blur, 1))

            for e in of("leak"):
                if e["start"] <= t < e["end"]:
                    u = (t - e["start"]) / max(0.01, e["end"] - e["start"])
                    f = leak(f, e.get("strength", 0.5) * math.sin(math.pi * u), u)
            for n, e in enumerate(of("polaroid")):
                if e["start"] <= t < e["end"]:
                    if n not in snaps:
                        pick = raw
                        if "snap" in e:
                            sj = max(0, int(e["snap"] * fps))
                            pick = bank.get(sj, raw)
                        snaps[n] = grade(pick)
                    f = polaroid(snaps[n], f, e, t)
            for e in of("sparkles"):
                if e["start"] <= t < e["end"]:
                    f = sparkles(f, e, t, mattes.get(j, raw, cuts, fps))
            for e in of("reveal"):
                if e["start"] <= t < e["end"]:
                    g = cv2.cvtColor(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
                    edge = ease((t - e["start"]) / max(0.01, e["end"] - e["start"])) * 1.3 - 0.15
                    m = np.clip((edge - (np.arange(W)[None, :] / W * 0.8 + np.arange(H)[:, None] / H * 0.2)) * 10 + 0.5, 0, 1)[
                        ..., None
                    ]
                    f = (g * (1 - m) + f * m).astype(np.uint8)
            for e in of("bars"):
                if e["start"] <= t < e["end"]:
                    f = bars(f, e, t)
            for e in of("caption"):
                if e["start"] <= t < e["end"]:
                    f = caption(f, e, t)
            if flash:
                f = cv2.addWeighted(f, 1 - flash, np.full_like(f, (225, 240, 255)), flash, 0)

            if draw_hook_fn is not None and render_hook_banner and hook_text:
                f = draw_hook_fn(f, hook_text, t, total, opening_face_top)
            if draw_cta_fn is not None and subscribe_cta and total > 1.0 and t >= max(0.0, total - 2.5):
                cta_prog = (t - max(0.0, total - 2.5)) / max(0.1, total - max(0.0, total - 2.5))
                f = draw_cta_fn(f, subscribe_text, cta_prog)

            assert ff.stdin is not None
            ff.stdin.write(np.ascontiguousarray(f).tobytes())
            i += 1
    finally:
        cap.release()
        bank.clear()
        if ff.stdin is not None:
            try:
                ff.stdin.close()
            except Exception:
                pass
        rc = ff.wait()
        stderr_tmp.seek(0)
        err = stderr_tmp.read().decode("utf-8", errors="replace")
        stderr_tmp.close()

    if rc != 0 or i == 0:
        raise RuntimeError(f"edit_engine FFmpeg encode failed (frames={i}): {err[-300:]}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("plan")
    ap.add_argument("out")
    ap.add_argument("--mattes")
    ap.add_argument("--allow-preview", action="store_true")
    ap.add_argument("--mirror", action="store_true")
    ap.add_argument("--hook-text", default="")
    ap.add_argument("--subscribe-text", default="")
    a = ap.parse_args()
    with open(a.plan, "r", encoding="utf-8") as pf:
        plan = json.load(pf)
    render_plan(
        a.src,
        plan,
        a.out,
        a.mattes,
        allow_preview=a.allow_preview,
        mirror_horizontal=a.mirror,
        hook_text=a.hook_text,
        render_hook_banner=bool(a.hook_text),
        subscribe_cta=bool(a.subscribe_text),
        subscribe_text=a.subscribe_text or "Subscribe for more",
    )


if __name__ == "__main__":
    main()
