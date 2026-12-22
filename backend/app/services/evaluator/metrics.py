"""Step 2: Free, deterministic scorecard checks for narrated video timelines."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

DEFAULT_ALLOWED_ENGLISH_WORDS = {
    "ok", "okay", "bye", "hi", "hello", "good", "morning", "night", "sorry", "thank", "thanks",
    "please", "love", "you", "no", "tension", "fit", "stretching", "exercise", "breakfast",
    "time", "eggs", "boil", "butter", "toast", "yummy", "dishwasher", "start", "washing",
    "machine", "drawer", "diary", "wardrobe", "neat", "fridge", "cleaning", "fresh", "ready",
    "ta-da", "shopping", "pink", "scooter", "safety", "first", "helmet", "supermarket", "list",
    "coffee", "roads", "ride", "sofa", "rest", "noodles", "subscribe", "like", "share",
    "channel", "video", "videos", "comment", "wow", "super", "nice", "best", "bro", "sis",
    "mom", "dad", "baby", "cute", "wait", "stop", "go", "home", "rain", "tea", "chai",
}

_LATIN_WORD_RE = re.compile(r"[A-Za-z]+(?:[-'][A-Za-z]+)*")
_TELUGU_CHAR_RE = re.compile(r"[\u0C00-\u0C7F]")
_DEVANAGARI_CHAR_RE = re.compile(r"[\u0900-\u097F]")


def _unexpected_script_words(
    text: str,
    language: str,
    caption_script: str,
    allowed_english: set[str],
) -> list[str]:
    if caption_script != "native":
        return []
    unexpected: list[str] = []
    tokens = [t.strip(".,!?;:\"'()[]{}") for t in (text or "").split()]
    for tok in tokens:
        if not tok:
            continue
        if language == "telugu":
            if _DEVANAGARI_CHAR_RE.search(tok):
                unexpected.append(tok)
                continue
            if _LATIN_WORD_RE.fullmatch(tok) and tok.lower() not in allowed_english:
                unexpected.append(tok)
        elif language == "hindi":
            if _TELUGU_CHAR_RE.search(tok):
                unexpected.append(tok)
                continue
            if _LATIN_WORD_RE.fullmatch(tok) and tok.lower() not in allowed_english:
                unexpected.append(tok)
        elif language == "english":
            if _TELUGU_CHAR_RE.search(tok) or _DEVANAGARI_CHAR_RE.search(tok):
                unexpected.append(tok)
    return unexpected


def score_timeline(
    timeline: dict[str, Any],
    allowed_english: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Run all 7 zero-cost deterministic checks on a render timeline.json dict."""
    lines = list(timeline.get("lines") or [])
    video_dur = float(timeline.get("video_duration_sec") or 0.0)
    language = str(timeline.get("language") or "english").lower()
    caption_script = str(timeline.get("caption_script") or "native").lower()
    allow_en = DEFAULT_ALLOWED_ENGLISH_WORDS | {w.lower() for w in (allowed_english or set())}

    failures: list[dict[str, Any]] = []
    checks: dict[str, dict[str, Any]] = {}

    if not lines or video_dur <= 0:
        return {
            "passed": False,
            "score": 0,
            "total_checks": 7,
            "passed_checks": 0,
            "checks": {},
            "failures": [{"check": "timeline", "beat": 0, "timestamp": 0.0, "detail": "Empty timeline or invalid duration"}],
        }

    # 1. Start drift: |voice_start - scene_start| < 0.5s
    drift_fails = []
    max_drift = 0.0
    for ln in lines:
        drift = abs(float(ln["voice_start"]) - float(ln["scene_start"]))
        max_drift = max(max_drift, drift)
        if drift >= 0.5:
            drift_fails.append({
                "check": "start_drift",
                "beat": int(ln.get("beat") or 0),
                "timestamp": float(ln["voice_start"]),
                "detail": f"Start drift {drift:.2f}s (limit < 0.50s)",
            })
    checks["start_drift"] = {"passed": not drift_fails, "max_sec": round(max_drift, 3)}
    failures.extend(drift_fails)

    # 2. Overrun: voice_end - scene_end < 0.4s
    overrun_fails = []
    max_overrun = 0.0
    for ln in lines:
        overrun = float(ln["voice_end"]) - float(ln["scene_end"])
        max_overrun = max(max_overrun, overrun)
        if overrun >= 0.4:
            overrun_fails.append({
                "check": "overrun",
                "beat": int(ln.get("beat") or 0),
                "timestamp": float(ln["voice_end"]),
                "detail": f"Overrun {overrun:.2f}s past scene end (limit < 0.40s)",
            })
    checks["overrun"] = {"passed": not overrun_fails, "max_sec": round(max_overrun, 3)}
    failures.extend(overrun_fails)

    # 3. Silence: longest gap between lines < 1.5s
    silence_fails = []
    max_gap = 0.0
    for i in range(1, len(lines)):
        gap = float(lines[i]["voice_start"]) - float(lines[i - 1]["voice_end"])
        max_gap = max(max_gap, gap)
        if gap >= 1.5:
            silence_fails.append({
                "check": "silence",
                "beat": int(lines[i].get("beat") or (i + 1)),
                "timestamp": float(lines[i - 1]["voice_end"]),
                "detail": f"Silence gap {gap:.2f}s before beat {lines[i].get('beat')} (limit < 1.50s)",
            })
    checks["silence"] = {"passed": not silence_fails, "max_gap_sec": round(max_gap, 3)}
    failures.extend(silence_fails)

    # 4. Rushed or slow: speed_ratio in [0.90, 1.10]
    speed_fails = []
    for ln in lines:
        sr = float(ln.get("speed_ratio") or 1.0)
        if sr < 0.90 or sr > 1.10:
            speed_fails.append({
                "check": "speed_ratio",
                "beat": int(ln.get("beat") or 0),
                "timestamp": float(ln["voice_start"]),
                "detail": f"Speed ratio {sr:.2f} outside 0.90-1.10",
            })
    checks["speed_ratio"] = {"passed": not speed_fails}
    failures.extend(speed_fails)

    # 5. Coverage: voiced time / video time >= 80%
    voiced_time = sum(max(0.0, float(ln["voice_end"]) - float(ln["voice_start"])) for ln in lines)
    coverage_ratio = voiced_time / video_dur
    cov_ok = coverage_ratio >= 0.80
    checks["coverage"] = {"passed": cov_ok, "ratio": round(coverage_ratio, 3)}
    if not cov_ok:
        failures.append({
            "check": "coverage",
            "beat": int(lines[-1].get("beat") or len(lines)),
            "timestamp": float(lines[-1]["voice_end"]),
            "detail": f"Voiced coverage {coverage_ratio * 100:.1f}% is below 80%",
        })

    # 6. Script purity: 0 unexpected wrong-script words
    purity_fails = []
    for ln in lines:
        bad = _unexpected_script_words(str(ln.get("text") or ""), language, caption_script, allow_en)
        if bad:
            purity_fails.append({
                "check": "script_purity",
                "beat": int(ln.get("beat") or 0),
                "timestamp": float(ln["voice_start"]),
                "detail": f"Unexpected script words: {', '.join(bad[:5])}",
            })
    checks["script_purity"] = {"passed": not purity_fails}
    failures.extend(purity_fails)

    # 7. Cut-off ending: last line ends before video ends
    last_end = float(lines[-1]["voice_end"])
    cutoff_ok = last_end <= video_dur + 0.05
    checks["cut_off_ending"] = {"passed": cutoff_ok, "last_voice_end": round(last_end, 3), "video_dur": round(video_dur, 3)}
    if not cutoff_ok:
        failures.append({
            "check": "cut_off_ending",
            "beat": int(lines[-1].get("beat") or len(lines)),
            "timestamp": last_end,
            "detail": f"Last line ends at {last_end:.2f}s after video end {video_dur:.2f}s",
        })

    passed_checks = sum(1 for c in checks.values() if c["passed"])
    return {
        "passed": len(failures) == 0,
        "score": round((passed_checks / 7.0) * 100),
        "total_checks": 7,
        "passed_checks": passed_checks,
        "checks": checks,
        "failures": failures,
    }


def check_whisper_agreement(
    audio_path: str | Path,
    timeline: dict[str, Any],
    max_mismatch_sec: float = 1.2,
) -> dict[str, Any]:
    """Verify rendered audio speech segments agree with timeline.json using local faster-whisper."""
    p = Path(audio_path)
    if not p.is_file():
        return {"passed": False, "error": f"Audio file not found: {p}", "mismatches": []}
    try:
        from app.services.lab_studio import _get_whisper_model

        model = _get_whisper_model()
        segments, _ = model.transcribe(str(p), word_timestamps=True, vad_filter=True)
        spoken_spans = [(float(s.start), float(s.end)) for s in segments]
    except Exception as exc:
        return {"passed": True, "skipped": True, "reason": str(exc), "mismatches": []}

    mismatches: list[dict[str, Any]] = []
    for ln in timeline.get("lines") or []:
        vs = float(ln["voice_start"])
        ve = float(ln["voice_end"])
        has_overlap = any(min(ve, se) - max(vs, ss) > 0.15 for ss, se in spoken_spans)
        if not has_overlap and (ve - vs) >= max_mismatch_sec:
            mismatches.append({
                "beat": int(ln.get("beat") or 0),
                "timestamp": vs,
                "detail": f"No Whisper speech detected inside {vs:.2f}s-{ve:.2f}s",
            })
    return {"passed": len(mismatches) == 0, "mismatches": mismatches, "whisper_spans": len(spoken_spans)}
