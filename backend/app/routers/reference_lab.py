"""Local, isolated IG editing experiments. No schedule or publishing calls."""
import asyncio
import json
from pathlib import Path
import re
import tempfile
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.services.fx_renderer import _render_fx_sync
from app.services.ig_techniques.motion_plan import analyze_motion, design_plan
from app.services.ig_techniques.reference_lab import (
    MATCH_THRESHOLD, adapted_plan, analyze_reference, folder, match_score, profiles, save_profile,
)
from app.services.local_library import get_library_item, library_dir
from app.services.download.ytdlp import ytdlp_download

router = APIRouter(prefix="/instagram", tags=["lab"])
from app.routers.technique_lab import router as technique_router

router.include_router(technique_router)
_render_lock = asyncio.Lock()


def _lookup(key):
    match = next((p for p in profiles() if p["id"] == key), None)
    if not match:
        raise HTTPException(404, "Reference not found")
    return match


@router.get("")
def list_references():
    return {"profiles": profiles(), "threshold": MATCH_THRESHOLD}


class ReelLink(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    auto_apply: bool = True


def reel_code(url):
    match = re.fullmatch(
        r"https://(?:(?:www|m)\.)?instagram\.com/(?:reels?|p)/([A-Za-z0-9_-]{5,64})/?(?:[?#][^\s]*)?",
        url.strip(), re.ASCII)
    if not match:
        raise HTTPException(422, "Paste a direct https://www.instagram.com/reel/… link.")
    return match[1]


def library_copy(code):
    # Read only metadata. The general library scan also reorganizes missing files.
    root = (library_dir() / "instagram").resolve()
    for meta in root.rglob("*.json"):
        try:
            item = json.loads(meta.read_text(encoding="utf8"))
            if not isinstance(item, dict) or item.get("source") != "instagram":
                continue
            if (item.get("shortcode") or reel_code(item.get("instagram_url") or "")) != code:
                continue
            video = Path(item["video_path"]).resolve()
            if video.is_relative_to(root) and video.is_file():
                return video
        except (HTTPException, KeyError, ValueError, OSError, TypeError):
            continue
    return None


async def _analyze(source, name, *, remote=False, auto_apply=False):
    if source.stat().st_size > 150*1024*1024:
        raise HTTPException(413, "Use a reference under 150 MB.")
    try:
        profile = await asyncio.to_thread(analyze_reference, str(source), name, visual_only=remote)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    existing = next((p for p in profiles() if p["id"] == profile["id"]), None)
    if existing:
        # Resubmitting a disabled reference must not silently undo the user's choice.
        if existing["version"] >= profile["version"]:
            return existing
        profile.update(active=existing["active"], name=existing["name"])
    else:
        reliable = any(e["effect"] in ("curve","mask") and e["confidence"] >= .8
                       for e in profile["events"]) or sum(e["confidence"]>=.75 for e in profile["events"]) >= 2
        profile["active"] = auto_apply and reliable
        if auto_apply and not reliable:
            profile["review"] = "Limited evidence. Preview before enabling."
    return save_profile(profile)


@router.post("/link")
async def learn_link(body: ReelLink):
    code = reel_code(body.url)
    url = f"https://www.instagram.com/reel/{code}/"
    root = folder()
    root.mkdir(parents=True, exist_ok=True)
    async with _render_lock:
        source = await asyncio.to_thread(library_copy, code)
        if source:
            return await _analyze(source, f"Reel {code}", auto_apply=body.auto_apply)
        with tempfile.TemporaryDirectory(dir=root) as work:
            try:
                info = await ytdlp_download(url, work, reference_visual_only=True)
                source = Path(info["video_path"]).resolve()
                if not source.is_relative_to(Path(work).resolve()) or not source.is_file():
                    raise ValueError("Unavailable video")
            except Exception as exc:
                raise HTTPException(422, "No accessible video-only stream for this Reel. Use Analyze reference to select a local copy.") from exc
            return await _analyze(source, f"Reel {code}", remote=True, auto_apply=body.auto_apply)


@router.post("")
async def learn(file: UploadFile = File(...)):
    root = folder()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as work:
        source = Path(work) / "reference.mp4"
        with source.open("wb") as stream:
            while chunk := await file.read(1024 * 1024):
                if stream.tell()+len(chunk) > 150*1024*1024:
                    raise HTTPException(413, "Use a reference under 150 MB.")
                stream.write(chunk)
        async with _render_lock:
            return await _analyze(source, file.filename or "Reference")


class Activation(BaseModel):
    active: bool


@router.put("/{key}")
def activate(key: str, body: Activation):
    profile = _lookup(key)
    profile["active"] = body.active
    profile.pop("review", None)
    return save_profile(profile)


def compare(profile, source):
    analysis = analyze_motion(source)
    score = match_score(analysis, profile)
    candidate = adapted_plan(analysis, profile, score) if score else None
    if not candidate:
        raise ValueError("Choose a longer portrait with a visible subject, a song and more space around the face.")
    baseline = design_plan(analysis, "auto_director")
    root = folder() / "previews"
    root.mkdir(exist_ok=True, parents=True)
    results = {}
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for key, plan in [("baseline", baseline), ("adapted", candidate)]:
            filename = uuid4().hex + ".mp4"
            output = Path(tmp) / filename
            _render_fx_sync(source, str(output), plan)
            results[key] = dict(url="/api/lab/instagram/media/"+filename,
                                reason=plan["ig_technique_reason"],
                                scenes=plan["motion_design"]["scenes"])
        for file in Path(tmp).glob("*.mp4"):
            file.replace(root/file.name)
    return {**results, "score": score, "eligible": score>=MATCH_THRESHOLD}


@router.post("/{key}/compare/{item_id}")
async def preview(key: str, item_id: str):
    profile = _lookup(key)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", item_id):
        raise HTTPException(400, "Invalid library item")
    item = get_library_item(item_id)
    if not item or item.get("source", "instagram") != "instagram":
        raise HTTPException(404, "Select an Instagram clip from the library.")
    async with _render_lock:
        try:
            return await asyncio.to_thread(compare, profile, str(item["video_path"]))
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc


@router.get("/media/{filename}")
def media(filename: str):
    target = folder() / "previews" / filename
    if not re.fullmatch(r"[a-f0-9]{32}\.mp4", filename) or not target.is_file():
        raise HTTPException(404, "Preview not found")
    return FileResponse(target, media_type="video/mp4")
