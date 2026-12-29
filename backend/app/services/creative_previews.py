"""On-demand 3-cut creative comparison for Library & Schedule.
- `saved(item)` / `render_set(item)`: Legacy print-cut comparison (preserved for backward-compatible unit tests).
- `saved_smart_set(item)` / `render_smart_set(item)`: Video-driven 3-cut Smart Director + Lab comparison at visually lossless quality, ready to lock directly into Scheduled uploads.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from typing import Any
from urllib.parse import quote

from app.config import settings
from .fx_renderer import _render_fx_sync, verify_original_timeline
from .ig_techniques.creative_cuts import CUTS, creative_plan
from .ig_techniques.motion_plan import analyze_motion
from .ig_techniques.scene_review import review

_VERSION = "print-1"
_SMART_VERSION = "smart-lab-hq-v3"
_render_lock = threading.Lock()
_WIN_FLAGS = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}


def directory(item):
    path = Path(item["video_path"])
    stat = path.stat()
    signature = repr((_VERSION, item["id"], str(path.resolve()), stat.st_mtime_ns, stat.st_size))
    fingerprint = hashlib.sha256(signature.encode()).hexdigest()[:32]
    return Path(settings.VIDEOS_DIR).resolve().parent / "previews" / "creative" / fingerprint


def saved(item):
    root = directory(item)
    try:
        data = json.loads((root / "cuts.json").read_text(encoding="utf-8"))
        if (isinstance(data, list) and len(data) == len(CUTS) and
                all(row["applied_style"] == key and (root / f"{key}.mp4").stat().st_size
                    for row, key in zip(data, CUTS))):
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def render_set(item):
    with _render_lock:
        cached = saved(item)
        if cached:
            return cached
        path = str(item["video_path"])
        root = directory(item)
        root.mkdir(parents=True, exist_ok=True)
        analysis = analyze_motion(path)
        review(path, analysis, is_preview=True)
        music = analysis["music"]
        bpm = music.get("bpm")
        tempo = f" · {bpm:g} BPM" if bpm else ""
        observed = [m["action"] for m in analysis.get("observations", [])]
        action = ", ".join(dict.fromkeys(observed)) or analysis["activity"]["primary"].replace("_", " ")
        summary = f"{action} · {music['mood']}{tempo}"
        results = []
        with tempfile.TemporaryDirectory(dir=root) as folder:
            stage = Path(folder)
            for key, title in CUTS.items():
                plan = creative_plan(analysis, key)
                spec = plan["motion_design"]
                _render_fx_sync(path, str(stage / f"{key}.mp4"), plan)
                if spec.get("fallback_shots"):
                    raise RuntimeError("The preview lost a composition. Please try another clip.")
                item_id = quote(item["id"], safe="")
                results.append(dict(
                    item_id=item["id"], applied_style=key, cut_title=title,
                    preview_url=f"/api/library/{item_id}/creative-previews/{key}?v={root.name}",
                    review_status=analysis.get("review_status"), review_detail=analysis.get("review_detail"),
                    reason=summary, scenes=spec["scenes"], beat_times=spec["marks"][1:-1],
                ))
            if directory(item) != root:
                raise RuntimeError("The original changed during rendering. Please retry.")
            (stage / "cuts.json").write_text(json.dumps(results), encoding="utf-8")
            for key in CUTS:
                (stage / f"{key}.mp4").replace(root / f"{key}.mp4")
            (stage / "cuts.json").replace(root / "cuts.json")
        return results


def _smart_render_config(item: dict[str, Any]) -> tuple[bool, bool, str, str]:
    from .scheduler import _derive_ig_hook_text, get_scheduler_config

    cfg = get_scheduler_config()
    mirror = bool(cfg.get("ig_mirror_flip", False))
    sub_cta = bool(cfg.get("subscribe_cta", True))
    sub_text = str(cfg.get("subscribe_text") or "Subscribe for more")[:36]
    hook_txt = _derive_ig_hook_text(item)
    return mirror, sub_cta, sub_text, hook_txt


def smart_directory(item: dict[str, Any]) -> Path:
    from .edit_engine import lab_bridge

    path = Path(item["video_path"])
    stat = path.stat()
    mirror, sub_cta, sub_text, hook_txt = _smart_render_config(item)
    signature = repr((
        _SMART_VERSION,
        item["id"],
        str(path.resolve()),
        stat.st_mtime_ns,
        stat.st_size,
        lab_bridge.lab_fingerprint(),
        mirror,
        sub_cta,
        sub_text,
        hook_txt,
    ))
    fingerprint = hashlib.sha256(signature.encode("utf-8")).hexdigest()[:32]
    return Path(settings.VIDEOS_DIR).resolve().parent / "previews" / "creative" / fingerprint


def saved_smart_set(item: dict[str, Any]) -> list[dict[str, Any]] | None:
    root = smart_directory(item)
    try:
        data = json.loads((root / "cuts.json").read_text(encoding="utf-8"))
        if (
            isinstance(data, list)
            and len(data) == 3
            and all(
                isinstance(row.get("applied_style"), str)
                and (root / f"{row['applied_style']}.mp4").is_file()
                and (root / f"{row['applied_style']}.mp4").stat().st_size > 0
                for row in data
            )
        ):
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _plan_to_preview_scenes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    from .edit_engine.auto import MOVE_LABELS

    scenes: list[dict[str, Any]] = []
    skip_types = {"push", "pull", "punch", "caption"}
    for ev_item in sorted(
        (plan.get("events") or []),
        key=lambda x: float(x.get("start", x.get("at", 0.0))),
    ):
        ev_type = str(ev_item.get("type") or "")
        if not ev_type or ev_type in skip_types:
            continue
        if ev_type == "transition":
            at_t = float(ev_item.get("at", 0.0))
            st_name = str(ev_item.get("style") or "cut").replace("_", " ").title()
            scenes.append({
                "start": round(max(0.0, at_t - 0.2), 2),
                "end": round(at_t + 0.2, 2),
                "accent_at": round(at_t, 2),
                "peak": round(at_t, 2),
                "effect": "transition",
                "name": f"{st_name} Cut",
                "cue": "transition",
            })
        else:
            s_t = float(ev_item.get("start", 0.0))
            e_t = float(ev_item.get("end", s_t + 1.2))
            raw_key = str(ev_item.get("id") if ev_type == "plugin" else ev_type)
            disp = MOVE_LABELS.get(raw_key, raw_key.replace("_", " ").title())
            scenes.append({
                "start": round(s_t, 2),
                "end": round(e_t, 2),
                "accent_at": round(min(e_t, s_t + 0.35), 2),
                "peak": round(min(e_t, s_t + 0.35), 2),
                "effect": ev_type,
                "name": disp,
                "cue": ev_type,
            })
    return scenes


def render_smart_set(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Analyze the clip ONCE and render 3 distinct, video-tailored & Lab-powered full-quality cuts."""
    from .edit_engine import Mattes, direct_from_analysis, direct_three_cuts, render_plan

    with _render_lock:
        cached = saved_smart_set(item)
        if cached:
            return cached

        path = str(Path(item["video_path"]).resolve())
        root = smart_directory(item)
        root.mkdir(parents=True, exist_ok=True)
        mirror, sub_cta, sub_text, hook_txt = _smart_render_config(item)

        clip, specs = direct_three_cuts(path, avoid_top_banner=bool(hook_txt))
        shared_mattes = Mattes()
        results: list[dict[str, Any]] = []
        item_id_q = quote(item["id"], safe="")

        with tempfile.TemporaryDirectory(dir=root) as folder:
            stage = Path(folder)
            rendered_keys: list[str] = []
            for idx, spec in enumerate(specs):
                key = str(spec["style"])
                out_mp4 = stage / f"{key}.mp4"
                plan = spec.get("plan")
                cut_title = str(spec["cut_title"])
                cut_summary = str(spec["cut_summary"])
                lab_applied = str(spec.get("lab_applied") or "")

                if key == "kinetic_text":
                    python = sys.executable.replace("pythonw.exe", "python.exe")
                    kinetic_script = Path(__file__).parent / "edit_engine" / "kinetic.py"
                    k_cmd = [python, str(kinetic_script), path, str(out_mp4)]
                    if mirror:
                        k_cmd.append("--mirror")
                    if sub_cta and sub_text:
                        k_cmd.extend(["--subscribe-text", sub_text])
                    res = subprocess.run(k_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, **_WIN_FLAGS)
                    if res.returncode != 0 or not out_mp4.is_file() or out_mp4.stat().st_size == 0:
                        # Fallback cleanly to next distinct visual archetype if speech word density < 1 word/s
                        fallback_key = "noir_spotlight" if all(s["style"] != "noir_spotlight" for s in specs) else "editorial_collage"
                        key = fallback_key
                        out_mp4 = stage / f"{key}.mp4"
                        plan = direct_from_analysis(
                            clip,
                            use_speech=False,
                            remember=False,
                            avoid_top_banner=bool(hook_txt),
                            archetype_override=key,
                            variant_salt=99,
                        )
                        rep_fb = plan["report"]
                        cut_title = str(rep_fb["cut_title"])
                        cut_summary = str(rep_fb["cut_summary"])
                        lab_applied = str(rep_fb.get("lab_applied") or "")

                if key != "kinetic_text" and plan is not None:
                    render_plan(
                        path,
                        plan,
                        str(out_mp4),
                        mattes_obj=shared_mattes,
                        mirror_horizontal=mirror,
                        hook_text=hook_txt,
                        render_hook_banner=bool(hook_txt),
                        subscribe_cta=sub_cta,
                        subscribe_text=sub_text,
                    )

                verify_original_timeline(path, str(out_mp4))
                rendered_keys.append(key)

                if plan is not None:
                    rep = plan.get("report") or {}
                    scenes = _plan_to_preview_scenes(plan)
                    beats = [round(float(b), 2) for b in (plan.get("beats") or [])[:24]]
                    reason = (
                        f"{cut_title} · {str(rep.get('mood', 'warm')).capitalize()} · "
                        f"{rep.get('shots', 1)} shot{'s' if rep.get('shots', 1) != 1 else ''} · {cut_summary}"
                    )
                    if lab_applied:
                        reason = f"{lab_applied} · {reason}"
                else:
                    scenes = [{"start": 0.0, "end": round(float(clip["dur"]), 2), "peak": 0.5, "effect": "kinetic_text", "name": "Kinetic Speech Words", "cue": "speech"}]
                    beats = [round(float(t), 2) for t, _ in (clip["snd"].get("beats") or [])[:24]]
                    reason = f"Kinetic Speech Typography · {cut_summary}"

                results.append({
                    "item_id": item["id"],
                    "applied_style": key,
                    "cut_title": cut_title,
                    "cut_summary": cut_summary,
                    "lab_applied": lab_applied or None,
                    "hook_text": hook_txt,
                    "preview_url": f"/api/library/{item_id_q}/creative-previews/{key}?v={root.name}",
                    "review_status": "Smart Director",
                    "review_detail": lab_applied or "100% source quality · Video-tailored local analysis",
                    "reason": reason,
                    "scenes": scenes,
                    "beat_times": beats,
                })

            if smart_directory(item) != root:
                raise RuntimeError("The original video or settings changed during rendering. Please retry.")
            (stage / "cuts.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
            for key in rendered_keys:
                (stage / f"{key}.mp4").replace(root / f"{key}.mp4")
            (stage / "cuts.json").replace(root / "cuts.json")
        return results
