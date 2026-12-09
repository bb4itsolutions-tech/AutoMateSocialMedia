"""Resolve ffmpeg for the whole backend and provide ffprobe-free media probing.

Many services call the bare ``"ffmpeg"`` command via subprocess. If ffmpeg is not
installed system-wide, we fall back to the portable binary shipped by the
``imageio-ffmpeg`` pip package: it is copied to ``backend/bin/ffmpeg.exe`` and that
folder is prepended to ``PATH`` so every existing ``subprocess.run(["ffmpeg", ...])``
call keeps working unchanged.

``ffprobe`` is not bundled, so ``probe_duration`` / ``has_audio_stream`` parse the
banner that ``ffmpeg -i <file>`` prints instead.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import wave

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
BIN_DIR = BACKEND_DIR / "bin"

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_ensured = False


def _no_window() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def ensure_ffmpeg_on_path() -> str | None:
    """Make sure a bare ``ffmpeg`` command resolves. Returns the resolved path (or None)."""
    global _ensured
    existing = shutil.which("ffmpeg")
    if existing:
        _ensured = True
        return existing

    exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    target = BIN_DIR / exe_name
    try:
        if not target.is_file():
            import imageio_ffmpeg  # type: ignore[import-not-found]

            src = Path(imageio_ffmpeg.get_ffmpeg_exe())
            BIN_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            logger.info("Bundled ffmpeg copied from %s to %s", src, target)
    except Exception as exc:  # pragma: no cover - depends on environment
        logger.warning("No system ffmpeg and bundled imageio-ffmpeg unavailable: %s", exc)
        return None

    bin_str = str(BIN_DIR)
    current = os.environ.get("PATH", "")
    if bin_str.lower() not in current.lower().split(os.pathsep):
        os.environ["PATH"] = bin_str + os.pathsep + current
    _ensured = True
    return shutil.which("ffmpeg") or str(target)


def has_ffprobe() -> bool:
    return shutil.which("ffprobe") is not None


def _ffmpeg_banner(path: str | Path) -> str:
    ensure_ffmpeg_on_path()
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-i", str(path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            **_no_window(),
        )
        return proc.stderr or ""
    except Exception as exc:
        logger.warning("ffmpeg probe failed for %s: %s", path, exc)
        return ""


def probe_duration(path: str | Path) -> float:
    """Duration in seconds without ffprobe (WAV header first, then ffmpeg banner, then OpenCV)."""
    p = Path(path)
    if p.suffix.lower() == ".wav":
        try:
            with wave.open(str(p), "rb") as wf:
                rate = wf.getframerate() or 1
                return wf.getnframes() / float(rate)
        except Exception:
            pass

    m = _DURATION_RE.search(_ffmpeg_banner(p))
    if m:
        h, mi, s = m.groups()
        return int(h) * 3600 + int(mi) * 60 + float(s)

    try:
        import cv2

        cap = cv2.VideoCapture(str(p))
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
        cap.release()
        if fps > 0 and frames > 0:
            return float(frames) / float(fps)
    except Exception:
        pass
    return 0.0


def probe_video_basic(path: str | Path) -> dict:
    """Duration / width / height / has_audio without ffprobe."""
    banner = _ffmpeg_banner(path)
    duration = 0.0
    m = _DURATION_RE.search(banner)
    if m:
        h, mi, s = m.groups()
        duration = int(h) * 3600 + int(mi) * 60 + float(s)

    width, height = 720, 1280
    vm = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", banner)
    if vm:
        width, height = int(vm.group(1)), int(vm.group(2))
    else:
        try:
            import cv2

            cap = cv2.VideoCapture(str(path))
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            hgt = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            if not duration:
                fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
                frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
                duration = float(frames) / float(fps) if fps else 0.0
            cap.release()
            if w and hgt:
                width, height = w, hgt
        except Exception:
            pass

    return {
        "duration": duration,
        "width": width,
        "height": height,
        "has_audio": "Audio:" in banner,
    }
