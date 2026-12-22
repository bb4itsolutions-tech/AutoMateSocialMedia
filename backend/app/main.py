import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlmodel import Session

from app.config import settings
from app.services.media_tools import ensure_ffmpeg_on_path

ensure_ffmpeg_on_path()

from app.database import create_db_and_tables, engine, get_session
from app.models import ProviderQuota
from app.routers import accounts, jobs, lab, library, settings as settings_router, youtube
from app.services.learning_memory import (
    daily_learning_background_loop,
    get_learning_summary,
    research_niche_winners,
    run_daily_learning_cycle,
    sync_youtube_performance,
)
from app.services.local_library import library_dir, organize_library_folders
from app.services.quota_tracker import ensure_default_quotas, get_all_quotas
from app.services.scheduler import scheduler_background_loop
from app.websocket import ws_manager


def _ensure_directories() -> None:
    Path(settings.VIDEOS_DIR).mkdir(parents=True, exist_ok=True)
    Path(settings.TOKENS_DIR).mkdir(parents=True, exist_ok=True)
    library_dir()
    organize_library_folders()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize database tables, directories, provider quotas, and scheduler loop."""
    _ensure_directories()
    create_db_and_tables()
    with Session(engine) as session:
        ensure_default_quotas(session)
    sched_task = asyncio.create_task(scheduler_background_loop())
    learn_task = asyncio.create_task(daily_learning_background_loop())
    try:
        yield
    finally:
        sched_task.cancel()
        learn_task.cancel()
        with suppress(asyncio.CancelledError):
            await sched_task
        with suppress(asyncio.CancelledError):
            await learn_task


# Ensure VIDEOS_DIR exists before mounting StaticFiles.
_ensure_directories()

app = FastAPI(
    title="Insta2Tube API",
    description="FastAPI backend for downloading Instagram videos, generating AI metadata, and uploading to YouTube.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(jobs.router)
app.include_router(youtube.router)
app.include_router(settings_router.router)
app.include_router(accounts.router)
app.include_router(library.router)
app.include_router(lab.router)

app.mount("/videos", StaticFiles(directory=settings.VIDEOS_DIR), name="videos")
app.mount("/library-media", StaticFiles(directory=str(library_dir())), name="library-media")


@app.get("/health")
def health_check() -> dict[str, str]:
    """Basic health check endpoint."""
    return {"status": "ok"}


@app.get("/api/providers", response_model=list[ProviderQuota], tags=["providers"])
def list_provider_quotas(
    session: Session = Depends(get_session),
) -> list[ProviderQuota]:
    """Return monthly quota status for all download providers."""
    return get_all_quotas(session)


@app.get("/api/learning/summary", tags=["learning"])
def learning_summary(session: Session = Depends(get_session)) -> dict:
    """Return self-learning memory stats (approved uploads, preferred vibes/effects, YouTube stats)."""
    return get_learning_summary(session)


@app.post("/api/learning/sync", tags=["learning"])
async def learning_sync(session: Session = Depends(get_session)) -> dict:
    """Sync YouTube video statistics so the AI learns which titles/hooks/edits perform best."""
    return await sync_youtube_performance(session)


@app.post("/api/learning/daily", tags=["learning"])
async def learning_daily(session: Session = Depends(get_session)) -> dict:
    """Run the full daily self-learning cycle (YouTube stats + niche benchmarks)."""
    return await run_daily_learning_cycle(session)


class NicheResearchRequest(BaseModel):
    niche: str


@app.post("/api/learning/niche", tags=["learning"])
async def learning_niche(payload: NicheResearchRequest) -> dict:
    """Benchmark top-viewed YouTube Shorts in a niche so Gemini learns proven viral patterns."""
    try:
        return await research_niche_winners(payload.niche)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.websocket("/ws/jobs/{job_id}")
async def job_progress_websocket(websocket: WebSocket, job_id: str) -> None:
    """WebSocket endpoint streaming live pipeline progress events for a job."""
    await ws_manager.connect(job_id, websocket)
    try:
        while True:
            # Keep connection alive and handle optional client messages/pings.
            message = await websocket.receive_text()
            if message.strip().lower() == "ping":
                await websocket.send_json({"type": "pong", "job_id": job_id})
    except WebSocketDisconnect:
        ws_manager.disconnect(job_id, websocket)
    except Exception:
        ws_manager.disconnect(job_id, websocket)
