"""Bridge connecting all three Lab learning systems into `edit_engine` (Library & Scheduler):
1. Instagram Reference Lab (`data/ig_references/*.json` via `reference_lab.profiles`)
2. Learned Smart Director Plugins (`data/edit_engine_techniques/*.py` via `plugins.approved`)
3. AI Lab Studio Rules (`data/lab_state.json` via `lab_studio.get_active_autopilot_lab_rules`)
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Callable, Optional

try:
    from . import plugins
except ImportError:
    import plugins  # type: ignore[no-redef]


_LAB_EFFECT_TO_MOVES: dict[str, tuple[str, ...]] = {
    "zoom_in": ("pull_back", "magnify"),
    "zoom_out": ("pull_back",),
    "punch_in": ("pull_back", "speed_ramp"),
    "bloom": ("sparkles", "leak", "particles"),
    "shake": ("shake", "speed_ramp"),
    "split_swap": ("panels", "mirror", "tile_flip"),
    "doodle": ("doodle_boil", "paper_cut"),
    "scribble_outline": ("outline", "doodle_boil"),
    "subject_glow": ("spotlight", "neon", "outline"),
    "clone_echo": ("echo", "clone"),
    "clone_slide": ("clone", "parallax"),
    "text_behind": ("behind_text", "headline_wall"),
    "rgb_split": ("rgb_glitch",),
    "crt": ("vhs",),
    "scatter_brain": ("rgb_glitch", "stutter"),
}

_REF_CUE_TO_MOVES: dict[str, tuple[str, ...]] = {
    "mask": ("behind_text", "color_pop", "breakout"),
    "wipe": ("behind_text", "color_pop", "before_after"),
    "rise": ("breakout", "parallax", "phone_mockup"),
    "slide": ("clone", "parallax", "panels"),
    "drop": ("polaroid", "breakout"),
    "grow": ("pull_back", "magnify"),
    "curve": ("depth", "parallax", "polaroid"),
    "tilt": ("polaroid", "phone_mockup"),
    "punch": ("speed_ramp", "pull_back"),
    "pan": ("panels", "echo", "speed_ramp"),
    "wide": ("behind_text", "depth"),
}


def _load_reference_profiles(active_only: bool = True) -> list[dict[str, Any]]:
    try:
        from app.services.ig_techniques.reference_lab import profiles

        return list(profiles(active_only=active_only))
    except Exception:
        return []


def _load_studio_rules() -> Optional[dict[str, Any]]:
    try:
        from app.services.lab_studio import get_active_autopilot_lab_rules

        return get_active_autopilot_lab_rules()
    except Exception:
        return None


def lab_fingerprint() -> str:
    """Short hash capturing current active Lab profiles, approved plugins, and promoted Studio rules."""
    payload = {
        "refs": [
            (p.get("id"), p.get("active"), len(p.get("events") or []))
            for p in _load_reference_profiles(active_only=False)
        ],
        "plugins": [
            (p.get("id"), p.get("approved_sha"))
            for p in plugins.approved()
        ],
        "rules": _load_studio_rules(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def score_reference_profile(
    profile: dict[str, Any],
    *,
    face_cov: float,
    face_width: float,
    motion_mid: float,
    cuts_per_sec: float,
    snd_pace: float,
    dur: float,
    worn_fn: Callable[[str], float],
) -> float:
    """Score how well a saved Reference Lab profile fits this clip's framing, motion, and rhythm."""
    if dur < 3.5 or cuts_per_sec > 0.65:
        return 0.0
    ref_face = float(profile.get("face_size") or 0.18)
    if face_cov >= 0.45 and face_width > 0.03:
        scale_fit = min(face_width, ref_face) / max(0.04, face_width, ref_face)
    else:
        scale_fit = 0.52

    ref_bpm = profile.get("bpm")
    est_bpm = snd_pace * 32.0 if snd_pace > 0.4 else 0.0
    if ref_bpm and est_bpm > 20.0:
        tempo_fit = min(float(ref_bpm), est_bpm) / max(float(ref_bpm), est_bpm)
    else:
        tempo_fit = 0.68

    learned_bonus = min(0.18, 0.02 * int(profile.get("learned_count") or 0))
    motion_fit = 0.14 if motion_mid >= 1.2 else 0.08
    raw = 0.46 * scale_fit + 0.24 * tempo_fit + 0.16 * min(1.0, max(0.35, face_cov)) + motion_fit + learned_bonus
    return round(raw * worn_fn(f"ref:{profile.get('id')}"), 4)


def build_reference_accents(
    profile: dict[str, Any],
    *,
    wins: list[dict[str, Any]],
    cuts: list[float],
    beats: list[tuple[float, float]],
    dur: float,
    occupied_windows: set[int],
    max_accents: int = 2,
) -> list[dict[str, Any]]:
    """Adapt a Reference Lab profile's learned `mask`, `curve`, `wipe`, or `rise`/`slide` cues to this clip."""
    ref_dur = max(1.0, float(profile.get("duration") or dur))
    ref_events = list(profile.get("events") or [])
    if not ref_events or dur < 4.0:
        return []

    # Prioritize custom pixel-learned cues (`mask`, `curve`) and clean cutouts/wipes
    priority_order = {"mask": 0, "curve": 1, "rise": 2, "slide": 2, "wipe": 3, "drop": 3}
    usable = [
        ev for ev in ref_events
        if ev.get("effect") in priority_order
    ]
    usable.sort(key=lambda ev: (priority_order.get(str(ev.get("effect")), 9), -float(ev.get("confidence", 0.8))))
    if not usable:
        return []

    beat_ts = [t for t, _ in sorted(beats, key=lambda x: -x[1])[:16]]
    win_anchors = [w["a"] for idx, w in enumerate(wins) if idx > 0 and idx not in occupied_windows]
    anchor_candidates = sorted({round(t, 2) for t in ([*cuts, *win_anchors, *beat_ts]) if 0.55 <= t <= dur - 0.85})

    accents: list[dict[str, Any]] = []
    used_times: list[float] = []
    for ref in usable:
        if len(accents) >= max_accents:
            break
        target_t = float(ref.get("at", 1.0)) / ref_dur * dur
        target_t = min(dur - 0.85, max(0.55, target_t))
        near = [t for t in anchor_candidates if abs(t - target_t) <= max(1.35, dur * 0.16)]
        at = min(near, key=lambda t: abs(t - target_t)) if near else round(target_t, 2)
        if any(abs(at - prev) < 1.85 for prev in used_times):
            continue

        win_match = next((w for w in wins if w["a"] <= at <= w["b"]), wins[min(len(wins) - 1, 0)])
        eye_anchor = win_match.get("anchor", [0.5, 0.30])
        eff = str(ref.get("effect"))
        span = float(ref.get("span") or 0.48) * math.sqrt(max(0.5, min(1.8, dur / ref_dur)))
        span = round(min(1.05, max(0.36, span)), 2)
        start_t = round(max(0.15, at - span * 0.45), 2)
        end_t = round(min(dur - 0.15, start_t + span), 2)
        if end_t - start_t < 0.28:
            continue

        if eff == "mask" and ref.get("arrival"):
            accents.append({
                "type": "ref_mask",
                "start": start_t,
                "end": end_t,
                "arrival": ref["arrival"],
                "anchor": eye_anchor,
                "ref_name": profile.get("name", "Lab Reference"),
            })
        elif eff == "curve" and ref.get("keys"):
            accents.append({
                "type": "ref_curve",
                "start": start_t,
                "end": end_t,
                "keys": ref["keys"],
                "anchor": eye_anchor,
                "ref_name": profile.get("name", "Lab Reference"),
            })
        elif eff == "wipe":
            accents.append({
                "type": "ref_wipe",
                "start": start_t,
                "end": end_t,
                "direction": int(ref.get("direction", 1)) or 1,
                "anchor": eye_anchor,
                "ref_name": profile.get("name", "Lab Reference"),
            })
        elif eff in ("rise", "slide", "drop") and win_match.get("subject", 0.0) >= 0.55:
            accents.append({
                "type": "ref_cutout",
                "motion": eff,
                "start": start_t,
                "end": round(min(dur - 0.15, start_t + max(0.52, span)), 2),
                "direction": int(ref.get("direction", 1)) or 1,
                "anchor": eye_anchor,
                "ref_name": profile.get("name", "Lab Reference"),
            })
        else:
            continue
        used_times.append(at)

    return accents


def resolve_lab_context(
    *,
    face_cov: float,
    face_width: float,
    motion_mid: float,
    cuts_per_sec: float,
    snd_pace: float,
    dur: float,
    worn_fn: Callable[[str], float],
    force_lab: bool = False,
    clip_seed: int = 0,
) -> dict[str, Any]:
    """Gather active Lab Reference profile, approved Smart Director plugins, and promoted Lab Studio rules."""
    boost_moves: dict[str, float] = {}
    drop_moves: set[str] = set()
    labels: list[str] = []

    # 1. AI Lab Studio promoted rules (`lab_state.json`)
    rules = _load_studio_rules()
    if rules:
        for eff in rules.get("boost_effects") or []:
            for mv in _LAB_EFFECT_TO_MOVES.get(str(eff), ()):
                boost_moves[mv] = max(boost_moves.get(mv, 1.0), 1.42)
        for eff in rules.get("drop_effects") or []:
            for mv in _LAB_EFFECT_TO_MOVES.get(str(eff), ()):
                drop_moves.add(mv)
        if boost_moves or drop_moves:
            labels.append("Lab Rules")

    # 2. Approved Smart Director Python Plugins (`data/edit_engine_techniques/*.py`)
    approved_plugins = {c["id"]: c for c in plugins.approved()}
    if approved_plugins:
        labels.append(f"{len(approved_plugins)} Lab Plugin{'s' if len(approved_plugins) != 1 else ''}")

    # 3. Instagram Reference Lab Profiles (`data/ig_references/*.json`)
    ref_candidates = _load_reference_profiles(active_only=True)
    if not ref_candidates and force_lab:
        ref_candidates = _load_reference_profiles(active_only=False)

    scored_refs: list[tuple[float, dict[str, Any]]] = []
    for prof in ref_candidates:
        sc = score_reference_profile(
            prof,
            face_cov=face_cov,
            face_width=face_width,
            motion_mid=motion_mid,
            cuts_per_sec=cuts_per_sec,
            snd_pace=snd_pace,
            dur=dur,
            worn_fn=worn_fn,
        )
        scored_refs.append((sc, prof))
    scored_refs.sort(key=lambda pair: -pair[0])

    min_thresh = 0.34 if force_lab else 0.48
    eligible_refs = [(sc, prof) for sc, prof in scored_refs if sc >= min_thresh]
    best_ref: Optional[dict[str, Any]] = None
    best_ref_score = 0.0
    if eligible_refs:
        # Rotate deterministically across competitive active Lab references within 0.16 of the top match
        top_sc = eligible_refs[0][0]
        near_top = [(sc, prof) for sc, prof in eligible_refs if top_sc - sc <= 0.16]
        pick_idx = (clip_seed % len(near_top)) if clip_seed else 0
        best_ref_score, best_ref = near_top[pick_idx]

    selected_ref = best_ref
    if selected_ref is not None:
        cue_counts: dict[str, int] = {}
        for ev in selected_ref.get("events") or []:
            ek = str(ev.get("effect") or "")
            cue_counts[ek] = cue_counts.get(ek, 0) + 1
        for ek, cnt in sorted(cue_counts.items(), key=lambda kv: -kv[1])[:4]:
            mult = 1.38 if force_lab else 1.24
            for mv in _REF_CUE_TO_MOVES.get(ek, ()):
                boost_moves[mv] = max(boost_moves.get(mv, 1.0), mult)
        labels.insert(0, f"Ref: {selected_ref.get('name', selected_ref.get('id'))}")

    has_any_lab = bool(selected_ref or approved_plugins or rules)
    return {
        "has_lab": has_any_lab,
        "reference_profile": selected_ref,
        "reference_score": best_ref_score,
        "approved_plugins": approved_plugins,
        "boost_moves": boost_moves,
        "drop_moves": drop_moves,
        "summary_label": " · ".join(labels) if labels else "",
    }
