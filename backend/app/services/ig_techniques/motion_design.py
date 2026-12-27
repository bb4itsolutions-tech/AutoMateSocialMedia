"""Three visual treatments sharing one tracked subject and one original soundtrack."""
from __future__ import annotations

from bisect import bisect_right
import math

import cv2
import numpy as np

from .motion_canvas import clamp, crop, ease, matte, mix, out, paste, project, radial, solid, star, text


PAPER = (224, 239, 249)
WINE = (37, 16, 123)
INK = (24, 13, 34)
GOLD = (30, 206, 255)
PINK = (104, 22, 250)
WHITE = (255, 255, 255)


def _portraits(path, analysis, mirror):
    cap = cv2.VideoCapture(path)
    photos = {}
    wanted = set(analysis["photos"])
    try:
        i = 0
        while wanted and cap.grab():
            if i in wanted:
                ok, raw = cap.retrieve()
                if not ok:
                    raise ValueError("Unreadable portrait frame")
                if mirror:
                    raw = cv2.flip(raw, 1)
                rh, rw = raw.shape[:2]
                if rw > 1080:
                    raw = cv2.resize(raw, (1080, round(rh * 1080 / rw)), interpolation=cv2.INTER_AREA)
                photos[i] = raw
                wanted.remove(i)
            i += 1
    finally:
        cap.release()
    return [photos[i] for i in analysis["photos"]]


def _mono(image):
    return cv2.cvtColor(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)


def _tone(dark, light):
    return np.linspace(dark, light, 256).astype(np.uint8).reshape(256, 1, 3)


def _card(photo, size, border, color, focus, zoom=1.):
    w, h = size
    result = solid(w, h, color)
    result[border:-border, border:-border] = crop(photo, w-2*border, h-2*border, zoom, focus, (.5, .35))
    return result


class MotionDesigner:
    def __init__(self, path, w, h, edl):
        self.w, self.h = w, h
        spec = edl["motion_design"]
        self.style, self.marks = spec["style"], spec["marks"]
        self.scenes = spec.get("scenes")
        self.fallback_shots = set()
        self.curves = spec.get("curves", [])
        self.title, self.refrain = spec["title"], spec["refrain"]
        analysis = spec["analysis"]
        self.red = analysis["red"]
        self.faces = [s for s in analysis["samples"] if s["face"]]
        self.mirror = edl.get("mirror_horizontal", False)
        self.beats = analysis["music"]["beats"]
        from .creative_cuts import CUTS, CreativeCut
        if self.style in CUTS:
            self.creative = CreativeCut(w, h, spec, _portraits(path, analysis, self.mirror), self.track)
            return
        if self.style == "reference_montage":
            from .runway import Runway
            self.runway = Runway(path, w, h, self.scenes, self.mirror, self.red)
            return
        families = {self.style} | {s.get("family", self.style) for s in self.scenes or []}
        accent = {"rose": (126, 80, 224), "amber": (48, 142, 237),
                  "midnight": (192, 74, 89), "coral": (86, 86, 250),
                  "electric": (247, 184, 39)}.get(spec.get("palette"))
        self.accent = accent or GOLD
        self.tint = _tone(INK, self.accent)
        self.x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
        self.y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
        self.natural = spec.get("natural", False)
        if self.natural or families == {"clean_cinematic"}:
            return
        self.pics = _portraits(path, analysis, self.mirror)
        self.focus = [self.track(i / analysis["fps"]) for i in analysis["photos"]]
        self.points = np.random.default_rng(91).random((58, 5))
        if "luxury_fashion" in families:
            self.paper = radial(w, h, (246, 251, 255), (190, 213, 228), grain=2.4)
            self.velvet = radial(w, h, accent or (66, 50, 211), (14, 6, 54), (.40, .28), 1.8)
            self.prints = []
            for i in range(5):
                image = self.pics[i]
                if i in (0, 2):
                    image = _mono(image)
                self.prints.append(_card(image, (640, 800), 14, PAPER, self.focus[i],
                                         [1.4, 1., 1.28, 1.3, 1.05][i]))
        if "orbit_3d" in families:
            self.sky = radial(w, h, (255, 249, 241), (246, 181, 156), (.43, .31))
            self.space = radial(w, h, accent or (250, 80, 47), (43, 8, 13), (.5, .45))
            self.cards = [_card(p, (388, 536), 6, WHITE, self.focus[i], 1.14 if i % 2 else 1.)
                          for i, p in enumerate(self.pics)]
        if "portrait_film" in families:
            self.paper = radial(w, h, (247, 249, 252), (176, 198, 221), grain=3.2)
            self.strip = solid(w, h, (19, 19, 21))
            for x in range(0, w, max(1, round(w * .067))):
                for y in (.026, .95):
                    cv2.rectangle(self.strip, (x, round(h*y)), (x+round(w*.039), round(h*(y+.022))), PAPER, -1)
        if accent and hasattr(self, "paper"):
            self.paper = mix(self.paper, solid(w, h, accent), .09)
        if "music_video" in families:
            self.tones = [_tone(INK, GOLD), _tone((54, 5, 84), (222, 204, 255)), _tone(INK, (239, 246, 78))]
            self.bursts = []
            yy, xx = np.mgrid[0:960, 0:540]
            angle = np.arctan2(yy-390, xx-270)
            dots = ((xx % 7 - 3)**2 + (yy % 7 - 3)**2) < 3.5
            for color, bright in [(self.accent, (104, 242, 255)), (PINK, (170, 67, 255)), ((225, 217, 58), (239, 246, 120))]:
                base = solid(540, 960, color)
                base[np.cos(angle * 25) > .2] = bright
                base[dots] = base[dots] * .86
                self.bursts.append(cv2.resize(base, (w, h)))

    def track(self, t):
        if not self.faces:
            return .5, .30
        nearby = [s for s in self.faces if abs(s["t"] - t) < .38]
        if not nearby:
            return .5, .30
        weight = [math.exp(-((s["t"] - t) / .21)**2) for s in nearby]
        x, y = np.average([[s["x"], s["y"]] for s in nearby], axis=0, weights=weight)
        return (1-x if self.mirror else x), y

    def _animate(self, result, t):
        """Move the footage underneath titles so the lettering stays readable."""
        for accent in self.curves:
            start, span = accent["start"], accent["span"]
            if start-span <= t < start+.35:
                from .learned_motion import apply_curve
                progress = min(1., 1+(t-start)/span)
                weight = ease(progress*5) if t < start else 1-ease((t-start)/.35)
                return apply_curve(result, accent["keys"], progress, self.track(t), weight)
        return result

    def render(self, frame, t, segmenter):
        """Use live footage for the rest of a shot if the composition loses its image."""
        i = min(len(self.marks)-2, max(0, bisect_right(self.marks, t)-1))
        if i in self.fallback_shots:
            return frame
        result = self._compose(frame, t, segmenter, i)
        if result is frame:
            return frame
        if (result is None or result.shape != frame.shape or result.dtype != np.uint8
                or (np.ptp(result[::12, ::12], axis=(0,1)).max() < 4
                    and np.ptp(frame[::12, ::12], axis=(0,1)).max() > 24)):
            self.fallback_shots.add(i)
            return frame
        return result

    def _compose(self, frame, t, segmenter, i):
        if hasattr(self, "creative"):
            return self.creative.render(frame, t, segmenter)
        if self.curves:
            frame = self._animate(frame, t)
        shot_index = i
        u = clamp((t - self.marks[i]) / max(.001, self.marks[i+1] - self.marks[i]))
        kick = max([math.exp(-((t - b) / .105)**2) for b in self.beats if abs(t-b) < .4], default=0.)
        focus = self.track(t)
        if self.style == "reference_montage":
            return self.runway.render(frame, t, i, u, focus, segmenter)
        family = self.style
        if self.scenes:
            scene = self.scenes[i]
            family = scene.get("family", family)
            effect, n = scene["effect"], scene["variant"]
            self.variant = n
            kick *= .45 + .55 * scene["energy"]
            if effect == "live":
                return frame
            if self.natural and effect in ("sweep","light","detail","action","stride","rhythm","contrast"):
                # Peak at the chosen transient. The start and end are unmodified frames.
                envelope = math.sin(math.pi*u)**2
                if effect == "detail":
                    # Subpixel camera move with one interpolation and a 4.5% limit.
                    zoom = 1 + .045*envelope
                    mat = cv2.getRotationMatrix2D((focus[0]*self.w, focus[1]*self.h),0,zoom)
                    return cv2.warpAffine(frame, mat, (self.w,self.h), flags=cv2.INTER_CUBIC,
                                          borderMode=cv2.BORDER_REFLECT_101)
                if effect == "contrast":
                    # S curve preserves both black and white points.
                    x = np.arange(256, dtype=np.float32)/255
                    y = x + .65*envelope*x*(1-x)*(2*x-1)
                    return cv2.LUT(frame, (255*y).round().astype(np.uint8))
                if effect == "light":
                    # Soft split tone in the shadows. Roll off highlights to keep skin detail.
                    values = np.arange(256, dtype=np.float32)[:,None] / 255
                    tint = np.array(self.accent, dtype=np.float32)/255
                    lut = 255*values + envelope*values*(1-values)*(24 + 36*(tint-.5))
                    return cv2.LUT(frame, np.clip(lut,0,255).astype(np.uint8).reshape(256,1,3))
                if effect == "stride":
                    # Soft pool of light travels with the step, below the face.
                    band = np.exp(-((self.y-.90+.30*u)/.15)**2)
                    strength = band * (.29*envelope)
                elif effect == "rhythm":
                    # Two complementary lights along opposite sides, no channel displacement.
                    tint = np.empty_like(frame)
                    tint[:, :self.w//2] = self.accent
                    tint[:, self.w//2:] = self.accent[::-1]
                    layer = cv2.addWeighted(frame,.75,tint,.54,0)
                    weight = np.clip((np.abs(self.x-.5)-.28)*5,0,1)*envelope*.6
                    shield = np.clip(((self.x-focus[0])/.27)**2 + ((self.y-focus[1])/.26)**2,0,1)
                    return mix(frame, layer, weight*shield)
                elif effect == "sweep":
                    # Follow lateral movement with a moving edge light. Keep the face clear.
                    direction = sum(s.get("dx",0) for s in self.faces if scene["start"]<=s["t"]<scene["end"])
                    left = (direction<0) != bool(self.mirror)
                    edge = self.x if left else 1-self.x
                    line = np.exp(-((edge-.06-.18*u+.08*(self.y-.5))/.14)**2)
                    strength = line * (.36 * envelope)
                else:
                    # Full frame gym or dance accent. No displaced copy of a moving limb.
                    strength = np.clip((np.abs(self.x-.5)-.29)*5,0,1) * (.26*envelope)
                shield = np.clip(((self.x-focus[0])/.30)**2 + ((self.y-focus[1])/.24)**2,0,1)
                strength = strength * shield
                layer = cv2.addWeighted(frame, .82, solid(self.w,self.h,self.accent), .5, 0)
                return mix(frame, layer, strength)
            if effect == "action":
                # Keep the full body in motion. Restrict the moving light and echo to the edges.
                distance = np.abs(self.x - .5) + .065 * (self.y - .5)
                intensity = np.clip((distance - .31) * 5, 0, 1)
                strength = scene["drive"] * (.24 + .76 * kick)
                glow = np.exp(-((distance - .49 + .1 * kick) / .072)**2)
                echo = crop(frame, self.w, self.h, 1.04 + .1 * kick, focus, focus)
                layer = cv2.addWeighted(echo, .67, solid(self.w, self.h, self.accent), .45, 0)
                return mix(frame, layer, intensity * strength * (.5 + .45 * glow))
            if effect == "duotone":
                shade = cv2.applyColorMap(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), self.tint)
                edge = (self.x if n % 2 else 1-self.x) + .28 * self.y
                sweep = np.clip((ease(u*1.5) * 1.45 - edge + .09*kick) * 7, 0, 1)
                return mix(shade, frame, sweep)
            if effect == "reveal":
                return mix(_mono(frame), frame, ease(u*2.4))
            if effect == "detail":
                return crop(frame, self.w, self.h, 1+.05*math.sin(u*math.pi)**2+.02*kick, focus, focus)
            if effect in ("negative", "frame"):
                return self.film(frame, effect, n, u, focus, kick)
            # Reuse the manual layouts as individual shots independent of their preset order.
            i = {"cover": 0, "layout": 2, "print": 3+n%4, "orbit": 2*(n%2),
                 "gallery": 1, "iris": 3, "panels": 7+2*(n%2), "stripes": 5,
                 "burst": (0, 2, 6)[n%3], "zoom": 1 if family == "luxury_fashion" else 3}[effect]
            if effect in ("print", "layout"):
                return self.fashion(frame, None, t, i, u, focus)
            if effect in ("panels", "stripes"):
                return self.pop(frame, None, t, i, u, focus, kick)
        # Use a soft, edge-guided matte for live occlusion. Never cut a hole in a
        # shot when segmentation has lost the performer.
        small = cv2.resize(frame, (432, 768), interpolation=cv2.INTER_AREA)
        mask = segmenter.mask(small)
        if mask is None or not .04 < np.mean(mask) / 255 < .98:
            self.fallback_shots.add(shot_index)
            return frame
        a = matte(frame, mask, self.red)
        if family == "luxury_fashion":
            return self.fashion(frame, a, t, i, u, focus)
        if family == "orbit_3d":
            return self.orbit(frame, a, t, i, u, focus, kick)
        return self.pop(frame, a, t, i, u, focus, kick)

    def film(self, f, effect, n, u, focus, kick):
        """Frame a close-up without cutting out the face or enlarging the eyes."""
        w, h = self.w, self.h
        if effect == "frame":
            canvas = self.paper.copy()
            progress = out(u*2.8)
            for j, side in enumerate((-1, 1)):
                pic = _card(_mono(self.pics[(n+j+1)%5]), (420, 620), 10, PAPER, self.focus[(n+j+1)%5])
                project(canvas, pic, (.5+side*(.11+.1*progress), .5), .72,
                        tilt=side*(.19-.04*progress), shadow=.02)
            portrait = _card(f, (max(40, int(w*.86)), max(60, int(h*.73))),
                             max(2, int(w*.018)), WHITE, focus)
            project(canvas, portrait, (.5, .5), .86+.14*(1-progress)+.02*kick,
                    tilt=-.08+.11*progress, shadow=.018)
            text(canvas, "P O R T R A I T", "sans", INK, .5, .066, .37)
            text(canvas, "on film", "italic", INK, .5, .925, .34, .06)
            return canvas
        canvas = self.strip.copy()
        # A live middle panel between two moving monochrome takes.
        left = round(.062*w)
        for j in range(3):
            ph = int(h*(.30 if j == 1 else .261))
            y = round((.078, .35, .661)[j]*h)
            if j == 1:
                panel = crop(f, w-2*left, ph, 1+.022*kick, focus, (.5,.56))
            else:
                k = (j+n+1)%5
                panel = _mono(crop(self.pics[k], w-2*left, ph, 1.03, self.focus[k], (.5,.56+.1*u)))
            paste(canvas, panel, left, y)
        return canvas

    def petals(self, b, t, near):
        """Drifting petals at two distances, with individual spin and foreshortening."""
        for j, (x, y, speed, phase, size) in enumerate(self.points[:36]):
            if (j % 5 == 0) != near:
                continue
            x += .085*math.sin(t*1.7 + phase*12)
            y = (y + t*(.09+.095*speed)) % 1.2 - .1
            if y < .058 or (near and .16 < x < .84 and y < .59):
                continue
            scale = (1.7 if near else 1.) * (.009 + .026*size) * self.w
            theta = t*(1+speed) + 8*phase
            a = round(.66*scale*abs(math.sin(theta)))
            center = (round(x*self.w), round(y*self.h))
            tint = (31+int(size*28), 15+int(size*36), 123+int(size*119))
            cv2.ellipse(b, center, (max(1, a), int(scale)), math.degrees(theta), 0, 360, tint, -1, cv2.LINE_AA)
            cv2.ellipse(b, center, (max(1, a), int(scale)), math.degrees(theta), 90, 270,
                        (tint[0]+12, tint[1]+9, min(255,tint[2]+23)), -1, cv2.LINE_AA)

    def fashion(self, f, a, t, i, u, focus):
        w, h = self.w, self.h
        # Warm paper, black-and-white portrait and a single richly colored textile.
        rich = cv2.convertScaleAbs(f, alpha=1.045, beta=-3)
        if i in (0, 7):
            opening = i == 0
            b = (self.paper if opening else self.velvet).copy()
            ink = WINE if opening else PAPER
            self.petals(b, t, False)
            text(b, self.title, "book", ink, .5, .124, .91 + .06*(1-out(u*2)), .147)
            text(b, "T H E   C O L O U R   I S S U E", "sans", ink, .5, .031, .44)
            b = mix(b, rich, a)
            self.petals(b, t, True)
            # Darken just the lower third under the calligraphic signature.
            fade = np.clip((np.arange(h, dtype=np.float32)/h-.58)*1.35, 0, .48)
            b = cv2.multiply(b, cv2.merge([np.broadcast_to(1-fade[:,None], (h,w))]*3), dtype=cv2.CV_8U)
            word = "in motion" if opening else "in bloom"
            text(b, word, "italic", PAPER, .49, .794+.045*(1-out(u*3)), .76, .111)
            star(b, .885, .725, .022, PAPER)
            return b
        if i == 1:
            # Open the magazine into a full-screen live beauty shot.
            b = mix(_mono(f), rich, a)
            b = crop(b, w, h, 1.48-.27*ease(u), focus, (.5, .31))
            side = int(w * .24 * (1-out(u*4)))
            if side:
                b[:, :side] = self.paper[:, :side]
                b[:, -side:] = self.paper[:, -side:]
            return b
        if i == 2:
            b = self.paper.copy()
            x, y = int(w*.038), int(h*.073)
            pw, ph = int(w*.57), int(h*.748)
            b[y:y+ph, x:x+pw] = crop(rich, pw, ph, 1.08+.13*u, focus, (.5, .28))
            number = self.variant if self.scenes else 0
            for n, j in enumerate([(3+number)%5, number%5]):
                wid, hei = int(w*.337), int(h*.367)
                pos = int(w*(.624+.39*(1-out(u*4-n*.52))))
                image = crop(self.pics[j], wid, hei, 1.42+.1*u, self.focus[j], (.5, .39))
                paste(b, _mono(image) if n == 0 else image, pos, y+n*int(h*.381))
            text(b, f"L O O K    N °   {number+1:02d}", "sans", WINE, .167, .043, .25)
            text(b, self.title, "book", WINE, .306, .886, .54, .084)
            text(b, "Silhouette", "italic", WINE, .787, .897, .337)
            return b
        # Accumulate physical prints on the four vocal repeats. Each lands with
        # a different roll and eases into contact with the previous photograph.
        b = self.velvet.copy()
        text(b, self.title, "book", PAPER, .5, .105, .89, .125)
        for j in range(i-2):
            v = u if j == i-3 else 1
            arrival = out(v*2.5)
            px = [.47, .54, .44, .52][j]
            py = [.48, .51, .52, .53][j]
            theta = [-.13, .17, -.21, .06][j]
            photo = self.prints[[0, 1, 2, 4][j]]
            if self.curves and j == i-3:
                photo = photo.copy()
                photo[14:-14,14:-14] = self._animate(photo[14:-14,14:-14], t)
            project(b, photo, (px+(1-arrival)*theta*.86, py-.145*(1-arrival)),
                    .78+.24*(1-arrival), tilt=theta*(2-arrival), pitch=.26*(1-arrival),
                    shadow=.024, opacity=clamp(v*10+.3))
        text(b, "É T U D E    /    0" + str(i-2), "sans", PAPER, .5, .867, .315)
        return b

    def ring(self, dst, t, front, tilt, scale, tint):
        # Same 3D ellipse is split at z=0 so that it wraps the moving silhouette.
        angle = np.linspace(0 if front else math.pi, math.pi if front else math.tau, 160)
        def point(phi):
            x = np.cos(phi) * .58 * scale
            y = np.sin(phi) * .12 * scale + tilt*x
            return np.stack([(x+.5)*self.w, (.58+y)*self.h], axis=-1).astype(np.int32)
        cv2.polylines(dst, [point(angle)], False, tint, max(1, round(self.w*.003)), cv2.LINE_AA)
        phi = t*3.4 % math.tau
        if (phi < math.pi) == front:
            x, y = point(phi)
            star(dst, x/self.w, y/self.h, .043, WHITE)
            cv2.circle(dst, (int(x), int(y)), int(.011*self.w), tint, -1, cv2.LINE_AA)

    def orbit(self, f, a, t, i, u, focus, kick):
        w, h = self.w, self.h
        if i == 3:
            b = crop(f, w, h, 1+.27*(1-out(u)), focus, focus)
            ring = b.copy()
            cv2.circle(ring, (w//2,h//2), int(w*(.28+out(u)*.88)), WHITE, max(1,int(.008*w)), cv2.LINE_AA)
            return mix(ring, b, a)
        dark = i == 2
        b = (self.space if dark else self.sky).copy()
        ink = WHITE if dark else (224, 56, 31)
        for j, (x, y, speed, phi, size) in enumerate(self.points):
            star(b, x, (y+t*.022*speed)%1, (.0015+.009*size**3)*(1+.5*math.sin(4*t+phi*10)), WHITE)
        if i == 1:
            # Portrait panels pull out into a curved gallery. Real perspective,
            # camera dolly, deferred foreground and smaller receding neighbors.
            for k in range(5):
                r = (.19+k*.135+.12*t)% .86+.1
                cv2.ellipse(b, (w//2, h//2), (int(w*r),int(h*r*.70)), 0, 0, 360, WHITE, max(1,w//410), cv2.LINE_AA)
            motion = ease(u)
            for j in [-1, 1]:
                x = .5+j*(.35+.105*motion)
                pic = self.cards[(j+3)%5]
                project(b, pic, (x, .46+.09*math.sin(t*3+j)), .40, yaw=-j*.45, tilt=j*.14, radius=.07, shadow=.014)
            layer = radial(440, 780, (247, 156, 130), (209, 55, 20))
            text(layer, "SPIN", "bold", WHITE, .50, .13, .93, .17)
            live = mix(cv2.resize(layer, (w,h)), f, a)
            live = cv2.copyMakeBorder(live, 9, 9, 9, 9, cv2.BORDER_CONSTANT, value=WHITE)
            pull = .5-.5*math.cos(math.tau*u)
            project(b, live, (.5,.5), 1.015-.40*pull+.03*kick,
                    yaw=.48*math.sin(math.tau*u), tilt=.13*math.sin(math.tau*u), pitch=-.1*pull, radius=.06, shadow=.025)
            return b
        word = (self.refrain or "ECHO") if dark else "ORBIT"
        # Offset extruded type and highlights behind the live subject.
        ty = .132+.022*math.sin(3*t)
        for step in (4, 2, 0):
            shade = ink if step==0 else ((144, 74, 38) if dark else (182, 32, 42))
            text(b, word, "bold", shade, .5+.003*step, ty+.0026*step, .92+.047*kick, .14+.012*kick)
        tilt = .135*math.cos(t*2.2)
        self.ring(b, t, False, tilt, 1, ink)
        self.ring(b, t+1, False, -tilt, .9, WHITE)
        # Depth-sort the rotating photo planes. The foreground pass stays low
        # so no near card obscures the eyes or mouth.
        planes = []
        for j in range(5):
            angle = math.tau*(j/5+(.09 if dark else -.13)+u*(.77 if dark else -.58))
            z = math.sin(angle)
            size = (.245+.025*kick) / (1-.34*z)
            x = .5+.495*math.cos(angle)/(1-.17*z)
            y = .61+.183*z+.053*math.cos(angle+t)
            planes.append((z, j, x, y, size, angle))
        for front in (False, True):
            if front:
                b = mix(b, f, a)
                self.ring(b, t, True, tilt, 1, ink)
                self.ring(b, t+1, True, -tilt, .9, WHITE)
            for z, j, x, y, size, angle in sorted(planes):
                if (z >= 0) != front:
                    continue
                project(b, self.cards[j], (x, y), size, yaw=-.65*math.cos(angle),
                        tilt=.145*math.cos(angle), pitch=.1*z, radius=.065, shadow=.012)
        return b

    def pop(self, f, a, t, i, u, focus, kick):
        w, h = self.w, self.h
        if i in (0, 1, 2, 4, 6, 8, 10, 12):
            color = {0:0, 1:1, 2:2, 4:0, 6:1, 8:0, 10:2, 12:0}[i]
            b = self.bursts[color].copy()
            px = int(w*(.18+.09*kick))
            # Offset chromatic silhouettes, then a clean paper outline.
            for shift, tint in ((-px, PINK), (px, INK), (-int(px*.58), INK), (int(px*.58), WHITE)):
                paste(b, a, shift, 0, a, tint)
            headline = self.refrain or "ECHO"
            if i in (8,10):
                for line in range(3):
                    text(b, headline, "black", INK if line != 1 else WHITE, .5, .125+line*.149,
                         .96+.08*kick, .14)
            cv2_size = max(3, round(w*.015))
            rim = cv2.dilate(a, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (cv2_size, cv2_size)))
            b = mix(b, solid(w,h,WHITE), rim)
            b = mix(b, f, a)
            if i in (8,10):
                text(b, headline, "black", INK, .51, .787, .84+.07*kick, .14)
                text(b, headline, "black", WHITE, .5, .777, .84+.07*kick, .14)
            else:
                for j, sign in enumerate([-1,1]):
                    star(b, .5+sign*(.402-.025*u), .35+.25*j+.05*math.sin(t*6), .075+.035*kick, WHITE)
            return crop(b, w,h, 1.0+.08*kick, focus, focus)
        if i == 3 or i == 11:
            # Graphic selective color and aggressive snap to a close-up on the beat.
            b = mix(_mono(f), f, a)
            return crop(b,w,h,1.21+.27*(1-out(u*1.6)),focus,(.5,.33))
        if i == 5:
            b = cv2.applyColorMap(cv2.cvtColor(f,cv2.COLOR_BGR2GRAY), self.tones[1])
            stripe = round(h*(.29+.04*kick))
            for j in range(3):
                y = int((.175+.325*j)*h)-stripe//2
                view = crop(f, w, stripe, 1.04+.16*j, focus, (.5,.45))
                if j != 1:
                    view = cv2.applyColorMap(cv2.cvtColor(view,cv2.COLOR_BGR2GRAY), self.tones[j])
                paste(b,view,0,y)
            return b
        # Keep the live face centered between diagonally sliding duotone panels.
        b = crop(f, w,h,1.60+.065*kick,focus,(.5,.31))
        for j, side in enumerate((-1,1)):
            x = .5 + side*(.405 - .012*ease(u))
            delayed = self.pics[3 if i==7 else 1]
            panel = crop(delayed, w//3,h,1.05,self.focus[3 if i==7 else 1],(.5,.33))
            tint = cv2.applyColorMap(cv2.cvtColor(panel,cv2.COLOR_BGR2GRAY),self.tones[(j+i)%3])
            tint = cv2.copyMakeBorder(tint,0,0,7,7,cv2.BORDER_CONSTANT,value=INK)
            project(b, tint, (x,.51), .348, tilt=.06 if i==7 else -.06)
        if not self.scenes:
            text(b, self.refrain or "ECHO", "black", INK, .51, .8, .75+.11*kick, .136)
            text(b, self.refrain or "ECHO", "black", GOLD, .5, .791, .75+.11*kick, .136)
        return b
