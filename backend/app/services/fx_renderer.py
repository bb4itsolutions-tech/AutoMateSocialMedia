import asyncio
import logging
import math
from pathlib import Path
import random
import shutil
import subprocess

from app.services.win_subprocess import no_window_kwargs
import tempfile
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

_FONTS_DIR = Path(__file__).resolve().parent.parent / "fonts"

_CAPTION_FONT_CANDIDATES = (
    "C:/Windows/Fonts/Nirmala.ttc",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def _load_caption_font(
    size: int,
    needs_indic: bool = False,
    weight: str = "bold",
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if needs_indic:
        candidates = _CAPTION_FONT_CANDIDATES
    elif weight == "italic_serif":
        candidates = (
            str(_FONTS_DIR / "PlayfairDisplay-Italic.ttf"),
            "C:/Windows/Fonts/georgiai.ttf",
            "C:/Windows/Fonts/timesi.ttf",
        )
    elif weight == "script":
        candidates = (
            str(_FONTS_DIR / "DancingScript-Bold.ttf"),
            str(_FONTS_DIR / "PlayfairDisplay-Italic.ttf"),
            "C:/Windows/Fonts/georgiai.ttf",
        )
    elif weight == "medium":
        candidates = (
            str(_FONTS_DIR / "Montserrat-Medium.ttf"),
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
        )
    else:
        candidates = (
            str(_FONTS_DIR / "Montserrat-ExtraBold.ttf"),
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/Nirmala.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        )
    for candidate in candidates:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _draw_kinetic_caption(
    frame: np.ndarray,
    text: str,
    progress: float,
    style: str = "hormozi",
) -> np.ndarray:
    """Render word-by-word active-highlighted viral Shorts captions (Hormozi, Iman, Ali, Neon Pop)."""
    raw_text = text.strip()
    if not raw_text:
        return frame

    h, w = frame.shape[:2]
    needs_indic = any(ord(ch) > 127 for ch in raw_text)
    style_key = (style or "hormozi").lower()

    if not needs_indic:
        if style_key in {"hormozi", "neon_pop", "viral_box", "cyber_glow"}:
            raw_text = raw_text.upper()
        elif style_key == "iman":
            raw_text = raw_text.lower()

    words = raw_text.split()
    if not words:
        return frame

    active_idx = min(len(words) - 1, max(0, int(progress * len(words))))

    if style_key == "editorial":
        # Dual-Font Editorial Pairing (Montserrat-ExtraBold + PlayfairDisplay-Italic)
        sans_size = max(18, int(w * 0.060))
        serif_size = max(20, int(w * 0.068))
        dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
        while sans_size > 14:
            f_sans = _load_caption_font(sans_size, needs_indic=needs_indic, weight="bold")
            f_serif = _load_caption_font(serif_size, needs_indic=needs_indic, weight="italic_serif")
            total_check = sum(
                dummy.textbbox((0, 0), wd, font=(f_serif if i == active_idx else f_sans))[2]
                - dummy.textbbox((0, 0), wd, font=(f_serif if i == active_idx else f_sans))[0]
                for i, wd in enumerate(words)
            ) + int(dummy.textlength(" ", font=f_sans)) * max(0, len(words) - 1)
            if total_check <= int(w * 0.84):
                break
            sans_size -= 2
            serif_size -= 2

        ss = 2
        hi_sans = _load_caption_font(sans_size * ss, needs_indic=needs_indic, weight="bold")
        hi_serif = _load_caption_font(serif_size * ss, needs_indic=needs_indic, weight="italic_serif")
        space_w = int(dummy.textlength(" ", font=hi_sans))

        metrics = []
        total_w = 0
        max_top, max_bot = 999999, -999999
        for i, wd in enumerate(words):
            f_cur = hi_serif if i == active_idx else hi_sans
            bb = dummy.textbbox((0, 0), wd, font=f_cur)
            ww = bb[2] - bb[0]
            metrics.append((wd, ww, f_cur, i == active_idx))
            total_w += ww + (space_w if i < len(words) - 1 else 0)
            max_top = min(max_top, bb[1])
            max_bot = max(max_bot, bb[3])

        line_h = max(20, max_bot - max_top)
        pad_x, pad_y = int(20 * ss), int(14 * ss)
        layer = Image.new("RGBA", (total_w + pad_x * 2 + 24, line_h + pad_y * 2 + 24), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        cur_x = 12 + pad_x
        base_y = 12 + pad_y - max_top

        for wd, ww, f_cur, is_act in metrics:
            fill = (254, 240, 138, 255) if is_act else (255, 255, 255, 255)
            # Soft editorial drop shadow + crisp dark edge
            draw.text((cur_x + 3, base_y + 5), wd, font=f_cur, fill=(0, 0, 0, 175))
            draw.text(
                (cur_x, base_y),
                wd,
                font=f_cur,
                fill=fill,
                stroke_width=max(2, (sans_size * ss) // 16),
                stroke_fill=(15, 15, 20, 210),
            )
            cur_x += ww + space_w

        layer_1x = layer.resize(
            (layer.width // ss, layer.height // ss),
            resample=Image.Resampling.LANCZOS,
        )
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        img = Image.fromarray(rgb).convert("RGBA")
        px = max(4, (w - layer_1x.width) // 2)
        py = max(8, min(h - layer_1x.height - 16, int(h * 0.71) - layer_1x.height // 2))
        img.alpha_composite(layer_1x, dest=(px, py))
        return cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)

    active_idx = min(len(words) - 1, max(0, int(progress * len(words))))
    weight = "medium" if style_key == "iman" else "bold"

    # Keep font_size constant across frames of a chunk so words never shift/jitter
    base_ratio = 0.050 if style_key == "iman" else 0.066 if style_key in {"viral_box", "cyber_glow"} else 0.064
    max_line_w = int(w * 0.84)
    font_size = max(18, int(w * base_ratio))
    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))

    joined = " ".join(words)
    while font_size > 15:
        f_test = _load_caption_font(font_size, needs_indic=needs_indic, weight=weight)
        bb = dummy.textbbox((0, 0), joined, font=f_test)
        if (bb[2] - bb[0]) <= max_line_w:
            break
        font_size -= 2

    ss = 2
    hi_font = _load_caption_font(font_size * ss, needs_indic=needs_indic, weight=weight)
    space_w = int(dummy.textlength(" ", font=hi_font))

    word_metrics: list[tuple[str, int, tuple[int, int, int, int]]] = []
    total_w = 0
    max_top = 999999
    max_bot = -999999
    for idx, word in enumerate(words):
        bb = dummy.textbbox((0, 0), word, font=hi_font)
        ww = bb[2] - bb[0]
        word_metrics.append((word, ww, bb))
        total_w += ww + (space_w if idx < len(words) - 1 else 0)
        max_top = min(max_top, bb[1])
        max_bot = max(max_bot, bb[3])

    line_h = max(20, max_bot - max_top)
    pad_x = int(22 * ss)
    pad_y = int(14 * ss)
    canvas_w = total_w + pad_x * 2 + 24
    canvas_h = line_h + pad_y * 2 + 24

    layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    # Frosted dark glass pill backdrop for hormozi & cyber_glow so captions stay crisp without clutter
    if style_key in {"hormozi", "cyber_glow"}:
        outline_col = (56, 189, 248, 130) if style_key == "cyber_glow" else (255, 255, 255, 35)
        draw.rounded_rectangle(
            [12, 12, canvas_w - 12, canvas_h - 12],
            radius=int(14 * ss),
            fill=(10, 12, 20, 140),
            outline=outline_col,
            width=max(2, ss),
        )

    cur_x = 12 + pad_x
    base_y = 12 + pad_y - max_top

    for idx, (word, ww, bb) in enumerate(word_metrics):
        is_active = idx == active_idx

        if style_key == "iman":
            fill = (255, 255, 255, 255) if is_active else (225, 225, 235, 145)
            draw.text((cur_x + 2, base_y + 3), word, font=hi_font, fill=(0, 0, 0, 150))
            draw.text((cur_x, base_y), word, font=hi_font, fill=fill)
        elif style_key in {"ali", "neon_pop", "viral_box"}:
            if is_active:
                if style_key == "viral_box":
                    pill_fill = (249, 115, 22, 240)
                    text_fill = (255, 255, 255, 255)
                elif style_key == "neon_pop":
                    pill_fill = (168, 85, 247, 235)
                    text_fill = (255, 255, 255, 255)
                else:
                    pill_fill = (250, 204, 21, 240)
                    text_fill = (15, 15, 20, 255)
                px0 = cur_x - int(8 * ss)
                py0 = 12 + pad_y - int(5 * ss)
                px1 = cur_x + ww + int(8 * ss)
                py1 = 12 + pad_y + line_h + int(5 * ss)
                draw.rounded_rectangle([px0, py0, px1, py1], radius=int(10 * ss), fill=pill_fill)
                draw.text((cur_x, base_y), word, font=hi_font, fill=text_fill)
            else:
                draw.text(
                    (cur_x, base_y),
                    word,
                    font=hi_font,
                    fill=(255, 255, 255, 255),
                    stroke_width=max(3, (font_size * ss) // 11),
                    stroke_fill=(0, 0, 0, 255),
                )
        elif style_key == "cyber_glow":
            stroke_w = max(3, (font_size * ss) // 11)
            if is_active:
                draw.text(
                    (cur_x, base_y),
                    word,
                    font=hi_font,
                    fill=(56, 189, 248, 140),
                    stroke_width=stroke_w + int(5 * ss),
                    stroke_fill=(56, 189, 248, 95),
                )
                draw.text(
                    (cur_x, base_y),
                    word,
                    font=hi_font,
                    fill=(103, 232, 249, 255),
                    stroke_width=stroke_w,
                    stroke_fill=(15, 23, 42, 255),
                )
            else:
                draw.text(
                    (cur_x, base_y),
                    word,
                    font=hi_font,
                    fill=(248, 250, 252, 245),
                    stroke_width=stroke_w,
                    stroke_fill=(0, 0, 0, 230),
                )
        else:  # hormozi: bold white with heavy crisp stroke, active word pops in neon yellow
            fill = (250, 204, 21, 255) if is_active else (255, 255, 255, 255)
            stroke_w = max(4, (font_size * ss) // 10)
            draw.text(
                (cur_x + 2, base_y + 4),
                word,
                font=hi_font,
                fill=(0, 0, 0, 160),
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, 160),
            )
            draw.text(
                (cur_x, base_y),
                word,
                font=hi_font,
                fill=fill,
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, 255),
            )

        cur_x += ww + space_w

    layer_1x = layer.resize(
        (layer.width // ss, layer.height // ss),
        resample=Image.Resampling.LANCZOS,
    )

    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb).convert("RGBA")
    px = max(4, (w - layer_1x.width) // 2)
    # 9:16 YouTube Shorts safe zone: keep captions above bottom title/UI (y <= 73%)
    y_anchor = 0.73 if style_key == "iman" else 0.70
    py = max(8, min(h - layer_1x.height - 16, int(h * y_anchor) - layer_1x.height // 2))
    img.alpha_composite(layer_1x, dest=(px, py))

    return cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)


def _draw_subscribe_cta(frame: np.ndarray, text: str, progress: float) -> np.ndarray:
    """Render a clean, notification-style white Subscribe card (inspired by reference Reels)."""
    h, w = frame.shape[:2]
    pulse = 1.0 + 0.03 * math.sin(progress * math.pi * 4)
    label = (text or "Subscribe for more").strip()

    ss = 2
    max_label_w = int(w * 0.44)
    font_size = max(14, int(w * 0.034 * pulse))
    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    while font_size > 11:
        f_test = _load_caption_font(font_size, needs_indic=any(ord(c) > 127 for c in label), weight="bold")
        bb = dummy.textbbox((0, 0), label, font=f_test)
        if (bb[2] - bb[0]) <= max_label_w:
            break
        font_size -= 1

    hi_label_font = _load_caption_font(font_size * ss, needs_indic=any(ord(c) > 127 for c in label), weight="bold")
    hi_btn_font = _load_caption_font(max(13, font_size) * ss, needs_indic=False, weight="bold")

    lb_bb = dummy.textbbox((0, 0), label, font=hi_label_font)
    btn_text = "Subscribe"
    bt_bb = dummy.textbbox((0, 0), btn_text, font=hi_btn_font)

    lw, lh = lb_bb[2] - lb_bb[0], lb_bb[3] - lb_bb[1]
    bw, bh = bt_bb[2] - bt_bb[0], bt_bb[3] - bt_bb[1]

    btn_pad_x, btn_pad_y = int(16 * ss), int(8 * ss)
    btn_w = bw + btn_pad_x * 2
    btn_h = bh + btn_pad_y * 2

    card_pad_x, card_pad_y = int(16 * ss), int(10 * ss)
    gap = int(14 * ss)
    card_w = card_pad_x * 2 + lw + gap + btn_w
    card_h = max(lh, btn_h) + card_pad_y * 2
    radius = int(14 * ss)

    canvas = Image.new("RGBA", (card_w + 20, card_h + 20), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    # Soft shadow
    draw.rounded_rectangle([12, 14, 12 + card_w, 14 + card_h], radius=radius, fill=(0, 0, 0, 110))
    # Clean frosted white card
    draw.rounded_rectangle(
        [10, 10, 10 + card_w, 10 + card_h],
        radius=radius,
        fill=(255, 255, 255, 242),
        outline=(226, 232, 240, 255),
        width=max(2, ss),
    )

    # Dark label text
    lx = 10 + card_pad_x - lb_bb[0]
    ly = 10 + (card_h - lh) // 2 - lb_bb[1]
    draw.text((lx, ly), label, font=hi_label_font, fill=(15, 23, 42, 255))

    # Red Subscribe button pill inside card
    bx0 = 10 + card_pad_x + lw + gap
    by0 = 10 + (card_h - btn_h) // 2
    draw.rounded_rectangle(
        [bx0, by0, bx0 + btn_w, by0 + btn_h],
        radius=int(8 * ss),
        fill=(220, 38, 38, 255),
    )
    btx = bx0 + btn_pad_x - bt_bb[0]
    bty = by0 + btn_pad_y - bt_bb[1]
    draw.text((btx, bty), btn_text, font=hi_btn_font, fill=(255, 255, 255, 255))

    card_1x = canvas.resize(
        (canvas.width // ss, canvas.height // ss),
        resample=Image.Resampling.LANCZOS,
    )

    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb).convert("RGBA")
    px = max(8, (w - card_1x.width) // 2)
    py = max(8, min(h - card_1x.height - 12, int(h * 0.76) - card_1x.height // 2))
    img.alpha_composite(card_1x, dest=(px, py))

    return cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)

# 4x4 Bayer matrix normalized to [-0.5, 0.5] for fast vectorized ordered dithering
_BAYER_4X4 = (
    np.array(
        [
            [0, 8, 2, 10],
            [12, 4, 14, 6],
            [3, 11, 1, 9],
            [15, 7, 13, 5],
        ],
        dtype=np.float32,
    )
    / 16.0
    - 0.5
)


def _hex_to_bgr(hex_color: str, default: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int]:
    clean = (hex_color or "").strip().lstrip("#")
    if len(clean) != 6:
        return default
    try:
        r = int(clean[0:2], 16)
        g = int(clean[2:4], 16)
        b = int(clean[4:6], 16)
        return (b, g, r)
    except ValueError:
        return default


class _PersonSegmenter:
    """Lazy wrapper around MediaPipe ImageSegmenter (Tasks API) with OpenCV fallback."""

    def __init__(self) -> None:
        self._seg = None
        self._mode = "none"
        self._init_attempted = False

    def _ensure_init(self) -> None:
        if self._init_attempted:
            return
        self._init_attempted = True
        model_path = Path(__file__).resolve().parent.parent.parent / "models" / "selfie_segmenter.tflite"
        try:
            import mediapipe as mp  # type: ignore

            if model_path.is_file():
                from mediapipe.tasks import python as mp_python  # type: ignore
                from mediapipe.tasks.python import vision  # type: ignore

                options = vision.ImageSegmenterOptions(
                    base_options=mp_python.BaseOptions(model_asset_path=str(model_path)),
                    output_confidence_masks=True,
                    output_category_mask=False,
                )
                self._seg = vision.ImageSegmenter.create_from_options(options)
                self._mode = "tasks"
                return

            if hasattr(mp, "solutions") and hasattr(mp.solutions, "selfie_segmentation"):
                self._seg = mp.solutions.selfie_segmentation.SelfieSegmentation(model_selection=1)
                self._mode = "solutions"
        except Exception as exc:
            logger.warning("MediaPipe segmentation unavailable, using edge fallback: %s", exc)
            self._seg = None
            self._mode = "none"

    def mask(self, frame_bgr: np.ndarray) -> np.ndarray:
        self._ensure_init()
        h, w = frame_bgr.shape[:2]
        if self._seg is not None and self._mode == "tasks":
            import mediapipe as mp  # type: ignore

            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            res = self._seg.segment(mp_image)
            if res.confidence_masks:
                prob = np.squeeze(res.confidence_masks[0].numpy_view())
                # selfie_segmenter confidence_masks[0]: 1.0 = person, 0.0 = background
                m = (prob > 0.62).astype(np.uint8) * 255
                k_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                m = cv2.morphologyEx(m, cv2.MORPH_OPEN, k_open)
                return cv2.morphologyEx(m, cv2.MORPH_CLOSE, k_open)

        if self._seg is not None and self._mode == "solutions":
            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            res = self._seg.process(rgb)
            if res.segmentation_mask is not None:
                m = (res.segmentation_mask > 0.45).astype(np.uint8) * 255
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                return cv2.morphologyEx(m, cv2.MORPH_CLOSE, kernel)

        # Fallback: center-weighted saliency/edge mask
        gray = cv2.GaussianBlur(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY), (7, 7), 0)
        edges = cv2.Canny(gray, 50, 140)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
        closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel)
        mask = np.zeros((h, w), dtype=np.uint8)
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            largest = max(contours, key=cv2.contourArea)
            cv2.drawContours(mask, [largest], -1, 255, thickness=cv2.FILLED)
        return mask

    def close(self) -> None:
        if self._seg is not None:
            try:
                self._seg.close()
            except Exception:
                pass


def _apply_color_grade(frame: np.ndarray, grade: str) -> np.ndarray:
    if grade == "none" or not grade:
        return frame

    img = frame.astype(np.float32)
    if grade == "teal_orange":
        # Subtle cool shadows / warm highlights without heavy color cast
        luma = (0.114 * img[:, :, 0] + 0.587 * img[:, :, 1] + 0.299 * img[:, :, 2]) / 255.0
        img[:, :, 0] = np.clip(img[:, :, 0] + (1.0 - luma) * 10.0 - luma * 5.0, 0, 255)
        img[:, :, 2] = np.clip(img[:, :, 2] + luma * 10.0 - (1.0 - luma) * 4.0, 0, 255)
        img = np.clip((img - 128.0) * 1.03 + 128.0, 0, 255)
    elif grade == "moody_film":
        img = np.clip((img - 128.0) * 1.05 + 125.0, 0, 255)
        hsv = cv2.cvtColor(img.astype(np.uint8), cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[:, :, 1] *= 0.92
        return cv2.cvtColor(np.clip(hsv, 0, 255).astype(np.uint8), cv2.COLOR_HSV2BGR)
    elif grade == "vibrant_pop":
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * 1.10, 0, 255)
        hsv[:, :, 2] = np.clip(hsv[:, :, 2] * 1.02, 0, 255)
        return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
    elif grade == "warm_golden":
        img[:, :, 2] = np.clip(img[:, :, 2] * 1.04 + 2, 0, 255)
        img[:, :, 1] = np.clip(img[:, :, 1] * 1.02 + 1, 0, 255)
        img[:, :, 0] = np.clip(img[:, :, 0] * 0.97, 0, 255)

    return img.astype(np.uint8)


def _shift_x_clamp(arr: np.ndarray, dx: int, replicate: bool = True) -> np.ndarray:
    """Shift an image or mask horizontally without wrap-around edge seams."""
    w = arr.shape[1]
    if dx == 0 or w == 0:
        return arr
    out = np.empty_like(arr)
    if abs(dx) >= w:
        if replicate:
            edge = arr[:, :1] if dx > 0 else arr[:, -1:]
            out[:] = edge
        else:
            out[:] = 0
        return out
    if dx > 0:
        out[:, dx:] = arr[:, : w - dx]
        out[:, :dx] = arr[:, :1] if replicate else 0
    else:
        shift = -dx
        out[:, : w - shift] = arr[:, shift:]
        out[:, w - shift :] = arr[:, -1:] if replicate else 0
    return out


def _apply_camera_transform(
    frame: np.ndarray,
    zoom: float,
    dx: int = 0,
    dy: int = 0,
) -> np.ndarray:
    if abs(zoom - 1.0) < 0.0015 and dx == 0 and dy == 0:
        return frame
    h, w = frame.shape[:2]
    cx = w * 0.5 + dx
    cy = h * 0.5 + dy
    mat = np.array(
        [
            [zoom, 0.0, w * 0.5 - zoom * cx],
            [0.0, zoom, h * 0.5 - zoom * cy],
        ],
        dtype=np.float32,
    )
    return cv2.warpAffine(frame, mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _is_single_standing_person(person_mask: np.ndarray) -> bool:
    """Return True only when a single dominant standing/walking person is detected."""
    fg = (person_mask > 128).astype(np.uint8)
    area_ratio = float(fg.mean())
    if area_ratio < 0.07 or area_ratio > 0.58:
        return False
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(fg)
    if num_labels <= 1:
        return False
    total_fg = int(fg.sum())
    max_area = int(stats[1:, cv2.CC_STAT_AREA].max())
    return (max_area / max(1, total_fg)) >= 0.72


_BEHIND_TEXT_CACHE: dict[tuple[str, int, int, tuple[int, int, int]], Image.Image] = {}


def _apply_text_behind(
    frame: np.ndarray,
    person_mask: np.ndarray,
    text: str,
    color_bgr: tuple[int, int, int] = (95, 95, 255),
    intensity: float = 0.85,
    progress: float = 0.5,
) -> np.ndarray:
    """Render bold background typography behind a single detected person."""
    if not _is_single_standing_person(person_mask):
        return frame
    clean = (text or "VIBE").strip().upper()[:14]
    if not clean:
        return frame
    h, w = frame.shape[:2]
    fade = 1.0
    if progress < 0.12:
        fade = max(0.1, progress / 0.12)
    elif progress > 0.88:
        fade = max(0.1, (1.0 - progress) / 0.12)

    rgb_color = (int(color_bgr[2]), int(color_bgr[1]), int(color_bgr[0]))
    cache_key = (clean, w, h, rgb_color)
    txt_layer = _BEHIND_TEXT_CACHE.get(cache_key)
    if txt_layer is None:
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        fs = max(48, int(w * 0.24))
        while fs > 28:
            fnt = _load_caption_font(fs, needs_indic=False, weight="bold")
            bb = draw.textbbox((0, 0), clean, font=fnt)
            if (bb[2] - bb[0]) <= int(w * 0.88):
                break
            fs -= 4
        fnt = _load_caption_font(fs, needs_indic=False, weight="bold")
        bb = draw.textbbox((0, 0), clean, font=fnt)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        tx = (w - tw) // 2 - bb[0]
        ty = max(int(h * 0.16), int(h * 0.28) - th // 2) - bb[1]
        draw.text((tx, ty), clean, font=fnt, fill=(*rgb_color, 235))
        if len(_BEHIND_TEXT_CACHE) > 16:
            _BEHIND_TEXT_CACHE.clear()
        _BEHIND_TEXT_CACHE[cache_key] = layer
        txt_layer = layer

    alpha_scale = max(0.15, min(0.95, intensity)) * fade
    overlay_rgba = np.array(txt_layer).astype(np.float32)
    text_rgb = overlay_rgba[:, :, :3][:, :, ::-1]  # RGB -> BGR
    text_a = (overlay_rgba[:, :, 3:4] / 255.0) * alpha_scale

    # Background with text, then restore person foreground cleanly on top
    fg_alpha = cv2.GaussianBlur((person_mask > 128).astype(np.float32), (0, 0), sigmaX=2.2)[:, :, None]
    visible_text_a = text_a * (1.0 - fg_alpha)
    out = frame.astype(np.float32) * (1.0 - visible_text_a) + text_rgb * visible_text_a
    return np.clip(out, 0, 255).astype(np.uint8)


def _apply_scribble_outline(
    frame: np.ndarray,
    person_mask: np.ndarray,
    frame_idx: int,
    color_bgr: tuple[int, int, int],
    intensity: float,
) -> np.ndarray:
    contours, _ = cv2.findContours(person_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return frame

    h, w = frame.shape[:2]
    layer = np.zeros_like(frame)
    boil_seed = frame_idx // 3  # 3-frame hand-drawn boil
    rng = random.Random(boil_seed)
    thickness = max(4, int(min(w, h) * 0.012 * (0.7 + 0.6 * intensity)))

    for cnt in contours:
        if cv2.contourArea(cnt) < (w * h * 0.015):
            continue
        approx = cv2.approxPolyDP(cnt, epsilon=6.0, closed=True)
        jittered = approx.copy()
        for pt in jittered:
            pt[0][0] += rng.randint(-5, 5)
            pt[0][1] += rng.randint(-5, 5)
        cv2.drawContours(layer, [jittered], -1, color_bgr, thickness=thickness, lineType=cv2.LINE_AA)

    glow = cv2.GaussianBlur(layer, (0, 0), sigmaX=7.0)
    out = cv2.addWeighted(frame, 1.0, glow, 0.75, 0)
    mask_line = cv2.cvtColor(layer, cv2.COLOR_BGR2GRAY) > 10
    out[mask_line] = layer[mask_line]
    return out


def _apply_rgb_split(frame: np.ndarray, intensity: float, frame_idx: int) -> np.ndarray:
    shift = max(4, int(14 * intensity * (0.7 + 0.3 * math.sin(frame_idx * 0.8))))
    b, g, r = cv2.split(frame)
    b_shifted = _shift_x_clamp(b, -shift, replicate=True)
    r_shifted = _shift_x_clamp(r, shift, replicate=True)
    return cv2.merge([b_shifted, g, r_shifted])


def _apply_dither(frame: np.ndarray, intensity: float) -> np.ndarray:
    h, w = frame.shape[:2]
    tiled = np.tile(_BAYER_4X4, (h // 4 + 1, w // 4 + 1))[:h, :w]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    dithered = ((gray + tiled * 0.65) > 0.5).astype(np.uint8) * 255
    dither_bgr = cv2.cvtColor(dithered, cv2.COLOR_GRAY2BGR)
    alpha = max(0.35, min(0.95, intensity))
    return cv2.addWeighted(frame, 1.0 - alpha, dither_bgr, alpha, 0)


def _apply_bloom(frame: np.ndarray, intensity: float) -> np.ndarray:
    """Film halation / soft bloom on bright highlights without washing out skin tones."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    _, bright = cv2.threshold(gray, 210, 255, cv2.THRESH_BINARY)
    highlights = cv2.bitwise_and(frame, frame, mask=bright)
    glow = cv2.GaussianBlur(highlights, (0, 0), sigmaX=14.0)
    strength = max(0.12, min(0.45, intensity * 0.45))
    return cv2.addWeighted(frame, 1.0, glow, strength, 0)


def _apply_crt(frame: np.ndarray, intensity: float) -> np.ndarray:
    """Retro CRT scanlines + subtle vignette."""
    h, w = frame.shape[:2]
    out = frame.astype(np.float32)
    # Every 3rd row darkened for CRT scanline texture
    scan_strength = 1.0 - 0.32 * max(0.3, min(1.0, intensity))
    out[::3, :, :] *= scan_strength
    return np.clip(out, 0, 255).astype(np.uint8)


def _apply_vignette(frame: np.ndarray, strength: float = 0.35) -> np.ndarray:
    """Subtle cinematic edge vignette so the center subject pops."""
    h, w = frame.shape[:2]
    y, x = np.ogrid[:h, :w]
    cy, cx = h / 2.0, w / 2.0
    dist = np.sqrt(((x - cx) / max(1.0, cx)) ** 2 + ((y - cy) / max(1.0, cy)) ** 2)
    mask = np.clip(1.0 - strength * (dist ** 1.8) * 0.45, 0.55, 1.0).astype(np.float32)
    return np.clip(frame.astype(np.float32) * mask[:, :, None], 0, 255).astype(np.uint8)


def _apply_subject_glow(
    frame: np.ndarray,
    person_mask: np.ndarray,
    color_bgr: tuple[int, int, int],
    intensity: float,
    prog: float,
) -> np.ndarray:
    """Subject outglow: feathered neon halo around the segmented person without hard cutout edges."""
    h, w = frame.shape[:2]
    fg_soft = cv2.GaussianBlur((person_mask > 128).astype(np.float32), (0, 0), sigmaX=4.0)
    if float(fg_soft.mean()) < 0.01:
        return frame
    k_sz = max(9, (min(w, h) // 45) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_sz, k_sz))
    dilated = cv2.dilate(person_mask, kernel, iterations=2)
    halo_raw = cv2.GaussianBlur(dilated.astype(np.float32) / 255.0, (0, 0), sigmaX=16.0)
    pulse = 0.85 + 0.25 * math.sin(prog * math.pi * 2.0)
    halo_alpha = np.clip((halo_raw - fg_soft * 0.90) * (0.90 * intensity * pulse), 0.0, 0.90)

    # Gently dim background while preserving smooth feathered subject edges
    frame_f = frame.astype(np.float32)
    bg_dim = frame_f * (1.0 - 0.14 * (1.0 - fg_soft[:, :, None]))
    glow_color = np.array(color_bgr, dtype=np.float32).reshape((1, 1, 3))
    out_bg = np.clip(bg_dim + glow_color * halo_alpha[:, :, None], 0.0, 255.0)
    blended = frame_f * fg_soft[:, :, None] + out_bg * (1.0 - fg_soft[:, :, None])
    return np.clip(blended, 0, 255).astype(np.uint8)


def _apply_clone_slide(
    frame: np.ndarray,
    person_mask: np.ndarray,
    color_bgr: tuple[int, int, int],
    intensity: float,
    prog: float,
) -> np.ndarray:
    """Clone slide of subject shine: twin feathered clones glide outward and snap back."""
    h, w = frame.shape[:2]
    fg_bool = person_mask > 128
    if float(fg_bool.mean()) < 0.01:
        return frame

    fg_soft = cv2.GaussianBlur(fg_bool.astype(np.float32), (0, 0), sigmaX=3.5)
    shift_px = max(6, int(w * 0.14 * max(0.4, intensity) * math.sin(prog * math.pi)))
    edges = cv2.Canny(person_mask, 80, 180)
    rim = cv2.dilate(edges, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))) > 0

    shined = frame.copy()
    rim_col = np.array(
        (min(255, color_bgr[0] + 90), min(255, color_bgr[1] + 90), min(255, color_bgr[2] + 90)),
        dtype=np.uint8,
    )
    shined[rim] = rim_col

    out_f = frame.astype(np.float32)
    shined_f = shined.astype(np.float32)
    for dx in (-shift_px, shift_px):
        s_frame = _shift_x_clamp(shined_f, dx, replicate=True)
        s_alpha = _shift_x_clamp(fg_soft, dx, replicate=False)[:, :, None] * 0.45
        out_f = out_f * (1.0 - s_alpha) + s_frame * s_alpha

    # Feather crisp original center subject on top
    fg_a = fg_soft[:, :, None]
    out_f = out_f * (1.0 - fg_a) + frame.astype(np.float32) * fg_a
    out = np.clip(out_f, 0, 255).astype(np.uint8)
    out[rim] = cv2.addWeighted(out, 0.50, shined, 0.50, 0)[rim]
    return out


def _apply_split_swap(
    frame: np.ndarray,
    person_mask: Optional[np.ndarray],
    intensity: float,
    prog: float,
) -> np.ndarray:
    """Split, duplicate & exchange stylish 3-band panels without edge wrap or shortening."""
    h, w = frame.shape[:2]
    wave = math.sin(prog * math.pi)
    shift = max(8, int(w * 0.20 * max(0.4, intensity) * wave))
    if shift < 4:
        return frame

    out = frame.copy()
    b1 = h // 3
    b2 = (2 * h) // 3
    out[:b1] = _shift_x_clamp(frame[:b1], shift, replicate=True)
    out[b2:] = _shift_x_clamp(frame[b2:], -shift, replicate=True)
    if wave > 0.35:
        out[:b1] = cv2.addWeighted(out[:b1], 0.88, _shift_x_clamp(frame[:b1], -shift // 2, replicate=True), 0.12, 0)
        out[b2:] = cv2.addWeighted(out[b2:], 0.88, _shift_x_clamp(frame[b2:], shift // 2, replicate=True), 0.12, 0)

    line_thick = max(2, h // 360)
    cv2.line(out, (0, b1), (w, b1), (255, 255, 255), line_thick)
    cv2.line(out, (0, b2), (w, b2), (240, 171, 252), line_thick)

    if person_mask is not None and wave < 0.7:
        fg_soft = cv2.GaussianBlur((person_mask > 128).astype(np.float32), (0, 0), sigmaX=3.5)[:, :, None]
        out = np.clip(out.astype(np.float32) * (1.0 - fg_soft) + frame.astype(np.float32) * fg_soft, 0, 255).astype(np.uint8)
    return out


def _apply_scatter_brain(
    frame: np.ndarray,
    intensity: float,
    frame_idx: int,
    prog: float,
) -> np.ndarray:
    """Scatter brain: rapid horizontal slice jitter + RGB prism + rhythmic flash."""
    h, w = frame.shape[:2]
    rng = random.Random(frame_idx // 2)
    out = _apply_rgb_split(frame, intensity * 0.9, frame_idx)
    bands = 5
    bh = max(1, h // bands)
    max_shift = max(4, int(w * 0.035 * intensity))
    for i in range(bands):
        y0 = i * bh
        y1 = h if i == bands - 1 else (i + 1) * bh
        dx = rng.randint(-max_shift, max_shift)
        if dx != 0:
            out[y0:y1] = _shift_x_clamp(out[y0:y1], dx, replicate=True)
    if prog < 0.22:
        flash = 1.0 + 0.16 * intensity * (1.0 - prog / 0.22)
        out = np.clip(out.astype(np.float32) * flash, 0, 255).astype(np.uint8)
    return out


_EMOJI_FONT_PATHS = (
    "C:/Windows/Fonts/seguiemj.ttf",
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
)
_BANNER_IMG_CACHE: dict[tuple[str, int, int], Image.Image] = {}


def _is_emoji_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        cp >= 0x1F000
        or (0x2600 <= cp <= 0x27BF)
        or (0x2300 <= cp <= 0x23FF)
        or cp in (0x200D, 0xFE0F)
    )


def _split_emoji_runs(text: str) -> list[tuple[bool, str]]:
    runs: list[tuple[bool, str]] = []
    for ch in text:
        is_em = _is_emoji_char(ch)
        if runs and runs[-1][0] == is_em:
            runs[-1] = (is_em, runs[-1][1] + ch)
        else:
            runs.append((is_em, ch))
    return runs


def _load_emoji_font(size: int) -> Optional[ImageFont.FreeTypeFont]:
    for fp in _EMOJI_FONT_PATHS:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return None


def _draw_hook_banner(frame: np.ndarray, text: str, t_sec: float) -> np.ndarray:
    """Render an eye-catching top Hook Banner across the entire video in the Shorts safe zone."""
    clean = (text or "").strip()
    if not clean:
        return frame
    h, w = frame.shape[:2]
    alpha_mul = 1.0
    if t_sec < 0.25:
        alpha_mul = max(0.15, t_sec / 0.25)
    if alpha_mul <= 0.02:
        return frame

    cache_key = (clean, w, h)
    base_banner = _BANNER_IMG_CACHE.get(cache_key)
    if base_banner is None:
        needs_indic = any(0x0900 <= ord(c) <= 0x0D7F for c in clean)
        ss = 2
        runs = _split_emoji_runs(clean)
        font_size = max(16, int(w * 0.044))
        dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))

        def _measure_runs(sz: int) -> tuple[int, int, Any, Any, list[tuple[bool, str, int, int, int, int]]]:
            tf = _load_caption_font(sz, needs_indic=needs_indic, weight="bold")
            ef = _load_emoji_font(sz) or tf
            cur_x = 0
            min_y, max_y = 0, 0
            measured: list[tuple[bool, str, int, int, int, int]] = []
            for is_em, chunk in runs:
                fnt = ef if is_em else tf
                bb = dummy.textbbox((0, 0), chunk, font=fnt)
                cw_r = max(1, bb[2] - bb[0])
                measured.append((is_em, chunk, cur_x, bb[0], bb[1], bb[3]))
                min_y = min(min_y, bb[1])
                max_y = max(max_y, bb[3])
                adv = dummy.textlength(chunk, font=fnt) if hasattr(dummy, "textlength") else cw_r
                cur_x += int(round(adv))
            return max(1, cur_x), max(1, max_y - min_y), min_y, (tf, ef), measured

        while font_size > 12:
            tw_1x, _, _, _, _ = _measure_runs(font_size)
            if tw_1x <= int(w * 0.80):
                break
            font_size -= 1

        tw, th, min_y, (hi_font, hi_emoji), measured = _measure_runs(font_size * ss)
        pad_x, pad_y = int(18 * ss), int(11 * ss)
        cw, ch = tw + pad_x * 2, th + pad_y * 2

        canvas = Image.new("RGBA", (cw + 20, ch + 20), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle([12, 14, 12 + cw, 14 + ch], radius=int(14 * ss), fill=(0, 0, 0, 130))
        draw.rounded_rectangle(
            [10, 10, 10 + cw, 10 + ch],
            radius=int(14 * ss),
            fill=(15, 23, 42, 220),
            outline=(250, 204, 21, 245),
            width=max(2, ss + 1),
        )
        base_x = 10 + pad_x
        base_y = 10 + pad_y - min_y
        for is_em, chunk, rx, bx0, _, _ in measured:
            if is_em and hi_emoji is not hi_font:
                try:
                    draw.text((base_x + rx - bx0, base_y), chunk, font=hi_emoji, embedded_color=True)
                except TypeError:
                    draw.text((base_x + rx - bx0, base_y), chunk, font=hi_emoji, fill=(255, 255, 255, 255))
            else:
                draw.text((base_x + rx - bx0, base_y), chunk, font=hi_font, fill=(255, 255, 255, 255))

        base_banner = canvas.resize((canvas.width // ss, canvas.height // ss), resample=Image.Resampling.LANCZOS)
        if len(_BANNER_IMG_CACHE) > 24:
            _BANNER_IMG_CACHE.clear()
        _BANNER_IMG_CACHE[cache_key] = base_banner

    banner_1x = base_banner
    if alpha_mul < 0.99:
        banner_1x = base_banner.copy()
        r, g, b, a = banner_1x.split()
        a = a.point(lambda p: int(p * alpha_mul))
        banner_1x = Image.merge("RGBA", (r, g, b, a))

    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb).convert("RGBA")
    px = max(8, (w - banner_1x.width) // 2)
    py = max(12, int(h * 0.055))
    img.alpha_composite(banner_1x, dest=(px, py))
    return cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)


def _draw_neon_doodle(
    frame: np.ndarray,
    doodle_type: str,
    cx_norm: float,
    cy_norm: float,
    color_bgr: tuple[int, int, int],
    frame_idx: int,
    progress: float,
) -> np.ndarray:
    h, w = frame.shape[:2]
    cx = int(cx_norm * w)
    cy = int(cy_norm * h)
    scale = min(w, h) * 0.11 * min(1.0, progress * 3.5)
    if scale < 5:
        return frame

    boil = frame_idx // 3
    rng = random.Random(boil + hash(doodle_type) % 997)
    jx = lambda: rng.randint(-3, 3)
    jy = lambda: rng.randint(-3, 3)

    layer = np.zeros_like(frame)
    pts: list[tuple[int, int]] = []

    if doodle_type == "heart":
        for t in np.linspace(0, 2 * math.pi, 36):
            hx = 16 * (math.sin(t) ** 3)
            hy = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
            pts.append((int(cx + (hx / 16.0) * scale + jx()), int(cy + (hy / 16.0) * scale + jy())))
    elif doodle_type == "circle":
        for t in np.linspace(0, 2 * math.pi, 32):
            pts.append((int(cx + math.cos(t) * scale + jx()), int(cy + math.sin(t) * scale * 0.75 + jy())))
    elif doodle_type == "lightning":
        raw = [(-0.2, -0.9), (0.35, -0.9), (-0.1, -0.05), (0.4, -0.05), (-0.3, 0.95), (0.05, 0.15), (-0.35, 0.15)]
        pts = [(int(cx + rx * scale + jx()), int(cy + ry * scale + jy())) for rx, ry in raw]
    elif doodle_type == "crown":
        raw = [(-0.8, 0.5), (-0.9, -0.4), (-0.35, 0.1), (0.0, -0.65), (0.35, 0.1), (0.9, -0.4), (0.8, 0.5), (-0.8, 0.5)]
        pts = [(int(cx + rx * scale + jx()), int(cy + ry * scale + jy())) for rx, ry in raw]
    elif doodle_type == "arrow":
        raw = [(-0.9, 0.2), (-0.2, -0.2), (0.5, 0.0), (0.25, -0.35), (0.65, 0.0), (0.25, 0.35)]
        pts = [(int(cx + rx * scale + jx()), int(cy + ry * scale + jy())) for rx, ry in raw]
    else:  # sparkles
        for angle_deg in (0, 90, 180, 270):
            rad = math.radians(angle_deg)
            p1 = (int(cx + math.cos(rad) * scale * 0.2 + jx()), int(cy + math.sin(rad) * scale * 0.2 + jy()))
            p2 = (int(cx + math.cos(rad) * scale + jx()), int(cy + math.sin(rad) * scale + jy()))
            cv2.line(layer, p1, p2, color_bgr, max(3, int(scale * 0.10)), cv2.LINE_AA)

    if len(pts) >= 2:
        arr = np.array(pts, dtype=np.int32).reshape((-1, 1, 2))
        cv2.polylines(layer, [arr], isClosed=(doodle_type in {"heart", "circle", "crown"}), color=color_bgr, thickness=max(4, int(scale * 0.11)), lineType=cv2.LINE_AA)

    # Neon glow + crisp white core
    glow = cv2.GaussianBlur(layer, (0, 0), sigmaX=9.0)
    out = cv2.addWeighted(frame, 1.0, glow, 0.9, 0)
    core = cv2.cvtColor(layer, cv2.COLOR_BGR2GRAY) > 25
    out[core] = (255, 255, 255)
    return out


def _probe_audio_duration(input_path: str) -> Optional[float]:
    """Return source audio stream duration in seconds, or None if video has no audio stream."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return None
    try:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=duration:format=duration",
                "-of",
                "default=nw=1:nk=1",
                input_path,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode != 0:
            return None
        for ln in (proc.stdout or "").splitlines():
            txt = ln.strip()
            if txt and txt.lower() != "n/a":
                val = float(txt)
                if val > 0.1:
                    return val
    except Exception:
        return None
    return None


def _build_extended_audio_file(
    ffmpeg_bin: str,
    input_path: str,
    target_duration: float,
    tmp_dir: Path,
) -> Optional[str]:
    """Seamlessly extend source music via crossfaded tail loop so freeze-inserts increase video length
    without silence or stutter."""
    audio_dur = _probe_audio_duration(input_path)
    if audio_dur is None:
        return None
    if audio_dur >= target_duration - 0.05:
        return None

    extra = target_duration - audio_dur
    xfade = min(0.65, max(0.22, audio_dur * 0.16))
    slice_len = min(audio_dur * 0.65, max(extra + xfade + 0.6, 3.0))
    slice_start = max(0.0, audio_dur - slice_len)
    fade_d = min(0.45, max(0.20, target_duration * 0.05))
    fade_start = max(0.0, target_duration - fade_d)

    out_wav = str(tmp_dir / "extended_audio.m4a")
    # Original track plays uninterrupted from 0..audio_dur, then crossfades smoothly into looped tail
    filter_complex = (
        f"[0:a]atrim=0:{audio_dur:.3f},asetpts=PTS-STARTPTS[orig];"
        f"[0:a]atrim=start={slice_start:.3f}:end={audio_dur:.3f},asetpts=PTS-STARTPTS,"
        f"aloop=loop=4:size=2097152[tail];"
        f"[orig][tail]acrossfade=d={xfade:.3f}:c1=tri:c2=tri,"
        f"atrim=0:{target_duration:.3f},asetpts=PTS-STARTPTS,"
        f"afade=t=out:st={fade_start:.3f}:d={fade_d:.3f}[aout]"
    )
    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-i",
        input_path,
        "-filter_complex",
        filter_complex,
        "-map",
        "[aout]",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        out_wav,
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=25,
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode == 0 and Path(out_wav).is_file() and Path(out_wav).stat().st_size > 1024:
            return out_wav
        logger.warning("Seamless audio extension fallback: %s", (proc.stderr or b"").decode("utf-8", errors="replace")[-250:])
    except Exception as exc:
        logger.warning("Seamless audio extension error: %s", exc)
    return None


def _render_fx_sync(input_path: str, output_path: str, edl: dict[str, Any]) -> str:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg executable not found on PATH.")

    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {input_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    orig_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    orig_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration_sec = (total_frames / fps) if (fps > 0 and total_frames > 0) else float(edl.get("duration", 15.0))

    # Preserve crisp HD resolution up to 1080px width in a single-pass lossless pipe
    if orig_w > 1080:
        scale = 1080.0 / orig_w
        w = 1080
        h = int(orig_h * scale) // 2 * 2
    else:
        w = orig_w // 2 * 2
        h = orig_h // 2 * 2

    freeze_inserts: list[dict[str, Any]] = sorted(
        [
            fi
            for fi in (edl.get("freeze_inserts") or [])
            if isinstance(fi, dict) and float(fi.get("duration_sec", 0.0)) >= 0.4
        ],
        key=lambda fi: float(fi.get("at_sec", 0.0)),
    )
    extra_freeze_sec = sum(float(fi.get("duration_sec", 0.0)) for fi in freeze_inserts)
    total_output_duration = duration_sec + extra_freeze_sec

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    audio_tmp_dir = Path(tempfile.mkdtemp(prefix="fx_audio_"))
    extended_audio_path: Optional[str] = None
    if extra_freeze_sec > 0.1:
        extended_audio_path = _build_extended_audio_file(
            ffmpeg_bin, input_path, total_output_duration + 0.05, audio_tmp_dir
        )
    audio_src = extended_audio_path or input_path

    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{w}x{h}",
        "-r",
        f"{fps:.6f}",
        "-i",
        "-",
        "-i",
        audio_src,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0?",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-af",
        "loudnorm=I=-14:TP=-1:LRA=11",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        output_path,
    ]
    stderr_tmp = tempfile.TemporaryFile()
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=stderr_tmp,
        **no_window_kwargs(),
    )

    segments: list[dict[str, Any]] = edl.get("segments", [])
    captions: list[dict[str, Any]] = edl.get("captions", []) or []
    caption_style: str = str(edl.get("caption_style") or "hormozi")
    subscribe_cta: bool = bool(edl.get("subscribe_cta", False))
    subscribe_text: str = str(edl.get("subscribe_text") or "Subscribe for more")
    color_grade = str(edl.get("color_grade", "none"))
    segmenter = _PersonSegmenter()
    clone_buffer: list[tuple[np.ndarray, np.ndarray]] = []
    fired_freezes: set[int] = set()

    depth_renderer = None
    depth_lyrics_cfg = edl.get("depth_lyrics")
    if isinstance(depth_lyrics_cfg, dict) and depth_lyrics_cfg.get("cues"):
        from app.services.ig_techniques.depth_lyrics_tunnel import build_depth_lyrics_renderer

        dl_eff = dict(depth_lyrics_cfg)
        if edl.get("mirror_horizontal"):
            dl_eff["vanishing_x"] = round(1.0 - float(dl_eff.get("vanishing_x", 0.50)), 3)
        depth_renderer = build_depth_lyrics_renderer(w, h, dl_eff)

    src_frame_idx = 0
    out_frame_idx = 0
    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            if frame.shape[1] != w or frame.shape[0] != h:
                frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)

            t_src = src_frame_idx / fps
            t_out = out_frame_idx / fps
            active = [s for s in segments if float(s["start"]) <= t_src <= float(s["end"])]

            # 1. Color grade + subtle cinematic vignette when graded
            frame = _apply_color_grade(frame, color_grade)
            if color_grade in {"teal_orange", "moody_film"}:
                frame = _apply_vignette(frame, 0.15)

            if edl.get("mirror_horizontal"):
                frame = cv2.flip(frame, 1)

            # 1b. Check if a Freeze-Insert technique triggers at this exact source timestamp
            triggered_fi: Optional[tuple[int, dict[str, Any]]] = None
            for fi_idx, fi in enumerate(freeze_inserts):
                if fi_idx not in fired_freezes and t_src >= float(fi.get("at_sec", 0.0)):
                    triggered_fi = (fi_idx, fi)
                    break

            if triggered_fi is not None:
                fi_idx, fi = triggered_fi
                fired_freezes.add(fi_idx)
                tech_id = str(fi.get("technique") or "scrapbook_freeze")
                freeze_frames = max(1, int(round(float(fi.get("duration_sec", 2.4)) * fps)))
                if tech_id == "scrapbook_freeze":
                    from app.services.ig_techniques.scrapbook_freeze import build_scrapbook_freeze_renderer

                    fi_eff = dict(fi)
                    if edl.get("mirror_horizontal"):
                        fi_eff["badge_side"] = "left" if fi_eff.get("badge_side") == "right" else "right"
                        fi_eff["badge_x_norm"] = round(1.0 - float(fi_eff.get("badge_x_norm", 0.74)), 3)
                    frozen_mask = segmenter.mask(frame)
                    renderer = build_scrapbook_freeze_renderer(frame, frozen_mask, fi_eff)
                    assert proc.stdin is not None
                    broken = False
                    for k in range(freeze_frames):
                        prog_f = k / max(1, freeze_frames - 1)
                        fr_out = renderer.render_frame(prog_f, out_frame_idx)
                        if not fr_out.flags["C_CONTIGUOUS"]:
                            fr_out = np.ascontiguousarray(fr_out)
                        try:
                            proc.stdin.write(fr_out.tobytes())
                        except BrokenPipeError:
                            broken = True
                            break
                        out_frame_idx += 1
                    if broken:
                        break
                    t_out = out_frame_idx / fps

            # 2. Camera motion (zoom + shake)
            zoom = 1.0
            dx, dy = 0, 0
            for s in active:
                eff = s["effect"]
                prog = (t_src - float(s["start"])) / max(0.01, float(s["end"]) - float(s["start"]))
                inten = float(s.get("intensity", 0.7))
                if eff == "zoom_in":
                    zoom = max(zoom, 1.0 + 0.16 * inten * prog)
                elif eff == "zoom_out":
                    zoom = max(zoom, 1.0 + 0.16 * inten * (1.0 - prog))
                elif eff == "punch_in":
                    zoom = max(zoom, 1.0 + 0.18 * inten * math.sin(prog * math.pi))
                elif eff == "shake":
                    dx += int(math.sin(out_frame_idx * 1.9) * 10 * inten)
                    dy += int(math.cos(out_frame_idx * 2.3) * 10 * inten)

            frame = _apply_camera_transform(frame, zoom, dx, dy)

            # 3. Person segmentation if needed (only segment for depth lyrics while words are active)
            # Called every frame so the renderer can follow the camera.
            depth_active_now = depth_renderer is not None
            needs_mask = depth_active_now or any(
                s["effect"] in {"scribble_outline", "clone_echo", "subject_glow", "clone_slide", "split_swap", "text_behind"}
                for s in active
            )
            person_mask = segmenter.mask(frame) if needs_mask else None

            # 3a. Technique #2: 3D Depth-Tunnel Spatial Lyrics (recedes behind foreground subject)
            if depth_renderer is not None and depth_active_now:
                frame = depth_renderer.render_frame(frame, t_src, person_mask)

            # 3b. Text behind single standing/walking person (deepest layer)
            if person_mask is not None:
                for s in active:
                    if s["effect"] == "text_behind":
                        prog = (t_src - float(s["start"])) / max(0.01, float(s["end"]) - float(s["start"]))
                        c_bgr = _hex_to_bgr(s.get("color", "#FF5E5E"), (94, 94, 255))
                        frame = _apply_text_behind(
                            frame,
                            person_mask,
                            str(s.get("text") or edl.get("behind_text") or "VIBE"),
                            c_bgr,
                            float(s.get("intensity", 0.85)),
                            prog,
                        )

            # 4. Subject Outglow (layered beneath clones/outline)
            if person_mask is not None:
                for s in active:
                    if s["effect"] == "subject_glow":
                        prog = (t_src - float(s["start"])) / max(0.01, float(s["end"]) - float(s["start"]))
                        c_bgr = _hex_to_bgr(s.get("color", "#A855F7"), (247, 85, 168))
                        frame = _apply_subject_glow(
                            frame, person_mask, c_bgr, float(s.get("intensity", 0.85)), prog
                        )

            # 4b. Clone echo trail & Clone Slide of Subject Shine
            if person_mask is not None and any(s["effect"] == "clone_echo" for s in active):
                clone_buffer.append((frame.copy(), person_mask.copy()))
                if len(clone_buffer) > 8:
                    clone_buffer.pop(0)
                if len(clone_buffer) >= 4:
                    ghost_frame, ghost_mask = clone_buffer[0]
                    shift_px = int(w * 0.06)
                    shifted_frame = _shift_x_clamp(ghost_frame, -shift_px, replicate=True)
                    shifted_alpha = cv2.GaussianBlur(
                        (_shift_x_clamp(ghost_mask, -shift_px, replicate=False) > 128).astype(np.float32),
                        (0, 0),
                        sigmaX=3.5,
                    )[:, :, None] * 0.42
                    frame_f = frame.astype(np.float32) * (1.0 - shifted_alpha) + shifted_frame.astype(np.float32) * shifted_alpha
                    fg_alpha = cv2.GaussianBlur((person_mask > 128).astype(np.float32), (0, 0), sigmaX=3.5)[:, :, None]
                    frame_f = frame_f * (1.0 - fg_alpha) + clone_buffer[-1][0].astype(np.float32) * fg_alpha
                    frame = np.clip(frame_f, 0, 255).astype(np.uint8)
            else:
                clone_buffer.clear()

            if person_mask is not None:
                for s in active:
                    if s["effect"] == "clone_slide":
                        prog = (t_src - float(s["start"])) / max(0.01, float(s["end"]) - float(s["start"]))
                        c_bgr = _hex_to_bgr(s.get("color", "#38BDF8"), (248, 189, 56))
                        frame = _apply_clone_slide(
                            frame, person_mask, c_bgr, float(s.get("intensity", 0.85)), prog
                        )

            # 5. Scribble outline
            if person_mask is not None:
                for s in active:
                    if s["effect"] == "scribble_outline":
                        c_bgr = _hex_to_bgr(s.get("color", "#FFFFFF"))
                        frame = _apply_scribble_outline(
                            frame, person_mask, out_frame_idx, c_bgr, float(s.get("intensity", 0.8))
                        )

            # 6. Stylize & Split-Moves (split_swap / scatter_brain / dither / rgb_split / bloom / crt)
            for s in active:
                prog = (t_src - float(s["start"])) / max(0.01, float(s["end"]) - float(s["start"]))
                if s["effect"] == "split_swap":
                    frame = _apply_split_swap(frame, person_mask, float(s.get("intensity", 0.8)), prog)
                elif s["effect"] == "scatter_brain":
                    frame = _apply_scatter_brain(frame, float(s.get("intensity", 0.75)), out_frame_idx, prog)
                elif s["effect"] == "dither":
                    frame = _apply_dither(frame, float(s.get("intensity", 0.7)))
                elif s["effect"] == "rgb_split":
                    frame = _apply_rgb_split(frame, float(s.get("intensity", 0.7)), out_frame_idx)
                elif s["effect"] == "bloom":
                    frame = _apply_bloom(frame, float(s.get("intensity", 0.7)))
                elif s["effect"] == "crt":
                    frame = _apply_crt(frame, float(s.get("intensity", 0.7)))

            # 7b. Top Hook Banner across live video (when enabled)
            if edl.get("render_hook_banner") and edl.get("hook_text"):
                frame = _draw_hook_banner(frame, str(edl["hook_text"]), t_out)

            # 7. Animated neon doodles
            for s in active:
                if s["effect"] == "doodle":
                    prog = (t_src - float(s["start"])) / max(0.01, float(s["end"]) - float(s["start"]))
                    c_bgr = _hex_to_bgr(s.get("color", "#FF2E93"), (147, 46, 255))
                    frame = _draw_neon_doodle(
                        frame,
                        s.get("doodle_type", "sparkles"),
                        float(s.get("x", 0.78)),
                        float(s.get("y", 0.28)),
                        c_bgr,
                        out_frame_idx,
                        prog,
                    )

            # 8. Kinetic captions (Hindi/Telugu/English)
            for cap_seg in captions:
                c_start = float(cap_seg.get("start", 0.0))
                c_end = float(cap_seg.get("end", 0.0))
                if c_start <= t_src <= c_end:
                    c_prog = (t_src - c_start) / max(0.05, c_end - c_start)
                    frame = _draw_kinetic_caption(
                        frame,
                        str(cap_seg.get("text", "")),
                        c_prog,
                        style=caption_style,
                    )
                    break

            # 9. Subscribe CTA in the final 2.5 seconds of the (extended) output timeline
            if subscribe_cta and total_output_duration > 1.0:
                cta_start = max(0.0, total_output_duration - 2.5)
                if t_out >= cta_start:
                    cta_prog = (t_out - cta_start) / max(0.1, total_output_duration - cta_start)
                    frame = _draw_subscribe_cta(frame, subscribe_text, cta_prog)

            assert proc.stdin is not None
            if not frame.flags["C_CONTIGUOUS"]:
                frame = np.ascontiguousarray(frame)
            try:
                proc.stdin.write(frame.tobytes())
            except BrokenPipeError:
                break
            src_frame_idx += 1
            out_frame_idx += 1
    finally:
        cap.release()
        segmenter.close()
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except Exception:
                pass
        returncode = proc.wait()
        stderr_tmp.seek(0)
        stderr_text = stderr_tmp.read().decode("utf-8", errors="replace")
        stderr_tmp.close()
        shutil.rmtree(audio_tmp_dir, ignore_errors=True)

    if returncode != 0 or out_frame_idx == 0:
        err = stderr_text.strip()[-400:]
        raise RuntimeError(f"FFmpeg encode failed (frames={out_frame_idx}): {err}")

    return output_path


async def render_ai_effects(input_path: str, output_path: str, edl: dict[str, Any]) -> str:
    """Render AI-directed cinematic effects asynchronously."""
    return await asyncio.to_thread(_render_fx_sync, input_path, output_path, edl)
