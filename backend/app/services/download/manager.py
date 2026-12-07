import logging
import time
from typing import Any, Awaitable, Callable, Optional

from sqlmodel import Session

from app.config import Settings
from app.database import engine
from app.services.download.apify import apify_download
from app.services.download.brightdata import brightdata_download
from app.services.download.fastdl import fastdl_download
from app.services.download.playwright_ig import playwright_download
from app.services.download.ytdlp import ytdlp_download
from app.services.quota_tracker import get_quota, increment_quota, reset_if_new_month
from app.websocket import ConnectionManager

logger = logging.getLogger(__name__)


async def _download_with_session(
    url: str,
    output_dir: str,
    settings: Settings,
    ws_manager: ConnectionManager,
    job_id: str,
    session: Session,
) -> dict[str, Any]:
    reset_if_new_month(session)

    last_reported_pct = -5.0

    async def _on_ytdlp_progress(percent: float) -> None:
        nonlocal last_reported_pct
        if percent >= 100.0 or (percent - last_reported_pct) >= 5.0:
            last_reported_pct = percent
            await ws_manager.send_progress(
                job_id=job_id,
                step=1,
                name="download",
                status="in_progress",
                provider="ytdlp",
                progress=percent,
            )

    providers: list[tuple[str, Callable[[], Awaitable[dict[str, Any]]]]] = [
        (
            "brightdata",
            lambda: brightdata_download(url, output_dir, settings.BRIGHTDATA_API_TOKEN),
        ),
        (
            "fastdl",
            lambda: fastdl_download(url, output_dir, settings.FASTDL_MCP_ENDPOINT),
        ),
        (
            "apify",
            lambda: apify_download(url, output_dir, settings.APIFY_API_TOKEN),
        ),
        (
            "ytdlp",
            lambda: ytdlp_download(url, output_dir, progress_callback=_on_ytdlp_progress),
        ),
        (
            "playwright",
            lambda: playwright_download(url, output_dir, settings.INSTAGRAM_SESSION_ID),
        ),
    ]

    errors: list[str] = []

    for provider_name, download_fn in providers:
        quota = get_quota(provider_name, session)
        if quota.monthly_limit is not None and quota.used_this_month >= quota.monthly_limit:
            msg = f"{provider_name}: monthly quota exhausted ({quota.used_this_month}/{quota.monthly_limit})"
            logger.info("Job %s - %s", job_id, msg)
            errors.append(msg)
            await ws_manager.send_progress(
                job_id=job_id,
                step=1,
                name="download",
                status="in_progress",
                provider=provider_name,
                message=msg,
            )
            continue

        start_time = time.monotonic()
        await ws_manager.send_progress(
            job_id=job_id,
            step=1,
            name="download",
            status="in_progress",
            provider=provider_name,
            progress=0,
            message=f"Attempting download via {provider_name}...",
        )

        try:
            result = await download_fn()
        except NotImplementedError:
            msg = f"{provider_name}: not implemented yet (Phase 2), trying next provider"
            logger.debug("Job %s - %s", job_id, msg)
            await ws_manager.send_progress(
                job_id=job_id,
                step=1,
                name="download",
                status="in_progress",
                provider=provider_name,
                message=msg,
            )
            continue
        except Exception as exc:
            msg = f"{provider_name} failed: {exc}"
            logger.warning("Job %s - %s", job_id, msg)
            errors.append(msg)
            await ws_manager.send_progress(
                job_id=job_id,
                step=1,
                name="download",
                status="in_progress",
                provider=provider_name,
                message=msg,
            )
            continue

        duration_sec = round(time.monotonic() - start_time, 2)
        increment_quota(provider_name, session)

        await ws_manager.send_progress(
            job_id=job_id,
            step=1,
            name="download",
            status="completed",
            provider=provider_name,
            progress=100,
            duration_sec=duration_sec,
        )

        return {
            **result,
            "provider_used": provider_name,
            "duration_sec": duration_sec,
        }

    detail = "; ".join(errors) if errors else "No download providers succeeded"
    raise RuntimeError(f"All download providers failed: {detail}")


async def download_video(
    url: str,
    output_dir: str,
    settings: Settings,
    ws_manager: ConnectionManager,
    job_id: str,
    session: Optional[Session] = None,
) -> dict[str, Any]:
    """Download video by trying providers in fallback order with quota tracking."""
    if session is not None:
        return await _download_with_session(
            url, output_dir, settings, ws_manager, job_id, session
        )

    with Session(engine) as db_session:
        return await _download_with_session(
            url, output_dir, settings, ws_manager, job_id, db_session
        )
