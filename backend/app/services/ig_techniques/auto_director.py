"""Choose a local edit for each shot using only this clip and its soundtrack."""
from __future__ import annotations

from statistics import median
import numpy as np


def dynamics(pcm: np.ndarray) -> list[float]:
    """Relative loudness and bass energy in 1/4 s windows at 16 kHz."""
    if not len(pcm) or np.max(np.abs(pcm)) < .0005:
        return []
    windows = np.pad(pcm, (0, -len(pcm) % 4000)).reshape(-1, 4000)
    rms = np.sqrt(np.mean(windows ** 2, axis=1))
    bass = np.sqrt(np.mean(windows.reshape(-1, 50, 80).mean(2) ** 2, axis=1))
    power = rms + .65 * bass
    ref = max(.0005, np.percentile(power, 95))
    return np.clip(power / ref, 0, 1).round(3).tolist()


def _energy(music, t):
    levels = music.get("energy", [])
    if not levels:
        return .5 if music["onsets"] else 0.
    index = int(t * 4)
    return max(levels[index:index+2], default=0.)


def _choose(a):
    music = a["music"]
    faces = [s for s in a["samples"] if s["face"]]
    size = median(s["size"] for s in faces) if faces else 0.
    speed = float(np.percentile([s["motion"] for s in a["samples"]], 75))
    density = sum(power >= .4 for _, power in music["onsets"]) / a["duration"]
    pulse = music["confidence"] >= .48 and len(music["beats"]) >= 4
    if (a["face_coverage"] < .55 or a.get("aspect", .56) > .8 or a["duration"] < 2.2
            or len(a["cuts"]) > a["duration"] * .75):
        return "clean_cinematic", "Limited portrait tracking, short duration or frequent cuts"
    if size >= .42:
        return "portrait_film", "Tight framing keeps the expression central"
    if size < .18 and len(set(a["photos"])) >= 3:
        return "luxury_fashion", "Wide framing shows the full outfit"
    if speed >= 2.7 and pulse and density >= .85:
        return "music_video", "Fast movement and a strong pulse"
    if speed < 2.6 and len(set(a["photos"])) >= 3 and music["onsets"]:
        return "luxury_fashion", "Gentle motion with spaced musical accents"
    return "portrait_film", "Irregular rhythm favors longer live shots"


def _boundaries(a, style):
    """Prefer actual transients. Keep natural cuts and leave room for a full action."""
    length, music = a["duration"], a["music"]
    gap = {"music_video": .44, "luxury_fashion": .85, "orbit_3d": 1.3,
           "portrait_film": 1.45, "clean_cinematic": 2.2}[style]
    gap *= {"romantic": 1.15, "emotional": 1.25, "playful": .92,
            "energetic": .88}.get(music.get("mood"), 1.)
    gap = max(gap, 4 / a["fps"])
    points = {0.: "opening", length: "end"}
    for cut in a["cuts"]:
        if 0 < cut < length:
            points[cut] = "source cut"
    candidates = []
    for t, strength in music["onsets"]:
        if not 0 < t < length:
            continue
        energy = _energy(music, t)
        if energy < .1:
            continue
        actions = {e["action"] for e in a["events"] if abs(e["at"] - t) < .15}
        event = bool(actions)
        downbeat = any(abs(b - t) < .065 for b in music["beats"])
        score = strength + .22 * event + .19 * downbeat + .35 * energy
        if actions.intersection({"smile", "turn", "step", "pose_change"}):
            score += .32
        sections = music.get("sections", [])
        if 0 < int(t) < len(sections):
            score += .4 * max(0., sections[int(t)]["drive"] - sections[int(t)-1]["drive"])
        candidates.append((score, t, "beat + movement" if event else "song accent"))
    if not candidates:
        candidates = [(1. if e["action"] == "face_reveal" else .5, e["at"], "movement")
                      for e in a["events"]]
        gap = max(gap, 2.)
    limit = max(1, round(length / (1.6 * gap)))
    if "activity" in a:
        # Resolve similar-strength hits across the whole song. Otherwise equal
        # beats cluster near the end and leave a long static opening.
        interval = length / (limit + 1)
        candidates = [(score + .13 * (1 - 2 * abs(t / interval - round(t / interval))), t, cue)
                      for score, t, cue in candidates]
    for score, t, cue in sorted(candidates, reverse=True):
        if limit <= 0:
            break
        if score < .38 or min(abs(t - mark) for mark in points) < gap:
            continue
        points[t] = cue
        limit -= 1
    return sorted(points), points


_NAMES = {
    "live": "Live shot", "reveal": "Color reveal", "cover": "Magazine cover",
    "layout": "Lookbook", "print": "Photo print", "burst": "Pop-art silhouette",
    "panels": "Color panels", "stripes": "Triple exposure", "zoom": "Selective color",
    "orbit": "Orbiting portraits", "gallery": "3D pullback", "negative": "Film strip",
    "frame": "Instant portrait", "iris": "Iris transition", "detail": "Beat push",
    "duotone": "Duotone reveal", "action": "Motion accent",
    "sweep": "Directional light", "light": "Portrait light",
    "stride": "Runway light", "rhythm": "Split color", "contrast": "Film contrast",
}


def automatic_plan(a: dict, style: str | None = None) -> dict:
    preferred, reason = _choose(a)
    style = style or preferred
    music = a["music"]
    marks, cues = _boundaries(a, style)
    scenes = []
    hits = []
    counts = {}
    for start, end in zip(marks, marks[1:]):
        group = [s for s in a["samples"] if start <= s["t"] < end]
        faces = [s for s in group if s["face"]]
        energy = _energy(music, start)
        pace = median(s["motion"] for s in group) if group else 0.
        safe = len(faces) >= .55 * max(1, len(group))
        center = safe and all(.23 < s["x"] < .77 and s["size"] < .37 for s in faces)
        short = end - start < .4
        opening = start == 0
        previous = scenes[-1]["effect"] if scenes else ""
        # Natural cuts, weak tracking or a musical rest warrant a clear view.
        if short or cues[start] == "source cut" or not safe or style == "clean_cinematic":
            effect = "reveal" if opening and not short else "live"
        elif opening:
            effect = {"luxury_fashion": "cover", "orbit_3d": "orbit",
                      "music_video": "burst", "portrait_film": "frame"}[style]
            if effect == "cover" and min(s["y"] for s in faces) < .22:
                effect = "layout"
        elif energy < .23 or end == a["duration"]:
            effect = "live"
        elif style == "music_video":
            if energy < .35:
                effect = "live" if previous == "zoom" else "zoom"
            elif center and counts.get("panels", 0) > counts.get("stripes", 0) and previous == "burst":
                effect = "stripes"
            elif pace > 3.6 and previous != "burst" and energy >= .5:
                effect = "burst"
            elif center and energy > .57 and previous != "panels":
                effect = "panels"
            elif center and pace < 3.5 and previous != "stripes":
                effect = "stripes"
            else:
                effect = "zoom" if previous != "zoom" else "live"
        elif style == "luxury_fashion":
            if pace > 2.2 or end-start > 2.1:
                effect = "zoom" if previous != "zoom" else "live"
            elif energy > .65 and previous != "print" and end-start < 1.65:
                effect = "print"
            elif min(s["y"] for s in faces) > .25 and "cover" not in counts:
                effect = "cover"
            else:
                effect = "layout" if previous != "layout" else "live"
        elif style == "orbit_3d":
            effect = "gallery" if energy > .55 and previous != "gallery" else "orbit"
            # The gallery scales the entire frame down. It can fit a closer
            # face than a narrow center panel between two duotone portraits.
            fits = all(.20 < s["x"] < .80 and s["size"] < .49 and s["y"] < .51 for s in faces)
            if not fits or previous == effect:
                effect = "iris" if previous != "iris" else "live"
        elif energy >= .58 and previous not in ("negative", "frame"):
            effect = "negative" if counts.get("negative", 0) <= counts.get("frame", 0) else "frame"
        else:
            effect = "detail" if previous != "detail" else "live"
        if (effect == "live" and previous == "live" and cues[start] != "source cut"
                and a.get("activity", {}).get("primary") != "exercise"):
            scenes[-1]["end"] = end
            continue
        variant = counts.get(effect, 0)
        counts[effect] = variant + 1
        if cues[start] in ("beat + movement", "song accent"):
            hits.append(start)
        scenes.append(dict(start=start, end=end, effect=effect, name=_NAMES[effect],
                           cue=cues[start], variant=variant, energy=round(energy, 2)))
    bpm = music["bpm"] if music["confidence"] >= .48 else None
    pulse = f"{bpm:g} BPM" if bpm else "no steady pulse"
    return {
        "vibe": "hype" if style == "music_video" else "cinematic",
        "duration": a["duration"], "ig_technique": style, "beat_times": hits,
        "ig_technique_reason": f"{reason} · {pulse} · {len(hits)} cuts on song accents",
        "motion_design": {"style": style, "analysis": a, "scenes": scenes,
                          "marks": [s["start"] for s in scenes] + [a["duration"]],
                          "title": "ROUGE" if a["red"] else "MUSE", "refrain": ""},
        "preserve_timeline": True, "suppress_hook_banner": True, "adds_duration_sec": 0,
        "color_grade": "none", "segments": [], "hook_text": "",
        "thumbnail_timestamp": a["photos"][-1] / a["fps"],
    }
