"""Local pose, expression and soundtrack analysis. Persist only aggregate observations."""
from __future__ import annotations

import logging
from pathlib import Path
import math
import cv2
import numpy as np

MODELS = Path(__file__).resolve().parents[3] / "models"
log = logging.getLogger(__name__)


class Tracker:
    """Sample at about 4 Hz. Keep landmarks transient and return only motion measurements."""
    def __init__(self):
        self.pose = self.face = None
        try:
            import mediapipe as mp
            from mediapipe.tasks.python import BaseOptions, vision
            self.mp = mp
            self.pose = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(MODELS/"pose_landmarker_lite.task")),
                min_pose_detection_confidence=.45))
            self.face = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(MODELS/"face_landmarker.task")),
                output_face_blendshapes=True, min_face_detection_confidence=.45))
        except Exception as exc:
            log.warning("Incomplete landmark tracking, using available motion signals: %s", exc)

    def close(self):
        for model in (self.pose,self.face):
            if model:
                model.close()

    def _image(self, bgr):
        return self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB))

    def sample(self, frame, face):
        obs = {}
        if self.face and face:
            x,y,w,h = face["box"]
            margin = int(max(w,h)*.65)
            region = frame[max(0,y-margin):y+h+margin,max(0,x-margin):x+w+margin]
            if region.size:
                result = self.face.detect(self._image(region))
                if result.face_blendshapes:
                    values = {c.category_name:c.score for c in result.face_blendshapes[0]}
                    obs["smile"] = round((values["mouthSmileLeft"]+values["mouthSmileRight"])/2,3)
                    obs["blink"] = round((values["eyeBlinkLeft"]+values["eyeBlinkRight"])/2,3)
        if not self.pose:
            return obs
        result = self.pose.detect(self._image(frame))
        if not result.pose_landmarks:
            return obs
        pts = result.pose_landmarks[0]
        xy = np.array([(p.x*frame.shape[1]/frame.shape[0],p.y,p.z) for p in pts])
        def good(*ids):
            return all(pts[j].visibility>.55 and pts[j].presence>.45 for j in ids)
        def save(k,v):
            obs[k]=round(float(v),3)
        def angle(i,j,k):
            v,w = xy[i,:2]-xy[j,:2],xy[k,:2]-xy[j,:2]
            return math.degrees(math.acos(np.clip(v@w/max(1e-5,np.linalg.norm(v)*np.linalg.norm(w)),-1,1)))
        if good(11,12):
            shoulders = (xy[11]+xy[12])/2
            width = max(.035, np.linalg.norm(xy[11]-xy[12]))
            save("turn",(xy[11,2]-xy[12,2])/width)
            save("torso_y",shoulders[1])
            if good(15,16):
                save("arms",(xy[15,1]+xy[16,1]-2*shoulders[1])/width)
                save("sway",(xy[15,0]+xy[16,0]-2*shoulders[0])/width)
            if good(23,24):
                hips=(xy[23]+xy[24])/2
                save("lean", abs(hips[0]-shoulders[0])/max(.03,np.linalg.norm(hips[:2]-shoulders[:2])))
                save("hip",hips[1])
        for key, triples in (("elbow",[(11,13,15),(12,14,16)]),
                             ("knee",[(23,25,27),(24,26,28)]),
                             ("bend",[(11,23,25),(12,24,26)])):
            values = [angle(*ids) for ids in triples if good(*ids)]
            if values:
                save(key,np.mean(values))
        if good(25,26):
            save("step",xy[25,2]-xy[26,2])
        if good(27,28):
            save("stride",xy[27,1]-xy[28,1])
        return obs


def classify(samples):
    """Classify continuous action from joint trajectories, allowing an independent smile."""
    def series(k):
        return np.array([s[k] for s in samples if k in s],float)
    def span(k):
        v=series(k)
        return float(np.diff(np.percentile(v,[10,90]))[0]) if len(v)>=4 else 0.
    def mid(k,default=0):
        v=series(k)
        return float(np.median(v)) if len(v)>=4 else default
    def cycles(k, amplitude, center=None):
        v=series(k)
        if len(v)<6:
            return 0
        v=v-(np.median(v) if center is None else center)
        signs=np.sign(v[np.abs(v)>amplitude])
        return int(np.count_nonzero(np.diff(signs)))
    labels={}
    if mid("smile")>.46 or (series("smile")>.65).sum()>=2:
        labels["smile"]=.88
    if span("turn")>.77 and mid("motion")>.65:
        labels["turn"]=.79
    walking = cycles("step",.045,0)>=3 or cycles("stride",.024,0)>=3
    if walking and mid("motion")>.35:
        labels["walk"]=.82
    if mid("bend",180)<123 and mid("knee",180)<137 and span("hip")<.11 and not walking:
        labels["seated"]=.78
    if span("hip")>.14 and span("bend")>41 and not walking:
        labels["sit_or_stand"]=.81
    if not walking and (cycles("knee", 22) >= 4 and span("hip") > .11
            or cycles("elbow", 26) >= 4 and (mid("lean") > .45 or
                (span("torso_y") > .115 and cycles("torso_y", .055) >= 3))):
        labels["exercise"]=.86
    if (cycles("sway",.45)>=2 or cycles("arms",.62)>=3) and mid("motion")>1.25:
        labels["dance"]=.76
    primary=next((k for k in ("exercise","dance","sit_or_stand","walk","turn","seated","smile") if k in labels),
                 "gesture" if mid("motion")>1.2 else "portrait")
    return primary, labels


def activity(a):
    samples=a["samples"]
    primary,tags=classify(samples)
    moments=[]
    for key,action in (("smile","smile"),("turn","turn"),("hip","pose_change"),("stride","step")):
        previous=-2.
        valid=[s for s in samples if key in s]
        for x,y,z in zip(valid,valid[1:],valid[2:]):
            if z["t"]-x["t"]>.85 or y["t"]-previous<.65:
                continue
            if any(x["t"]<=cut<=z["t"] for cut in a["cuts"]):
                continue
            l,m,r=x[key],y[key],z[key]
            if key=="smile":
                peak=m>.55 and m>=l and m>r and y.get("blink",0)<.4
            else:
                peak=abs(m)>=abs(l) and abs(m)>abs(r) and abs(m)>{"turn":.5,"hip":.2,"stride":.022}[key]
                if key=="hip":
                    peak=peak and abs(l-r)>.025
            if peak:
                moments.append(dict(action=action,at=y["t"]))
                previous=y["t"]
    a["events"].extend(moments)
    a["events"].sort(key=lambda e:e["at"])
    return {"primary":primary,"tags":tags,"pose_samples":sum("turn" in s for s in samples),
            "expression_samples":sum("smile" in s for s in samples)}


def song_character(pcm, music):
    """Estimate musical feel from percussion, spectral balance, pulse and dynamic contrast."""
    if len(pcm)<2048 or not music["energy"]:
        return {"mood":"quiet","drive":0., "sections":[]}
    # Compute normalized spectral features at 20 Hz, then summarize 1 s phrases.
    windows=np.lib.stride_tricks.sliding_window_view(pcm,2048)[::800]
    freq=np.fft.rfftfreq(2048,1/16000)
    rows=[]
    for start in range(0,len(windows),200):
        spec=np.abs(np.fft.rfft(windows[start:start+200]*np.hanning(2048)))**1.4
        spec/=np.maximum(1e-8,spec.sum(1,keepdims=True))
        rows.append(np.column_stack((spec[:,freq<170].sum(1),spec[:,freq>2300].sum(1),
                                     spec@freq/4000,spec.max(1))))
    features=np.vstack(rows)
    levels=np.array(music["energy"])
    tempo=np.clip(((music.get("bpm") or 100)-75)/70,0,1)
    sections=[]
    for sec in range(math.ceil(len(levels)/4)):
        block=features[sec*20:(sec+1)*20]
        if not len(block):
            continue
        bass,treble,bright,tonal=block.mean(0)
        loud=float(levels[sec*4:(sec+1)*4].mean())
        hits=sum(min(1,p) for t,p in music["onsets"] if sec<=t<sec+1)
        drive=float(np.clip(.18*tempo+.30*min(1,hits/1.65)+.23*loud+.17*min(1,treble*9)+.12*min(1,bass*3),0,1))
        sections.append(dict(at=sec,energy=round(loud,3),drive=round(drive if loud>.09 else 0.,3)))
    bass,treble,bright,tonal=features.mean(0)
    drive=float(np.mean([s["drive"] for s in sections]))
    contrast=float(np.percentile(levels,90)-np.percentile(levels,10))
    if drive>.66 and music["confidence"]>.4:
        mood="energetic"
    elif contrast>.51 and (bass>.19 or drive>.48):
        mood="dramatic"
    elif (bright>.20 or treble>.067) and drive>.44 and tempo>.32:
        mood="playful"
    elif contrast>.36 or tonal>.19:
        mood="emotional"
    else:
        mood="romantic"
    return dict(mood=mood,drive=round(drive,3),contrast=round(contrast,3),sections=sections,
                bass=round(float(bass),3),brightness=round(float(bright),3))
