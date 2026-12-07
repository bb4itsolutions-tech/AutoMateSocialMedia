import asyncio
import logging
from pathlib import Path
import shutil
import subprocess

from app.services.win_subprocess import no_window_kwargs
import textwrap
from typing import Literal

logger = logging.getLogger(__name__)

OverlayPosition = Literal["top", "bottom"]
OverlayStyle = Literal["dark", "light", "yellow", "purple", "editorial"]

_STYLE_MAP: dict[str, tuple[str, str]] = {
    "dark": ("white", "black@0.78"),
    "light": ("black", "white@0.92"),
    "yellow": ("black", "0xFACC15@0.95"),
    "purple": ("white", "0x7C3AED@0.90"),
}

_FONT_CANDIDATES = (
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def _find_font_path() -> str | None:
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _escape_drawtext(value: str) -> str:
    """Escape characters that have special meaning in FFmpeg drawtext."""
    return (
        value.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def _wrap_text(text: str, max_chars: int = 26) -> list[str]:
    lines: list[str] = []
    for raw_line in text.strip().splitlines():
        wrapped = textwrap.wrap(raw_line.strip(), width=max_chars)
        if wrapped:
            lines.extend(wrapped)
    return lines[:4]


def _run_editorial_banner(
    input_path: str,
    output_path: str,
    text: str,
    position: OverlayPosition = "top",
) -> str:
    """Render a 2-font Editorial Hook Banner (Script/Italic accent + Bold Sans anchor)."""
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw
    from app.services.fx_renderer import _load_caption_font

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg executable not found on PATH.")

    words = text.strip().split()
    if not words:
        raise ValueError("Overlay text cannot be empty.")

    # Split into 2 lines: accent word(s) + anchor word(s)
    if len(words) >= 3:
        line1 = " ".join(words[: len(words) // 2])
        line2 = " ".join(words[len(words) // 2 :])
    elif len(words) == 2:
        line1, line2 = words[0], words[1]
    else:
        line1, line2 = words[0], ""

    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {input_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) // 2 * 2
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) // 2 * 2

    needs_indic = any(ord(c) > 127 for c in text)
    ss = 2
    s1 = max(24, int(w * 0.068))
    s2 = max(26, int(w * 0.072))
    f1 = _load_caption_font(s1 * ss, needs_indic=needs_indic, weight="script")
    f2 = _load_caption_font(s2 * ss, needs_indic=needs_indic, weight="bold")
    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))

    bb1 = dummy.textbbox((0, 0), line1, font=f1)
    bb2 = dummy.textbbox((0, 0), line2, font=f2) if line2 else (0, 0, 0, 0)
    w1, h1 = bb1[2] - bb1[0], bb1[3] - bb1[1]
    w2, h2 = bb2[2] - bb2[0], bb2[3] - bb2[1]

    cw = max(w1, w2) + 80
    ch = h1 + (h2 + 12 if line2 else 0) + 60
    ov = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    dr = ImageDraw.Draw(ov)

    x1 = (cw - w1) // 2 - bb1[0]
    y1 = 20 - bb1[1]
    dr.text((x1 + 3, y1 + 4), line1, font=f1, fill=(0, 0, 0, 165))
    dr.text((x1, y1), line1, font=f1, fill=(239, 68, 68, 255))

    if line2:
        x2 = (cw - w2) // 2 - bb2[0]
        y2 = 20 + h1 + 8 - bb2[1]
        dr.text((x2 + 3, y2 + 4), line2, font=f2, fill=(0, 0, 0, 175))
        dr.text(
            (x2, y2),
            line2,
            font=f2,
            fill=(254, 243, 199, 255),
            stroke_width=max(2, (s2 * ss) // 18),
            stroke_fill=(15, 15, 20, 210),
        )

    ov_1x = ov.resize((ov.width // ss, ov.height // ss), resample=Image.Resampling.LANCZOS)
    px = max(4, (w - ov_1x.width) // 2)
    py = int(h * 0.72) - ov_1x.height // 2 if position == "bottom" else int(h * 0.14) - ov_1x.height // 2
    py = max(8, min(h - ov_1x.height - 8, py))

    out_p = Path(output_path)
    temp_silent = str(out_p.parent / f"_silent_{out_p.name}")
    writer = cv2.VideoWriter(temp_silent, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    ov_np = np.array(ov_1x)
    alpha = (ov_np[:, :, 3:4].astype(np.float32) / 255.0)
    ov_bgr = cv2.cvtColor(ov_np[:, :, :3], cv2.COLOR_RGB2BGR).astype(np.float32)

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            if frame.shape[1] != w or frame.shape[0] != h:
                frame = cv2.resize(frame, (w, h))
            roi = frame[py : py + ov_1x.height, px : px + ov_1x.width].astype(np.float32)
            blended = roi * (1.0 - alpha) + ov_bgr * alpha
            frame[py : py + ov_1x.height, px : px + ov_1x.width] = np.clip(blended, 0, 255).astype(np.uint8)
            writer.write(frame)
    finally:
        cap.release()
        writer.release()

    cmd = [
        ffmpeg_bin, "-y", "-i", temp_silent, "-i", input_path,
        "-map", "0:v:0", "-map", "1:a:0?", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
        "-shortest", "-movflags", "+faststart", output_path,
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, **no_window_kwargs())
    Path(temp_silent).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg editorial banner failed: {(proc.stderr or '')[-300:]}")
    return output_path


def _run_ffmpeg_overlay(
    input_path: str,
    output_path: str,
    text: str,
    position: OverlayPosition = "top",
    style: OverlayStyle = "dark",
    font_size: int = 40,
) -> str:
    if style == "editorial":
        return _run_editorial_banner(input_path, output_path, text, position)
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg executable not found on PATH.")

    lines = _wrap_text(text)
    if not lines:
        raise ValueError("Overlay text cannot be empty.")

    font_color, box_color = _STYLE_MAP.get(style, _STYLE_MAP["dark"])
    font_path = _find_font_path()
    font_opt = f"fontfile='{_escape_drawtext(font_path)}':" if font_path else ""

    line_height = int(font_size * 1.35)
    total_height = line_height * len(lines)
    filters: list[str] = []

    for idx, line in enumerate(lines):
        escaped_line = _escape_drawtext(line)
        if position == "bottom":
            y_expr = f"h-{total_height}-h*0.10+{idx * line_height}"
        else:
            y_expr = f"h*0.08+{idx * line_height}"

        filters.append(
            f"drawtext={font_opt}"
            f"text='{escaped_line}':"
            f"fontcolor={font_color}:"
            f"fontsize=max(24\\,min({font_size}\\,w*0.055)):"
            f"box=1:boxcolor={box_color}:boxborderw=18:"
            f"x=(w-text_w)/2:"
            f"y={y_expr}"
        )

    vf = ",".join(filters)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        input_path,
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "22",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        output_path,
    ]

    logger.info("Running FFmpeg overlay: %s -> %s", input_path, output_path)
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, **no_window_kwargs())
    if proc.returncode != 0:
        err = (proc.stderr or "").strip()[-400:]
        raise RuntimeError(f"FFmpeg overlay failed: {err}")

    return output_path


async def apply_text_overlay(
    input_path: str,
    output_path: str,
    text: str,
    position: OverlayPosition = "top",
    style: OverlayStyle = "dark",
    font_size: int = 40,
) -> str:
    """Burn a styled top/bottom text banner onto a video asynchronously."""
    return await asyncio.to_thread(
        _run_ffmpeg_overlay,
        input_path,
        output_path,
        text,
        position,
        style,
        font_size,
    )
