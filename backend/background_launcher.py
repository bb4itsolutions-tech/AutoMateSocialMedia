"""Silent background launcher for Insta2Tube FastAPI + Auto-Pilot scheduler.

Designed to be invoked by Windows Task Scheduler via pythonw.exe (no console window):
- Exits immediately if port 8000 is already serving (no duplicate instances).
- Logs output to backend/data/background_server.log (rotated above 2 MB).
- Runs uvicorn app.main:app on 127.0.0.1:8000 so scheduler_background_loop stays active.
"""

import os
from pathlib import Path
import socket
import sys

BACKEND_DIR = Path(__file__).resolve().parent
DATA_DIR = BACKEND_DIR / "data"
LOG_FILE = DATA_DIR / "background_server.log"


def _port_in_use(host: str = "127.0.0.1", port: int = 8000) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.5):
            return True
    except OSError:
        return False


def _setup_logging() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if LOG_FILE.is_file() and LOG_FILE.stat().st_size > 2 * 1024 * 1024:
        backup = LOG_FILE.with_suffix(".log.old")
        backup.unlink(missing_ok=True)
        LOG_FILE.rename(backup)
    log_stream = LOG_FILE.open("a", encoding="utf-8", buffering=1)
    sys.stdout = log_stream
    sys.stderr = log_stream


def main() -> None:
    if _port_in_use("127.0.0.1", 8000):
        return

    os.environ["INSTA2TUBE_RUNNER_MODE"] = "windows_scheduler"
    os.chdir(BACKEND_DIR)
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    _setup_logging()
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        log_level="info",
    )


if __name__ == "__main__":
    main()
