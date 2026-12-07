import logging
from typing import Any, Optional

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    """Manages active WebSocket connections grouped by job ID."""

    def __init__(self) -> None:
        self.active_connections: dict[str, list[WebSocket]] = {}

    async def connect(self, job_id: str, websocket: WebSocket) -> None:
        """Accept and register a WebSocket connection for a given job."""
        await websocket.accept()
        self.active_connections.setdefault(job_id, []).append(websocket)

    def disconnect(self, job_id: str, websocket: WebSocket) -> None:
        """Unregister a WebSocket connection for a given job."""
        connections = self.active_connections.get(job_id)
        if not connections:
            return
        if websocket in connections:
            connections.remove(websocket)
        if not connections:
            self.active_connections.pop(job_id, None)

    async def send_progress(
        self,
        job_id: str,
        step: int,
        name: str,
        status: str,
        progress: Optional[float] = None,
        data: Optional[dict[str, Any]] = None,
        provider: Optional[str] = None,
        duration_sec: Optional[float] = None,
        message: Optional[str] = None,
        youtube_url: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        """Broadcast a structured pipeline progress event to all job subscribers."""
        payload: dict[str, Any] = {
            "job_id": job_id,
            "step": step,
            "name": name,
            "status": status,
        }
        if progress is not None:
            payload["progress"] = progress
        if provider is not None:
            payload["provider"] = provider
        if duration_sec is not None:
            payload["duration_sec"] = duration_sec
        if data is not None:
            payload["data"] = data
        if message is not None:
            payload["message"] = message
        if youtube_url is not None:
            payload["youtube_url"] = youtube_url
        if error is not None:
            payload["error"] = error

        connections = list(self.active_connections.get(job_id, []))
        for websocket in connections:
            try:
                await websocket.send_json(payload)
            except Exception as exc:
                logger.debug("Removing disconnected WebSocket for job %s: %s", job_id, exc)
                self.disconnect(job_id, websocket)


ws_manager = ConnectionManager()
