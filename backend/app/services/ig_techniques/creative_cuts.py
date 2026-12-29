"""Three preview-only cuts. The live performance and original audio share one clock."""
from __future__ import annotations

import math
from bisect import bisect_right

import cv2
import numpy as np

from .motion_canvas import clamp, crop, ease, matte, mix, out, paste, solid, star, text

CUTS = {"cinema": "Silver Screen", "cover": "Cover Story", "pulse": "Beat Print"}
PAPER = (224, 237, 248)
INK = (24, 16, 21)
RED = (45, 17, 172)


def creative_plan(a, variant):
    """Fit the sections to the song's attacks, favoring motion and the musical peak."""
    music, length = a["music"], a["duration"]
    events = [e["at"] for e in a["events"] if e["action"] in
              ("gesture", "turn", "pose_change", "face_reveal", "step", "smile")]
    notes = a.get("observations", [])
    events.extend(m["at"] for m in notes if m["intent"] in ("follow", "accent"))
    avoid = [m["at"] for m in notes if m["intent"] == "avoid"]
    beats = {round(t, 4): .23 for t in music["beats"]}
    beats.update({round(t, 4): strength for t, strength in music["onsets"]})
    if not beats:
        beats = {t: .2 for t in events}
    hits = sorted(beats)

    def pick(target, half, peak=False):
        options = [t for t in hits if abs(t-target) < half and 0 < t < length and
                   not any(abs(t-x) < .18 for x in avoid)]
        def score(t):
            motion = any(abs(t-x) < .16 for x in events)
            return beats[t] + .15*motion - abs(t-target)/half*(.25 if peak else .73)
        return max(options, key=score, default=target)

    peak = pick(length*.51, length*.135, True)
    first = pick(peak*.50, peak*.18)
    late = peak + (length-peak)*.63
    smiles = [m["at"] for m in notes if m["action"] == "smile" and
              .47 < (m["at"]-peak)/(length-peak) < .79]
    if smiles:
        late = min(smiles, key=lambda x: abs(x-late))
    end = pick(late, min(.34, (length-peak)*.105))
    portrait = a["face_coverage"] >= .48 and a["activity"]["primary"] not in (
        "exercise", "dance", "walk", "sit_or_stand")
    if variant == "cinema":
        sections = [(0., "silver", "Selective color" if a["red"] else "Silver tones"),
                    (first, "split", "Three-panel portrait"),
                    (peak, "bloom", "Color reveal"),
                    (end, "hero", "Close-up" if portrait else "Wide finish")]
    elif variant == "cover":
        # Bring the wider contact sheet in on the pickup and open the cover
        # portrait just ahead of the chorus, leaving space for the final smile.
        first = pick(.36*peak,.115*peak)
        peak = pick(.83*peak,.12*peak)
        end = pick(.75*length,.048*length)
        sections = [(0., "cover", "Cover reveal"), (first, "spread", "Moving contact sheet"),
                    (peak, "poster", "Paper cutout"), (end, "frame", "Final portrait")]
    else:
        sections = [(0., "print", "Ink silhouette"),
                    (pick(first*.45, first*.19), "push", "Beat zoom"),
                    (first, "bands", "Three panels"),
                    (pick((peak+first)*.5, (peak-first)*.235), "push", "Punch in"),
                    (peak, "burst", "Color burst"),
                    (pick((peak+end)*.5, (end-peak)*.2), "echo", "Offset prints"),
                    (end, "hero", "Clean finish")]
    scenes = []
    marks = [s[0] for s in sections]+[length]
    for i, (start, effect, name) in enumerate(sections):
        stop = marks[i+1]
        at = min(stop-1/a["fps"], start+min(.42, (stop-start)*.46))
        scenes.append(dict(start=start, end=stop, name=name, effect=effect, peak=max(start, at),
                           cue="song accent" if start in beats else "movement"))
    return dict(duration=length, preserve_timeline=True, color_grade="none", beat_times=hits,
                motion_design=dict(style=variant, analysis=a, source_quality=True,
                                   portrait=portrait, marks=marks, scenes=scenes, title="", refrain=""))


def mono(image):
    return cv2.cvtColor(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)


def curve(points):
    return np.array([np.interp(np.arange(256), [0, 48, 128, 208, 255], channel)
                     for channel in points], np.uint8).T.copy().reshape(256, 1, 3)


FILM = curve([[18, 49, 121, 201, 242], [12, 43, 124, 207, 249], [10, 42, 135, 223, 255]])
SILVER = curve([[15, 42, 127, 214, 247], [14, 39, 126, 216, 249], [12, 36, 126, 219, 254]])
PUNCH = curve([[14, 40, 128, 222, 255], [5, 33, 127, 219, 249], [12, 38, 136, 224, 255]])


class CreativeCut:
    def __init__(self, w, h, spec, pictures, track):
        self.w, self.h, self.spec = w, h, spec
        self.track, self.pictures = track, pictures
        self.a = spec["analysis"]
        self.look, self.marks = spec["style"], spec["marks"]
        self.music = self.a["music"]
        self.peaks = self.music["onsets"] or [(t, .65) for t in self.music["beats"]]
        self.faces = [track(i/self.a["fps"]) for i in self.a["photos"]]
        self.red = self.a["red"]
        self.word = "ROUGE" if self.red else "MUSE"
        self.cool = self.music["mood"] in ("quiet", "emotional", "romantic")
        self.accent = RED if self.red else (113, 63, 52) if self.cool else (95, 32, 143)
        self.zoom = 1. if spec["portrait"] else .12
        if w <= 768:
            self.zoom = min(self.zoom, .18)
        if any(s.get("size", 0) > .4 for s in self.a["samples"]):
            self.zoom *= .32
        self.x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
        self.y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
        self.paper = solid(w, h, PAPER)
        self.ink = solid(w, h, INK)
        self.color = solid(w, h, self.accent)
        self.focus = (.5, .33)
        if self.look == "pulse":
            self.palettes = [(64, 195, 255), (197, 214, 44), (151, 119, 255)]
            if self.cool:
                self.palettes = [(175, 200, 255), (227, 196, 124), (219, 173, 252)]
            self.screens = []
            for j, tone in enumerate(self.palettes):
                canvas = solid(w, h, tone)
                for n in range(25):
                    angle = 2*math.pi*n/25 + .31*j
                    pts = [(w*.48, h*.38)] + [(w*(.48+2*math.cos(theta)), h*(.38+2*math.sin(theta)))
                                             for theta in (angle, angle+.083)]
                    cv2.fillConvexPoly(canvas, np.int32(pts), tuple(round(c*.84) for c in tone), cv2.LINE_AA)
                grid = max(6, w//69)
                yy, xx = np.ogrid[:h, :w]
                dots = ((xx % grid-grid/2)**2+(yy % grid-grid/2)**2) < (grid*.18)**2
                canvas[dots] = canvas[dots]*.78
                self.screens.append(canvas)

    def render(self, frame, t, segmenter):
        idx = min(len(self.marks)-2, bisect_right(self.marks,t)-1)
        start, stop = self.marks[idx:idx+2]
        effect = self.spec["scenes"][idx]["effect"]
        u = clamp((t-start)/(stop-start))
        beat = max((math.exp(-((t-b)/.118)**2)*(.3+.7*s) for b,s in self.peaks
                    if abs(t-b)<.33), default=0.)
        self.focus = self.track(t)
        self.t = t
        if self.look == "cinema":
            return self.cinema(frame, effect, u, beat)
        if self.look == "cover":
            return self.editorial(frame, effect, u, beat, segmenter)
        return self.pulse(frame, effect, u, beat, segmenter)

    def shot(self, image, amount):
        z = self.zoom*amount
        if z < .001:
            return image
        # One subpixel resample, with no reflected or invented image edges.
        tx = max(-z, min(0., .5-(1+z)*self.focus[0]))
        ty = max(-z, min(0., .32-(1+z)*self.focus[1]))
        mat = np.float32([[1+z,0,self.w*tx],[0,1+z,self.h*ty]])
        return cv2.warpAffine(image, mat, (self.w,self.h), flags=cv2.INTER_LANCZOS4,
                              borderMode=cv2.BORDER_REPLICATE)

    def selective(self, frame):
        silver = cv2.LUT(mono(frame), SILVER)
        if not self.red:
            return silver
        hsv = cv2.cvtColor(frame,cv2.COLOR_BGR2HSV)
        hue, sat, _ = cv2.split(hsv)
        weight = np.clip((sat.astype(np.float32)-110)/51,0,1)
        weight *= np.clip((10-np.minimum(hue,180-hue).astype(np.float32))/6,0,1)
        return mix(silver,cv2.LUT(frame,PUNCH),cv2.GaussianBlur(weight,(7,7),1.3))

    def cinema(self, frame, effect, u, beat):
        w,h = self.w,self.h
        if effect == "silver":
            image = self.shot(self.selective(frame),.06+.27*ease(u)+beat*.055)
        elif effect == "split":
            # One live middle band with different moments above and below.
            image = self.ink.copy()
            a,b,g = int(.285*h),int(.715*h),max(2,h//360)
            for j, y, height in [(0,0,a-g),(4,b+g,h-b-g)]:
                image[y:y+height] = cv2.LUT(mono(crop(self.pictures[j],w,height,1+.09*(u if j else 1-u),
                                                    self.faces[j],(.5,.49))), SILVER)
            image[a:b] = crop(self.selective(frame),w,b-a,1+.09*beat,self.focus,(.50,.41))
        else:
            # Compress green foliage into cooler shadows, retain warm skin and fabric.
            tinted = cv2.LUT(frame, FILM)
            green = cv2.subtract(frame[:,:,1],frame[:,:,2])
            weight = cv2.LUT(green,np.clip(np.arange(256)*7,0,172).astype(np.uint8))
            bg = cv2.LUT(mono(tinted),curve([[23,65,141,215,249],[19,63,142,219,251],[6,26,101,194,244]]))
            image = mix(tinted,bg,weight.astype(np.float32)/255.)
            image = self.shot(image, (.33*(1-out(u))+.07 if effect=="bloom" else .28+.14*ease(u))+.035*beat)
        # Soft amber light leak sweeps across the cut, never a white flash.
        delta = self.t-self.marks[2]
        if -.32 < delta < .33:
            line = self.x+.2*(self.y-.5) - (.55+2.75*delta)
            flare = np.exp(-(line/.28)**2)*.63 + np.exp(-(line/.076)**2)*.32
            glow = np.uint8(np.clip(flare*255,0,255))
            image = cv2.add(image,cv2.merge((glow//6,glow//2,glow)))
        return image

    def editorial(self, frame, effect, u, beat, segmenter):
        w,h = self.w,self.h
        toned = cv2.LUT(frame, FILM)
        if effect in ("cover","frame"):
            page = self.paper.copy()
            if effect=="cover":
                # Fit the entire masthead above the hairline.
                text(page,self.word,"book",self.accent,.5,.103,.92,.126)
                text(page,"M O T I O N    S T U D Y","sans",INK,.23,.19,.36)
                text(page,"N O .   0 1","sans",INK,.86,.19,.18)
                x,y,r,b = round(w*.04),round(h*.215),round(w*.96),round(h*.976)
                page[y:b,x:r] = crop(toned,r-x,b-y,1+.13*ease(u)*self.zoom,
                                     self.focus,(.5,.29))
                if u < .22:
                    # A print develops from left to right.
                    phase = out(u/.22)
                    page[y:b,x:r] = mix(mono(page[y:b,x:r]),page[y:b,x:r],
                                       np.clip((phase*1.4-self.x[:,x:r]-.19*self.y[y:b])*6,0,1))
            else:
                page = self.color.copy()
                x,y,r,b = round(w*.06),round(h*.04),round(w*.94),round(h*.848)
                page[y:b,x:r] = crop(toned,r-x,b-y,1+(.24+.13*ease(u))*self.zoom,self.focus,(.5,.32))
                text(page,self.word,"book",PAPER,.50,.918,.59,.082)
                star(page,.117,.918,.031,PAPER)
                star(page,.883,.918,.031,PAPER)
            return page
        if effect=="spread":
            page = self.paper.copy()
            x,r,y,b = round(w*.04),round(w*.96),round(h*.065),round(h*.625)
            page[y:b,x:r] = crop(toned,r-x,b-y,1+.13*u*self.zoom,self.focus,(.5,.37))
            text(page,"P O R T R A I T S","sans",INK,.19,.034,.29)
            text(page,"02","italic",self.accent,.913,.032,.072)
            # Three individual prints slide up on successive attacks.
            y,b = round(h*.637),round(h*.942)
            for k,j in enumerate((0,2,4)):
                left=round((.04+k*.31)*w)
                tw=round(.30*w)
                photo = crop(self.pictures[j],tw,b-y,1.12,self.faces[j],(.5,.36))
                if k != 1:
                    photo = cv2.LUT(mono(photo),SILVER)
                start = self.marks[1]
                accents = [v for v,_ in self.peaks if start+.1<v<self.marks[2]-.25]
                enter = [start]+accents
                dy = int((b-y)*(1-out((self.t-enter[min(k,len(enter)-1)])/.22)))
                if dy:
                    page[y:b,left:left+tw] = cv2.addWeighted(mono(photo),.23,page[y:b,left:left+tw],.77,0)
                if dy < b-y:
                    page[y+dy:b,left:left+tw]=photo[:b-y-dy]
            cv2.line(page,(x,round(.969*h)),(r,round(.969*h)),self.accent,max(1,w//330))
            return page
        alpha = self.mask(frame,segmenter)
        if alpha is None:
            return self.shot(toned,.16*ease(u))
        page = self.paper.copy()
        for j in range(4):
            text(page,self.word,"book",self.accent,.5+(-1)**j*(.09-.18*ease(u)),.15+.224*j,1.22,.19,
                 outline=.003 if j%2 else 0)
        rim=cv2.dilate(alpha,np.ones((max(3,w//50),)*2,np.uint8))
        page = mix(page,self.paper,rim)
        return mix(page,toned,alpha)

    def mask(self,frame,segmenter):
        # Segment a proxy but retain the actual full-resolution pixels for the subject.
        small = cv2.resize(frame,(432,768),interpolation=cv2.INTER_AREA)
        mask = segmenter.mask(small)
        if not .055 < np.mean(mask)/255 < .953:
            return None
        alpha = matte(small,mask,self.red)
        if self.red:
            # Keep flowing fabric connected all the way out to the screen edge.
            color = cv2.cvtColor(small,cv2.COLOR_BGR2HSV)
            red = ((color[:,:,0] < 9) | (color[:,:,0] > 166)) & (color[:,:,1] > 115)
            alpha = np.maximum(alpha,cv2.GaussianBlur(red.astype(np.float32),(5,5),1))
        return cv2.resize(alpha,(self.w,self.h))

    def pulse(self, frame, effect, u, beat, segmenter):
        w,h = self.w,self.h
        clean = cv2.LUT(frame,PUNCH)
        if effect in ("push","hero"):
            return self.shot(clean, (.06+.19*out(1-u) if effect=="push" else .30*ease(u))+.11*beat)
        hits = [at for at,p in self.peaks if p>=.32 and at<=self.t]
        n = len(hits)
        if effect=="bands":
            page = self.ink.copy()
            for j in range(3):
                y = round(j*h/3)
                b = round((j+1)*h/3) - (max(2,w//165) if j!=2 else 0)
                z = 1+(.06+.24*(1+math.sin(u*3.14+j*1.7))+.15*beat)*self.zoom
                strip = crop(clean,w,b-y,z,self.focus,(.5,.48))
                if j != n%3:
                    duo = np.linspace(INK,self.palettes[(j+n)%3],256).astype(np.uint8).reshape(256,1,3)
                    strip = cv2.LUT(mono(strip),duo)
                page[y:b]=strip
            return page
        alpha = self.mask(frame,segmenter)
        if alpha is None:
            return self.shot(clean,.12+.12*beat)
        if effect == "echo":
            page = cv2.addWeighted(mono(frame),.44,self.ink,.8,0)
        else:
            page = self.screens[n%3].copy()
        for j,direction in enumerate((-1,1)):
            dx = int(w*direction*(.14+.085*beat+.10*ease(u)))
            shade = self.palettes[(n+j+1)%3] if effect=="echo" else (INK if j else self.accent)
            paste(page,alpha,dx,0,alpha,color=shade)
        if effect != "echo":
            for x,y,r in [(.085,.25,.043),(.877,.13,.061),(.93,.43,.025)]:
                star(page,x,y,r*(1+beat*.36),PAPER)
        rim=cv2.dilate(alpha,np.ones((max(3,w//60),)*2,np.uint8))
        return mix(mix(page,self.paper,rim),clean,alpha)
