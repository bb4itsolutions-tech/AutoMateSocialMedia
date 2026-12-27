"""Choose a coherent edit, then combine compatible shots at musical and visual landmarks."""
from __future__ import annotations

from difflib import SequenceMatcher
from itertools import islice
import hashlib

from .auto_director import automatic_plan, _choose, _energy, _NAMES
from .edit_history import history, retention_bias, recipe
from .reference_lab import matching_references

FASHION, FILM, POP, CLEAN = "luxury_fashion","portrait_film","music_video","clean_cinematic"
COLORS = {"romantic":"rose", "emotional":"amber", "dramatic":"midnight", "playful":"coral",
          "energetic":"electric", "quiet":"natural"}


def _noise(a, key):
    # Tie breaker varies with footage, remains stable on retry.
    value = a.get("signature","") + str(key)
    return int.from_bytes(hashlib.blake2s(value.encode(),digest_size=2).digest(),"big")/65535


def _rotation(plan, rows):
    """Discourage recent repeats, including the same sequence under a different name."""
    r=recipe(plan)
    penalty=0.
    for n,old in enumerate(reversed(rows[-12:])):
        age=.76**n
        if old.get("style")==r["style"]:
            penalty+=.13*age
        if r["reference"] and r["reference"]==old.get("reference"):
            penalty+=.25*age
        seq=old.get("sequence",[])
        if seq and seq==r["sequence"]:
            penalty+=.28
        if seq and r["sequence"][:2]==seq[:2]:
            penalty+=.16*age
        if seq:
            similarity=SequenceMatcher(None,r["sequence"],seq,autojunk=False).ratio()
            penalty+=max(0.,similarity-.7)*.78*age
    return min(1.,penalty)


def _protect(a, t):
    return any(abs(t-m["at"]) <= .6 for m in a.get("observations", [])
               if m["intent"] in ("avoid", "hold") or m["framing"] == "uncertain")


def _anchors(a):
    """Find musical hits that coincide with movement, with room to ease in and out."""
    music = a["music"]
    length = a["duration"]
    cues = [(e["at"], e["action"]) for e in a["events"]]
    notes = a.get("observations", [])
    beats = music["onsets"] or [(t, .45) for t, action in cues if action in ("turn", "smile", "step")]
    candidates = []
    for t, strength in beats:
        if not .55 < t < length-.55 or any(abs(t-c) < .55 for c in a["cuts"]):
            continue
        near = [m for m in notes if abs(t-m["at"]) <= .32]
        actions = [act for at, act in cues if abs(at-t)<.2]
        action = next((x for x in actions if x in ("turn","step","smile","pose_change")), None)
        note = min(near, key=lambda m: abs(m["at"]-t), default={})
        energy = _energy(music, t)
        if music["onsets"] and energy < .13:
            continue
        if _protect(a, t):
            continue
        score = strength + energy*.35 + (.7 if action else .15 if actions else 0.)
        score += 1.1 if note else 0.
        score += .22 if any(abs(t-b)<.07 for b in music["beats"]) else 0.
        candidates.append((score, t, note, action))
    return sorted(candidates, key=lambda x: x[0], reverse=True)


def _choices(a, t, note, event):
    primary = a["activity"]["primary"]
    music = a["music"]
    samples = [s for s in a["samples"] if abs(s["t"]-t)<.55]
    faces = [s for s in samples if s["face"]]
    stable = bool(faces) and len(faces) >= .85*len(samples) and all(
        .23 < s["x"] < .77 and .13 < s["y"] < .66 and .17 < s["size"] < .48
        and s.get("blink", 0) < .55 for s in faces)
    if stable:
        stable = max(s["x"] for s in faces)-min(s["x"] for s in faces)<.18
    movement = note.get("action") or event or primary
    drive = next((s["drive"] for s in music["sections"] if s["at"]==int(t)), music["drive"])
    full = (primary in ("exercise","walk","dance","sit_or_stand")
            or movement in ("exercise","walk","dance","step","pose_change","sit_or_stand")
            or note.get("framing") in ("full","uncertain"))
    if full:
        if "exercise" in (primary, movement):
            options = ["action","contrast"] if drive>.45 else ["contrast"]
        elif "dance" in (primary, movement):
            options = ["rhythm","action","contrast"] if drive>.45 else ["light","contrast"]
        elif primary=="walk" or movement in ("walk","step"):
            options = ["stride","sweep","contrast"]
        else:
            options = ["light","contrast"]
    elif not stable:
        options = ["light","contrast"]
    elif movement in ("turn", "gesture"):
        options = ["sweep","detail","light"]
    elif music["mood"] in ("romantic","emotional","quiet"):
        options = ["light","detail","contrast"]
    else:
        options = ["detail","light","contrast"]
    request = {"light":"light", "follow":"detail", "accent":options[0] if full else "sweep"}.get(note.get("intent"))
    if request == "light":
        return ["light"]
    if request in options:
        return [request]
    return options


def _cut(a, anchors, variation):
    music = a["music"]
    primary = a["activity"]["primary"]
    weak = _choose(a)[0] == CLEAN and primary != "exercise"
    if primary=="exercise" and not a.get("observations"):
        # Exercise keeps the centre clear. Alternate between beats and clear motion.
        anchors = [x for x in anchors if x[0]>.5]
    length = a["duration"]
    gap = 2.15 if music["mood"] in ("energetic","playful") else 3.35
    limit = max(1, min(6, int(length/gap)))
    best = max((s for s in a["samples"] if s["face"] and s.get("smile",0)>.55),
               key=lambda s:s["smile"]-.04*s["motion"], default=None)
    marks = {0.: ("live", None), **{c:("live", None) for c in a["cuts"] if 0<c<length}}
    used = []
    if weak and length>=1 and not a.get("observations") and not a["cuts"]:
        marks[0.] = ("reveal", 0.)
        marks[min(.65,length*.4)] = ("live", None)
    elif not weak:
        selected = []
        for _, t, note, event in anchors:
            if len(selected)>=limit:
                break
            if any(abs(t-prev)<gap for prev,*_ in selected):
                continue
            # Return to the full source frame before a natural cut, a protected
            # expression or a model-identified artifact. Never freeze a pose.
            half = min(.64 if gap<3 else .87, t, length-t,
                       min((abs(t-c) for c in a["cuts"]), default=length))
            protected = [abs(t-m["at"])-.5 for m in a.get("observations",[]) if _protect(a,m["at"])]
            if best and best["size"]>.3:
                protected.append(abs(t-best["t"])-.3)
            half = min(half, min(protected, default=length))
            if half<.34:
                continue
            selected.append((t, half, note, event))
        for t, half, note, event in sorted(selected, key=lambda point: point[0]):
            choices = _choices(a,t,note,event)
            if used and len(choices)>1 and used[-1][1] in choices:
                choices.remove(used[-1][1])
            effect = choices[variation % len(choices)]
            marks[round(t-half,4)] = (effect,t)
            marks[round(t+half,4)] = ("live",None)
            used.append((t,effect))
    # A weak or crowded clip can remain unaltered. Avoid inventing a beat.
    plan = automatic_plan(a, CLEAN)
    spec = plan["motion_design"]
    scenes = []
    times = sorted(t for t in marks if t<length)+[length]
    for start,end in zip(times,times[1:]):
        effect,at = marks[start]
        family = {"action":CLEAN,"detail":FILM,"light":FILM,"sweep":FASHION,
                  "stride":FASHION,"rhythm":POP}.get(effect,CLEAN)
        cue = "source cut" if start in a["cuts"] else "opening" if start==0 else "movement" if at else "release"
        if at and music["onsets"]:
            cue = "song accent"
        scenes.append(dict(start=start,end=end,family=family,effect=effect,variant=0,name=_NAMES[effect],
                           cue=cue,peak=at,drive=music["drive"],energy=_energy(music,at or start)))
    families = [s["family"] for s in scenes if s["effect"]!="live"]
    main = (POP if primary=="dance" and used else families[0] if families else CLEAN)
    spec.update(style=main, scenes=scenes, marks=times, palette=COLORS.get(music["mood"],"natural"),
                natural=True)
    plan["beat_times"] = sorted(t for t,_ in used) if music["onsets"] else []
    plan["ig_technique"] = main
    plan["vibe"] = "hype" if music["mood"]=="energetic" else "cinematic"
    return plan


def direct(a, rows=None, use_references=True):
    rows = history() if rows is None else rows
    bias = retention_bias(rows,a)
    anchors = _anchors(a)
    options = []
    for variant in range(3):
        plan = _cut(a, anchors, variant)
        style = plan["ig_technique"]
        score = bias.get(style,0) - _rotation(plan,rows) + .08*_noise(a,variant) - .055*variant
        options.append((score,plan))
    # A new filename or still frame index is not evidence of a distinct pose.
    # Only consider a montage when there are actual source cuts or pose changes.
    primary = a["activity"]["primary"]
    poses = [s["turn"] for s in a["samples"] if "turn" in s]
    distinct = len(poses)>=6 and max(poses)-min(poses)>.85
    if (use_references and (distinct or len(a["cuts"])>=2) and primary in ("turn","gesture","seated")
            and not a.get("observations") and a["music"]["mood"] in ("energetic","playful","dramatic")
            and _choose(a)[0]!=CLEAN and not any(r.get("reference") for r in rows[-5:])):
        for match, ref in islice(matching_references(a),5):
            design = ref["motion_design"]
            if (match < .9 or design["style"]!="reference_montage" or
                    any(s["effect"] in ("orbit","gallery","iris") for s in design["scenes"])):
                continue
            options.append((match-.85 + bias.get(design["style"],0)-_rotation(ref,rows),ref))
    _,plan = max(options,key=lambda pair:pair[0])
    spec = plan["motion_design"]
    spec["source_quality"] = True
    spec["retention_used"] = bool(bias)
    if spec.get("reference_id"):
        reason = plan["ig_technique_reason"]
    else:
        effects = [s["name"]+" %.2fs"%s["peak"] for s in spec["scenes"] if s.get("peak") is not None]
        reason = ", ".join(effects) or "Keep original movement"
    review = a.get("review_status","Local")
    observed = list(dict.fromkeys(m["action"] for m in a.get("observations",[])))
    actions = ", ".join(observed) if observed else primary.replace("_"," ")
    plan["ig_technique_reason"] = f"{review} | {actions} | {a['music']['mood']} | {reason}"
    return plan
