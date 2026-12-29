"""Local portrait analysis and musical timing for the three motion-design treatments."""
from __future__ import annotations

import math
import cv2
import hashlib
import numpy as np

from app.services.beat_sync import detect_beats, song_pcm
from .auto_director import automatic_plan, dynamics
from .performance_scan import Tracker, activity, song_character


STYLES = {
    "luxury_fashion": "Luxury Fashion",
    "orbit_3d": "3D Gallery",
    "music_video": "Music Video",
}
PREVIEW_STYLES = {
    "edit_engine": "Smart Director",
    "smart_engine": "Smart Director",
    "kinetic_text": "Kinetic Typography",
    "auto_director": "Auto Director",
    **STYLES,
}


def rhythm(beats: list[tuple[float, float]], duration: float) -> dict:
    """Estimate a beat and its phase from repeated attacks, including missed hits."""
    if len(beats) < 4:
        return {"beats": [t for t, _ in beats], "bpm": None, "confidence": 0.0}
    t, weights = np.array(beats).T
    weights = np.sqrt(weights)
    # Fit both beats and eighth notes. Use alternation to pick the downbeat phase.
    rates = np.arange(72, 161, 0.25)
    phases = 2 * math.pi * rates[:, None] / 60 * t
    fundamental = np.exp(1j * phases)
    half = (fundamental ** 2) @ weights
    score = (np.abs(fundamental @ weights) * 0.42 + np.abs(half)) / sum(weights)
    idx = int(score.argmax())
    confidence = round(min(1., float(score[idx])), 3)
    if confidence < 0.35:
        return {"beats": t.tolist(), "bpm": None, "confidence": confidence}
    period = 60 / float(rates[idx])
    phase = np.angle(half[idx]) / (4 * math.pi) * period
    if np.cos(2 * math.pi * (t - phase) / period) @ weights < 0:
        phase += period / 2
    grid = []
    for mark in np.arange(phase % period, duration, period):
        closest = int(np.argmin(abs(t - mark)))
        if abs(t[closest] - mark) < 0.067:
            mark = t[closest]
        elif np.min(abs(t - mark)) > period:
            continue  # Never extrapolate into a silent passage.
        grid.append(round(float(mark), 3))
    return {"beats": grid, "bpm": float(rates[idx]), "confidence": confidence}


def _inspect(path: str) -> dict:
    from nudenet import NudeDetector

    faces = NudeDetector()
    tracker = Tracker()
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    stride = max(1, round(fps / 8))
    samples, cuts, colors = [], [], []
    prev = None
    index = 0
    try:
        while cap.grab():
            i = index
            index += 1
            if i % stride:
                continue
            ok, image = cap.retrieve()
            if not ok:
                continue
            h = 512
            w = max(8, round(h * image.shape[1] / image.shape[0]))
            image = cv2.resize(image, (w, h), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            tiny = cv2.resize(gray, (90, 160))
            motion, direction = 0.0, 0.0
            if prev is not None:
                flow = cv2.calcOpticalFlowFarneback(prev, tiny, None, 0.5, 3, 15, 3, 5, 1.1, 0)
                # Subtract camera drift at the edges before measuring a gesture.
                flow -= np.median(np.vstack((flow[:, :6], flow[:, -6:])), axis=(0, 1))
                motion = float(np.percentile(np.linalg.norm(flow, axis=2), 80))
                direction = float(np.mean(flow[30:120, 20:70, 0]))
                if np.mean(cv2.absdiff(tiny, prev)) > 48:
                    t_cut = round(i / fps, 3)
                    if not cuts or (t_cut - cuts[-1]) >= 0.35:
                        cuts.append(t_cut)
            prev = tiny
            detections = [d for d in faces.detect(image) if d["class"].startswith("FACE") and d["score"] > 0.48]
            target = max(detections, key=lambda d: d["score"] * d["box"][2], default=None)
            if target:
                x, y, fw, fh = target["box"]
                cx, cy = (x + fw / 2) / w, (y + fh / 2) / h
                crop = gray[y:y + fh, x:x + fw]
                cloth = image[y + int(fh * 1.7):y + int(fh * 3.2), x:x + fw]
                if cloth.size:
                    colors.append(np.median(cloth, axis=(0, 1)))
            else:
                cx, cy, fw, crop = 0.5, 0.30, w * 0.23, gray
            detail = float(cv2.Laplacian(crop, cv2.CV_32F).var()) if crop.size else 0
            samples.append(dict(frame=i, t=round(i / fps, 4), face=bool(target), x=round(cx, 4),
                                y=round(cy, 4), size=round(fw / w, 4), detail=round(detail, 2),
                                motion=round(motion, 2), dx=round(direction, 2)))
            if i % (stride*2) == 0:
                samples[-1].update(tracker.sample(image,target))
    finally:
        cap.release()
        tracker.close()
    if not samples:
        raise ValueError("No readable frames for motion design")
    duration = index / fps
    tracked = [s for s in samples if s["face"]]
    # Useful for matching a reveal to a turn, or a cut to a direction reversal.
    events = []
    for a, b, c in zip(samples, samples[1:], samples[2:]):
        if not a["face"] and b["face"] and c["face"]:
            events.append({"action": "face_reveal", "at": b["t"]})
        elif a["dx"] * c["dx"] < -2 and b["motion"] > 1:
            events.append({"action": "direction_change", "at": b["t"]})
        elif a["motion"] < b["motion"] >= c["motion"] and b["motion"] > 2:
            events.append({"action": "gesture", "at": b["t"]})
    # Pick sharp, separated stills across the take and avoid capturing transitions.
    photos = []
    for center in (0.12, 0.32, 0.49, 0.68, 0.88):
        def rank(s):
            return (math.log1p(s["detail"]) - 0.15 * s["motion"]
                    - 13 * abs(s["t"] / duration - center)
                    - 5 * s.get("blink",0) + .55 * s.get("smile",0)
                    - 3 * any(abs(s["t"] - cut) < 0.18 for cut in cuts))
        photos.append(max(tracked or samples, key=rank)["frame"])
    b, g, r = np.median(colors, axis=0) if colors else (0, 0, 0)
    return dict(duration=duration, fps=fps, samples=samples, events=events, cuts=cuts, aspect=w/h,
                photos=photos, red=bool(r > 1.45 * max(g, b) and r > 75),
                face_coverage=round(len(tracked) / len(samples), 3))


def analyze_motion(path: str) -> dict:
    analysis = _inspect(path)
    pcm = song_pcm(path)
    beats = detect_beats(pcm)
    music = rhythm(beats, analysis["duration"])
    music["energy"] = dynamics(pcm)
    music["onsets"] = [[t, round(p, 3)] for t, p in beats]
    analysis["music"] = music
    analysis["activity"] = activity(analysis)
    music.update(song_character(pcm,music))
    fingerprint = [(s["x"], s["y"], s["detail"], s["motion"]) for s in analysis["samples"][::3]]
    analysis["signature"] = hashlib.blake2s(repr((fingerprint, music["onsets"])).encode(), digest_size=8).hexdigest()
    return analysis


def design_plan(analysis: dict, style: str, refrain: str = "") -> dict:
    """Use different shot lengths per style. Snap cuts to strong attacks near visual events."""
    if style == "auto_director":
        if "activity" in analysis:
            from .creative_director import direct
            return direct(analysis, use_references=False)
        return automatic_plan(analysis)
    if style not in STYLES:
        raise ValueError(f"Unknown motion design: {style}")
    music = analysis["music"]
    duration = analysis["duration"]
    # Nominal phrase landmarks in an eight-second measure. Scale to the
    # source length, then snap to the detected attacks and visual gestures.
    targets = {
        "luxury_fashion": [1.30, 2.75, 4.04, 4.68, 5.32, 5.96, 6.60],
        "orbit_3d": [2.11, 4.04, 6.28, 7.55],
        "music_video": [0.49, 0.81, 1.30, 2.11, 2.75, 3.42, 4.04, 4.68, 5.32, 5.96, 6.60, 7.26],
    }[style]
    accents = []
    for f in targets:
        target = f * duration / 8
        window = min(0.23, duration * 0.018)
        options = [(t, strength) for t, strength in music["onsets"] if abs(t - target) <= window]
        options += [(t, 0.12) for t in music["beats"] if abs(t - target) <= window]
        def quality(candidate):
            t, strength = candidate
            gesture = any(abs(e["at"] - t) < 0.13 for e in analysis["events"])
            return strength + 0.20 * gesture - abs(t - target) / window * 0.4
        t = max(options, key=quality)[0] if options else target
        accents.append(round(t, 4))
    title = "ROUGE" if analysis["red"] else "MUSE"
    return {
        "vibe": "cinematic" if style != "music_video" else "hype",
        "duration": duration, "ig_technique": style, "beat_times": accents,
        "motion_design": {"style": style, "analysis": analysis, "marks": [0, *accents, duration],
                          "title": title, "refrain": refrain.strip().upper()[:10]},
        "ig_technique_reason": f"{STYLES[style]} · {len(accents)} transitions · original song and duration",
        "preserve_timeline": True, "suppress_hook_banner": True, "adds_duration_sec": 0,
        "color_grade": "none", "segments": [], "hook_text": title if style == "luxury_fashion" else "",
        "thumbnail_timestamp": analysis["photos"][-1] / analysis["fps"],
    }
