"""Lab endpoints for learned Smart Director techniques. Mounted under /api/lab/instagram/techniques."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.services.download.ytdlp import ytdlp_download
from app.services.edit_engine import learn, plugins
from app.services.gemini_pool import get_gemini_keys
from app.services.ig_techniques.reference_lab import folder as reference_folder
from app.services.local_library import get_library_item

router = APIRouter(prefix="/techniques", tags=["lab"])
_lock = asyncio.Lock()


def _client() -> Any:
    from google import genai
    from google.genai import types

    keys = get_gemini_keys()
    if not keys:
        raise HTTPException(422, "Turn on Gemini and set GEMINI_API_KEY to learn a reference.")
    return genai.Client(
        api_key=keys[0],
        http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
    )


learn.client = _client


def _cards() -> list[dict[str, Any]]:
    ok = {c["id"] for c in plugins.approved()}
    folder = Path(plugins.STORE)
    if not folder.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(folder.glob("*.json")):
        try:
            card = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(card, dict):
                out.append({**card, "approved": p.stem in ok})
        except (OSError, ValueError):
            continue
    return out


def _code(key: str) -> str:
    try:
        path = Path(plugins.paths(key)[1])
    except ValueError as exc:
        raise HTTPException(400, "Invalid technique id") from exc
    if not path.is_file():
        raise HTTPException(404, "Technique not found")
    return path.read_text(encoding="utf-8")


@router.get("")
def list_techniques() -> dict[str, Any]:
    return {"techniques": _cards()}


@router.post("")
async def learn_reference(file: UploadFile = File(...)) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as work:
        source = os.path.join(work, "reference.mp4")
        size = 0
        with open(source, "wb") as stream:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > 150 * 1024 * 1024:
                    raise HTTPException(413, "Use a reference under 150 MB.")
                stream.write(chunk)
        async with _lock:
            try:
                result = await asyncio.to_thread(learn.learn, source)
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(502, f"Learning failed: {type(exc).__name__}: {exc}") from exc
    return {"techniques": _cards(), "result": result}


class TechniqueLinkRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


@router.post("/link")
async def learn_reference_link(body: TechniqueLinkRequest) -> dict[str, Any]:
    from app.routers.reference_lab import library_copy, reel_code

    code = reel_code(body.url)
    url = f"https://www.instagram.com/reel/{code}/"
    async with _lock:
        source = await asyncio.to_thread(library_copy, code)
        if source:
            try:
                result = await asyncio.to_thread(learn.learn, str(source))
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(502, f"Learning failed: {type(exc).__name__}: {exc}") from exc
            return {"techniques": _cards(), "result": result}

        with tempfile.TemporaryDirectory() as work:
            try:
                info = await ytdlp_download(url, work, reference_visual_only=True)
                downloaded = Path(info["video_path"]).resolve()
                if not downloaded.is_relative_to(Path(work).resolve()) or not downloaded.is_file():
                    raise ValueError("Unavailable video")
            except Exception as exc:
                raise HTTPException(
                    422,
                    "No accessible video stream for this Reel. Upload a local MP4 copy instead.",
                ) from exc
            try:
                result = await asyncio.to_thread(learn.learn, str(downloaded))
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(502, f"Learning failed: {type(exc).__name__}: {exc}") from exc
    return {"techniques": _cards(), "result": result}


@router.get("/{key}/code")
def get_code(key: str) -> dict[str, str]:
    return {"code": _code(key)}


@router.post("/{key}/approve")
def approve(key: str) -> dict[str, Any]:
    _code(key)
    try:
        learn.approve(key)
    except (ValueError, SyntaxError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"techniques": _cards()}


@router.post("/{key}/preview/{item_id}")
async def preview_technique(key: str, item_id: str) -> dict[str, str]:
    _code(key)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", item_id):
        raise HTTPException(400, "Invalid library item")
    item = get_library_item(item_id)
    if not item or item.get("source", "instagram") != "instagram":
        raise HTTPException(404, "Select an Instagram clip from the library.")

    root = reference_folder() / "previews"
    root.mkdir(exist_ok=True, parents=True)
    filename = uuid4().hex + ".mp4"
    target = root / filename
    async with _lock:
        try:
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                tmp_out = Path(tmp) / filename
                await asyncio.to_thread(learn.preview, key, str(item["video_path"]), 4.5, str(tmp_out))
                tmp_out.replace(target)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(422, f"Preview failed: {exc}") from exc
    return {"id": key, "item_id": item_id, "url": f"/api/lab/instagram/media/{filename}"}


@router.delete("/{key}")
def delete(key: str) -> dict[str, Any]:
    _code(key)
    for path in plugins.paths(key):
        Path(path).unlink(missing_ok=True)
    return {"techniques": _cards()}
