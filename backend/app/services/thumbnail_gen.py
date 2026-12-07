import asyncio
import logging
from pathlib import Path
import textwrap

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.services.fx_renderer import _PersonSegmenter, _apply_scribble_outline
from app.services.win_subprocess import no_window_kwargs

logger = logging.getLogger(__name__)

_FONT_CANDIDATES = (
    "C:/Windows/Fonts/impact.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)

_INDIC_FONT_CANDIDATES = (
    "C:/Windows/Fonts/NirmalaB.ttf",
    "C:/Windows/Fonts/Nirmala.ttf",
    "C:/Windows/Fonts/NirmalaS.ttf",
    "C:/Windows/Fonts/mangalb.ttf",
    "C:/Windows/Fonts/gautamib.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
)


def _load_font(size: int, needs_indic: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _INDIC_FONT_CANDIDATES + _FONT_CANDIDATES if needs_indic else _FONT_CANDIDATES
    for candidate in candidates:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _generate_thumbnail_sync(
    video_path: str,
    output_path: str,
    hook_text: str,
    timestamp_sec: float = 1.5,
    clean_style: bool = False,
) -> str:
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video for thumbnail: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    target_frame = min(max(0, int(timestamp_sec * fps)), max(0, total_frames - 1))
    cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
    ret, frame = cap.read()
    cap.release()

    if not ret or frame is None:
        raise RuntimeError("Failed to extract frame for thumbnail")

    if clean_style:
        # Clean 2D/Ghibli cover look: rich color/contrast punch without cutting out artwork
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * 1.12, 0, 255)
        hsv[:, :, 2] = np.clip(hsv[:, :, 2] * 1.04, 0, 255)
        styled = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
    else:
        # Add subject glow outline & subtle cinematic vignette
        segmenter = _PersonSegmenter()
        try:
            mask = segmenter.mask(frame)
        finally:
            segmenter.close()

        bg_dark = (frame.astype(np.float32) * 0.75).astype(np.uint8)
        fg = mask > 128
        bg_dark[fg] = frame[fg]
        styled = _apply_scribble_outline(bg_dark, mask, frame_idx=0, color_bgr=(255, 255, 255), intensity=0.95)

    # Convert to PIL for crisp typography
    rgb = cv2.cvtColor(styled, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb).convert("RGBA")
    w, h = img.size

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    clean_hook = (hook_text or "WATCH THIS").strip()
    needs_indic = any(ord(c) > 127 for c in clean_hook)

    # Bottom gradient scrim for hook text readability
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw_ov = ImageDraw.Draw(overlay)
    scrim_top = int(h * 0.56)
    for y in range(scrim_top, h):
        alpha = int(215 * ((y - scrim_top) / max(1, h - scrim_top)))
        draw_ov.line([(0, y), (w, y)], fill=(8, 10, 18, alpha))
    img = Image.alpha_composite(img, overlay)

    ffmpeg_bin = __import__("shutil").which("ffmpeg")
    if needs_indic and ffmpeg_bin:
        # Render Indic (Telugu/Hindi) via FFmpeg libass (HarfBuzz/DirectWrite) so conjunct glyphs join 100% accurately
        import subprocess
        import tempfile

        img.convert("RGB").save(str(out), format="JPEG", quality=94)
        wrapped = r"\N".join(textwrap.wrap(clean_hook, width=20)[:2]) or clean_hook
        font_sz = max(36, int(w * 0.068))
        margin_v = int(h * 0.16)
        margin_lr = int(w * 0.07)
        ass_content = (
            "[Script Info]\nScriptType: v4.00+\n"
            f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Thumb,Nirmala UI,{font_sz},&H0015CCFA,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,6,3,2,{margin_lr},{margin_lr},{margin_v},1\n\n"
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            f"Dialogue: 0,0:00:00.00,0:00:05.00,Thumb,,0,0,0,,{wrapped}\n"
        )
        with tempfile.TemporaryDirectory(prefix="thumb_ass_") as td:
            td_p = Path(td)
            base_jpg = td_p / "base.jpg"
            ass_p = td_p / "thumb.ass"
            img.convert("RGB").save(str(base_jpg), format="JPEG", quality=94)
            ass_p.write_text(ass_content, encoding="utf-8")
            ass_esc = str(ass_p).replace("\\", "/").replace(":", "\\:")
            proc = subprocess.run(
                [ffmpeg_bin, "-y", "-i", str(base_jpg), "-vf", f"ass='{ass_esc}'", "-q:v", "2", str(out)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                **no_window_kwargs(),
            )
            if proc.returncode == 0 and out.is_file():
                return str(out)

    draw = ImageDraw.Draw(img)
    if not needs_indic:
        clean_hook = clean_hook.upper()
    lines = textwrap.wrap(clean_hook, width=18)[:3]

    font_size = max(36, int(w * (0.072 if needs_indic else 0.085)))
    font = _load_font(font_size, needs_indic=needs_indic)
    line_h = int(font_size * 1.24)
    start_y = int(h * 0.73) - (len(lines) * line_h) // 2

    for idx, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        tx = (w - tw) // 2 - bbox[0]
        ty = start_y + idx * line_h - bbox[1]

        fill_color = (250, 204, 21, 255) if idx == 0 else (255, 255, 255, 255)
        draw.text(
            (tx, ty),
            line,
            font=font,
            fill=fill_color,
            stroke_width=max(4, font_size // 10),
            stroke_fill=(0, 0, 0, 255),
        )

    img.convert("RGB").save(str(out), format="JPEG", quality=92)
    return str(out)


async def generate_ai_thumbnail(
    video_path: str,
    output_path: str,
    hook_text: str,
    timestamp_sec: float = 1.5,
    clean_style: bool = False,
) -> str:
    """Generate a high-contrast YouTube thumbnail with Indic-safe hook text."""
    return await asyncio.to_thread(
        _generate_thumbnail_sync,
        video_path,
        output_path,
        hook_text,
        timestamp_sec,
        clean_style,
    )
