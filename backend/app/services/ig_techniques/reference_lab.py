"""Local reference measurements. Stored profiles contain timing and framing, never frames or music."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from statistics import median
from uuid import uuid4

import cv2
import numpy as np

from app.config import settings
from app.services.beat_sync import song_beats
from .learned_motion import MotionLearner, valid_curve

EFFECTS = {
    "rise": "Rising cutout", "slide": "Side entrance", "drop": "Falling cutout",
    "grow": "Scale entrance", "wipe": "White-line wipe", "tilt": "Tilted angle",
    "punch": "Detail push", "wide": "Wide reset", "pan": "Whip reveal",
    "curve": "Learned motion", "mask": "Learned wipe",
}
CUTOUTS = {"rise", "slide", "drop", "grow"}
MATCH_THRESHOLD = .80


def folder():
    return Path(settings.VIDEOS_DIR).resolve().parent / "ig_references"


def profiles(active_only=False):
    result = []
    for file in sorted(folder().glob("*.json")):
        try:
            profile = json.loads(file.read_text(encoding="utf8"))
            if (profile["version"] in (1,2) and (profile["active"] or not active_only)
                    and profile["id"] == file.stem and profile["events"]
                    and all(e["effect"] in EFFECTS and valid_curve(e) for e in profile["events"])):
                result.append(profile)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return result


def save_profile(profile):
    root = folder()
    root.mkdir(exist_ok=True, parents=True)
    target = root / (profile["id"] + ".json")
    temp = root / (uuid4().hex + ".tmp")
    temp.write_text(json.dumps(profile, indent=2), encoding="utf8")
    temp.replace(target)
    return profile


def _groups(rows, gap):
    groups = []
    for row in rows:
        if not groups or row[0]-groups[-1][-1][0] > gap:
            groups.append([])
        groups[-1].append(row)
    return groups


def analyze_reference(path: str, name: str, *, visual_only=False) -> dict:
    from nudenet import NudeDetector
    from .motion_plan import rhythm

    with open(path, "rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            digest.update(chunk)
    key = digest.hexdigest()[:20]
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS)
    total = cap.get(cv2.CAP_PROP_FRAME_COUNT)
    if not cap.isOpened() or not 1 <= fps <= 120 or not 1 <= total/fps <= 120:
        cap.release()
        raise ValueError("Use a readable 1–120 second reference clip.")
    faces = NudeDetector()
    learner = MotionLearner()
    stride = max(1, round(fps/12))
    tracks, changes, lines, rolls, doubles = [], [], [], [], []
    previous = None
    i = 0
    try:
        while True:
            ok, raw = cap.read()
            if not ok:
                break
            t = i / fps
            i += 1
            if t >= 120:
                raise ValueError("Reference exceeds 120 seconds.")
            b = cv2.resize(raw, (288, 512), interpolation=cv2.INTER_AREA)
            g = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
            if previous is not None:
                diff = cv2.absdiff(previous, g).mean()
                if diff > 32:
                    changes.append((t, float(diff)))
            previous = g
            bright = np.flatnonzero((g > 220).mean(0) > .8)
            if 2 < len(bright) < 26 and np.ptp(bright) < 28:
                lines.append((t, float(bright.mean()/288)))
            if (i-1) % stride:
                continue
            learner.sample(t, b)
            edges = cv2.HoughLinesP(cv2.Canny(g, 80, 180), 1, np.pi/180, 58,
                                     minLineLength=108, maxLineGap=10)
            if edges is not None:
                angles = [math.degrees(math.atan((x1-x0)/(y1-y0))) for x0,y0,x1,y1 in edges.reshape(-1,4)
                          if abs(int(y1-y0)) > 104 and abs(x1-x0) < .5*abs(y1-y0)]
                if len(angles) >= 2 and 6 < abs(median(angles)) < 26:
                    rolls.append((t, float(median(angles))))
            boxes = []
            for p in faces.detect(b):
                if p["score"] > .34 and p["class"].startswith("FACE"):
                    x,y,w,h = p["box"]
                    boxes.append(((x+w/2)/288, (y+h/2)/512, w/288))
            tracks.append((t, boxes))
            if len(boxes) == 2:
                doubles.append((t, boxes))
    finally:
        cap.release()
    duration = i / fps
    cues = []
    def add(at, effect, span, confidence, direction=1):
        cues.append(dict(at=round(at, 3), effect=effect, name=EFFECTS[effect],
                         span=round(span, 3), confidence=confidence, direction=direction))

    for group in _groups(lines, .12):
        start, end = group[0], group[-1]
        if len(group) >= 3 and abs(end[1]-start[1]) > .38:
            add(end[0], "wipe", end[0]-start[0]+1/fps, .96, 1 if end[1]>start[1] else -1)
    for group in _groups(doubles, .18):
        if len(group) < 3 or group[-1][0]-group[0][0] > 1.2:
            continue
        # Track the incoming face against the steadier one, allowing detector order to flip.
        first, last = group[0][1], group[-1][1]
        dist = lambda p,q: math.dist(p[:2],q[:2]) + abs(p[2]-q[2])
        a,b = min(((j,k) for j in (0,1) for k in (0,1)), key=lambda pair:dist(first[pair[0]],last[pair[1]]))
        x,y,w = first[1-a]
        X,Y,W = last[1-b]
        if Y-y < -.16:
            effect = "rise"
        elif abs(X-x) > .14:
            effect = "slide"
        elif W > 1.24*w:
            effect = "grow"
        else:
            continue
        add(group[-1][0]+stride/fps, effect, group[-1][0]-group[0][0]+stride/fps,
            .87, 1 if x>X else -1)
    for j in range(2, len(tracks)-3):
        at, boxes = tracks[j]
        if len(boxes) != 1 or boxes[0][1] > .085 or tracks[j-1][1]:
            continue
        following = tracks[j+3][1]
        if len(following)==1 and following[0][1] > boxes[0][1]+.065:
            add(at+.38, "drop", .52, .77)
    for group in _groups(rolls, .22):
        if group[-1][0]-group[0][0] >= .35:
            add(group[0][0], "tilt", group[-1][0]-group[0][0], .8, 1 if group[0][1]>0 else -1)
    for group in _groups(changes, .18):
        t = max(group, key=lambda p:p[1])[0]
        if len(group)>=4 and group[-1][0]-group[0][0] >= .16:
            add(group[0][0], "pan", group[-1][0]-group[0][0], .69)
            continue
        if any(abs(c["at"]-t)<.36 for c in cues):
            continue
        def width(lo, hi):
            return [boxes[0][2] for ts,boxes in tracks if lo <= ts < hi and len(boxes)==1]
        before, after = width(t-.38,t), width(t,t+.36)
        if before and after:
            ratio = median(after) / max(.01, median(before))
            if ratio > 1.24 or ratio < .8:
                add(t, "punch" if ratio>1 else "wide", .32, .83)
            elif max(s for _,s in group) > 39:
                add(t, "wide", .24, .63)
    sizes = [boxes[0][2] for _,boxes in tracks if len(boxes)==1]
    learned = [e for e in learner.extract() if valid_curve(e)
               and not any(c["effect"] in CUTOUTS and abs(c["at"]-e["at"])<.24 for c in cues)]
    # Prefer measured trajectories over a generic pan/zoom or hard cut at the same point.
    for event in learned:
        beginning = event["at"]-event["span"]
        cues = [c for c in cues if c["effect"] in CUTOUTS or
                not beginning-.12 <= c["at"] <= event["at"]+.12]
    cues.extend(learned)
    if not cues or not sizes:
        raise ValueError("No reliable portrait transition found. Try a clear portrait with a distinct change in motion or framing.")
    music = rhythm([] if visual_only else song_beats(path), duration)
    for cue in cues:
        cue["offset"] = round(min((abs(t-cue["at"]) for t in music["beats"]), default=duration),3)
    return dict(version=2, id=key, name=Path(name).stem[:72], duration=round(duration,3),
                learned_count=len(learned), visual_only=visual_only,
                bpm=music["bpm"], face_size=round(median(sizes),3), active=False,
                events=sorted(cues, key=lambda e:e["at"]))


def match_score(a, profile):
    """Reject unreliable, crowded or already fast-cut shots before scoring similarity."""
    s = [p for p in a["samples"] if p["face"]]
    d = a["duration"]
    if (not s or d<4 or a["face_coverage"]<.75 or a.get("aspect", .56)>.72
            or len(a["cuts"]) > d*.32 or len(a["music"]["onsets"]) < 4):
        return 0.
    size = median(p["size"] for p in s)
    if size > .38 or size > 1.85*profile["face_size"]:
        return 0.
    bpm = a["music"]["bpm"]
    speed = median(p["motion"] for p in s)
    # A photo montage can have almost zero flow between distinct source poses.
    poses = len(_groups([(t,) for t in a["cuts"]], .35))
    if speed < .45 and poses < 2:
        return 0.
    tempo = min(bpm,profile["bpm"])/max(bpm,profile["bpm"]) if profile["bpm"] and bpm else .4
    scale = min(size,profile["face_size"])/max(.01,size,profile["face_size"])
    visual = .47*scale + .15*min(max(speed/2,poses/3),1) + .15*a["face_coverage"]
    if profile.get("visual_only"):
        return round(visual/.77,3)
    return round(visual + .23*tempo,3)


def adapted_plan(a, profile, score):
    """Map the reference's order and spacing to actual onsets and poses in this source."""
    length = a["duration"]
    hits = a["music"]["onsets"]
    scenes = [{"start":0., "effect":"wide", "name":"Opening shot", "cue":"opening", "span":0., "direction":1}]
    for ref in profile["events"]:
        target = ref["at"] / profile["duration"] * length
        effect = ref["effect"]
        if target < .25 and effect == "pan":
            scenes[0].update(effect=effect, name=ref["name"], span=.32)
            continue
        if effect == "tilt" and abs(target-scenes[-1]["start"])<.4 and scenes[-1]["effect"] in CUTOUTS:
            scenes[-1]["tilt"] = ref["direction"]
            scenes[-1]["name"] += " + tilt"
            continue
        measured = effect in ("curve","mask")
        span = min(1.35 if measured else .53,max(.22,ref["span"]*math.sqrt(length/profile["duration"])))
        spacing = max(.82 if effect in CUTOUTS else .62, span+.08)
        window = min(.62, max(.28, length*.05))
        if measured:
            target = min(length-.42, max(spacing+.05, target))
            window = max(window,.52)
        near = [(t,p) for t,p in hits if abs(t-target)<window and scenes[-1]["start"]+spacing<t<length-.36
                and not any(abs(t-cut)<.48 for cut in a["cuts"])]
        if not near:
            continue
        def rank(pair):
            t,p = pair
            gesture = any(abs(e["at"]-t)<.16 for e in a["events"])
            return min(p,1)*.36 + .22*gesture - abs(t-target)/window
        at = max(near, key=rank)[0]
        pose = min(a["samples"],key=lambda p:abs(p["t"]-at))
        if effect in CUTOUTS and (not pose["face"] or pose["size"]>.34 or not .2<pose["x"]<.8):
            effect = "wipe"
        if effect == scenes[-1]["effect"] and effect in ("wide","punch","tilt"):
            continue
        scenes.append(dict(start=at, effect=effect, name=ref["name"] if measured else EFFECTS[effect], cue="reference + song",
                           direction=ref["direction"], span=span,
                           reference_at=ref["at"]))
        if measured:
            param = "keys" if effect == "curve" else "arrival"
            scenes[-1][param] = ref[param]
    if len(scenes)<3 and not any(s["effect"] in ("curve","mask") for s in scenes):
        return None
    marks = [s["start"] for s in scenes]+[length]
    for scene,end in zip(scenes,marks[1:]):
        scene["end"] = end
    basis = "visual match" if profile.get("visual_only") else "framing and rhythm match"
    if scenes[0]["effect"] == "wide" and all(s["effect"] == "curve" for s in scenes[1:]):
        # A single newly learned accent should not replace the entire destination edit.
        from .auto_director import automatic_plan
        base = automatic_plan(a)
        design = base["motion_design"]
        design.update(reference_id=profile["id"], curves=scenes[1:])
        base["beat_times"] = sorted(set(base["beat_times"] + marks[1:-1]))
        base["ig_technique_reason"] = f'{profile["name"]} · {score:.0%} {basis} · ' + ", ".join(
            f'{s["name"]} at {s["start"]:.2f}s' for s in scenes[1:4])
        for accent in scenes[1:]:
            shot = next(s for s in design["scenes"] if s["start"]<=accent["start"]<s["end"])
            shot["name"] += f' + {accent["name"]}'
            shot["accent_at"] = accent["start"]
        return base
    return dict(ig_technique="reference_montage", vibe="cinematic", duration=length,
                beat_times=marks[1:-1], preserve_timeline=True, suppress_hook_banner=True,
                adds_duration_sec=0, color_grade="none", segments=[], hook_text="",
                thumbnail_timestamp=a["photos"][-1]/a["fps"],
                ig_technique_reason=f'{profile["name"]} · {len(scenes)-1} song accents · {score:.0%} {basis}',
                motion_design=dict(style="reference_montage", reference_id=profile["id"], analysis=a,
                                   scenes=scenes, marks=marks, title="", refrain=""))


def matching_references(a):
    candidates = [(match_score(a, p), p) for p in profiles(active_only=True)]
    for score, profile in sorted(candidates, key=lambda pair: -pair[0]):
        if score < MATCH_THRESHOLD:
            break
        plan = adapted_plan(a, profile, score)
        if plan:
            yield score, plan


def select_reference(a):
    return next((plan for _, plan in matching_references(a)), None)
