"""Pose-led transitions. Only the destination reel supplies pixels and audio."""
from __future__ import annotations

import math

import cv2
import numpy as np

from .motion_canvas import crop, ease, matte, mix, paste
from .reference_lab import CUTOUTS
from .learned_motion import apply_curve


class Runway:
    def __init__(self, path, w, h, scenes, mirror, red):
        self.w, self.h, self.scenes = w, h, scenes
        self.mirror, self.red = mirror, red
        self.cap = cv2.VideoCapture(path)
        self.fps = self.cap.get(cv2.CAP_PROP_FPS)
        self.cached = None
        self.grid = None

    def close(self):
        self.cap.release()

    def _angle(self, frame, i, u, focus):
        s = self.scenes[i]
        effect = s["effect"]
        h, w = self.h, self.w
        if effect == "tilt" or s.get("tilt"):
            angle = s.get("tilt", s["direction"]) * (8.5-4.5*ease(u))
            scale = math.cos(math.radians(angle))+abs(math.sin(math.radians(angle)))*h/w
            transform = cv2.getRotationMatrix2D((w/2,h/2), angle, scale+.01)
            return cv2.warpAffine(frame, transform, (w,h), borderMode=cv2.BORDER_REFLECT_101)
        if effect == "pan":
            speed = (1-min(1., u*(s["end"]-s["start"])/s["span"]))**3
            shot = crop(frame,w,h,1+.25*speed,(.5,.4),(.5+.12*speed,.4))
            return cv2.blur(shot, (max(1, round(w*.11*speed)),1)) if speed>.02 else shot
        if effect == "punch":
            zoom = 1.65-.25*ease(min(1,u*3))
        elif effect in ("grow", "wipe", "mask"):
            zoom = 1.45-.17*ease(u)
        elif effect in ("rise","slide","drop"):
            zoom = (1.18 if i%2 else 1.04) + .055*ease(u)
        else:
            zoom = 1+.04*ease(u)
        return crop(frame,w,h,zoom,focus,(.5, .31))

    def _incoming(self, j, focus, segmenter):
        if self.cached is not None and self.cached[0] == j:
            return self.cached[1:]
        # Seek once per transition, then reuse one cutout until it lands.
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, math.ceil(self.scenes[j]["start"]*self.fps))
        ok, raw = self.cap.read()
        if not ok:
            raise ValueError("Missing incoming pose")
        raw = cv2.resize(raw,(self.w,self.h),interpolation=cv2.INTER_AREA)
        if self.mirror:
            raw = cv2.flip(raw,1)
        shot = self._angle(raw,j,0,focus)
        mask = segmenter.mask(cv2.resize(shot,(432,768),interpolation=cv2.INTER_AREA))
        alpha = None
        if .055 < mask.mean()/255 < .86:
            alpha = matte(shot, mask, self.red)
        self.cached = (j, shot, alpha)
        return shot, alpha

    def render(self, frame, t, i, u, focus, segmenter):
        base = self._angle(frame, i, u, focus)
        current = self.scenes[i]
        if current["effect"] == "curve":
            settle = min(.4, (current["end"]-current["start"])*.42)
            if t-current["start"] < settle:
                weight = 1-ease((t-current["start"])/settle)
                base = apply_curve(frame,current["keys"],1.,focus,weight)
        j = i+1
        if j == len(self.scenes):
            return base
        s = self.scenes[j]
        effect = s["effect"]
        if effect not in CUTOUTS and effect not in ("wipe","mask","curve"):
            return base
        left = s["start"]-t
        if left >= s["span"]:
            return base
        p = 1-left/s["span"]
        w,h = self.w,self.h
        if effect == "curve":
            return apply_curve(base,s["keys"],p,focus,ease(p*5))
        if effect == "mask":
            if self.grid is None or self.grid[0]!=j:
                self.grid = j, cv2.resize(np.asarray(s["arrival"],np.float32),(w,h),interpolation=cv2.INTER_CUBIC)
            # This is the measured sequence of arrivals, with a feathered moving edge.
            delta = p - (.06+.88*np.clip(self.grid[1],0.,1.))
            alpha = np.clip(.5+delta*10,0.,1.)
            return mix(base,self._angle(frame,j,0,focus),alpha)
        if effect in CUTOUTS:
            pose,alpha = self._incoming(j, focus, segmenter)
        if effect == "wipe" or alpha is None:
            # Reveal a moving alternate crop under a traveling divider.
            incoming = self._angle(frame,j,0,focus)
            x = round(w*(ease(p) if s["direction"]>0 else 1-ease(p)))
            if s["direction"]>0:
                base[:,:x] = incoming[:,:x]
            else:
                base[:,x:] = incoming[:,x:]
            cv2.line(base,(x,0),(x,h),(250,250,250),max(2,round(w*.021)))
            return base
        remaining = (1-p)**2
        dx = s["direction"]*w*remaining if effect=="slide" else 0
        dy = h*remaining*{"rise":1, "drop":-1}.get(effect,0)
        scale = 1 - (.67 if effect=="grow" else .14)*remaining
        width,height = round(w*scale),round(h*scale)
        x = round(dx+(w-width)/2)
        y = round(dy+(h-height)*(.92 if effect=="grow" else .5))
        cutout = cv2.resize(pose,(width,height))
        a = cv2.resize(alpha,(width,height))
        shadow = cv2.blur(a,(max(3,w//28),max(3,w//28))) * (.18*ease(p*5))
        paste(base,shadow,x+w//80,y+h//160,shadow,(18,16,25))
        paste(base,cutout,x,y,a*ease(p*6))
        return mix(base,pose,ease((p-.83)/.17))
