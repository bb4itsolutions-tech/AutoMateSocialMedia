"""Choose a few visual accents on the source song's timeline. Times are in seconds."""
from __future__ import annotations

import logging
import math
import shutil
import subprocess
from typing import Any

import numpy as np

from app.services.win_subprocess import no_window_kwargs

logger = logging.getLogger(__name__)


def detect_beats(pcm: np.ndarray) -> list[tuple[float, float]]:
    """16 kHz mono samples. Return measured onsets with a rhythm-weighted strength.

    A 10 ms hop localizes drum attacks. Favor repeated attacks at a common
    interval, without inventing beats through pauses or quiet introductions.
    """
    if len(pcm) < 5440 or np.max(np.abs(pcm)) < 0.0005:
        return []
    frames = np.lib.stride_tricks.sliding_window_view(pcm, 640)[::160]
    window = np.hanning(640).astype(np.float32)
    flux = []
    previous = np.zeros(321)
    for i in range(0, len(frames), 512):
        spectrum = np.log1p(np.abs(np.fft.rfft(frames[i:i + 512] * window)))
        rises = np.maximum(0, np.diff(spectrum, axis=0, prepend=previous[None, :]))
        previous = spectrum[-1]
        # Combine kick, midrange and percussion. Normalize each band separately.
        flux.append(np.stack([rises[:, 1:9].mean(1), rises[:, 9:80].mean(1),
                              rises[:, 80:280].mean(1)], axis=1))
    bands = np.concatenate(flux)
    bands /= np.maximum(np.percentile(bands, 99, axis=0), 0.01)
    signal = bands @ np.array([0.46, 0.22, 0.32])
    smooth = np.convolve(signal, [0.2, 0.6, 0.2], mode="same")
    baseline = np.convolve(smooth, np.ones(31) / 31, mode="same")
    strength = np.maximum(0, smooth - baseline * 1.25)
    if strength.max() < 0.06:
        return []
    strength /= strength.max()
    # Infer the prevailing pulse (roughly 70–180 BPM) by autocorrelation.
    lags = range(33, min(86, len(strength) // 3))
    lag = max(lags, key=lambda k: float(strength[k:] @ strength[:-k]), default=0)
    scores = strength.copy()
    if lag:
        nearby = np.lib.stride_tricks.sliding_window_view(np.pad(strength, 3), 7).max(axis=1)
        scores[lag:] *= 1 + nearby[:-lag]
        scores[:-lag] *= 1 + nearby[lag:]
    peaks = np.flatnonzero((strength > 0.09) & (strength >= np.roll(strength, 1))
                           & (strength > np.roll(strength, -1)))
    accepted = []
    available = np.ones(len(scores), dtype=bool)
    for i in peaks[np.argsort(-scores[peaks])]:
        if i < 4 or not available[i]:
            continue
        available[max(0, i - 22):i + 23] = False
        accepted.append((round((int(i) + 1) / 100, 3), float(scores[i])))
    return sorted(accepted)


def song_pcm(path: str) -> np.ndarray:
    """Decode the first audio track once, on the source clock."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return np.empty(0, dtype=np.float32)
    try:
        result = subprocess.run(
            [ffmpeg, "-v", "error", "-i", path, "-map", "0:a:0", "-vn",
             "-af", "aresample=16000:first_pts=0", "-ac", "1", "-f", "f32le", "-"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=40, **no_window_kwargs(),
        )
        if not result.returncode:
            return np.frombuffer(result.stdout, dtype="<f4")
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Unable to analyze song, using visual motion: %s", exc)
    return np.empty(0, dtype=np.float32)


def song_beats(path: str) -> list[tuple[float, float]]:
    return detect_beats(song_pcm(path))


def plan_accents(edl: dict[str, Any], analysis: dict[str, Any], duration: float,
                 beats: list[tuple[float, float]], moments: list | None = None) -> None:
    """Replace template zoom segments with smooth, shot-bounded musical cues."""
    edl["preserve_timeline"] = True
    edl["duration"] = duration
    framing = analysis.get("primary_framing")
    tight = framing == "closeup" or analysis.get("is_split_screen")
    minimal = edl["vibe"] == "minimal" or edl.get("minimal_edit") or edl.get("ig_technique") == "depth_lyrics_tunnel"
    energetic = not (tight or minimal) and (
        edl["vibe"] == "hype" or analysis.get("motion_pace") == "fast"
        or edl.get("video_style") == "high_energy_action"
    )
    # A director can highlight the exact moment a smile, step, turn or rep lands.
    anchors = []
    for moment in (moments or [])[:8]:
        if isinstance(moment, dict) and isinstance(moment.get("at"), (int, float)):
            if 0 < moment["at"] < duration:
                anchors.append((moment["at"], str(moment.get("action", ""))))
    if not anchors:
        anchors = [(t, "motion") for t in analysis.get("motion_peaks", [])]

    boundaries = [0.0, *analysis.get("scene_cuts", []), duration]
    freeze = next(iter(edl.get("freeze_inserts") or []), None)
    avoid = (freeze["at_sec"] - 0.5, freeze["at_sec"] + freeze["duration_sec"] + 0.5) if freeze else None
    candidates = []
    for t, power in beats:
        if t < 0.16 or t > duration - 0.24 or (avoid and avoid[0] <= t <= avoid[1]):
            continue
        left = max(b for b in boundaries if b <= t)
        right = min(b for b in boundaries if b > t)
        if min(t - left, right - t) < 0.14:
            continue
        distance, action = min(((abs(a - t), name) for a, name in anchors), default=(99, ""))
        score = power * (1 + 1.7 * max(0, 1 - distance / 0.42))
        candidates.append((score, t, left, right, action if distance < 0.35 else ""))

    accents = []
    spacing = 1.45 if energetic else (3.2 if minimal or tight else 2.35)
    limit = min(8, max(1, round(duration / (spacing + 0.85))))
    if candidates:
        strongest = max(x[0] for x in candidates)
        # Give the opening one clear accent when the song actually has one.
        # Compare the opening to raw musical strength, since a later visual
        # event can more than double an otherwise identical onset's score.
        threshold = 0.20 * max(power for _, power in beats)
        early = [x for x in candidates if 0.36 <= x[1] <= 1.35 and x[0] >= threshold]
        ordered = ([max(early)] if early else []) + sorted(candidates, reverse=True)
        for score, t, left, right, action in ordered:
            if len(accents) >= limit or (accents and score < strongest * 0.20):
                break
            if any(abs(t - s["peak"]) < spacing for s in accents):
                continue
            quick = energetic or action in {"rep", "step"}
            soft = tight or minimal or action in {"smile", "glance"}
            rise, release = (0.18, 0.42) if quick and not soft else (0.68, 0.95)
            if avoid:
                if t < avoid[0]:
                    right = min(right, avoid[0] + 0.5)
                else:
                    left = max(left, avoid[1] - 0.5)
            amount = (0.032 if soft else 0.066 if quick else 0.044) * (0.72 + 0.28 * score / strongest)
            accents.append({
                "effect": "beat_push" if quick and not soft else "beat_glide",
                "start": max(left, t - rise), "peak": t, "end": min(right, t + release),
                "intensity": round(amount, 4), "action": action,
                "light": not minimal and not energetic and (action in {"turn", "smile"} or not accents),
            })
    accents.sort(key=lambda s: s["peak"])
    # Let a colorful opening turn bloom into full color on an opening beat.
    if (accents and not minimal and not freeze and not analysis.get("is_split_screen")
            and analysis.get("opening_saturation", 0) > 70
            and 0.36 <= accents[0]["peak"] <= 1.35 and accents[0]["start"] < 0.7
            and not any(t < accents[0]["peak"] for t in boundaries[1:])):
        accents[0]["color_reveal"] = True
        accents[0]["start"] = 0.0
    edl["beat_times"] = [s["peak"] for s in accents]
    if not accents and not freeze and duration > 0.5:
        # No reliable pulse. A continuous gentle drift returns to neutral for replay.
        left, right = max(zip(boundaries, boundaries[1:]), key=lambda pair: pair[1] - pair[0])
        accents.append({"effect": "glide", "start": left, "peak": (left + right) / 2,
                        "end": right, "intensity": 0.015 if tight else 0.03})
    edl["segments"] = accents
    edl["hook_duration"] = min(1.6, duration * 0.24)
    if any(s.get("color_reveal") for s in accents) or tight or minimal:
        edl["suppress_hook_banner"] = True
    edl["cta_duration"] = min(1.5, duration * 0.14)


def accent_weight(segment: dict, time: float) -> float:
    """Raised cosine, with zero velocity at the attack, apex and release."""
    peak = segment["peak"]
    edge = segment["start"] if time < peak else segment["end"]
    phase = min(1.0, abs(time - peak) / max(1e-6, abs(edge - peak)))
    return 0.5 * (1 + math.cos(math.pi * phase))
