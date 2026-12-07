"""Windows subprocess helper to prevent console popup windows under pythonw.exe."""

from __future__ import annotations

import subprocess
import sys
from typing import Any


def no_window_kwargs() -> dict[str, Any]:
    """Return creationflags=CREATE_NO_WINDOW on Windows so background ffmpeg/ffprobe never flashes a console."""
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}
