import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from typing import Any, Optional

from google import genai
from google.genai import types
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from sqlmodel import Session, select

from app.config import settings
from app.models import Job, JobStatus, Metadata, YouTubeResult
from app.services.gemini_pool import get_gemini_keys, run_with_gemini_keys
from app.services.youtube_upload import YOUTUBE_SCOPES, RETENTION_SCOPES, analytics_path, resolve_credentials_path
from app.services.ig_techniques.edit_history import sync_retention, history

logger = logging.getLogger(__name__)

_REFLECTION_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
    "gemini-3-flash-preview",
)
_ALL_FX = [
    "zoom_in", "zoom_out", "punch_in", "shake", "scribble_outline",
    "subject_glow", "clone_echo", "clone_slide", "split_swap", "scatter_brain",
    "rgb_split", "dither", "bloom", "crt", "doodle",
]
_ALL_CAP_STYLES = ["viral_box", "cyber_glow", "hormozi", "iman", "ali", "neon_pop", "editorial"]


def _data_dir() -> Path:
    p = Path(settings.VIDEOS_DIR).parent
    p.mkdir(parents=True, exist_ok=True)
    return p


def _perf_file() -> Path:
    return _data_dir() / "yt_performance.json"


def _prefs_file() -> Path:
    return _data_dir() / "edit_preferences.json"


def _niche_file() -> Path:
    return _data_dir() / "niche_playbook.json"


def _edit_log_file() -> Path:
    return _data_dir() / "video_edit_log.json"


def _learned_playbook_file() -> Path:
    return _data_dir() / "learned_playbook.json"


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def record_editing_choice(
    vibe: Optional[str] = None,
    effects: Optional[list[str]] = None,
    hook_text: Optional[str] = None,
    caption_style: Optional[str] = None,
    caption_mode: Optional[str] = None,
) -> None:
    """Remember which editing vibes, effects, caption styles, and hooks the user picks."""
    prefs = _load_json(
        _prefs_file(),
        {"vibe_counts": {}, "effect_counts": {}, "caption_style_counts": {}, "approved_hooks": []},
    )
    if vibe and vibe != "auto":
        vc = prefs.setdefault("vibe_counts", {})
        vc[vibe] = int(vc.get(vibe, 0)) + 1
    if caption_style and caption_style != "auto":
        cs = prefs.setdefault("caption_style_counts", {})
        cs[caption_style] = int(cs.get(caption_style, 0)) + 1
    if caption_mode:
        cm = prefs.setdefault("caption_mode_counts", {})
        cm[caption_mode] = int(cm.get(caption_mode, 0)) + 1
    if effects:
        ec = prefs.setdefault("effect_counts", {})
        for eff in effects:
            ec[eff] = int(ec.get(eff, 0)) + 1
    if hook_text and hook_text.strip():
        hooks: list[str] = prefs.setdefault("approved_hooks", [])
        clean = hook_text.strip()[:70]
        if clean in hooks:
            hooks.remove(clean)
        hooks.insert(0, clean)
        prefs["approved_hooks"] = hooks[:15]
    _save_json(_prefs_file(), prefs)


def record_narration_choice(
    language: str,
    caption_script: str,
    tone: str,
    hook_line: Optional[str] = None,
    voice_profile: str = "cute_female",
    series_context: Optional[str] = None,
    script_edited: bool = False,
) -> None:
    """Self-learn creator's preferred narration language, voice profile, series themes, and hooks."""
    prefs = _load_json(
        _prefs_file(),
        {"vibe_counts": {}, "effect_counts": {}, "caption_style_counts": {}, "approved_hooks": []},
    )
    nl = prefs.setdefault("narration_language_counts", {})
    nl[language] = int(nl.get(language, 0)) + 1
    nc = prefs.setdefault("narration_script_counts", {})
    nc[caption_script] = int(nc.get(caption_script, 0)) + 1
    nt = prefs.setdefault("narration_tone_counts", {})
    nt[tone] = int(nt.get(tone, 0)) + 1
    nv = prefs.setdefault("narration_voice_counts", {})
    nv[voice_profile] = int(nv.get(voice_profile, 0)) + 1
    if script_edited:
        prefs["narration_script_edits"] = int(prefs.get("narration_script_edits", 0)) + 1
    if series_context and series_context.strip():
        sc = prefs.setdefault("series_themes", [])
        clean_sc = series_context.strip()[:80]
        if clean_sc in sc:
            sc.remove(clean_sc)
        sc.insert(0, clean_sc)
        prefs["series_themes"] = sc[:10]
    if hook_line and hook_line.strip():
        nh: list[str] = prefs.setdefault("narration_hooks", [])
        clean = hook_line.strip()[:120]
        if clean in nh:
            nh.remove(clean)
        nh.insert(0, clean)
        prefs["narration_hooks"] = nh[:10]
    _save_json(_prefs_file(), prefs)


def record_safety_feedback(
    account: Optional[str],
    approved: bool,
    reason: str = "",
) -> None:
    """Learn per-account safety reputation when creator approves or rejects/deletes a video."""
    acct = (account or "unknown").strip().lstrip("@").lower() or "unknown"
    prefs = _load_json(_prefs_file(), {})
    stats = prefs.setdefault("account_safety_stats", {})
    entry = stats.setdefault(acct, {"approved": 0, "rejected": 0, "reasons": []})
    if approved:
        entry["approved"] = int(entry.get("approved", 0)) + 1
    else:
        entry["rejected"] = int(entry.get("rejected", 0)) + 1
        if reason.strip():
            reasons = entry.setdefault("reasons", [])
            reasons.insert(0, reason.strip()[:100])
            entry["reasons"] = reasons[:5]
    _save_json(_prefs_file(), prefs)


def get_account_safety_profile(account: Optional[str]) -> dict[str, Any]:
    """Return learned strictness for an account (tightens if prior videos were rejected)."""
    acct = (account or "unknown").strip().lstrip("@").lower() or "unknown"
    prefs = _load_json(_prefs_file(), {})
    entry = (prefs.get("account_safety_stats") or {}).get(acct, {})
    rejected = int(entry.get("rejected", 0))
    approved = int(entry.get("approved", 0))
    tightened = rejected >= 2 and rejected > approved
    return {
        "account": acct,
        "rejected": rejected,
        "approved": approved,
        "tightened": tightened,
        "max_vulgarity": 2 if tightened else 3,
        "recent_reasons": entry.get("reasons", []),
    }


def record_job_edit_recipe(
    job_id: str,
    vibe: Optional[str] = None,
    color_grade: Optional[str] = None,
    effects: Optional[list[str]] = None,
    caption_style: Optional[str] = None,
    caption_mode: Optional[str] = None,
    hook_text: Optional[str] = None,
    narrator_language: Optional[str] = None,
    narrator_tone: Optional[str] = None,
    voice_profile: Optional[str] = None,
) -> None:
    """Store exact creative recipe per job so AI can attribute views to specific edits."""
    if not job_id:
        return
    log = _load_json(_edit_log_file(), {"jobs": {}})
    entry = log.setdefault("jobs", {}).setdefault(job_id, {})
    if vibe:
        entry["vibe"] = vibe
    if color_grade:
        entry["color_grade"] = color_grade
    if effects is not None:
        entry["effects"] = list(dict.fromkeys(effects))
    if caption_style:
        entry["caption_style"] = caption_style
    if caption_mode:
        entry["caption_mode"] = caption_mode
    if hook_text:
        entry["hook_text"] = hook_text[:80]
    if narrator_language:
        entry["narrator_language"] = narrator_language
    if narrator_tone:
        entry["narrator_tone"] = narrator_tone
    if voice_profile:
        entry["voice_profile"] = voice_profile
    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save_json(_edit_log_file(), log)


_YT_ID_RE = re.compile(r"(?:youtu\.be/|v=|/shorts/)([A-Za-z0-9_-]{11})")


def _extract_yt_id(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    m = _YT_ID_RE.search(url)
    return m.group(1) if m else None


def _parse_json_safe(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


def _available_creds_paths() -> list[Path]:
    paths: list[Path] = []
    for slot in ("ig", "youtube_2d"):
        p = resolve_credentials_path(settings.TOKENS_DIR, slot)
        if p.is_file() and p not in paths:
            paths.append(p)
    return paths


def _load_autopilot_uploads() -> list[dict[str, Any]]:
    """Load uploaded items from schedule_queue.json with parsed youtube_id."""
    q = _load_json(_data_dir() / "schedule_queue.json", [])
    if not isinstance(q, list):
        return []
    out: list[dict[str, Any]] = []
    for item in q:
        if not isinstance(item, dict) or item.get("status") != "uploaded_scheduled":
            continue
        yt_id = _extract_yt_id(item.get("youtube_url"))
        if yt_id:
            out.append({**item, "youtube_id": yt_id})
    return out


async def sync_youtube_performance(session: Session) -> dict[str, Any]:
    """Fetch views/likes/comments from YouTube across ALL connected channels & Auto-Pilot uploads."""
    creds_list = _available_creds_paths()
    if not creds_list:
        return {"synced": 0, "message": "YouTube not connected yet."}

    yt_rows = session.exec(select(YouTubeResult)).all()
    auto_uploads = _load_autopilot_uploads()
    video_ids = list(
        dict.fromkeys(
            [r.youtube_id for r in yt_rows if r.youtube_id]
            + [a["youtube_id"] for a in auto_uploads if a.get("youtube_id")]
        )
    )

    def _fetch_stats() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        stats_map: dict[str, dict[str, Any]] = {}
        channels_map: dict[str, dict[str, Any]] = {}
        for slot in ("ig", "youtube_2d"):
            creds_path = resolve_credentials_path(settings.TOKENS_DIR, slot)
            if not creds_path.is_file():
                continue
            try:
                creds = Credentials.from_authorized_user_file(str(creds_path), scopes=YOUTUBE_SCOPES)
                if creds.expired and creds.refresh_token:
                    creds.refresh(Request())
                    creds_path.write_text(creds.to_json(), encoding="utf-8")

                youtube = build("youtube", "v3", credentials=creds)
                try:
                    ch_resp = youtube.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()
                    ch_items = ch_resp.get("items") or []
                    if ch_items:
                        ch = ch_items[0]
                        ch_st = ch.get("statistics") or {}
                        channels_map[slot] = {
                            "channel_id": ch.get("id"),
                            "title": (ch.get("snippet") or {}).get("title") or slot,
                            "subscribers": int(ch_st.get("subscriberCount", 0)),
                            "total_views": int(ch_st.get("viewCount", 0)),
                            "video_count": int(ch_st.get("videoCount", 0)),
                        }
                        # Also pull recent channel uploads so stats populate even on a fresh local DB
                        uploads_pl = ((ch.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
                        if uploads_pl:
                            try:
                                pl_resp = youtube.playlistItems().list(
                                    part="contentDetails", playlistId=uploads_pl, maxResults=25
                                ).execute()
                                for pli in pl_resp.get("items") or []:
                                    v_id = (pli.get("contentDetails") or {}).get("videoId")
                                    if v_id and v_id not in video_ids:
                                        video_ids.append(v_id)
                            except Exception:
                                pass
                except Exception as ch_exc:
                    logger.warning("Channel stats fetch failed for %s: %s", slot, ch_exc)

                for idx in range(0, len(video_ids), 50):
                    batch = video_ids[idx : idx + 50]
                    resp = youtube.videos().list(part="statistics,snippet,status", id=",".join(batch)).execute()
                    for item in resp.get("items", []):
                        vid = item.get("id")
                        st = item.get("statistics", {})
                        if not vid:
                            continue
                        views = int(st.get("viewCount", 0))
                        likes = int(st.get("likeCount", 0))
                        # Keep highest observed stats if queried across multiple channel tokens
                        if vid in stats_map and stats_map[vid].get("views", 0) > views:
                            continue
                        comments_list: list[str] = []
                        try:
                            c_resp = youtube.commentThreads().list(
                                part="snippet",
                                videoId=vid,
                                maxResults=5,
                                order="relevance",
                            ).execute()
                            for c_item in c_resp.get("items", []):
                                txt = (
                                    c_item.get("snippet", {})
                                    .get("topLevelComment", {})
                                    .get("snippet", {})
                                    .get("textDisplay", "")
                                )
                                if txt:
                                    comments_list.append(txt.strip()[:120])
                        except Exception:
                            pass
                        stats_map[vid] = {
                            "published": (item.get("snippet") or {}).get("publishedAt")
                            if (item.get("status") or {}).get("privacyStatus") == "public" else None,
                            "views": views,
                            "likes": likes,
                            "comments": int(st.get("commentCount", 0)),
                            "engagement_pct": round((likes / views) * 100, 2) if views > 0 else 0.0,
                            "top_comments": comments_list,
                        }
            except Exception as exc:
                logger.warning("Stats sync with %s failed: %s", creds_path.name, exc)
        return stats_map, channels_map

    stats_map, channels_map = await asyncio.to_thread(_fetch_stats)
    def _fetch_retention():
        path = analytics_path(settings.TOKENS_DIR)
        channel = channels_map.get("ig",{}).get("channel_id")
        if not path.is_file() or not channel or not history(channel):
            return 0
        creds = Credentials.from_authorized_user_file(str(path),scopes=RETENTION_SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            path.write_text(creds.to_json(),encoding="utf8")
        service = build("youtubeAnalytics","v2",credentials=creds)
        return sync_retention(service,channel,stats_map)
    try:
        measured = await asyncio.to_thread(_fetch_retention)
    except Exception as exc:
        logger.warning("Retention sync unavailable: %s", type(exc).__name__)
        measured = 0
    payload = {
        "last_synced": datetime.now(timezone.utc).isoformat(),
        "videos": stats_map,
        "channels": channels_map,
    }
    _save_json(_perf_file(), payload)
    return {"synced": len(stats_map), "retention_synced": measured, "channels": channels_map, "last_synced": payload["last_synced"]}


async def research_niche_winners(niche: str) -> dict[str, Any]:
    """Fetch top-viewed YouTube Shorts in a niche so Gemini learns proven viral title/hook patterns."""
    clean_niche = (niche or "").strip()
    if not clean_niche:
        raise ValueError("Niche keyword is required.")

    creds_list = _available_creds_paths()
    if not creds_list:
        raise RuntimeError("Connect YouTube in Settings first so we can query viral Shorts.")
    creds_path = creds_list[0]

    def _search_viral() -> list[dict[str, Any]]:
        creds = Credentials.from_authorized_user_file(str(creds_path), scopes=YOUTUBE_SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            creds_path.write_text(creds.to_json(), encoding="utf-8")

        youtube = build("youtube", "v3", credentials=creds)
        search_resp = youtube.search().list(
            part="id",
            q=f"{clean_niche} #shorts",
            type="video",
            videoDuration="short",
            order="viewCount",
            maxResults=10,
        ).execute()

        vid_ids = [
            item["id"]["videoId"]
            for item in search_resp.get("items", [])
            if item.get("id", {}).get("videoId")
        ]
        if not vid_ids:
            return []

        vid_resp = youtube.videos().list(
            part="snippet,statistics",
            id=",".join(vid_ids),
        ).execute()

        winners: list[dict[str, Any]] = []
        for item in vid_resp.get("items", []):
            vid_id = item.get("id")
            snip = item.get("snippet", {})
            st = item.get("statistics", {})
            winners.append({
                "video_id": vid_id,
                "url": f"https://www.youtube.com/watch?v={vid_id}" if vid_id else None,
                "title": (snip.get("title") or "").strip()[:100],
                "views": int(st.get("viewCount", 0)),
                "likes": int(st.get("likeCount", 0)),
                "tags": (snip.get("tags") or [])[:8],
            })
        winners.sort(key=lambda x: x["views"], reverse=True)
        return winners

    winners = await asyncio.to_thread(_search_viral)

    # Reverse-engineer top 2 external viral videos by watching them directly via Gemini YouTube URL (with multi-key failover)
    viral_breakdowns: list[dict[str, Any]] = []
    if get_gemini_keys() and winners:
        def _analyze_top_viral() -> list[dict[str, Any]]:
            results: list[dict[str, Any]] = []
            for w in winners[:2]:
                yt_url = w.get("url")
                if not yt_url:
                    continue
                prompt = (
                    f"Watch this viral YouTube video ('{w['title']}', {w['views']:,} views) and reverse-engineer "
                    "WHY it succeeded so a creator can apply these techniques.\n"
                    "Return ONLY valid JSON:\n"
                    '{"hook_technique": "How the first 3 seconds hook viewers", '
                    '"editing_pacing": "Cut speed, zooms, color vibe, visual effects", '
                    '"caption_and_voice_style": "Caption style, voice energy, storytelling/satire", '
                    '"why_it_went_viral": "1-sentence core takeaway"}'
                )

                def _watch_with_key(active_key: str) -> dict[str, Any]:
                    client = genai.Client(api_key=active_key.strip())
                    last_exc: Optional[Exception] = None
                    for m in _REFLECTION_MODELS:
                        try:
                            resp = client.models.generate_content(
                                model=m,
                                contents=[
                                    types.Part.from_uri(file_uri=yt_url, mime_type="video/*"),
                                    prompt,
                                ],
                                config=types.GenerateContentConfig(
                                    response_mime_type="application/json",
                                    temperature=0.3,
                                ),
                            )
                            return _parse_json_safe(resp.text or "")
                        except Exception as exc:
                            last_exc = exc
                    raise RuntimeError(f"Viral video watch failed: {last_exc}")

                try:
                    parsed = run_with_gemini_keys(_watch_with_key)
                    results.append({
                        "title": w["title"],
                        "views": w["views"],
                        "url": yt_url,
                        **parsed,
                    })
                except Exception as exc:
                    logger.debug("Viral video watch %s failed across keys: %s", yt_url, exc)
            return results

        viral_breakdowns = await asyncio.to_thread(_analyze_top_viral)

    playbook = _load_json(_niche_file(), {"niches": {}})
    playbook.setdefault("niches", {})[clean_niche.lower()] = {
        "niche": clean_niche,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "winners": winners[:8],
        "viral_breakdowns": viral_breakdowns,
    }
    _save_json(_niche_file(), playbook)
    return {
        "niche": clean_niche,
        "count": len(winners),
        "winners": winners[:8],
        "viral_breakdowns": viral_breakdowns,
    }


_GENERIC_TITLES = {
    "follow for more",
    "new post",
    "new reel",
    "explorepage",
    "untitled video",
    "good morning",
    "good morning everyone",
    "good morning friends",
    "good night",
    "good night friends",
    "good night everyone",
    "happy morning",
    "this is for you",
    "are you the one",
    "just for you",
    "for you",
    "only for you",
    "take it",
}
_PUNCT_EMOJI_RE = re.compile(r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe00-\ufe0f\u200d\u20e3.,!?\"'()\[\]:;–—\-…/]+")
_HEX_TITLE_RE = re.compile(r"^(?=[0-9a-f\s_-]*\d)[0-9a-f]{6,}(?:[-_\s]+[0-9a-f]{2,})*$", re.IGNORECASE)


def normalize_title_key(title: str) -> str:
    """Normalize a title for deduplication & cliché filtering (preserves Indic/Latin letters)."""
    stripped = _PUNCT_EMOJI_RE.sub(" ", (title or "").lower())
    return re.sub(r"\s+", " ", stripped).strip()


def is_cliche_or_noise_title(title: str) -> bool:
    """Return True if title is a generic greeting/filler phrase or raw filename/handle."""
    norm = normalize_title_key(title)
    if not norm or len(norm) < 4:
        return True
    if _HEX_TITLE_RE.match(norm):
        return True
    if norm in _GENERIC_TITLES:
        return True
    if norm.startswith(("follow for more", "video by ", "good morning everyone", "good night friends")):
        return True
    return False


def get_recent_channel_titles(session: Optional[Session] = None, limit: int = 30) -> list[str]:
    """Collect recent uploaded/reviewed channel titles so metadata avoids repeating them."""
    seen: set[str] = set()
    titles: list[str] = []

    def _add(raw: Optional[str]) -> None:
        t = (raw or "").strip().splitlines()[0][:80]
        if not t or _HEX_TITLE_RE.match(normalize_title_key(t)):
            return
        key = normalize_title_key(t)
        if key and key not in seen:
            seen.add(key)
            titles.append(t)

    try:
        for ap in reversed(_load_autopilot_uploads()):
            _add(ap.get("title"))
            if len(titles) >= limit:
                return titles
    except Exception:
        pass

    try:
        from app.database import engine  # local import avoids startup ordering issues

        def _query(db_sess: Session) -> None:
            rows = db_sess.exec(
                select(Metadata)
                .order_by(Metadata.job_id.desc())
                .limit(limit * 2)
            ).all()
            for m in rows:
                _add(m.final_title or m.ai_title)
                if len(titles) >= limit:
                    break

        if session is not None:
            _query(session)
        else:
            with Session(engine) as s:
                _query(s)
    except Exception:
        pass

    return titles[:limit]


def build_learning_context(session: Session) -> str:
    """Build a compact self-learning memory prompt from past user edits, preferences, and YouTube stats."""
    perf_data = _load_json(_perf_file(), {"videos": {}})
    video_stats: dict[str, dict[str, Any]] = perf_data.get("videos", {})
    prefs = _load_json(_prefs_file(), {})
    niche_data = _load_json(_niche_file(), {"niches": {}})

    rows = session.exec(
        select(Job, Metadata, YouTubeResult)
        .join(Metadata, Metadata.job_id == Job.id)
        .outerjoin(YouTubeResult, YouTubeResult.job_id == Job.id)
        .where(Job.status.in_([JobStatus.UPLOADING, JobStatus.COMPLETED]))
        .order_by(Job.created_at.desc())
        .limit(100)
    ).all()

    lines: list[str] = []

    # 1. Preferred editing style, caption style & approved hooks
    vibe_counts = prefs.get("vibe_counts", {})
    effect_counts = prefs.get("effect_counts", {})
    caption_style_counts = prefs.get("caption_style_counts", {})
    approved_hooks = prefs.get("approved_hooks", [])
    narration_lang_counts = prefs.get("narration_language_counts", {})
    narration_tone_counts = prefs.get("narration_tone_counts", {})
    narration_hooks = prefs.get("narration_hooks", [])

    if vibe_counts or effect_counts or caption_style_counts or approved_hooks or narration_lang_counts:
        lines.append("CREATOR STYLE & SELF-LEARNING MEMORY (adapt tone/editing only — NEVER copy exact phrases):")
        if vibe_counts:
            top_vibes = sorted(vibe_counts.items(), key=lambda x: x[1], reverse=True)[:2]
            lines.append(f"- Preferred editing vibes: {', '.join(k for k, _ in top_vibes)}")
        if caption_style_counts:
            top_caps = sorted(caption_style_counts.items(), key=lambda x: x[1], reverse=True)[:2]
            lines.append(f"- Preferred caption styles: {', '.join(k for k, _ in top_caps)}")
        if effect_counts:
            top_fx = sorted(effect_counts.items(), key=lambda x: x[1], reverse=True)[:4]
            lines.append(f"- Most-used visual effects: {', '.join(k for k, _ in top_fx)}")
        if approved_hooks:
            lines.append(f"- Recent on-screen hook tone examples: {approved_hooks[:4]}")
        if narration_lang_counts:
            top_lang = sorted(narration_lang_counts.items(), key=lambda x: x[1], reverse=True)[0][0]
            lines.append(f"- Preferred narration language: {top_lang}")
        if narration_tone_counts:
            top_tone = sorted(narration_tone_counts.items(), key=lambda x: x[1], reverse=True)[0][0]
            lines.append(f"- Preferred narration tone: {top_tone}")
        if narration_hooks:
            lines.append(f"- Recent narration opening hooks used: {narration_hooks[:3]}")

    # 2. Past non-cliché, distinct uploads (never reinforce generic greetings)
    examples: list[tuple[int, str]] = []
    seen_example_keys: set[str] = set()
    for _job, meta, yt in rows:
        final_title = (meta.final_title or meta.ai_title or "").strip()
        if not final_title or is_cliche_or_noise_title(final_title):
            continue
        ex_key = normalize_title_key(final_title)
        if ex_key in seen_example_keys:
            continue
        seen_example_keys.add(ex_key)
        views = 0
        perf_note = ""
        if yt and yt.youtube_id in video_stats:
            st = video_stats[yt.youtube_id]
            views = st.get("views", 0)
            eng = st.get("engagement_pct", 0.0)
            perf_note = f" [YouTube: {views} views, {st.get('likes', 0)} likes, {eng}% eng]"
            if st.get("top_comments"):
                perf_note += f" Top viewer comments: {st['top_comments'][:2]}"
        edited_flag = ""
        if meta.final_title and meta.ai_title and meta.final_title.strip() != meta.ai_title.strip():
            edited_flag = f" (edited from AI: '{meta.ai_title.strip()[:50]}')"
        examples.append((views, f"  * Title style: '{final_title}'{edited_flag}{perf_note}"))

    for ap in _load_autopilot_uploads():
        ap_title = (ap.get("title") or ap.get("ig_caption") or "").strip().splitlines()[0][:80]
        if not ap_title or is_cliche_or_noise_title(ap_title):
            continue
        ex_key = normalize_title_key(ap_title)
        if ex_key in seen_example_keys:
            continue
        seen_example_keys.add(ex_key)
        yt_id = ap.get("youtube_id", "")
        st = video_stats.get(yt_id, {})
        views = st.get("views", 0)
        perf_note = ""
        if yt_id in video_stats:
            perf_note = f" [YouTube: {views} views, {st.get('likes', 0)} likes, {st.get('engagement_pct', 0.0)}% eng]"
            if st.get("top_comments"):
                perf_note += f" Top viewer comments: {st['top_comments'][:2]}"
        examples.append((views, f"  * Title style: '{ap_title}'{perf_note}"))

    if examples:
        examples.sort(key=lambda x: x[0], reverse=True)
        if not lines:
            lines.append("CREATOR STYLE & SELF-LEARNING MEMORY (structure ONLY — NEVER copy verbatim):")
        lines.append("- Past distinct titles that performed well (do NOT reuse these phrases):")
        lines.extend(text for _, text in examples[:5])

    # 3. External Viral Niche Benchmarks & Reverse-Engineered Editing Breakdowns
    niches_map = niche_data.get("niches", {})
    if niches_map:
        lines.append("- EXTERNAL VIRAL YOUTUBE WINNERS & EDITING BREAKDOWNS (learn outside the bubble):")
        for n_entry in list(niches_map.values())[-3:]:
            n_name = n_entry.get("niche", "")
            for w in (n_entry.get("winners") or [])[:3]:
                lines.append(f"  * [{n_name}] '{w.get('title')}' ({w.get('views', 0):,} views)")
            for vb in (n_entry.get("viral_breakdowns") or [])[:2]:
                lines.append(
                    f"  * [Analyzed {vb.get('views', 0):,} views] Hook: {vb.get('hook_technique', '')} | "
                    f"Pacing/FX: {vb.get('editing_pacing', '')} | Voice/Cap: {vb.get('caption_and_voice_style', '')}"
                )

    # 4. Daily AI Reflection Playbook (scrub stale generic phrase quotes)
    playbook = _load_json(_learned_playbook_file(), {})
    if playbook:
        lines.append("- AI LEARNED PLAYBOOK (apply structural rules only; NEVER copy quoted greeting examples):")
        for rule in (playbook.get("winning_patterns") or [])[:3]:
            low = str(rule).lower()
            if any(phrase in low for phrase in ("good morning everyone", "this is for you", "are you the one")):
                continue
            lines.append(f"  * KEEP: {rule}")
        for avoid in (playbook.get("avoid_patterns") or [])[:2]:
            lines.append(f"  * DROP: {avoid}")
        for exp in (playbook.get("next_experiments") or [])[:2]:
            lines.append(f"  * TEST NEW EDIT: {exp}")

    return "\n".join(lines)


def get_learning_summary(session: Session) -> dict[str, Any]:
    """Return structured summary of what the agent has learned so far for the UI."""
    perf_data = _load_json(_perf_file(), {"videos": {}, "last_synced": None})
    prefs = _load_json(_prefs_file(), {"vibe_counts": {}, "effect_counts": {}, "approved_hooks": []})
    niche_data = _load_json(_niche_file(), {"niches": {}})
    playbook = _load_json(_learned_playbook_file(), {})
    completed_count = len(
        session.exec(
            select(Job).where(Job.status.in_([JobStatus.UPLOADING, JobStatus.COMPLETED]))
        ).all()
    ) + len(_load_autopilot_uploads())
    video_stats = perf_data.get("videos", {})
    total_views = sum(v.get("views", 0) for v in video_stats.values())
    stored_channels = perf_data.get("channels") or {}

    # Attribute tracked videos & views to Channel 1 (ig) vs Channel 2 (youtube_2d)
    yt_id_to_slot: dict[str, str] = {}
    for ap in _load_autopilot_uploads():
        yid = ap.get("youtube_id")
        if yid:
            yt_id_to_slot[yid] = "youtube_2d" if ap.get("platform") == "youtube" else "ig"
    for r in session.exec(select(YouTubeResult)).all():
        if r.youtube_id and r.youtube_id not in yt_id_to_slot:
            yt_id_to_slot[r.youtube_id] = "ig"

    channels_summary: dict[str, dict[str, Any]] = {}
    for slot, default_label in (("ig", "Channel 1 (IG Reels)"), ("youtube_2d", "Channel 2 (YT 2D Studio)")):
        ch_meta = stored_channels.get(slot) or {}
        slot_vids = [st for vid, st in video_stats.items() if yt_id_to_slot.get(vid, "ig") == slot]
        channels_summary[slot] = {
            "title": ch_meta.get("title") or default_label,
            "connected": resolve_credentials_path(settings.TOKENS_DIR, slot).is_file(),
            "subscribers": ch_meta.get("subscribers"),
            "total_views": ch_meta.get("total_views"),
            "video_count": ch_meta.get("video_count"),
            "tracked_videos": len(slot_vids),
            "tracked_views": sum(int(v.get("views", 0)) for v in slot_vids),
            "tracked_likes": sum(int(v.get("likes", 0)) for v in slot_vids),
        }

    breakdowns_count = sum(
        len(v.get("viral_breakdowns") or [])
        for v in (niche_data.get("niches") or {}).values()
    )

    return {
        "learned_uploads": completed_count,
        "synced_youtube_videos": len(video_stats),
        "total_tracked_views": total_views,
        "channels": channels_summary,
        "last_synced": perf_data.get("last_synced"),
        "daily_runs": int(prefs.get("daily_learning_runs", 0)),
        "last_daily_learning": prefs.get("last_daily_learning"),
        "tracked_niches": [v.get("niche") for v in niche_data.get("niches", {}).values() if v.get("niche")],
        "viral_breakdowns_count": breakdowns_count,
        "playbook": {
            "winning_patterns": playbook.get("winning_patterns", []),
            "avoid_patterns": playbook.get("avoid_patterns", []),
            "next_experiments": playbook.get("next_experiments", []),
            "updated_at": playbook.get("updated_at"),
        },
        "top_vibes": sorted(
            prefs.get("vibe_counts", {}).items(), key=lambda x: x[1], reverse=True
        )[:3],
        "top_effects": sorted(
            prefs.get("effect_counts", {}).items(), key=lambda x: x[1], reverse=True
        )[:5],
        "top_languages": sorted(
            prefs.get("narration_language_counts", {}).items(), key=lambda x: x[1], reverse=True
        )[:3],
        "top_tones": sorted(
            prefs.get("narration_tone_counts", {}).items(), key=lambda x: x[1], reverse=True
        )[:3],
        "recent_hooks": prefs.get("approved_hooks", [])[:5],
        "narration_hooks": prefs.get("narration_hooks", [])[:5],
    }


def _generate_ai_reflection(session: Session) -> dict[str, Any]:
    """Compare channel top/bottom uploads + external viral breakdowns + untried FX to evolve."""
    if not get_gemini_keys():
        return {}

    perf_data = _load_json(_perf_file(), {"videos": {}})
    video_stats: dict[str, dict[str, Any]] = perf_data.get("videos", {})
    edit_log: dict[str, dict[str, Any]] = _load_json(_edit_log_file(), {"jobs": {}}).get("jobs", {})
    prefs = _load_json(_prefs_file(), {})
    niche_data = _load_json(_niche_file(), {"niches": {}})

    rows = session.exec(
        select(Job, Metadata, YouTubeResult)
        .join(Metadata, Metadata.job_id == Job.id)
        .outerjoin(YouTubeResult, YouTubeResult.job_id == Job.id)
        .where(Job.status.in_([JobStatus.UPLOADING, JobStatus.COMPLETED]))
        .order_by(Job.created_at.desc())
        .limit(50)
    ).all()

    attributed: list[dict[str, Any]] = []
    seen_yt_ids: set[str] = set()
    for job, meta, yt in rows:
        recipe = edit_log.get(job.id, {})
        st = video_stats.get(yt.youtube_id, {}) if yt else {}
        if yt and yt.youtube_id:
            seen_yt_ids.add(yt.youtube_id)
        attributed.append({
            "title": (meta.final_title or meta.ai_title or "")[:70],
            "views": st.get("views", 0),
            "likes": st.get("likes", 0),
            "engagement_pct": st.get("engagement_pct", 0.0),
            "comments": st.get("top_comments", [])[:2],
            "recipe": recipe,
        })

    for ap in _load_autopilot_uploads():
        yt_id = ap.get("youtube_id", "")
        if yt_id in seen_yt_ids:
            continue
        recipe = edit_log.get(f"sched_{ap.get('id', '')}", {})
        st = video_stats.get(yt_id, {})
        attributed.append({
            "title": (ap.get("title") or ap.get("ig_caption") or "")[:70],
            "platform": ap.get("platform") or "instagram",
            "views": st.get("views", 0),
            "likes": st.get("likes", 0),
            "engagement_pct": st.get("engagement_pct", 0.0),
            "comments": st.get("top_comments", [])[:2],
            "recipe": recipe,
        })
    attributed.sort(key=lambda x: x["views"], reverse=True)

    used_fx = set((prefs.get("effect_counts") or {}).keys())
    untried_fx = [fx for fx in _ALL_FX if fx not in used_fx]
    used_caps = set((prefs.get("caption_style_counts") or {}).keys())
    untried_caps = [c for c in _ALL_CAP_STYLES if c not in used_caps]

    external_notes: list[dict[str, Any]] = []
    for n_entry in (niche_data.get("niches") or {}).values():
        external_notes.extend((n_entry.get("viral_breakdowns") or [])[:2])

    prompt = f"""You are a YouTube Growth & Creative Strategist.
Analyze this creator's channel performance + edit recipes + external viral video breakdowns, and design tomorrow's creative playbook so they NEVER repeat stale edits or repetitive greeting titles.

IMPORTANT RULE:
- NEVER recommend copying or repeating literal generic phrases like 'Good morning everyone', 'This is for you', or 'Are you the one'. Describe reusable visual/storytelling hook structures only (e.g. 'open with a concrete visual contrast or unexpected reaction').

CHANNEL TOP PERFORMERS (excluding repetitive fillers):
{json.dumps([x for x in attributed if not is_cliche_or_noise_title(x.get("title", ""))][:5], ensure_ascii=False)}

CHANNEL LOWEST PERFORMERS:
{json.dumps(attributed[-4:] if len(attributed) > 5 else [], ensure_ascii=False)}

EXTERNAL VIRAL VIDEO BREAKDOWNS (from outside niches):
{json.dumps(external_notes[:4], ensure_ascii=False)}

UNTRIED EFFECTS AVAILABLE: {untried_fx or _ALL_FX}
UNTRIED CAPTION STYLES AVAILABLE: {untried_caps or _ALL_CAP_STYLES}

Return ONLY valid JSON:
{{
  "winning_patterns": ["2-3 concrete structural rules on what visual hooks/micro-stories/edits drove views (NO generic greetings)"],
  "avoid_patterns": ["1-2 things that underperformed or felt repetitive to drop"],
  "next_experiments": ["2-3 specific NEW effect/caption/hook combinations from the untried lists or external breakdowns to test next"]
}}
"""
    def _reflect_with_key(active_key: str) -> dict[str, Any]:
        client = genai.Client(api_key=active_key.strip())
        last_exc: Optional[Exception] = None
        for m in _REFLECTION_MODELS:
            try:
                resp = client.models.generate_content(
                    model=m,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.5,
                    ),
                )
                parsed = _parse_json_safe(resp.text or "")
                parsed["updated_at"] = datetime.now(timezone.utc).isoformat()
                parsed["model"] = m
                _save_json(_learned_playbook_file(), parsed)
                return parsed
            except Exception as exc:
                last_exc = exc
                logger.warning("AI reflection %s failed: %s", m, exc)
        raise RuntimeError(f"AI reflection failed: {last_exc}")

    try:
        return run_with_gemini_keys(_reflect_with_key)
    except Exception as exc:
        logger.warning("AI reflection skipped: %s", exc)
        return {}


def _default_niches_from_config() -> list[str]:
    cfg = _load_json(_data_dir() / "scheduler_config.json", {})
    yt_lang = str(cfg.get("yt_language") or "telugu").strip().lower()
    return [
        f"{yt_lang} mini vlog story",
        "aesthetic lifestyle reels",
        "indian animated story",
    ]


async def run_daily_learning_cycle(session: Session) -> dict[str, Any]:
    """Run daily self-learning: sync YouTube stats, watch external viral winners, and run AI reflection."""
    sync_res = await sync_youtube_performance(session)
    niche_data = _load_json(_niche_file(), {"niches": {}})
    tracked_entries = [
        (entry.get("niche") or "").strip()
        for entry in list((niche_data.get("niches") or {}).values())[:3]
        if (entry.get("niche") or "").strip()
    ]
    if not tracked_entries:
        tracked_entries = _default_niches_from_config()

    refreshed_niches: list[str] = []
    for niche_name in tracked_entries:
        try:
            await research_niche_winners(niche_name)
            refreshed_niches.append(niche_name)
        except Exception as exc:
            logger.warning("Daily niche refresh failed for '%s': %s", niche_name, exc)

    playbook = await asyncio.to_thread(_generate_ai_reflection, session)

    prefs = _load_json(_prefs_file(), {})
    now_iso = datetime.now(timezone.utc).isoformat()
    prefs["last_daily_learning"] = now_iso
    prefs["daily_learning_runs"] = int(prefs.get("daily_learning_runs", 0)) + 1
    _save_json(_prefs_file(), prefs)

    return {
        "ran_at": now_iso,
        "daily_runs": prefs["daily_learning_runs"],
        "synced": sync_res.get("synced", 0),
        "refreshed_niches": refreshed_niches,
        "playbook_updated": bool(playbook),
    }


async def daily_learning_background_loop() -> None:
    """Background task that runs the self-learning cycle once every 24 hours."""
    from app.database import engine  # local import avoids circular dependency

    await asyncio.sleep(20)
    while True:
        try:
            prefs = _load_json(_prefs_file(), {})
            last_str = prefs.get("last_daily_learning")
            should_run = True
            if last_str:
                try:
                    last_dt = datetime.fromisoformat(last_str)
                    if (datetime.now(timezone.utc) - last_dt).total_seconds() < 86400:
                        should_run = False
                except Exception:
                    should_run = True
            if should_run:
                with Session(engine) as session:
                    res = await run_daily_learning_cycle(session)
                    logger.info("Daily self-learning cycle completed: %s", res)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Daily self-learning loop error: %s", exc)
        await asyncio.sleep(3600)
