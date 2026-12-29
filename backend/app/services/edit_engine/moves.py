"""Classic editing moves. Time moves change which source frame is shown (length and audio stay the same)."""
import math, os
import cv2, numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
TIME = ("freeze", "speed_ramp", "rewind", "boomerang", "stutter")
LOOKS = ("boomerang", "stutter", "breakout", "freeze", "clone", "spotlight", "magnify", "grid", "shake", "rgb_glitch", "rewind",
         "bg_swap", "parallax", "face_tag", "neon", "double_exposure", "comic", "duotone", "vhs", "old_film",
         "particles", "mirror", "tilt_shift", "iris", "tile_flip", "before_after",
         "phone_mockup", "headline_wall", "doodle_boil", "cover_story", "glass_type", "paper_cut", "pull_back")
NEEDS_MASK = ("breakout", "freeze", "clone", "spotlight", "bg_swap", "parallax", "neon", "double_exposure",
              "headline_wall", "doodle_boil", "cover_story", "paper_cut", "particles")


def ease(x):
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def source_index(events, i, fps):
    """Which source frame to show at output frame i."""
    t = i / fps
    for e in events:
        if e["type"] in TIME and e["start"] <= t < e["end"]:
            d = e["end"] - e["start"]
            u = (t - e["start"]) / d
            if e["type"] == "freeze":
                s = 0.0
            elif e["type"] == "speed_ramp":      # quick, slow motion in the middle, quick
                s = u + .75 * math.sin(2 * math.pi * u) / (2 * math.pi)
            elif e["type"] == "boomerang":       # there and back, twice
                s = .3 * (1 - abs((u * 4) % 2 - 1))
            elif e["type"] == "stutter":         # each moment repeats in small jumps
                s = math.floor(u * 6) / 6 + ((u * 18) % 1) / 18
            else:                                # forward, jump back, race to catch up
                s = float(np.interp(u, [0, .4, .65, 1], [0, .4, .05, 1]))
            return int(round((e["start"] + s * d) * fps))
    return i


def _ring(mask, px):
    hard = (mask[..., 0] > .5).astype(np.uint8)
    return (cv2.dilate(hard, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (px, px))) - hard)[..., None]


def breakout(f, mask, e, t, k):
    """The picture shrinks into a crisp frame while her head and shoulders pop out above it in 3D."""
    H, W = f.shape[:2]
    if "_top" not in e:
        if e.get("face"):
            # Place top frame bar just below her chin/neck so her entire head & hair break out cleanly in 3D
            e["_top"] = float(np.clip(e["face"][3] + .04, .22, .48))
        else:
            rows = np.where((mask[..., 0] > .5).mean(1) > .03)[0]
            head = rows[0] / H if len(rows) else .15
            e["_top"] = min(.48, head + .18)
    x0, x1 = int(W * .085 * k), int(W * (1 - .085 * k))
    y0, y1 = int(H * e["_top"] * k), int(H * (1 - .065 * k))
    back = cv2.resize(cv2.GaussianBlur(cv2.resize(f, (W // 6, H // 6)), (0, 0), 4), (W, H)).astype(np.float32)
    out = back * (1 - .62 * k)
    out[y0:y1, x0:x1] = f[y0:y1, x0:x1]
    cv2.rectangle(out, (x0, y0), (x1, y1), (255, 255, 255), max(2, int(W * .012 * k)), cv2.LINE_AA)
    a = mask.copy()
    a[y1:] = 0
    return (out * (1 - a) + f * a).astype(np.uint8)


def freeze(f, mask, e, t, k):
    """Stop the moment: she becomes a sticker over a grey backdrop, with a name tag."""
    H, W = f.shape[:2]
    age = t - e["start"]
    u = ease(age / .25)
    grey = cv2.cvtColor(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR) * .55
    z = 1 + .07 * u
    M = np.float32([[z, 0, (1 - z) * W / 2], [0, z, (1 - z) * H * .75]])
    person = cv2.warpAffine(f, M, (W, H), borderMode=cv2.BORDER_REFLECT)
    m = cv2.warpAffine(mask[..., 0], M, (W, H))[..., None]
    out = np.where(_ring(m, int(W * .022) | 1) > 0, 250.0, grey)
    out = out * (1 - m) + person * m
    label = e.get("label", "")
    if label:
        im = Image.fromarray(out.astype(np.uint8)[..., ::-1].copy())
        d = ImageDraw.Draw(im)
        font = ImageFont.truetype(os.path.join(HERE, "fonts", "Montserrat[wght].ttf"), int(W * .065))
        font.set_variation_by_axes([800])
        tw = d.textlength(label, font=font)
        x, y = (W - tw) / 2, H * .83 + (1 - u) * H * .1
        d.rounded_rectangle([x - 30, y - 16, x + tw + 30, y + W * .065 + 30], 18, fill=(255, 255, 255))
        d.text((x, y), label, font=font, fill=(20, 20, 20))
        out = np.array(im)[..., ::-1].astype(np.float32)
    flash = max(0, 1 - age / .18)
    return (out * (1 - flash) + 255 * flash).astype(np.uint8)


def clone(f, mask, e, t, k):
    """Two more of her slide out to the sides, behind the real one."""
    H, W = f.shape[:2]
    out = f.astype(np.float32)
    for side in (-1, 1):
        M = np.float32([[1, 0, side * W * .31 * k], [0, 1, 0]])
        g = cv2.warpAffine(f, M, (W, H), borderMode=cv2.BORDER_REPLICATE)
        a = cv2.warpAffine(mask[..., 0], M, (W, H))[..., None] * (1 - mask) * min(1, k * 2)
        out = out * (1 - a) + g * a
    return out.astype(np.uint8)


def spotlight(f, mask, e, t, k):
    H, W = f.shape[:2]
    inner = cv2.erode(mask[..., 0], np.ones((9, 9), np.uint8))
    soft = cv2.GaussianBlur(inner, (0, 0), W * .008)[..., None]
    lit = np.clip(np.maximum(mask * .6, soft), 0, 1)
    return np.clip(f * (1 - k * .72 * (1 - lit)), 0, 255).astype(np.uint8)


def magnify(f, mask, e, t, k):
    """A round close-up of her face beside her."""
    H, W = f.shape[:2]
    try:
        from .faces import face as find
    except ImportError:
        from faces import face as find  # follow her: the face moves and the shot can change
    found = find(cv2.resize(f, (540, int(540 * H / W))))
    if found:
        e["face"] = found["box"]
    elif "face" not in e:
        return f
    x0, y0, x1, y1 = e["face"]
    r = int(W * .19 * ease((t - e["start"]) / .3) * min(1, k * 2))
    if r < 8:
        return f
    fx, fy = int((x0 + x1) / 2 * W), int((y0 + y1) / 2 * H)
    side = int(max((x1 - x0) * W, (y1 - y0) * H) * .75)
    pad = cv2.copyMakeBorder(f, side, side, side, side, cv2.BORDER_REFLECT)
    crop = cv2.resize(pad[fy:fy + 2 * side, fx:fx + 2 * side], (2 * r, 2 * r), interpolation=cv2.INTER_CUBIC)
    if "_cx" not in e:                          # pick a side once, so it does not jump
        e["_cx"] = .76 if fx < W / 2 else .24
    cx = int(W * e["_cx"])
    cy = int(min(H * .78, fy + H * .3))
    out = f.copy()
    cv2.line(out, (fx, int(y1 * H)), (cx, cy - r), (255, 255, 255), 4, cv2.LINE_AA)
    circle = np.zeros((2 * r, 2 * r), np.uint8)
    cv2.circle(circle, (r, r), r - 1, 255, -1, cv2.LINE_AA)
    roi = out[cy - r:cy + r, cx - r:cx + r]
    a = circle[..., None] / 255
    roi[:] = roi * (1 - a) + crop * a
    cv2.circle(out, (cx, cy), r, (255, 255, 255), 8, cv2.LINE_AA)
    return out


def grid(f, mask, e, t, k):
    """Four tiles pop in one after another, each with its own colour treatment."""
    H, W = f.shape[:2]
    small = cv2.resize(f, (W // 2, H // 2))
    grey = cv2.cvtColor(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    tiles = [small, grey, cv2.convertScaleAbs(small * np.float32([.85, .95, 1.15])),
             cv2.convertScaleAbs(small * np.float32([1.15, 1.0, .85]))]
    out = f.copy()
    step = (e["end"] - e["start"]) / 6
    for n, tile in enumerate(tiles):
        if t - e["start"] >= n * step:
            y, x = (n // 2) * (H // 2), (n % 2) * (W // 2)
            out[y:y + H // 2, x:x + W // 2] = tile
            cv2.rectangle(out, (x, y), (x + W // 2, y + H // 2), (255, 255, 255), 6)
    return out


def shake(f, mask, e, t, k):
    H, W = f.shape[:2]
    age = t - e["start"]
    amp = W * .03 * math.exp(-age / .35)
    M = np.float32([[1.07, 0, -.035 * W + amp * math.sin(age * 71)], [0, 1.07, -.035 * H + amp * math.cos(age * 53)]])
    return cv2.warpAffine(f, M, (W, H), borderMode=cv2.BORDER_REFLECT)


def rgb_glitch(f, mask, e, t, k):
    H, W = f.shape[:2]
    rng = np.random.default_rng(int(t * 12))
    if rng.random() < .35:
        return f
    s = int(W * .018 * (.4 + rng.random()))
    out = f.copy()
    out[..., 2] = np.roll(f[..., 2], s, axis=1)
    out[..., 0] = np.roll(f[..., 0], -s, axis=1)
    for _ in range(5):
        y, h = int(rng.integers(0, H - 80)), int(rng.integers(10, 80))
        out[y:y + h] = np.roll(out[y:y + h], int(rng.integers(-60, 60)), axis=1)
    return out


def rewind(f, mask, e, t, k):
    """Tape look while the picture runs backwards."""
    u = (t - e["start"]) / (e["end"] - e["start"])
    if not .4 <= u < .65:
        return f
    H, W = f.shape[:2]
    out = f.copy()
    out[..., 2] = np.roll(f[..., 2], 9, axis=1)
    out[(np.arange(H) + int(t * 600)) % 14 < 4] = (out[(np.arange(H) + int(t * 600)) % 14 < 4] * .7).astype(np.uint8)
    for x in (int(W * .09), int(W * .14)):
        cv2.fillPoly(out, [np.int32([[x, H * .09], [x + W * .05, H * .07], [x + W * .05, H * .11]])], (255, 255, 255))
    return out


def _mix(f, out, k):
    return cv2.addWeighted(f, 1 - k, np.clip(out, 0, 255).astype(np.uint8), k, 0)


def bg_swap(f, mask, e, t, k):
    """New backdrop: your picture (e["image"]) or a studio gradient."""
    H, W = f.shape[:2]
    if "_bg" not in e:
        img = cv2.imread(e["image"]) if e.get("image") else None
        if img is None:
            yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
            glow = np.exp(-(((xx - W / 2) / (W * .6)) ** 2 + ((yy - H * .35) / (H * .4)) ** 2))[..., None]
            img = np.float32([45, 25, 60]) + glow * np.float32([110, 80, 190])
        else:
            z = max(W / img.shape[1], H / img.shape[0])
            img = cv2.resize(img, None, fx=z, fy=z)
            img = img[(img.shape[0] - H) // 2:][:H, (img.shape[1] - W) // 2:][:, :W]
        e["_bg"] = img.astype(np.float32)
    return _mix(f, e["_bg"] * (1 - mask) + f * mask, k)


def parallax(f, mask, e, t, k):
    """3D feel: the background grows and drifts while she stays put."""
    H, W = f.shape[:2]
    u = ease((t - e["start"]) / max(0.05, e["end"] - e["start"]))
    z = 1 + .11 * u
    hole = cv2.dilate((mask[..., 0] > .4).astype(np.uint8), np.ones((21, 21), np.uint8))
    small = cv2.resize(f, (W // 4, H // 4))
    filled = cv2.inpaint(small, cv2.resize(hole, (W // 4, H // 4), interpolation=cv2.INTER_NEAREST), 5, cv2.INPAINT_TELEA)
    filled = cv2.resize(filled, (W, H))
    plate = np.where(hole[..., None] > 0, filled, f)     # erase her from the back layer first
    M = np.float32([[z, 0, (1 - z) * W / 2 + W * .018 * u], [0, z, (1 - z) * H / 2]])
    plate = cv2.warpAffine(plate, M, (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT_101)
    # Subtle depth blur on moving backdrop makes the 3D plane separation unmistakable
    plate = cv2.GaussianBlur(plate, (0, 0), max(1.2, W * .003 * u))
    return _mix(f, plate * (1 - mask) + f * mask, k)


def face_tag(f, mask, e, t, k):
    """A label with a pointer that follows her face."""
    try:
        from .faces import face as find
    except ImportError:
        from faces import face as find
    H, W = f.shape[:2]
    found = find(cv2.resize(f, (540, int(540 * H / W))))
    if found:
        b = np.array(found["box"])
        e["_b"] = b if "_b" not in e else e["_b"] * .6 + b * .4
    if "_b" not in e or not e.get("label"):
        return f
    x0, y0, x1, y1 = e["_b"]
    out = f.copy()
    ax, ay = int(x1 * W), int(y0 * H)
    font = cv2.FONT_HERSHEY_DUPLEX
    scale = W / 500
    (tw, th), _ = cv2.getTextSize(e["label"], font, scale, 2)
    bx = max(20, min(W - tw - 40, ax + int(W * .08)))
    by = max(th + 40, ay - int(H * .05))
    cv2.circle(out, (ax, ay), 9, (255, 255, 255), -1, cv2.LINE_AA)
    cv2.line(out, (ax, ay), (bx, by), (255, 255, 255), 3, cv2.LINE_AA)
    cv2.rectangle(out, (bx - 16, by - th - 22), (bx + tw + 16, by + 12), (255, 255, 255), -1)
    cv2.putText(out, e["label"], (bx, by - 4), font, scale, (25, 25, 25), 2, cv2.LINE_AA)
    return _mix(f, out, k)


def neon(f, mask, e, t, k):
    """Glowing outline that changes colour, on a dimmed backdrop."""
    hsv = np.uint8([[[int(t * 70) % 180, 230, 255]]])
    col = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)[0, 0].astype(np.float32)
    ring = _ring(mask, 15)[..., 0].astype(np.float32)
    glow = np.clip(cv2.GaussianBlur(ring, (0, 0), 14) * 2.2 + ring, 0, 1)[..., None]
    dim = f * (mask + (1 - mask) * .4)
    return _mix(f, dim * (1 - glow) + col * glow, k)


def double_exposure(f, mask, e, t, k):
    """A huge soft copy of her blended into the backdrop."""
    H, W = f.shape[:2]
    M = np.float32([[2.0, 0, -W * .5 + (t - e["start"]) * 25], [0, 2.0, -H * .3]])
    big = cv2.warpAffine(f, M, (W, H), borderMode=cv2.BORDER_REFLECT)
    big = cv2.cvtColor(cv2.cvtColor(big, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR).astype(np.float32)
    screen = 255 - (255 - f.astype(np.float32) * .6) * (255 - big * .55) / 255
    return _mix(f, screen * (1 - mask) + f * mask, k)


def comic(f, mask, e, t, k):
    H, W = f.shape[:2]
    small = cv2.resize(f, (W // 2, H // 2))
    flat = cv2.bilateralFilter(cv2.bilateralFilter(small, 9, 40, 7), 9, 40, 7)
    flat = (flat // 20) * 20 + 10
    g = cv2.medianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), 5)
    lines = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 11, 8)
    return _mix(f, cv2.resize(cv2.bitwise_and(flat, flat, mask=lines), (W, H)), k)


def duotone(f, mask, e, t, k):
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32)[..., None] / 255
    dark, light = np.float32([90, 20, 50]), np.float32([120, 200, 255])
    return _mix(f, dark + (light - dark) * g, k)


def vhs(f, mask, e, t, k):
    H, W = f.shape[:2]
    out = cv2.resize(cv2.resize(f, (W // 3, H // 2)), (W, H))
    out[..., 2] = np.roll(out[..., 2], 6, axis=1)
    out = out.astype(np.float32) * .95 + 12
    out[::4] *= .78
    y = int((t * 420) % (H - 60))
    out[y:y + 40] = np.roll(out[y:y + 40], 22, axis=1) + 30
    out = np.clip(out, 0, 255).astype(np.uint8)
    cv2.putText(out, "PLAY >", (int(W * .07), int(H * .08)), cv2.FONT_HERSHEY_SIMPLEX, W / 700, (255, 255, 255), 3, cv2.LINE_AA)
    return _mix(f, out, k)


def old_film(f, mask, e, t, k):
    H, W = f.shape[:2]
    rng = np.random.default_rng(int(t * 18))
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32)
    out = np.stack([g * .82, g * .95, g * 1.06], -1) * (.92 + .12 * rng.random())
    out += cv2.resize(rng.normal(0, 14, (H // 2, W // 2)).astype(np.float32), (W, H))[..., None]
    out = np.clip(out, 0, 255).astype(np.uint8)
    for _ in range(3):
        x = int(rng.integers(W))
        cv2.line(out, (x, 0), (x + int(rng.integers(-15, 15)), H), (200, 210, 215), 1)
    return _mix(f, out, k)


def particles(f, mask, e, t, k):
    """e["kind"]: petals, snow or bokeh. They drift down and avoid the face."""
    H, W = f.shape[:2]
    kind = e.get("kind", "petals")
    rng = np.random.default_rng(7)
    layer = np.zeros_like(f)
    x0, y0, x1, y1 = e.get("face", [.32, .14, .68, .44])
    for _ in range(45 if kind != "bokeh" else 22):
        x, y, speed, size = rng.random(4)
        yy = (y + (t * (.08 + .12 * speed)) * (-1 if kind == "bokeh" else 1)) % 1
        xx = (x + .03 * math.sin(t * 2 + speed * 9)) % 1
        if x0 < xx < x1 and y0 < yy < y1:
            continue
        c = (int(xx * W), int(yy * H))
        if kind == "snow":
            cv2.circle(layer, c, int(3 + 7 * size), (255, 250, 245), -1, cv2.LINE_AA)
        elif kind == "bokeh":
            cv2.circle(layer, c, int(18 + 40 * size), (60, 140, 190), -1, cv2.LINE_AA)
        else:
            cv2.ellipse(layer, c, (int(8 + 12 * size), int(5 + 6 * size)), t * 90 * speed + x * 360, 0, 360,
                        (190, 160, 255), -1, cv2.LINE_AA)
    if kind == "bokeh":
        layer = cv2.GaussianBlur(layer, (0, 0), 5)
    bg_keep = (1.0 - 0.88 * mask) if mask is not None else 1.0
    if kind == "bokeh":
        return cv2.add(f, (layer.astype(np.float32) * (0.8 * k) * bg_keep).astype(np.uint8))
    a = (layer.max(axis=2, keepdims=True) > 0) * 0.8 * k * bg_keep
    return (f * (1 - a) + layer * a).astype(np.uint8)


def mirror(f, mask, e, t, k):
    H, W = f.shape[:2]
    x0, _, x1, _ = e.get("face", [.35, 0, .65, 0])
    cx = int((x0 + x1) / 2 * W)
    M = np.float32([[1, 0, W * .25 - cx], [0, 1, 0]])
    half = cv2.warpAffine(f, M, (W, H), borderMode=cv2.BORDER_REFLECT)[:, :W // 2]
    return _mix(f, np.hstack([half, half[:, ::-1]]), k)


def tilt_shift(f, mask, e, t, k):
    """Sharp band across the face, soft above and below."""
    H, W = f.shape[:2]
    _, y0, _, y1 = e.get("face", [0, .2, 0, .4])
    mid = (y0 + y1) / 2
    d = np.abs(np.arange(H) / H - mid)
    a = np.clip((d - .15) / .2, 0, 1)[:, None, None]
    soft = cv2.GaussianBlur(f, (0, 0), 12)
    return _mix(f, f * (1 - a) + soft * a, k)


def iris(f, mask, e, t, k):
    """Circle closes in on her face."""
    H, W = f.shape[:2]
    x0, y0, x1, y1 = e.get("face", [.35, .15, .65, .35])
    u = ease((t - e["start"]) / .6)
    full = math.hypot(W, H)
    r = int(full + (W * .3 - full) * u)
    hole = np.zeros((H, W), np.uint8)
    cv2.circle(hole, (int((x0 + x1) / 2 * W), int((y0 + y1) / 2 * H)), r, 255, -1, cv2.LINE_AA)
    return _mix(f, f * (hole[..., None] / 255), ease((e["end"] - t) / .25))


def tile_flip(f, mask, e, t, k):
    """The picture flips into place tile by tile."""
    H, W = f.shape[:2]
    out = np.zeros_like(f)
    ys, xs = np.linspace(0, H, 7).astype(int), np.linspace(0, W, 5).astype(int)
    for r in range(6):
        for c in range(4):
            u = ease((t - e["start"] - .05 * (r + c)) / .3)
            y0, y1, x0, x1 = ys[r], ys[r + 1], xs[c], xs[c + 1]
            w = int((x1 - x0) * u)
            if w > 1:
                x = x0 + (x1 - x0 - w) // 2
                out[y0:y1, x:x + w] = cv2.resize(f[y0:y1, x0:x1], (w, y1 - y0))
    return out


def before_after(f, mask, e, t, k):
    """A line sweeps across: flat original on one side, rich colour on the other."""
    H, W = f.shape[:2]
    u = (t - e["start"]) / (e["end"] - e["start"])
    x = int(W * (.5 - .45 * math.cos(u * math.pi * 2)))
    hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[..., 1] *= .35
    out = f.copy()
    out[:, x:] = cv2.cvtColor(np.clip(hsv, 0, 255).astype(np.uint8), cv2.COLOR_HSV2BGR)[:, x:]
    cv2.line(out, (x, 0), (x, H), (255, 255, 255), 6)
    return _mix(f, out, k)


def boomerang(f, mask, e, t, k):
    return f


def stutter(f, mask, e, t, k):
    return f


def _font(name, size, weight=None):
    f = ImageFont.truetype(os.path.join(HERE, "fonts", name), max(10, int(size)))
    if weight:
        f.set_variation_by_axes([weight])
    return f


def _fit(text, name, width, max_size, weight=None):
    probe = _font(name, 200, weight)
    return _font(name, float(min(max_size, 200 * width / max(1, probe.getlength(text)))), weight)


def phone_mockup(f, mask, e, t, k):
    """The video shrinks into a phone that floats over a soft copy of itself."""
    H, W = f.shape[:2]
    back = cv2.resize(cv2.GaussianBlur(cv2.resize(f, (W // 8, H // 8)), (0, 0), 4), (W, H)) * .6
    z = 1 - .34 * k
    w, h = int(W * z), int(H * z)
    screen = cv2.resize(f, (w, h))
    b = max(2, int(W * .022 * k))
    ph = Image.new("RGBA", (w + 2 * b, h + 2 * b), (0, 0, 0, 0))
    d = ImageDraw.Draw(ph)
    r = int(W * .09 * k) + 2
    d.rounded_rectangle([0, 0, w + 2 * b - 1, h + 2 * b - 1], r + b, fill=(18, 18, 20, 255), outline=(120, 120, 128, 255), width=3)
    hole = Image.new("L", (w, h), 0)
    ImageDraw.Draw(hole).rounded_rectangle([0, 0, w - 1, h - 1], r, fill=255)
    ph.paste(Image.fromarray(screen[..., ::-1].copy()), (b, b), hole)
    d.rounded_rectangle([(w + 2 * b) // 2 - int(w * .15), b + int(h * .012), (w + 2 * b) // 2 + int(w * .15), b + int(h * .012) + int(h * .028 * k)],
                        int(h * .014), fill=(8, 8, 10, 255))
    ph = np.array(ph)
    angle = 3.5 * k * math.sin((t - e["start"]) * 2)
    M = cv2.getRotationMatrix2D((ph.shape[1] / 2, ph.shape[0] / 2), angle, 1)
    M[0, 2] += (W - ph.shape[1]) / 2
    M[1, 2] += (H - ph.shape[0]) / 2
    ph = cv2.warpAffine(ph, M, (W, H), flags=cv2.INTER_LANCZOS4)
    a = ph[..., 3:] / 255.0
    shadow = cv2.GaussianBlur(cv2.warpAffine(a.astype(np.float32), np.float32([[1, 0, 0], [0, 1, H * .02]]), (W, H)), (0, 0), W * .025)[..., None]
    out = back * (1 - .5 * shadow)
    return (out * (1 - a) + ph[..., 2::-1] * a).astype(np.uint8)


def headline_wall(f, mask, e, t, k):
    """Rows of your headline slide across the wall behind her."""
    text = (e.get("text") or "").upper()
    if not text:
        return f
    H, W = f.shape[:2]
    if "_strip" not in e:
        font = _font("Anton-Regular.ttf", H * .085)
        unit = text + "   "
        n = int(3 * W / max(1, font.getlength(unit))) + 2
        rows = []
        for r in range(2):
            im = Image.new("L", (int(font.getlength(unit * n)), int(H * .11)), 0)
            d = ImageDraw.Draw(im)
            if r == 0:
                d.text((0, 0), unit * n, font=font, fill=255)
            else:
                d.text((0, 0), unit * n, font=font, fill=0, stroke_width=3, stroke_fill=255)
            rows.append(np.array(im))
        e["_strip"], e["_unit"] = rows, font.getlength(unit)
    layer = np.zeros((H, W), np.float32)
    rh = e["_strip"][0].shape[0]
    for r in range(H // rh + 1):
        row = e["_strip"][r % 2]
        x = int(((t * W * .12) if r % 2 else (-t * W * .12)) % e["_unit"])
        part = row[:min(rh, H - r * rh), x:x + W]
        layer[r * rh:r * rh + part.shape[0], :part.shape[1]] = part / 255
    back = f * .45
    a = layer[..., None] * .85
    back = back * (1 - a) + 245 * a
    return _mix(f, back * (1 - mask) + f * mask, k)


def doodle_boil(f, mask, e, t, k):
    """Hand-drawn outline and scribbles that wobble like a flip book."""
    H, W = f.shape[:2]
    rng = np.random.default_rng(int(t * 8))
    out = f.copy()
    contours, _ = cv2.findContours((mask[..., 0] > .5).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if contours:
        c = max(contours, key=cv2.contourArea)[::28, 0, :].astype(np.float32)
        for pad in (0, 1):
            wob = c + rng.normal(0, W * .006, c.shape) + pad * rng.normal(0, W * .004, c.shape)
            cv2.polylines(out, [wob.astype(np.int32)], False, (255, 255, 255), 5 - 2 * pad, cv2.LINE_AA)
    x0, y0, x1, y1 = e.get("face", [.35, .15, .65, .35])
    j = lambda: rng.normal(0, W * .004)
    col = (60, 220, 255)
    for cx, cy, r in ((x0 - .14, y0 - .03, .045), (x1 + .15, y0 + .04, .03), (x1 + .11, y1 + .14, .038)):
        cx, cy, r = min(.93, max(.07, cx)) * W, max(.05, cy) * H, r * W
        for i in range(8):
            a = i * math.pi / 4
            cv2.line(out, (int(cx + math.cos(a) * r * .4 + j()), int(cy + math.sin(a) * r * .4 + j())),
                     (int(cx + math.cos(a) * r + j()), int(cy + math.sin(a) * r + j())), col, 6, cv2.LINE_AA)
    pts = np.int32([[W * (.12 + .06 * i) + j(), H * .92 + (i % 2) * H * .012 + j()] for i in range(13)])
    cv2.polylines(out, [pts], False, col, 7, cv2.LINE_AA)
    return _mix(f, out, k)


def cover_story(f, mask, e, t, k):
    """Magazine cover: your title as the masthead behind her head, your cover lines lower down."""
    text = (e.get("text") or "").upper()
    if not text:
        return f
    H, W = f.shape[:2]
    u = ease((t - e["start"]) / .35)
    im = Image.new("L", (W, H), 0)
    ImageDraw.Draw(im).text((W / 2, H * .05 - (1 - u) * H * .1), text, font=_fit(text, "Anton-Regular.ttf", W * .9, H * .17), fill=255, anchor="mt")
    head = (np.array(im) / 255.0)[..., None]
    if "_ink" not in e:                        # dark masthead on a bright sky, white on a dark wall
        e["_ink"] = np.float32([35, 20, 125]) if f[:H // 5].mean() > 150 else np.float32([250, 250, 250])
    out = f * (1 - head * (1 - mask)) + e["_ink"] * head * (1 - mask)
    page = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)[..., ::-1].copy())
    d = ImageDraw.Draw(page)
    m = int(W * .035)
    d.rectangle([m, m, W - m, H - m], outline=(255, 255, 255), width=4)
    for i, line in enumerate(list(e.get("lines", []))[:3]):
        d.text((m * 2 - (1 - u) * W * .3, H * (.70 + .055 * i)), line, font=_fit(line, "Lora-Italic-Variable.ttf", W * .75, H * .042),
               fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
    rng = np.random.default_rng(3)
    x, y = W - m * 2 - int(W * .2), H - m * 2 - int(H * .05)
    d.rectangle([x - 8, y - 8, x + int(W * .2) + 8, y + int(H * .05) + 8], fill=(255, 255, 255))
    for bx in range(x, x + int(W * .2), 6):
        d.rectangle([bx, y, bx + int(rng.integers(1, 4)), y + int(H * .05)], fill=(0, 0, 0))
    return _mix(f, np.array(page)[..., ::-1], k)


def glass_type(f, mask, e, t, k):
    """Your word cut from frosted glass, below the face."""
    text = (e.get("text") or "").upper()
    if not text:
        return f
    H, W = f.shape[:2]
    face_bottom = e.get("face", [0, 0, 0, .4])[3]
    y = H * min(.8, max(.66, face_bottom + .2))
    u = ease((t - e["start"]) / .4)
    im = Image.new("L", (W, H), 0)
    ImageDraw.Draw(im).text((W / 2, y + (1 - u) * H * .05), text, font=_fit(text, "Anton-Regular.ttf", W * .92, H * .2), fill=255, anchor="mm")
    letters = np.array(im)
    a = (letters / 255.0)[..., None]
    frost = cv2.GaussianBlur(f, (0, 0), W * .02) * .72 + 255 * .28
    edge = (cv2.morphologyEx(letters, cv2.MORPH_GRADIENT, np.ones((5, 5), np.uint8)) / 255.0)[..., None]
    shade = (cv2.GaussianBlur(np.roll(letters, int(H * .008), axis=0), (0, 0), W * .012) / 255.0)[..., None]
    out = f * (1 - .45 * shade * (1 - a))
    out = out * (1 - a) + frost * a
    out = out * (1 - edge * .85) + 255 * edge * .85
    return _mix(f, out, k)


def paper_cut(f, mask, e, t, k):
    """She becomes a torn-paper cut-out on crumpled paper."""
    H, W = f.shape[:2]
    if "_paper" not in e:
        rng = np.random.default_rng(11)
        big = cv2.resize(rng.normal(0, 6, (H // 60, W // 60)).astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)
        fine = rng.normal(0, 5, (H, W)).astype(np.float32)
        e["_paper"] = np.float32([188, 214, 232]) + (big + fine)[..., None]
        e["_tear"] = np.stack([cv2.resize(rng.normal(0, W * .006, (H // 14, W // 14)).astype(np.float32), (W, H)) for _ in range(2)])
    step = int(t * 8)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    ring = cv2.dilate((mask[..., 0] > .5).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(W * .035) | 1,) * 2))
    torn = cv2.remap(ring, xx + np.roll(e["_tear"][0], step * 17, 0), yy + np.roll(e["_tear"][1], step * 23, 1), cv2.INTER_LINEAR)
    torn = torn.astype(np.float32)[..., None]
    drop = cv2.warpAffine(torn[..., 0], np.float32([[1, 0, W * .02], [0, 1, H * .012]]), (W, H))
    shadow = cv2.GaussianBlur(drop, (0, 0), W * .012)[..., None]
    out = e["_paper"] * (1 - .35 * shadow)
    out = out * (1 - torn) + 248 * torn
    out = out * (1 - mask) + f * mask
    return _mix(f, out, k)


def pull_back(f, mask, e, t, k):
    """Cinema eye-line pull-back opener: crisp 1.24x–1.34x eye focus gliding back to 1:1 native framing."""
    H, W = f.shape[:2]
    x0, y0, x1, y1 = e.get("face", [.35, .15, .65, .35])
    u = ease((t - e["start"]) / max(.32, (e["end"] - e["start"]) * .82))
    max_z = 1.22 if W <= 768 else 1.32
    z = 1.0 + (max_z - 1.0) * ((1.0 - u) ** 1.55)
    if z <= 1.002:
        return f
    cx, cy = (x0 + x1) / 2 * W, (y0 + (y1 - y0) * .42) * H
    tx, ty = cx + (W / 2 - cx) * (1 - u), cy + (H * .44 - cy) * (1 - u)
    M = np.float32([[z, 0, tx - cx * z], [0, z, ty - cy * z]])
    out = cv2.warpAffine(f, M, (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT_101)
    # Subtle optical zoom-motion feather only during the initial rapid pull (0..28%)
    if u < 0.28:
        mb = (0.28 - u) / 0.28
        z_m = z * (1.0 + 0.025 * mb)
        M2 = np.float32([[z_m, 0, tx - cx * z_m], [0, z_m, ty - cy * z_m]])
        streak = cv2.warpAffine(f, M2, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        out = cv2.addWeighted(out, 1.0 - 0.28 * mb, streak, 0.28 * mb, 0)
    return out


def zoom_through(f, held, d, anchor):
    """Crisp optical zoom-through cut transition (capped zoom so 720p stays sharp)."""
    H, W = f.shape[:2]
    c = (anchor[0] * W, anchor[1] * H)

    def scaled(img, z):
        return cv2.warpAffine(img, cv2.getRotationMatrix2D(c, 0, z), (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT_101)

    def rush(img, z, amount):
        acc = np.zeros(img.shape, np.float32)
        for i in range(4):
            acc += scaled(img, z * (1 + amount * i / 3))
        return (acc / 4).astype(np.uint8)

    if d < 0:
        p = 1 + d / .25
        return rush(f, 1 + 0.42 * (p ** 2.6), .14 * p ** 2)
    p = min(1.0, d / .25)
    old = rush(held if held is not None else f, 1.42 + 0.25 * p, .14 * (1 - p))
    size = .68 + .32 * ease(p)
    M = cv2.getRotationMatrix2D(c, 0, size)
    new = cv2.warpAffine(f, M, (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT_101)
    hole = cv2.warpAffine(np.full((H, W), 255, np.uint8), M, (W, H))
    a = (cv2.GaussianBlur(hole, (0, 0), W * .025 * (1 - p) + .5) / 255.0)[..., None]
    return (old * (1 - a) + new * a).astype(np.uint8)


def apply(f, mask, e, t):
    k = ease((t - e["start"]) / .3) * ease((e["end"] - t) / .25)
    return globals()[e["type"]](f, mask, e, t, k)
