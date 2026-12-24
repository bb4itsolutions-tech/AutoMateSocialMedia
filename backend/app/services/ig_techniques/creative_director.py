"""Choose a coherent edit, then combine compatible shots at musical and visual landmarks."""
from __future__ import annotations

from difflib import SequenceMatcher
from itertools import islice
from statistics import median
import hashlib

from .auto_director import automatic_plan, _choose, _NAMES
from .edit_history import history, retention_bias, recipe
from .reference_lab import matching_references

FASHION, FILM, POP, ORBIT, CLEAN = "luxury_fashion","portrait_film","music_video","orbit_3d","clean_cinematic"
NAMES = {FASHION:"Lookbook",FILM:"Portrait",POP:"Pop art",ORBIT:"Gallery",CLEAN:"Live action"}
COLORS = {"romantic":"rose", "emotional":"amber", "dramatic":"midnight", "playful":"coral",
          "energetic":"electric", "quiet":"natural"}


def _noise(a, key):
    # Tie breaker varies with footage, remains stable on retry.
    value = a.get("signature","") + str(key)
    return int.from_bytes(hashlib.blake2s(value.encode(),digest_size=2).digest(),"big")/65535


def _scores(a):
    preferred,_ = _choose(a)
    primary=a["activity"]["primary"]
    mood=a["music"]["mood"]
    if preferred==CLEAN or primary=="exercise":
        return {CLEAN:1.}
    size=median(s["size"] for s in a["samples"] if s["face"])
    if size>=.42:
        return {FILM:1.}
    scores={FILM:.41,FASHION:.46}
    if size<.36 and len(set(a["photos"]))>=4:
        scores[ORBIT]=.48
    if size<.35 and a["music"]["confidence"] >= .48 and len(a["music"]["beats"])>=4 and mood not in ("quiet","emotional"):
        scores[POP]=.41
    def boost(style,amount):
        if style in scores:
            scores[style]+=amount
    boost(preferred,.27)
    for style in {
        "walk":[FASHION,ORBIT],"turn":[ORBIT,FASHION],"smile":[FILM],
        "dance":[POP],"seated":[FILM,FASHION],"sit_or_stand":[FILM],
    }.get(primary,[]):
        boost(style,.20)
    for style in {"energetic":[POP],"dramatic":[ORBIT],"playful":[POP,ORBIT],
                  "quiet":[FILM],"romantic":[FASHION,FILM],"emotional":[FILM]}.get(mood,[]):
        boost(style,.21)
    return scores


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


def _replace(s, family, effect):
    s.update(family=family,effect=effect,name=_NAMES[effect])


def _mix(plan, a, variation):
    spec=plan["motion_design"]
    main=spec["style"]
    shots=spec["scenes"]
    music=a["music"]
    activity=a["activity"]["primary"]
    mood=music["mood"]
    spec["palette"]=COLORS.get(mood,"natural")
    target = max(1,min(3,len(shots)//3))
    alternatives=[]
    smiles = [s for s in a["samples"] if s["face"] and s.get("smile", 0) > .55 and s.get("blink", 0) < .4]
    best = max(smiles, key=lambda s: s["smile"] - .04 * s.get("motion", 0), default=None)
    for i,s in enumerate(shots):
        s["family"]=main
        start,end=s["start"],s["end"]
        if s["cue"]=="source cut" or end-start<.42:
            continue
        window=[x for x in a["samples"] if start<=x["t"]<end]
        tracked=[x for x in window if x["face"]]
        section=music["sections"][int(start)] if int(start)<len(music["sections"]) else {}
        drive=section.get("drive",music["drive"])
        s["drive"]=drive
        if main==CLEAN:
            if i==0 and variation and mood!="quiet":
                _replace(s,CLEAN,"duotone")
            elif activity=="exercise" and i:
                _replace(s,CLEAN,"action" if drive>.45 else "live")
            continue
        if not window or len(tracked)<.72*len(window):
            if s["effect"] not in ("live","reveal"):
                _replace(s,main,"live")
            continue
        near=[e["action"] for e in a["events"] if start-.05<=e["at"]<end]
        big=max(x["size"] for x in tracked)
        centered=all(.23<x["x"]<.77 for x in tracked)
        if i==len(shots)-1 and len(shots)>1:
            _replace(s,main,"live")
            continue
        if (best and start<=best["t"]<end and big>.3) or (activity=="sit_or_stand" and "pose_change" in near):
            _replace(s,main,"detail" if big<.56 else "live")
            continue
        if activity in ("sit_or_stand","dance","walk") and s["effect"] in ("print","negative","stripes","panels"):
            _replace(s,main,"live")
        if s["effect"]=="cover" and min(x["y"] for x in tracked)<.23:
            _replace(s,FASHION,"layout")
        if s["effect"]=="negative" and big>.4:
            _replace(s,main,"live")
        if i==0 and variation:
            opener=("reveal" if variation==1 else "detail")
            if main==FASHION and variation==2:
                opener="layout"
            if main==POP and variation==2 and big<.29 and centered and activity not in ("walk","dance"):
                opener="stripes"
            _replace(s,main,opener)
        if activity in ("walk","dance") and s["effect"] in ("zoom","cover","layout","orbit"):
            _replace(s,CLEAN,"action" if drive>.45 else "live")
        if s["effect"] in ("orbit","burst","gallery") and (not centered or big>=.38):
            _replace(s,main,"live")
        if i==0 or s["energy"]<.22 or activity=="sit_or_stand":
            continue
        options=[]
        if big<.32 and centered and end-start>=.85 and main!=ORBIT and mood not in ("quiet","emotional") and drive>.49:
            options.append((ORBIT,"gallery" if "turn" in near else "iris"))
        if main!=POP and centered and big<.29 and mood in ("playful","energetic") and drive>.57:
            options.append((POP,"burst"))
        if main!=FASHION and big<.36 and end-start>.83 and mood in ("romantic","emotional","dramatic") and activity not in ("dance","walk"):
            options.append((FASHION,"layout"))
        if main!=FILM and activity not in ("walk","dance") and end-start>.92 and mood!="energetic":
            options.append((FILM,"frame"))
        if main!=CLEAN and drive>.6 and activity in ("walk","dance","turn"):
            options.append((CLEAN,"action"))
        if main==FILM and big>.36 and end-start>.8 and mood!="quiet":
            options.append((CLEAN,"duotone"))
        if options:
            value=drive+.35*("turn" in near)+.2*("step" in near)+.21*_noise(a,(i,variation))
            alternatives.append((value,i,options))
    used=[]
    secondary=None
    for _,i,options in sorted(alternatives,reverse=True):
        if len(used)>=target or any(abs(i-j)<2 for j in used):
            continue
        matches=[p for p in options if secondary in (None,p[0])]
        if matches:
            secondary,effect=matches[variation%len(matches)]
            _replace(shots[i],secondary,effect)
            used.append(i)
    counts={}
    compact=[]
    for s in shots:
        effect=s["effect"]
        if compact and compact[-1]["effect"]==effect and s["cue"]!="source cut":
            if effect in ("live","detail","action"):
                compact[-1]["end"]=s["end"]
                continue
            if effect not in ("print","burst"):
                _replace(s,main,"live")
                effect="live"
        s["variant"]=counts.get(effect,0)
        counts[effect]=s["variant"]+1
        compact.append(s)
    spec["scenes"]=compact
    spec["marks"]=[s["start"] for s in compact]+[a["duration"]]
    plan["beat_times"]=[s["start"] for s in compact if s["cue"] in ("beat + movement","song accent")]
    return plan


def direct(a, rows=None, use_references=True):
    rows=history() if rows is None else rows
    scores=_scores(a)
    bias=retention_bias(rows,a)
    options=[]
    for style,fit in scores.items():
        for variation in range(3 if style!=CLEAN else 2):
            plan=_mix(automatic_plan(a,style),a,variation)
            score=fit+bias.get(style,0)-_rotation(plan,rows)+.09*_noise(a,(style,variation))
            scenes = plan["motion_design"]["scenes"]
            if style!=CLEAN and a["duration"]>4 and all(s["effect"] in ("live","detail") for s in scenes):
                score-=.65
            options.append((score-(.07 if variation else 0),plan))
    if use_references and CLEAN not in scores and a["activity"]["primary"] not in ("dance","sit_or_stand"):
        for match,ref in islice(matching_references(a), 5):
            spec=ref["motion_design"]
            spec["palette"]=COLORS.get(a["music"]["mood"],"natural")
            value=max(scores.values())+.14+(match-.86)+bias.get(spec["style"],0)-_rotation(ref,rows)
            options.append((value,ref))
    _,plan=max(options,key=lambda v:v[0])
    spec=plan["motion_design"]
    primary=a["activity"]["primary"].replace("_"," ")
    mood=a["music"]["mood"]
    if spec.get("reference_id"):
        description=plan["ig_technique_reason"]
    else:
        families=list(dict.fromkeys(s["family"] for s in spec["scenes"]))
        description=" + ".join(NAMES[f] for f in families)
    plan["ig_technique_reason"]=f"{primary.capitalize()} · {mood} · {description}"
    spec["retention_used"]=bool(bias)
    return plan
