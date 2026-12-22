"""Step 4: Sandboxed Lab evaluation runner, history, comparison, ratings, promote & rollback."""

from __future__ import annotations

import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import settings
from app.services.evaluator.judge import judge_render_beats
from app.services.evaluator.metrics import check_whisper_agreement, score_timeline
from app.services.narrator import (
    CaptionScriptMode,
    NarratorLanguage,
    NarratorTone,
    VoiceProfile,
    _git_short_commit,
    generate_narrator_script,
    probe_video_info,
    render_narrated_video,
)

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent.parent
EVAL_DIR = _BACKEND_DIR / "data" / "lab_eval"
VIDEOS_DIR = EVAL_DIR / "videos"
RUNS_DIR = EVAL_DIR / "runs"
CONFIG_FILE = EVAL_DIR / "config.json"
LIVE_CONFIG_FILE = EVAL_DIR / "live_promoted.json"
PREV_LIVE_CONFIG_FILE = EVAL_DIR / "live_previous.json"
USAGE_FILE = EVAL_DIR / "eval_usage.json"

DEFAULT_EVAL_CONFIG: dict[str, Any] = {
    "version": "baseline_v1",
    "prompt_version": "narrator_v1",
    "language": "telugu",
    "caption_script": "native",
    "tone": "satire",
    "voice_profile": "cute_female",
    "wps": 1.25,
    "min_scene_sec": 3.5,
    "speed_min": 0.90,
    "speed_max": 1.10,
    "rate": 5,
    "pitch": 2,
    "volume_db": 3.0,
    "cuteness": 20,
    "use_whisper_sync": True,
    "allow_edge_fallback": False,
    "daily_gemini_call_limit": 30,
}


def _ensure_dirs() -> None:
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)


def get_eval_config() -> dict[str, Any]:
    _ensure_dirs()
    if CONFIG_FILE.is_file():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            return {**DEFAULT_EVAL_CONFIG, **saved}
        except Exception:
            pass
    CONFIG_FILE.write_text(json.dumps(DEFAULT_EVAL_CONFIG, indent=2), encoding="utf-8")
    return dict(DEFAULT_EVAL_CONFIG)


def get_live_promoted_config() -> Optional[dict[str, Any]]:
    _ensure_dirs()
    if LIVE_CONFIG_FILE.is_file():
        try:
            return json.loads(LIVE_CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def _today_eval_calls() -> int:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if USAGE_FILE.is_file():
        try:
            data = json.loads(USAGE_FILE.read_text(encoding="utf-8"))
            if data.get("date") == today:
                return int(data.get("calls") or 0)
        except Exception:
            pass
    return 0


def _add_eval_calls(count: int) -> int:
    _ensure_dirs()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    cur = _today_eval_calls() + max(0, count)
    USAGE_FILE.write_text(json.dumps({"date": today, "calls": cur}, indent=2), encoding="utf-8")
    return cur


def list_test_videos() -> list[dict[str, Any]]:
    """List test videos in backend/data/lab_eval/videos/ (isolated from data/library)."""
    _ensure_dirs()
    items: list[dict[str, Any]] = []
    for p in sorted(VIDEOS_DIR.iterdir()):
        if not p.is_file() or p.suffix.lower() not in {".mp4", ".mov", ".webm", ".mkv"}:
            continue
        info = probe_video_info(str(p))
        cached_beats = VIDEOS_DIR / f"{p.stem}.beats.json"
        items.append({
            "name": p.name,
            "stem": p.stem,
            "duration_sec": round(float(info.get("duration") or 0.0), 2),
            "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
            "has_cached_beats": cached_beats.is_file(),
        })
    return items


def estimate_eval_calls(
    video_names: Optional[list[str]] = None,
    use_cached_beats: bool = True,
    run_judge: bool = False,
) -> dict[str, int]:
    """Estimate Gemini API calls before running an evaluation."""
    all_vids = list_test_videos()
    selected = [v for v in all_vids if not video_names or v["name"] in video_names]
    script_calls = sum(0 if (use_cached_beats and v["has_cached_beats"]) else 1 for v in selected)
    tts_calls = len(selected)
    judge_calls = len(selected) if run_judge else 0
    return {
        "videos": len(selected),
        "script_calls": script_calls,
        "tts_calls": tts_calls,
        "judge_calls": judge_calls,
        "total_calls": script_calls + tts_calls + judge_calls,
        "used_today": _today_eval_calls(),
        "daily_limit": int(get_eval_config().get("daily_gemini_call_limit") or 30),
    }


async def run_eval_suite(
    video_names: Optional[list[str]] = None,
    run_name: Optional[str] = None,
    language: NarratorLanguage = "telugu",
    caption_script: CaptionScriptMode = "native",
    tone: NarratorTone = "satire",
    voice_profile: VoiceProfile = "cute_female",
    use_cached_beats: bool = True,
    run_judge: bool = False,
    config_override: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Render and score test videos in backend/data/lab_eval/runs/<run_id>/. Never uploads."""
    _ensure_dirs()
    cfg = {**get_eval_config(), **(config_override or {})}
    cfg.update({
        "language": language,
        "caption_script": caption_script,
        "tone": tone,
        "voice_profile": voice_profile,
    })

    all_vids = list_test_videos()
    selected = [v for v in all_vids if not video_names or v["name"] in video_names]
    if not selected:
        raise ValueError("No test videos found in backend/data/lab_eval/videos/.")

    est = estimate_eval_calls([v["name"] for v in selected], use_cached_beats=use_cached_beats, run_judge=run_judge)
    daily_limit = int(cfg.get("daily_gemini_call_limit") or 30)
    if est["used_today"] + est["total_calls"] > daily_limit:
        raise RuntimeError(
            f"Daily eval Gemini cap reached ({est['used_today']}/{daily_limit} used, need {est['total_calls']})."
        )

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_id = f"run_{ts}_{uuid.uuid4().hex[:6]}"
    run_dir = RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []
    actual_calls = 0

    for v in selected:
        src_path = VIDEOS_DIR / v["name"]
        beats_cache_path = VIDEOS_DIR / f"{v['stem']}.beats.json"
        out_mp4 = run_dir / f"{v['stem']}.mp4"
        video_calls = 0

        script_meta: dict[str, Any] = {}
        beats: list[dict[str, Any]] = []
        if use_cached_beats and beats_cache_path.is_file():
            try:
                cached = json.loads(beats_cache_path.read_text(encoding="utf-8"))
                beats = list(cached.get("beats") or [])
                script_meta = cached
            except Exception:
                beats = []

        if not beats:
            script_res = await generate_narrator_script(
                video_path=str(src_path),
                api_key=settings.GEMINI_API_KEY,
                language=language,
                caption_script=caption_script,
                tone=tone,
            )
            beats = list(script_res.get("beats") or [])
            script_meta = script_res
            beats_cache_path.write_text(json.dumps(script_res, ensure_ascii=False, indent=2), encoding="utf-8")
            video_calls += 1

        render_res = await render_narrated_video(
            input_path=str(src_path),
            output_path=str(out_mp4),
            beats=beats,
            api_key=settings.GEMINI_API_KEY,
            language=language,
            caption_script=caption_script,
            voice_profile=voice_profile,
            tone=tone,
            hook_headline=str(script_meta.get("hook_headline") or ""),
            music_mood=str(script_meta.get("music_mood") or "cozy_lofi"),
            music_bpm=int(script_meta.get("music_bpm") or 84),
            thumbnail_timestamp=float(script_meta.get("thumbnail_timestamp") or 1.5),
            rate=int(cfg.get("rate", 5)),
            pitch=int(cfg.get("pitch", 2)),
            volume_db=float(cfg.get("volume_db", 3.0)),
            cuteness=int(cfg.get("cuteness", 20)),
            allow_edge_fallback=bool(cfg.get("allow_edge_fallback", False)),
            use_whisper_sync=bool(cfg.get("use_whisper_sync", True)),
        )
        if render_res.get("tts_engine") == "gemini":
            video_calls += 1

        tl_src = Path(render_res.get("timeline_path") or (run_dir / "timeline.json"))
        tl_dst = run_dir / f"{v['stem']}.timeline.json"
        timeline: dict[str, Any] = {}
        if tl_src.is_file():
            timeline = json.loads(tl_src.read_text(encoding="utf-8"))
            if tl_src != tl_dst:
                shutil.copy2(tl_src, tl_dst)

        free_score = score_timeline(timeline)
        whisper_check = check_whisper_agreement(out_mp4, timeline)
        judge_res: Optional[dict[str, Any]] = None
        if run_judge and free_score.get("passed"):
            judge_res = await judge_render_beats(out_mp4, timeline, language=language)
            video_calls += 1

        actual_calls += video_calls
        results.append({
            "video": v["name"],
            "stem": v["stem"],
            "rendered_file": out_mp4.name,
            "video_url": f"/api/lab/eval/video/{run_id}/{out_mp4.name}",
            "tts_engine": render_res.get("tts_engine"),
            "voice": render_res.get("voice"),
            "sync_method": render_res.get("sync_method"),
            "free_score": free_score,
            "whisper_check": whisper_check,
            "judge": judge_res,
            "api_calls": video_calls,
        })

    _add_eval_calls(actual_calls)
    passed_videos = sum(1 for r in results if r["free_score"].get("passed"))
    avg_score = round(sum(r["free_score"].get("score", 0) for r in results) / max(1, len(results)), 1)

    summary = {
        "run_id": run_id,
        "run_name": (run_name or "").strip() or run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_short_commit(),
        "config": cfg,
        "videos_count": len(results),
        "passed_videos": passed_videos,
        "pass_rate_pct": round((passed_videos / max(1, len(results))) * 100, 1),
        "avg_score": avg_score,
        "actual_api_calls": actual_calls,
        "results": results,
        "ratings": [],
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def list_eval_runs() -> list[dict[str, Any]]:
    _ensure_dirs()
    runs: list[dict[str, Any]] = []
    for d in sorted(RUNS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        sf = d / "summary.json"
        if d.is_dir() and sf.is_file():
            try:
                runs.append(json.loads(sf.read_text(encoding="utf-8")))
            except Exception:
                continue
    return runs


def get_eval_run(run_id: str) -> dict[str, Any]:
    sf = RUNS_DIR / run_id / "summary.json"
    if not sf.is_file():
        raise FileNotFoundError(f"Eval run '{run_id}' not found.")
    return json.loads(sf.read_text(encoding="utf-8"))


def compare_eval_runs(run_a: str, run_b: str) -> dict[str, Any]:
    a = get_eval_run(run_a)
    b = get_eval_run(run_b)
    b_map = {r["video"]: r for r in b.get("results") or []}
    pairs: list[dict[str, Any]] = []
    for ra in a.get("results") or []:
        rb = b_map.get(ra["video"])
        pairs.append({"video": ra["video"], "a": ra, "b": rb})
    return {"a": a, "b": b, "pairs": pairs}


def rate_eval_run(run_id: str, rating: int, note: str = "") -> dict[str, Any]:
    sf = RUNS_DIR / run_id / "summary.json"
    if not sf.is_file():
        raise FileNotFoundError(f"Eval run '{run_id}' not found.")
    data = json.loads(sf.read_text(encoding="utf-8"))
    ratings = list(data.get("ratings") or [])
    ratings.append({
        "rating": max(1, min(5, int(rating))),
        "note": (note or "").strip(),
        "rated_at": datetime.now(timezone.utc).isoformat(),
    })
    data["ratings"] = ratings
    sf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def promote_eval_run(run_id: str) -> dict[str, Any]:
    data = get_eval_run(run_id)
    if LIVE_CONFIG_FILE.is_file():
        shutil.copy2(LIVE_CONFIG_FILE, PREV_LIVE_CONFIG_FILE)
    promoted = {
        "promoted_from_run": run_id,
        "promoted_at": datetime.now(timezone.utc).isoformat(),
        "config": data.get("config") or get_eval_config(),
    }
    LIVE_CONFIG_FILE.write_text(json.dumps(promoted, indent=2), encoding="utf-8")
    CONFIG_FILE.write_text(json.dumps(promoted["config"], indent=2), encoding="utf-8")
    return promoted


def rollback_eval_config() -> dict[str, Any]:
    if not PREV_LIVE_CONFIG_FILE.is_file():
        raise FileNotFoundError("No previous promoted version to roll back to.")
    prev = json.loads(PREV_LIVE_CONFIG_FILE.read_text(encoding="utf-8"))
    LIVE_CONFIG_FILE.write_text(json.dumps(prev, indent=2), encoding="utf-8")
    if isinstance(prev.get("config"), dict):
        CONFIG_FILE.write_text(json.dumps(prev["config"], indent=2), encoding="utf-8")
    return prev
