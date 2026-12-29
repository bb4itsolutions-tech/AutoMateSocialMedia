"""Kinetic typography edit: big words behind the person, curved text, punch-in framing.

  python kinetic.py in.mp4 out.mp4                      # words come from the speech in the video
  python kinetic.py in.mp4 out.mp4 --script lines.txt   # no speech (music only): you write the lines
  options: --brand "NAME" --tagline "..."  adds an end card
           --accent "#FF9A00"              main colour (default orange)
           --matte-step 2                  cut out the person on every Nth frame (speed)

Script file: one on-screen phrase per line. *word* marks the key word.
A line may start with [giant] [hero] [arc] [stack] [side] [sweep] [badge] [cards] to force a look.
[cards] takes items split by |, for example:  [cards] Fitness | Travel | Food | Style
English / Latin text only (the bundled fonts have no Indian scripts).
"""
import argparse, glob, math, os, re, subprocess, sys, tarfile, urllib.request
import cv2, numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
_WIN_FLAGS = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
ASR_NAME = "sherpa-onnx-zipformer-small-en-2023-06-26"
ASR_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{ASR_NAME}.tar.bz2"
STOP = set("""a an the and or but so to of in on at for with from by is are am was were be been it its this that these
those i im you your we our they their he she his her my me us them do does did can will would could should have has had
not no yes just very really when then than as if how what why who get got gets let lets make sure like about into out
up down over here there""".split())


# ---------------------------------------------------------------- words
def speech_words(path):
    """[{w, s}] with start times. Uses faster-whisper if installed, else a small offline model."""
    for model_size in ("small", "tiny"):
        try:
            from faster_whisper import WhisperModel
            segs, _ = WhisperModel(model_size, compute_type="int8").transcribe(path, word_timestamps=True, vad_filter=True)
            return [{"w": w.word.strip(), "s": float(w.start)} for s in segs for w in s.words if w.probability > .35]
        except Exception:
            pass
    import sherpa_onnx
    root = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data", "edit_engine_asr"))
    if not os.path.isdir(os.path.join(root, ASR_NAME)) and os.path.isdir(os.path.join(HERE, "asr", ASR_NAME)):
        root = os.path.join(HERE, "asr")
    mdir = os.path.join(root, ASR_NAME)
    if not os.path.isdir(mdir):
        os.makedirs(root, exist_ok=True)
        print("downloading speech model (about 110 MB, once)...", flush=True)
        tmp = os.path.join(root, "model.tar.bz2")
        urllib.request.urlretrieve(ASR_URL, tmp)
        with tarfile.open(tmp) as t:
            t.extractall(root, filter="data")
        os.remove(tmp)
    p = lambda s: sorted(glob.glob(os.path.join(mdir, s)))[0]
    rec = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=p("encoder*int8.onnx"), decoder=p("decoder*[0-9].onnx"), joiner=p("joiner*int8.onnx"),
        tokens=p("tokens.txt"), num_threads=2)
    st = rec.create_stream()
    st.accept_waveform(16000, audio(path))
    rec.decode_stream(st)
    out = []
    for tok, t in zip(st.result.tokens, st.result.timestamps):
        if tok.startswith((" ", "\u2581")) or not out:
            out.append({"w": tok.strip(" \u2581").lower(), "s": float(t)})
        else:
            out[-1]["w"] += tok.lower()
    return [w for w in out if w["w"]]


def audio(path):
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         stdin=subprocess.DEVNULL, capture_output=True, **_WIN_FLAGS).stdout
    return np.frombuffer(pcm, np.int16).astype(np.float32) / 32768


def onsets(path):
    a = audio(path)
    if len(a) < 16000:
        return []
    hop = 320
    e = np.array([np.sqrt(np.mean(a[i:i + hop] ** 2)) for i in range(0, len(a) - hop, hop)])
    d = np.maximum(0, np.diff(e, prepend=e[0]))
    thr = d.mean() + 1.5 * d.std()
    out = []
    for i in range(1, len(d) - 1):
        if d[i] > thr and d[i] >= d[i - 1] and d[i] >= d[i + 1] and (not out or i * .02 - out[-1] > .3):
            out.append(i * .02)
    return out


def keyword(ws):
    marked = [i for i, w in enumerate(ws) if w.get("key")]
    if marked:
        return marked[0]
    score = lambda i: (ws[i]["w"].lower().strip(".,!?'") not in STOP, len(ws[i]["w"]))
    return max(range(len(ws)), key=score)


def phrases_from_speech(words, dur):
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1]["s"] if i + 1 < len(words) else dur
        strong = w["w"].lower() not in STOP
        if i + 1 == len(words) or nxt - w["s"] > .7 or len(cur) >= 4 or w["w"][-1:] in ".?!" or (len(cur) >= 3 and strong):
            out.append({"words": cur, "look": None})
            cur = []
    return out


def phrases_from_script(path, dur, beats):
    lines = [l.strip() for l in open(path, encoding="utf-8") if l.strip() and not l.startswith("#")]
    if not lines:
        sys.exit("The script file is empty.")
    out, t0, t1 = [], .15, dur - .4
    step = (t1 - t0) / len(lines)
    for i, line in enumerate(lines):
        look = None
        m = re.match(r"\[(\w+)\]\s*(.*)", line)
        if m:
            look, line = m.group(1).lower(), m.group(2)
        t = t0 + i * step
        near = [b for b in beats if abs(b - t) < step * .15]
        if near and i:
            t = min(near, key=lambda b: abs(b - t))
        if look == "cards":
            items = [x.strip() for x in line.split("|") if x.strip()][:4]
            ws = [{"w": x, "s": t + k * min(.3, step / 6)} for k, x in enumerate(items)]
        else:
            toks = line.split()
            gap = min(.28, step * .55 / max(1, len(toks)))
            ws = [{"w": x.replace("*", ""), "key": "*" in x, "s": t + k * gap} for k, x in enumerate(toks)]
        if ws:
            out.append({"words": ws, "look": look})
    return out


# ---------------------------------------------------------------- analysis
class Matte:
    """Person cut-out, computed on every Nth source frame and blended in between."""
    def __init__(self, step, cache):
        self.step, self.cache, self.data = step, cache, {}
        if cache and os.path.exists(cache):
            z = np.load(cache)
            self.data = {int(k): z[k] for k in z.files}

    def build(self, frames):
        try:
            from .matte import matte
        except ImportError:
            from matte import matte
        need = sorted(set(range(0, len(frames), self.step)) | {len(frames) - 1})
        for n, i in enumerate(need):
            if i not in self.data:
                raw = frames[i] if frames[i].ndim == 3 else cv2.imdecode(frames[i], 1)
                self.data[i] = matte(raw)
                if n % 40 == 0:
                    print(f"  cut-out {n}/{len(need)}", flush=True)
                    self.save()
        self.save()
        self.keys = np.array(sorted(self.data))

    def save(self):
        if self.cache:
            np.savez_compressed(self.cache, **{str(k): v for k, v in self.data.items()})

    def get(self, i, W, H):
        j = int(np.searchsorted(self.keys, i))
        b = self.keys[min(j, len(self.keys) - 1)]
        a = self.keys[max(0, j if b == i else j - 1)]
        u = 0 if a == b else (i - a) / (b - a)
        m = cv2.addWeighted(self.data[a], 1 - u, self.data[b], u, 0).astype(np.float32) / 255
        m = cv2.resize(m, (W, H), interpolation=cv2.INTER_CUBIC)
        return np.clip((m - .6) * 2.4 + .5, 0, 1)


def face_track(frames, fps):
    """Per-frame face box [cx, cy, w, h] in 0..1, smoothed; holds the last value when the face turns away."""
    try:
        from .faces import face
    except ImportError:
        from faces import face
    idx, boxes, last = [], [], [.5, .33, .25, .14]
    for i in range(0, len(frames), 3):
        raw = frames[i] if frames[i].ndim == 3 else cv2.imdecode(frames[i], 1)
        f = face(raw)
        if f:
            x0, y0, x1, y1 = f["box"]
            last = [(x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0]
        idx.append(i)
        boxes.append(last)
    b = np.array(boxes)
    k = np.ones(5) / 5
    b = np.stack([np.convolve(np.pad(b[:, c], 2, mode="edge"), k, "valid") for c in range(4)], 1)
    return np.stack([np.interp(range(len(frames)), idx, b[:, c]) for c in range(4)], 1)


# ---------------------------------------------------------------- drawing
_fonts, _sprites = {}, {}


def font(kind, size):
    size = max(8, int(size))
    if (kind, size) not in _fonts:
        if kind == "big":
            f = ImageFont.truetype(os.path.join(HERE, "fonts", "Anton-Regular.ttf"), size)
        else:
            f = ImageFont.truetype(os.path.join(HERE, "fonts", "InterTight.ttf"), size)
            f.set_variation_by_axes([800])
        _fonts[(kind, size)] = f
    return _fonts[(kind, size)]


def rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def sprite(text, kind, size, color, stretch=1.0, glow=None):
    """RGBA numpy image of one word. color: (r,g,b) or ((top),(bottom)) gradient."""
    key = (text, kind, int(size), color, stretch, glow)
    if key in _sprites:
        return _sprites[key]
    f = font(kind, size)
    x0, y0, x1, y1 = f.getbbox(text)
    # one baseline box for all words of a font so letters on a curve stay level
    a, d = f.getmetrics()
    size = float(size)
    pad = int(size * .3) + 6
    W, H = x1 - x0 + 2 * pad, a + d + 2 * pad
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).text((pad - x0, pad), text, font=f, fill=255)
    if isinstance(color[0], tuple):
        t = np.clip((np.arange(H) - pad - a * .25) / max(1, a * .75), 0, 1)[:, None]
        col = np.array(color[0]) * (1 - t) + np.array(color[1]) * t
        fill = Image.fromarray(np.repeat(col[:, None, :], W, 1).astype(np.uint8), "RGB")
    else:
        fill = Image.new("RGB", (W, H), color)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    under = mask.filter(ImageFilter.GaussianBlur(float(max(2, size * .06))))
    out.paste(Image.new("RGB", (W, H), glow or (0, 0, 0)), (0, int(size * .03)),
              under.point(lambda v: int(v * (.9 if glow else .5))))
    top = fill.convert("RGBA")
    top.putalpha(mask)
    out.alpha_composite(top)
    s = np.array(out)
    if stretch != 1:
        s = cv2.resize(s, (W, int(H * stretch)), interpolation=cv2.INTER_LINEAR)
    _sprites[key] = s
    return s


def paste(frame, s, cx, cy, scale=1.0, angle=0.0, alpha=1.0, blur=0.0, occl=None):
    """Draw sprite centred at (cx, cy). occl: person mask; where it is 1 the sprite is hidden (text behind)."""
    if alpha <= .01 or scale <= .02:
        return
    h, w = s.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
    c, n = abs(M[0, 0]), abs(M[0, 1])
    W, H = int(h * n + w * c) + 2, int(h * c + w * n) + 2
    if W > 6000 or H > 6000:
        return
    M[0, 2] += W / 2 - w / 2
    M[1, 2] += H / 2 - h / 2
    pm = s.astype(np.float32)
    pm[..., :3] *= pm[..., 3:] / 255
    r = cv2.warpAffine(pm, M, (W, H), flags=cv2.INTER_LINEAR)
    if blur > 1:
        r = cv2.GaussianBlur(r, (0, 0), blur)
    x, y = int(cx - W / 2), int(cy - H / 2)
    fh, fw = frame.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(fw, x + W), min(fh, y + H)
    if x1 <= x0 or y1 <= y0:
        return
    r = r[y0 - y:y1 - y, x0 - x:x1 - x]
    a = r[..., 3:] / 255 * alpha
    col = r[..., 2::-1] * alpha
    if occl is not None:
        keep = 1 - occl[y0:y1, x0:x1, None]
        a, col = a * keep, col * keep
    frame[y0:y1, x0:x1] = frame[y0:y1, x0:x1] * (1 - a) + col


def ease(x):
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def pop(t, d=.22):
    """Entrance: (scale, blur, alpha) t seconds after a word starts."""
    u = ease(t / d)
    return 1.35 - .35 * u, 22 * (1 - u), min(1, t / (d * .5))


def bezier(p, u):
    a, b, c = map(np.array, p)
    return (1 - u) ** 2 * a + 2 * u * (1 - u) * b + u ** 2 * c


def on_path(frame, words, path, size, t, colors, occl=None, center=False):
    """Words laid letter by letter along a quadratic curve, appearing as they are said."""
    pts = np.array([bezier(path, u) for u in np.linspace(0, 1, 200)])
    seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    f = font("text", size)
    total = f.getlength(" ".join(w["w"] for w in words))
    if total > seg[-1] * .96:
        size *= seg[-1] * .96 / total
        f = font("text", size)
        total = f.getlength(" ".join(w["w"] for w in words))
    pos = (seg[-1] - total) / 2 if center else seg[-1] * .02
    for k, w in enumerate(words):
        sc, bl, al = pop(t - w["s"])
        for ch in w["w"]:
            adv = f.getlength(ch)
            if t >= w["s"]:
                d = pos + adv / 2
                x = np.interp(d, seg, pts[:, 0])
                y = np.interp(d, seg, pts[:, 1])
                x2 = np.interp(d + 6, seg, pts[:, 0]) - np.interp(d - 6, seg, pts[:, 0])
                y2 = np.interp(d + 6, seg, pts[:, 1]) - np.interp(d - 6, seg, pts[:, 1])
                paste(frame, sprite(ch, "text", size, colors[k]), x, y, 1 + (sc - 1) * .4,
                      -math.degrees(math.atan2(y2, x2)), al, bl * .4, occl)
            pos += adv
        pos += f.getlength(" ")


def stack(frame, words, cx, top, size, t, colors, W, key=None, big=1.55, align="c"):
    """Words one under another, tight line spacing."""
    y = top
    for k, w in enumerate(words):
        sz = size * (big if k == key else 1)
        sz = min(sz, sz * W * .9 / max(1, font("text", sz).getlength(w["w"])))
        y += sz * .46
        if t >= w["s"]:
            sc, bl, al = pop(t - w["s"])
            s = sprite(w["w"], "text", sz, colors[k])
            wid = font("text", sz).getlength(w["w"])
            x = cx if align == "c" else cx + wid / 2 if align == "l" else cx - wid / 2
            x = min(max(x, wid / 2 + W * .02), W - wid / 2 - W * .02)
            paste(frame, s, x, y, sc, 0, al, bl)
        y += sz * .40


def star(color, size):
    s = size * 2
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    pts = [(size + math.cos(i * math.pi / 8) * size * (.98 if i % 2 == 0 else .76),
            size + math.sin(i * math.pi / 8) * size * (.98 if i % 2 == 0 else .76)) for i in range(16)]
    ImageDraw.Draw(im).polygon(pts, fill=color + (255,))
    return np.array(im)


def card(w, h, color):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    g = np.linspace(1.12, .9, h)[:, None, None] * np.array(color)
    body = Image.fromarray(np.clip(np.repeat(g, w, 1), 0, 255).astype(np.uint8), "RGB").convert("RGBA")
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], w // 10, fill=255)
    im.paste(body, (0, 0), m)
    return np.array(im)


def cursor(size):
    im = Image.new("RGBA", (size, int(size * 1.5)), (0, 0, 0, 0))
    pts = [(2, 2), (2, size * 1.2), (size * .3, size * .93), (size * .52, size * 1.42), (size * .72, size * 1.32),
           (size * .5, size * .86), (size * .92, size * .86)]
    ImageDraw.Draw(im).polygon(pts, fill=(255, 255, 255, 255), outline=(20, 20, 20, 255), width=3)
    return np.array(im)


def dashed_box(frame, x0, y0, x1, y1, occl):
    lay = np.zeros(frame.shape[:2], np.uint8)
    for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        n = max(1, int(math.dist(a, b) // 22))
        for i in range(n):
            p = lambda u: (int(a[0] + (b[0] - a[0]) * u), int(a[1] + (b[1] - a[1]) * u))
            cv2.line(lay, p(i / n), p((i + .55) / n), 255, 3, cv2.LINE_AA)
    al = (lay / 255 * (1 - occl))[..., None]
    frame[:] = frame * (1 - al) + 255 * al


def readable(p, mask, cx, cy, w, h):
    """Decided once per phrase: can a word of this size sit behind the person and still be read?"""
    if "behind" not in p:
        H, W = mask.shape
        area = mask[max(0, int(cy - h / 2)):int(cy + h / 2), max(0, int(cx - w / 2)):int(cx + w / 2)]
        p["behind"] = area.size > 0 and float(area.mean()) < .42
    return p["behind"]


# ---------------------------------------------------------------- looks
ZOOM = {"giant": 1.0, "hero": 1.0, "arc": 1.2, "stack": 1.04, "side": 1.12, "sweep": 1.08, "badge": 1.14, "cards": 1.0}


def choose(phrases, track, fps, matte, W, H):
    """Pick a look per phrase from what the picture leaves room for. Never the same twice in a row."""
    order = ["hero", "arc", "side", "stack", "hero", "sweep", "badge"]
    used, prev, turn = {}, None, 0
    for n, p in enumerate(phrases):
        i = min(len(track) - 1, int(p["words"][0]["s"] * fps))
        cx, cy, fw, fh = track[i]
        ws = p["words"]
        key = ws[keyword(ws)]["w"]
        head_top = cy - fh * .95
        ok = {
            "hero": len(key) >= 3,
            "arc": fh < .26 and len(ws) >= 2 and head_top > .07,
            "side": fw < .42 and len(ws) >= 2,
            "stack": len(ws) >= 2,
            "sweep": len(ws) >= 3,
            "badge": fw < .34 and 2 <= len(ws),
        }
        look = p["look"]
        if look is None:
            if n == 0 and len(ws) <= 3:
                look = "giant"
            elif n == len(phrases) - 1:
                look = "hero"
            else:
                cands = [order[(turn + k) % len(order)] for k in range(len(order))]
                cands = [c for c in cands if ok[c] and c != prev]
                look = min(cands, key=lambda c: used.get(c, 0)) if cands else "stack"
                turn += 1
        if look not in ZOOM:
            sys.exit(f"Unknown look [{look}] in the script. Use one of: {', '.join(ZOOM)}")
        p["look"], prev = look, look
        used[look] = used.get(look, 0) + 1
    return phrases


def draw(canvas, mask, p, t, face, st):
    """Draw one phrase. canvas: zoomed float BGR frame, mask: zoomed person mask, face in canvas pixels."""
    H, W = canvas.shape[:2]
    fx, fy, fw, fh = face
    ws, look = p["words"], p["look"]
    k = keyword(ws)
    key, t0 = ws[k], ws[0]["s"]
    white, accent, grad = (255, 255, 255), st["accent"], st["grad"]
    col = [accent if i == k else white for i in range(len(ws))]
    rest = [w for i, w in enumerate(ws) if i != k]
    age = t - t0
    head_top = fy - fh * .95

    if look == "giant":
        out = ease((t - ws[-1]["s"] - .35) / .3)
        lines = [dict(w, s=w["s"]) for w in ws]
        widest = max(font("text", 100).getlength(w["w"]) for w in ws)
        size = min(W * .92 / widest * 100, H * .62 / len(ws))
        y = H * .64 - size * .86 * len(ws) / 2
        for i, w in enumerate(lines):
            if t >= w["s"]:
                u = ease((t - w["s"]) / .25)
                paste(canvas, sprite(w["w"].capitalize(), "text", size, white), W / 2, y + size * .86 * (i + .5),
                      (1.9 - .9 * u) * (1 + out * .5), 0, 1 - out, 30 * (1 - u) + 24 * out)

    elif look == "hero":
        word = key["w"].upper()
        size = min(W * .92 / max(1, font("big", 400).getlength(word)) * 400, H * .2)
        th = size * 1.05 * 1.25
        cy = max(H * .05 + th / 2 + size * .25, head_top - th * .08)
        wid = font("big", size).getlength(word)
        behind = readable(p, mask, W / 2, cy, wid, th * .8)
        if not behind:  # close-up: the head would hide the word, so it goes in front, below the face
            cy = H * .76
        if t >= key["s"] - .02:
            u = ease((t - key["s"]) / .3)
            s = sprite(word, "big", size, grad, 1.25, tuple(int(c * .5) for c in accent))
            paste(canvas, s, W / 2, cy + (1 - u) * th * .5, 1 + .03 * age, 0, u, 14 * (1 - u), mask if behind else None)
            if st["phrase"] % 2 == 0 and behind:
                dashed_box(canvas, W / 2 - wid / 2 - 14, cy - th * .5, W / 2 + wid / 2 + 14, cy + th * .5, mask)
        if rest:
            sm = min(size * .28, W * .06)
            step = W * .86 / max(1, len(rest))
            for i, w in enumerate(rest):
                if t >= w["s"]:
                    sc, bl, al = pop(t - w["s"])
                    x = W / 2 if len(rest) == 1 else W * .07 + step * (i + .5)
                    paste(canvas, sprite(w["w"], "text", sm, white), x, cy - th * .5 - sm * .55, sc, 0, al, bl)

    elif look == "arc":
        r = max(fh, fw * 1.2) * 1.12
        ang = lambda d: (fx + r * 1.15 * math.cos(d), fy + r * math.sin(d))
        a0, am, a1 = ang(math.radians(-172)), ang(math.radians(-90)), ang(math.radians(-8))
        ctrl = (2 * am[0] - (a0[0] + a1[0]) / 2, 2 * am[1] - (a0[1] + a1[1]) / 2)
        on_path(canvas, ws, (a0, ctrl, a1), max(W * .064, fw * .28), t, col, mask, center=True)

    elif look == "stack":
        size = W * .11
        total = size * .86 * (len(ws) + .55)
        top = min(H * .9 - total, max(fy + fh * 1.1, H * .6))
        stack(canvas, ws, W / 2, top, size, t, col, W, key=k)

    elif look == "side":
        left = mask[:, :W // 3].mean() < mask[:, -W // 3:].mean()
        if "side" not in p:
            p["side"] = left
        left = p["side"]
        if rest:
            x = W * .07 if left else W * .93
            stack(canvas, rest, x, max(H * .1, fy - fh * .6), W * .085, t, [white] * len(rest), W,
                  align="l" if left else "r")
        if t >= key["s"]:
            word = key["w"].upper()
            size = min(W * .66 / max(1, font("big", 400).getlength(word)) * 400, H * .13)
            wid = font("big", size).getlength(word)
            u = ease((t - key["s"]) / .3)
            x = W - wid / 2 - W * .02 if left else wid / 2 + W * .02
            y = min(H * .76, max(H * .6, fy + fh * 1.7))
            behind = readable(p, mask, x, y, wid, size)
            x += (1 - u) * W * .25 * (1 if left else -1)
            paste(canvas, sprite(word, "big", size, grad, 1.3, tuple(int(c * .5) for c in accent)),
                  x, y, 1, 0, u, 12 * (1 - u), mask if behind else None)

    elif look == "sweep":
        y = min(H * .84, max(H * .68, fy + fh * 2.0))
        path = ((-W * .02, y - H * .02), (W * .45, y + H * .11), (W * 1.02, y - H * .08))
        u = ease(age / .5)
        line = np.array([bezier(path, v) + (0, W * .065) for v in np.linspace(0, u, 60)]).astype(np.int32)
        over = np.zeros(canvas.shape[:2], np.uint8)
        for i in range(len(line) - 1):
            cv2.line(over, tuple(line[i]), tuple(line[i + 1]), 255,
                     max(2, int(W * .016 * math.sin(math.pi * (i + 1) / len(line)))), cv2.LINE_AA)
        soft = cv2.GaussianBlur(over, (0, 0), 9) / 255 * .8
        a = np.clip(over / 255 + soft, 0, 1)[..., None]
        canvas[:] = canvas * (1 - a) + np.array(accent[::-1]) * a
        on_path(canvas, ws, path, W * .082, t, col)

    elif look == "badge":
        right = mask[:, -W // 3:].mean() <= mask[:, :W // 3].mean()
        if "side" not in p:
            p["side"] = right
        right = p["side"]
        rad = int(W * .17)
        cx, cy = (W * .81 if right else W * .19), min(H * .66, max(H * .3, fy + fh * 1.3))
        if t >= key["s"]:
            u = ease((t - key["s"]) / .25)
            paste(canvas, star(accent, rad), cx, cy, 1.5 - .5 * u, 14 * math.sin(t * 2.2), u)
            word = key["w"].upper()
            size = min(rad * 1.35 / max(1, font("big", 200).getlength(word)) * 200, rad * .75)
            paste(canvas, sprite(word, "big", size, white, 1.15), cx, cy, 1.5 - .5 * u, -8, u)
        if rest:
            on_path(canvas, rest, ((W * .03, H * .84), (W * .5, H * .93), (W * .97, H * .78)), W * .075, t,
                    [white] * len(rest), center=True)

    elif look == "cards":
        cw, ch = int(W * .34), int(W * .26)
        top = max(H * .06, head_top - ch * 1.2)
        for i, w in enumerate(ws[:4]):
            if t < w["s"]:
                continue
            u = ease((t - w["s"]) / .25)
            x = W * (.81 if i % 2 else .19)
            y = top + ch / 2 + (i // 2) * (ch + W * .025)
            paste(canvas, card(cw, ch, accent), x, y, .7 + .3 * u, 0, u, 0, mask)
            label = w["w"]
            size = min(cw * .82 / max(1, font("text", 100).getlength(label)) * 100, ch * .26)
            paste(canvas, sprite(label, "text", size, white), x, y, .7 + .3 * u, 0, u)
        move = ease((t - t0) / 1.6)
        paste(canvas, cursor(int(W * .035)), W * (.35 + .35 * move), top + ch * (.6 + .8 * math.sin(move * 2.6)),
              occl=mask)


def bands(canvas, t):
    """Short sliced-stripe glitch at a phrase change."""
    H, W = canvas.shape[:2]
    rng = np.random.default_rng(int(t * 30))
    for _ in range(6):
        y, h = int(rng.integers(0, H - 90)), int(rng.integers(20, 90))
        canvas[y:y + h] = np.roll(canvas[y:y + h], int(rng.integers(-90, 90)), axis=1) * 1.12


def end_card(W, H, t, brand, tagline, accent):
    f = np.zeros((H, W, 3), np.float32)
    u = ease(t / .6)
    size = min(W * .8 / max(1, font("big", 300).getlength(brand)) * 300, H * .12)
    paste(f, sprite(brand, "big", size, ((255, 255, 255), accent), 1.1, accent), W / 2, H * .46, 2.2 - 1.2 * u, 0, u,
          25 * (1 - u))
    if tagline and t > .5:
        sm = min(W * .045, W * .85 / max(1, font("text", 100).getlength(tagline)) * 100)
        paste(f, sprite(tagline, "text", sm, (255, 255, 255)), W / 2, H * .46 + size * .95, alpha=ease((t - .5) / .4))
    return f


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src"); ap.add_argument("out"); ap.add_argument("--script"); ap.add_argument("--brand")
    ap.add_argument("--tagline", default=""); ap.add_argument("--accent", default="#FF9A00")
    ap.add_argument("--matte-step", type=int, default=2); ap.add_argument("--matte-cache")
    ap.add_argument("--mirror", action="store_true"); ap.add_argument("--subscribe-text", default="")
    a = ap.parse_args()

    cap = cv2.VideoCapture(a.src)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    proxies = []
    W = H = 0
    try:
        while True:
            ok, f = cap.read()
            if not ok:
                break
            if a.mirror:
                f = cv2.flip(f, 1)
            if not proxies:
                h, w = f.shape[:2]
                W = min(1080, w) // 2 * 2
                H = int(round(h * W / w)) // 2 * 2
            pw = min(540, W)
            ph = max(2, int(round(H * pw / W)))
            proxies.append(cv2.resize(f, (pw, ph), interpolation=cv2.INTER_AREA))
    finally:
        cap.release()
    if not proxies:
        sys.exit("Could not read the video.")
    dur = len(proxies) / fps

    if a.script:
        phrases = phrases_from_script(a.script, dur, onsets(a.src))
    else:
        words = speech_words(a.src)
        if len(words) < dur:  # under one word a second: music or lyrics, not someone talking
            sys.exit(f"Only {len(words)} spoken words found in {dur:.0f}s. Write the lines in a text file and pass "
                     "--script lines.txt (see the top of kinetic.py).")
        phrases = phrases_from_speech(words, dur)
        print("heard:", " ".join(x["w"] for x in words))

    print("analysing faces and cutting out the person...", flush=True)
    track = face_track(proxies, fps)
    matte = Matte(max(1, a.matte_step), a.matte_cache)
    matte.build(proxies)
    choose(phrases, track, fps, matte, W, H)
    proxies.clear()
    for p in phrases:
        print(f"  {p['words'][0]['s']:5.2f}s {p['look']:6s} {' '.join(x['w'] for x in p['words'])}")

    accent = rgb(a.accent)
    light = tuple(min(255, int(c * .6 + 255 * .4)) for c in accent)
    st = {"accent": accent, "grad": (light, accent), "phrase": 0}

    draw_cta_fn = None
    if a.subscribe_text:
        backend_root = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
        if backend_root not in sys.path:
            sys.path.insert(0, backend_root)
        try:
            from app.services.fx_renderer import _draw_subscribe_cta
            draw_cta_fn = _draw_subscribe_cta
        except Exception:
            draw_cta_fn = None

    n_src = len(track)
    total = n_src + (int(2.6 * fps) if a.brand else 0)
    if a.brand:
        audio_args = ["-af", f"apad,atrim=0:{total / fps:.3f}", "-c:a", "aac", "-b:a", "192k", "-t", f"{total / fps:.3f}"]
    else:
        audio_args = ["-c:a", "copy"]
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", f"{fps:.6f}",
        "-i", "-", "-i", a.src, "-map", "0:v:0", "-map", "1:a:0?",
        "-sws_flags", "lanczos+accurate_rnd+full_chroma_int+full_chroma_inp",
        "-c:v", "libx264", "-preset", "medium", "-crf", "14", "-profile:v", "high",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-pix_fmt", "yuv420p", *audio_args, "-movflags", "+faststart", a.out,
    ]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE, **_WIN_FLAGS)
    starts = [p["words"][0]["s"] for p in phrases]
    zprev = 1.0
    cur_z = 1.0
    last = -1
    cap2 = cv2.VideoCapture(a.src)
    i = 0
    try:
        while i < n_src:
            ok, raw_f = cap2.read()
            if not ok:
                break
            if a.mirror:
                raw_f = cv2.flip(raw_f, 1)
            if raw_f.shape[1] != W or raw_f.shape[0] != H:
                frame = cv2.resize(raw_f, (W, H), interpolation=cv2.INTER_LANCZOS4)
            else:
                frame = raw_f
            t = i / fps
            n = max([k for k, s in enumerate(starts) if s <= t + 1e-6], default=-1)
            p = phrases[n] if n >= 0 else None
            st["phrase"] = n
            cx, cy, fw, fh = track[i]
            if n != last:
                zprev, last = cur_z, n
            if p:
                age = t - starts[n]
                max_z = 1.08 if W <= 768 else ZOOM[p["look"]]
                z = min(max_z, max(1.0, .3 / max(fh, .05)))  # never punch in on an existing close-up
                cur_z = zprev + (z - zprev) * ease(age / .14) + .006 * age
            z = max(1.0, cur_z)
            mask = matte.get(i, W, H)
            if z > 1.003:
                ax, ay = cx * W, min(cy, .5) * H
                M = np.float32([[z, 0, ax * (1 - z)], [0, z, ay * (1 - z)]])
                frame = cv2.warpAffine(frame, M, (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT_101)
                mask = cv2.warpAffine(mask, M, (W, H), borderMode=cv2.BORDER_REPLICATE)
            else:
                M = np.float32([[1, 0, 0], [0, 1, 0]])
            canvas = frame.astype(np.float32)
            if p:
                face = (z * cx * W + M[0, 2], z * cy * H + M[1, 2], z * fw * W, z * fh * H)
                draw(canvas, mask, p, t, face, st)
                if n and n % 3 == 0 and t - starts[n] < .14:
                    bands(canvas, t)
            out_u8 = np.clip(canvas, 0, 255).astype(np.uint8)
            if draw_cta_fn is not None and a.subscribe_text and dur > 1.0 and t >= max(0.0, dur - 2.5):
                cta_prog = (t - max(0.0, dur - 2.5)) / max(0.1, dur - max(0.0, dur - 2.5))
                out_u8 = draw_cta_fn(out_u8, a.subscribe_text, cta_prog)
            ff.stdin.write(np.ascontiguousarray(out_u8).tobytes())
            if i % 90 == 0:
                print(f"  render {i}/{n_src}", flush=True)
            i += 1
    finally:
        cap2.release()
    for j in range(total - i if a.brand else 0):
        ff.stdin.write(np.clip(end_card(W, H, j / fps, a.brand, a.tagline, accent), 0, 255).astype(np.uint8).tobytes())
    ff.stdin.close()
    if ff.wait():
        sys.exit("ffmpeg failed")
    print("wrote", a.out)


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    main()
