"""Fit short, bounded transition curves from pixels. Profiles contain numbers only."""
from __future__ import annotations

import math
import cv2
import numpy as np

GRID = (20, 12)
CHANNELS = ("zoom", "roll", "pan", "lift", "exposure", "saturation")
LIMITS = np.array([.24, 6., .07, .05, .15, .82])


def valid_curve(event):
    """Check persisted measurements again before using them in the renderer."""
    try:
        if event["effect"] not in ("curve", "mask"):
            return True
        if not (0 < event["span"] <= 1.6 and 0 <= event["at"] <= 120.1):
            return False
        if event["effect"] == "mask":
            grid = np.asarray(event["arrival"], dtype=float)
            return grid.shape == GRID and bool(np.all((0 <= grid) & (grid <= 1)))
        keys = np.asarray(event["keys"], dtype=float)
        return (keys.ndim == 2 and keys.shape[1] == len(CHANNELS)
                and 4 <= len(keys) <= 32 and bool(np.all(np.abs(keys) <= LIMITS+.0001)))
    except (ValueError, TypeError, KeyError, OverflowError):
        return False


def _measure(first, last):
    """Estimate whole-frame movement, rejecting tracked points confined to the subject."""
    pts = cv2.goodFeaturesToTrack(first, 100, .015, 6)
    if pts is None or len(pts)<14:
        return None
    dst, ok, err = cv2.calcOpticalFlowPyrLK(first, last, pts, None, winSize=(17,17), maxLevel=2)
    good = (ok.ravel()>0) & (err.ravel()<24)
    if good.sum()<12:
        return None
    src = pts.reshape(-1,2)[good]
    target = dst.reshape(-1,2)[good]
    # Fit a similarity transform with a second pass over inliers. Deterministic on all builds.
    def fit(a,b):
        x,y = a.mean(0), b.mean(0)
        ac,bc = a-x, b-y
        den = max(1.,float((ac*ac).sum()))
        k = float((ac*bc).sum())/den
        l = float((ac[:,0]*bc[:,1]-ac[:,1]*bc[:,0]).sum())/den
        mat = np.array([[k,-l],[l,k]])
        return mat, y-mat@x
    # Median displacement removes large outliers before fitting.
    shifts = target-src
    initial = np.linalg.norm(shifts-np.median(shifts,axis=0),axis=1)<12
    if initial.sum()<10:
        return None
    mat, off = fit(src[initial],target[initial])
    inlier = np.linalg.norm(src@mat.T+off-target,axis=1)<1.7
    extent = np.array(first.shape[::-1])
    if (inlier.sum()<10 or inlier.mean()<.60
            or np.min(np.ptp(src[inlier],axis=0)/extent)<.46):
        return None
    mat,off = fit(src[inlier],target[inlier])
    scale = math.hypot(*mat[0])
    roll = math.degrees(math.atan2(mat[0,1],mat[0,0]))
    dx,dy = (mat@(extent/2)+off-extent/2)/extent
    if not .84<scale<1.18 or abs(roll)>8 or max(abs(dx),abs(dy))>.16:
        return None
    return (math.log(scale),roll,dx,dy)


def _arrival(frames):
    """Learn the order in which regions change shots, including irregular and curved wipes."""
    a = np.asarray(frames, dtype=np.float32)
    delta = np.linalg.norm(a[-1]-a[0],axis=2)
    reliable = delta>41
    if reliable.mean()<.52:
        return None
    path = a[1:-1]
    d0 = np.linalg.norm(path-a[0],axis=3)
    d1 = np.linalg.norm(path-a[-1],axis=3)
    mix = d1<d0
    stable = (np.minimum(d1,d0) < .29*delta+7)[:,reliable].mean()
    if stable<.78 or np.any(np.diff(mix.astype(int),axis=0)<0,axis=0)[reliable].mean()>.09:
        return None
    # A hard cut or a global crossfade has no spatial progression.
    progression = mix[:,reliable].mean(1)
    if ((progression>.07)&(progression<.93)).sum()<2 or np.max(np.diff(np.r_[0,progression,1]))>.58:
        return None
    times = 1-(mix.sum(0)+.5)/(len(a)-1)
    # Fill uncertain cells using confident neighbors, then remove isolated outliers.
    for _ in range(6):
        weights = cv2.blur(reliable.astype(np.float32),(3,3))
        local = cv2.blur(times*reliable,(3,3))/np.maximum(weights,.0001)
        times = np.where(reliable,times,local)
        reliable |= weights>0
    times = cv2.medianBlur(times.astype(np.float32),3)
    if times.std()<.13:
        return None
    return np.clip(times.astype(float),0,1).round(3).tolist(),round(float(stable),3)


class MotionLearner:
    def __init__(self):
        self.frames = []
        self.steps = []
        self.prev = None

    def sample(self, t, bgr):
        small = cv2.resize(bgr, (144,256), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)
        grid = cv2.resize(small,GRID[::-1],interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small,cv2.COLOR_BGR2HSV)
        light, sat = float(gray.mean()/255), float(hsv[:,:,1].mean()/255)
        if self.prev is not None:
            old, old_light, old_sat = self.prev
            movement = _measure(old,gray)
            if movement is None:
                # Strong color changes can disrupt feature tracking. Allow them only
                # when the edges still align spatially.
                similarity = cv2.matchTemplate(old,gray,cv2.TM_CCOEFF_NORMED)[0,0]
                if similarity>.92 and gray.std()>10:
                    movement = (0.,)*4
            self.steps.append(None if movement is None else (*movement,light-old_light,sat-old_sat))
        self.prev = gray, light, sat
        self.frames.append((t,grid))

    def extract(self):
        if len(self.steps)<3:
            return []
        result = []
        times = np.array([t for t,_ in self.frames])
        grids = np.array([f for _,f in self.frames])
        changes = np.abs(np.diff(grids.astype(float),axis=0)).mean(axis=(1,2,3))
        # Evaluate windows around bursts of spatial change, scoring longer masks first.
        candidates = []
        for start in range(len(changes)-3):
            if changes[start]<1.9:
                continue
            for end in range(start+4,min(start+16,len(times))):
                if times[end]-times[start]>1.1 or changes[end-1]<1.9:
                    continue
                if np.mean(changes[start:end])<5 or np.min(changes[start+1:end-1])<1.0:
                    continue
                mask = _arrival(grids[start:end+1])
                if mask:
                    candidates.append((mask[1]+.022*(end-start),start,end,mask))
        occupied = set()
        for _,start,end,(arrival,confidence) in sorted(candidates,reverse=True):
            if occupied.intersection(range(start,end)):
                continue
            occupied.update(range(start,end))
            result.append(dict(at=round(float(times[end]),3), effect="mask", name="Learned wipe",
                               span=round(float(times[end]-times[start]),3), direction=1,
                               arrival=arrival,confidence=confidence))
        # Accumulate transforms into a motion path. Retain non-linear timing and reversals.
        start = 0
        while start<len(self.steps):
            end = start
            while end<len(self.steps) and end-start<22 and times[end+1]-times[start]<=1.45:
                step = self.steps[end]
                if end in occupied or step is None or np.max(np.abs(step)/LIMITS)<.048:
                    break
                end += 1
            if end-start>=3:
                keys = np.vstack([np.zeros(6),np.cumsum(self.steps[start:end],axis=0)])
                extent = np.ptp(keys,axis=0)
                channels = extent >= [.083,2.6,.075,.062,.11,.115]
                if channels.any():
                    keys[:,~channels] = 0
                    keys *= np.minimum(1,LIMITS/np.maximum(np.abs(keys).max(0),.0001))
                    names = [label for label,used in zip(CHANNELS,channels) if used]
                    result.append(dict(at=round(float(times[end]),3),effect="curve",
                                       name=" + ".join(names).capitalize(),direction=1,
                                       span=round(float(times[end]-times[start]),3),
                                       keys=keys.round(4).tolist(),confidence=.82))
            start = max(start+1,end)
        return sorted(result,key=lambda e:e["at"])


def apply_curve(frame, keys, progress, focus, weight=1.):
    """Interpolate the measured path. Constrain the crop to the destination image."""
    position = float(np.clip(progress,0,1))*(len(keys)-1)
    left = min(int(position),len(keys)-2)
    a,b = np.asarray(keys[left:left+2])
    zoom,angle,x,y,light,sat = (a+(b-a)*(position-left))*weight
    zoom -= weight*min(0,min(row[0] for row in keys))
    h,w = frame.shape[:2]
    out = frame
    if max(abs(zoom),abs(angle),abs(x),abs(y))>.0001:
        # Rotate around center and offset the crop towards the subject.
        r = math.radians(angle)
        cover = math.cos(r)+abs(math.sin(r))*max(w/h,h/w)
        scale = cover*math.exp(max(0,zoom))
        scale = min(1.55,max(scale,cover+2.4*max(abs(x),abs(y))))
        m = cv2.getRotationMatrix2D((w/2,h/2),float(angle),float(scale))
        shift = np.array([x,y]) + (.5-np.array(focus))*(scale-cover)*.35
        shift = np.clip(shift,-(scale-cover)*.4,(scale-cover)*.4)
        m[:,2] += shift*[w,h]
        out = cv2.warpAffine(frame,m,(w,h),borderMode=cv2.BORDER_REFLECT_101)
    if abs(sat)>.001:
        mono = cv2.cvtColor(cv2.cvtColor(out,cv2.COLOR_BGR2GRAY),cv2.COLOR_GRAY2BGR)
        out = cv2.addWeighted(out,1+sat,mono,-sat,0)
    if abs(light)>.001:
        out = cv2.addWeighted(out,1.,out,0.,float(light)*176)
    return out
