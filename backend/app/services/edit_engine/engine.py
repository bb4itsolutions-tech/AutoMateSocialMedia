"""Plan-driven editor (no Gemini) with optional app hook banner & Subscribe CTA."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.services.win_subprocess import no_window_kwargs
from . import plugins

FONT_DIRS = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts"),
    "/usr/share/fonts",
    "C:/Windows/Fonts",
]


def font(name: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for d in FONT_DIRS:
        for root, _, files in os.walk(d):
            for f in files:
                if f.lower().startswith(name.lower()) and ("italic" in f.lower()) == ("italic" in name.lower()):
                    ft = ImageFont.truetype(os.path.join(root, f), size)
                    if "[wght]" in f or "Variable" in f:
                        try:
                            ft.set_variation_by_name("ExtraBold" if "Mont" in name else "Medium")
                        except Exception:
                            pass
                    return ft
    return ImageFont.load_default(size)


def ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


_cache: dict[tuple[Any, ...], np.ndarray] = {}


def text_layer(
    text: str,
    fname: str,
    size: int,
    color: tuple[int, int, int, int],
    max_w: float,
    shadow: bool = True,
    spacing: float = 0.0,
) -> np.ndarray:
    key = (text, fname, size, color, max_w, shadow, spacing)
    if key in _cache:
        return _cache[key]
    while True:
        ft = font(fname, size)
        gap = size * spacing
        w = sum(ft.getlength(c) for c in text) + gap * (len(text) - 1) if spacing else ft.getlength(text)
        if w <= max_w or size <= 24:
            break
        size = int(size * 0.94)
    pad = int(size * 0.45)
    img = Image.new("RGBA", (int(w) + 2 * pad, int(size * 1.45) + 2 * pad), (0, 0, 0, 0))

    def put(layer: Image.Image, fill: tuple[int, int, int, int], off: int = 0) -> None:
        d = ImageDraw.Draw(layer)
        x = float(pad)
        if not spacing:
            d.text((pad, pad + off), text, font=ft, fill=fill)
        else:
            for c in text:
                d.text((x, pad + off), c, font=ft, fill=fill)
                x += ft.getlength(c) + gap

    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        put(sh, (0, 0, 0, 150), int(size * 0.04))
        img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(size * 0.08)))
    top = Image.new("RGBA", img.size, (0, 0, 0, 0))
    put(top, color)
    img.alpha_composite(top)
    a = np.array(img)
    a[:, :, :3] = a[:, :, 2::-1]
    if len(_cache) > 64:
        _cache.clear()
    _cache[key] = a
    return a


def place(
    frame: np.ndarray,
    layer: np.ndarray,
    cx: float,
    cy: float,
    scale: float = 1.0,
    alpha: float = 1.0,
    yaw: float = 0.0,
    pitch: float = 0.0,
) -> np.ndarray:
    """Composite an RGBA layer with a real perspective (3D) rotation, angles in degrees."""
    H, W = frame.shape[:2]
    h, w = layer.shape[:2]
    pts = np.array([[-w / 2, -h / 2, 0], [w / 2, -h / 2, 0], [w / 2, h / 2, 0], [-w / 2, h / 2, 0]], np.float32) * scale
    ya, pa = math.radians(yaw), math.radians(pitch)
    ry = np.array([[math.cos(ya), 0, math.sin(ya)], [0, 1, 0], [-math.sin(ya), 0, math.cos(ya)]])
    rx = np.array([[1, 0, 0], [0, math.cos(pa), -math.sin(pa)], [0, math.sin(pa), math.cos(pa)]])
    p = pts @ (ry @ rx).T
    f = 1.6 * W
    dst = np.float32([[cx + x * f / (f + z), cy + y * f / (f + z)] for x, y, z in p])
    m = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), dst)
    la = layer.astype(np.float32) / 255
    la[:, :, :3] *= la[:, :, 3:]
    out = cv2.warpPerspective(la, m, (W, H), flags=cv2.INTER_LINEAR) * alpha
    res = frame.astype(np.float32) * (1 - out[:, :, 3:]) + out[:, :, :3] * 255
    return np.clip(res, 0, 255).astype(np.uint8)


def hexrgba(s: str) -> tuple[int, int, int, int]:
    s = s.lstrip("#")
    return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4)) + (255,)  # type: ignore[return-value]


class Grade:
    def __init__(self, w: int, h: int, g: dict[str, Any]) -> None:
        x = np.arange(256, dtype=np.float32) / 255
        curve = x + g.get("contrast", 0.25) * x * (1 - x) * (2 * x - 1)
        warm = g.get("warmth", 0.5)
        lut = np.stack(
            [
                curve + warm * (0.06 * (1 - x) ** 2 * x * 4 - 0.045 * x ** 2 * (1 - x) * 4),
                curve + warm * 0.008 * x * (1 - x) * 4,
                curve + warm * (0.055 * x ** 2 * (1 - x) * 4 - 0.030 * (1 - x) ** 2 * x * 4),
            ],
            -1,
        )
        self.lut = np.clip(lut * 255, 0, 255).astype(np.uint8).reshape(256, 1, 3)
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        r = np.sqrt(((xx / w - 0.5) / 0.75) ** 2 + ((yy / h - 0.5) / 0.75) ** 2)
        self.vig = (1 - g.get("vignette", 0.22) * np.clip(r - 0.45, 0, 1) ** 1.3 * 1.8)[..., None].astype(np.float32)

    def __call__(self, f: np.ndarray) -> np.ndarray:
        return (cv2.LUT(f, self.lut) * self.vig).astype(np.uint8)


class Mattes:
    def __init__(self, cache: Optional[str] = None) -> None:
        self.m = np.load(cache)["m"] if cache and os.path.exists(cache) else None
        self.fn = None
        self.memo: dict[int, np.ndarray] = {}

    def raw(self, i: int, frame: np.ndarray) -> np.ndarray:
        if self.m is not None and i < len(self.m):
            return self.m[i]
        if i not in self.memo:
            if self.fn is None:
                from .matte import matte

                self.fn = matte
            self.memo[i] = self.fn(frame)
            if len(self.memo) > 240:
                self.memo.pop(next(iter(self.memo)))
        return self.memo[i]

    def get(self, i: int, frame: np.ndarray, cuts: list[float], fps: float) -> np.ndarray:
        m = self.raw(i, frame).astype(np.float32)
        if self.m is not None:
            near = [
                j
                for j in (i - 1, i + 1)
                if 0 <= j < len(self.m) and not any(min(i, j) < c * fps <= max(i, j) for c in cuts)
            ]
            if near:
                m = 0.6 * m + 0.4 * np.mean([self.m[j] for j in near], axis=0)
        m = cv2.resize(m / 255, (frame.shape[1], frame.shape[0]), interpolation=cv2.INTER_CUBIC)
        m = np.clip((m - 0.35) / 0.35, 0, 1)
        return cv2.GaussianBlur(m, (0, 0), 1.2)[..., None]


def zoom(f: np.ndarray, z: float, cx: float, cy: float, dx: float = 0) -> np.ndarray:
    H, W = f.shape[:2]
    m = np.float32([[z, 0, (1 - z) * cx * W + dx], [0, z, (1 - z) * cy * H]])
    return cv2.warpAffine(f, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


def behind_text(frame: np.ndarray, mask: np.ndarray, e: dict[str, Any], t: float) -> np.ndarray:
    H, W = frame.shape[:2]
    u = t - e["start"]
    left = e["end"] - t
    k = ease(u / 0.8)
    a = min(1, u / 0.3, max(0, left) / 0.25)
    col = hexrgba(e.get("color", "#6E1423"))
    big = text_layer(e["text"].upper(), "Montserrat", int(W * 0.30), col, W * 0.92, shadow=False)
    cy = e.get("y", 0.17) * H
    back = place(
        frame,
        big,
        W / 2,
        cy + (1 - k) * H * 0.07,
        1 + 0.06 * u / max(0.1, e["end"] - e["start"]),
        a,
        yaw=(1 - k) * 38,
        pitch=(1 - k) * -22,
    )
    out = (back * (1 - mask) + frame * mask).astype(np.uint8)
    if e.get("sub"):
        s = text_layer(e["sub"], "Lora-Italic", int(W * 0.085), hexrgba(e.get("sub_color", "#FFF6E6")), W * 0.8)
        out = place(out, s, W / 2, H * e.get("sub_y", 0.84) + (1 - ease((u - 0.35) / 0.7)) * 40, 1, a * min(1, max(0, u - 0.35) / 0.4))
    return out


def caption(frame: np.ndarray, e: dict[str, Any], t: float) -> np.ndarray:
    H, W = frame.shape[:2]
    words = e["text"].split()
    u = t - e["start"]
    col = hexrgba(e.get("color", "#FFF6E6"))
    size = int(W * 0.082)
    layers = [text_layer(w, "Lora-Italic" if e.get("style") == "soft" else "Montserrat", size, col, W * 0.8) for w in words]
    widths = [l.shape[1] - 2 * int(size * 0.45) for l in layers]
    space = size * 0.28
    x = (W - sum(widths) - space * (len(words) - 1)) / 2
    y = e.get("y", 0.83) * H
    out_a = min(1, max(0, e["end"] - t) / 0.25)
    for n, (l, wd) in enumerate(zip(layers, widths)):
        k = ease((u - n * 0.14) / 0.4)
        if k > 0:
            frame = place(frame, l, x + wd / 2, y + (1 - k) * 55, 0.85 + 0.15 * k, k * out_a, pitch=(1 - k) * 60)
        x += wd + space
    return frame


def polaroid(snap: np.ndarray, frame: np.ndarray, e: dict[str, Any], t: float) -> np.ndarray:
    H, W = frame.shape[:2]
    u = t - e["start"]
    k = ease(u / 0.45)
    bg = cv2.GaussianBlur(cv2.resize(frame, (W // 4, H // 4)), (0, 0), 7)
    bg = (cv2.resize(bg, (W, H)) * 0.6).astype(np.uint8)
    cw = int(W * 0.80)
    ph = int(cw * 1.25)
    b = int(cw * 0.05)
    card = np.full((ph + b + int(cw * 0.2), cw + 2 * b, 4), (232, 242, 250, 255), np.uint8)
    sw = snap.shape[1]
    sh = int(sw * 1.25)
    top = int(np.clip(e.get("crop_y", 0.08) * H, 0, max(0, H - sh)))
    card[b : b + ph, b : b + cw, :3] = cv2.resize(snap[top : top + sh], (cw, ph), interpolation=cv2.INTER_AREA)
    label = text_layer(e.get("label", "this one"), "Lora-Italic", int(cw * 0.085), (70, 40, 35, 255), cw * 0.9, shadow=False)
    lh, lw = label.shape[:2]
    ly = b + ph + (card.shape[0] - b - ph - lh) // 2
    lx = (card.shape[1] - lw) // 2
    ly = max(0, min(ly, card.shape[0] - lh))
    al = label[:, :, 3:] / 255
    card[ly : ly + lh, lx : lx + lw, :3] = card[ly : ly + lh, lx : lx + lw, :3] * (1 - al) + label[:, :, :3] * al
    out = place(bg, card, W / 2, H * 0.48, 1.18 - 0.18 * k, 1, yaw=(1 - k) * -35 + 4 * u)
    flash = max(0, 1 - u / 0.18)
    return cv2.addWeighted(out, 1 - flash, np.full_like(out, 255), flash, 0)


def bars(frame: np.ndarray, e: dict[str, Any], t: float) -> np.ndarray:
    H, _ = frame.shape[:2]
    k = ease((t - e["start"]) / 0.5) * ease((e["end"] - t) / 0.4)
    n = int(H * 0.085 * k)
    if n:
        frame[:n] = 12
        frame[-n:] = 12
    return frame


def leak(frame: np.ndarray, strength: float, u: float) -> np.ndarray:
    H, W = frame.shape[:2]
    yy, xx = np.mgrid[0 : H // 8, 0 : W // 8].astype(np.float32)
    g = np.exp(-(((xx / (W / 8) - (-0.1 + 1.2 * u)) / 0.38) ** 2 + ((yy / (H / 8) - 0.25) / 0.5) ** 2))
    col = cv2.resize(g[..., None] * np.float32([60, 150, 255]) * strength, (W, H))
    return (255 - (255 - frame.astype(np.float32)) * (1 - col / 255)).astype(np.uint8)


def person_fx(f: np.ndarray, mask: np.ndarray, e: dict[str, Any], t: float, past: list[tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
    H, W = f.shape[:2]
    k = ease((t - e["start"]) / 0.35) * ease((e["end"] - t) / 0.35)
    kind = e["type"]
    if kind == "color_pop":
        bg = cv2.cvtColor(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        out = bg * (1 - mask) + f * mask
    elif kind == "depth":
        small = cv2.GaussianBlur(cv2.resize(f, (W // 4, H // 4)), (0, 0), 4)
        out = cv2.resize(small, (W, H)) * (1 - mask) + f * mask
    elif kind == "outline":
        hard = (mask[..., 0] > 0.5).astype(np.uint8)
        ring = cv2.dilate(hard, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25))) - hard
        out = f * (mask + (1 - mask) * 0.55)
        out = np.where(ring[..., None] > 0, 245.0, out)
    else:
        out = f.astype(np.float32)
        for n, (old, om) in enumerate(past[::-5][1:3]):
            a = om * (1 - mask) * (0.45 - 0.18 * n)
            out = out * (1 - a) + old * a
    return np.clip(f * (1 - k) + out * k, 0, 255).astype(np.uint8)


def sparkles(f: np.ndarray, e: dict[str, Any], t: float) -> np.ndarray:
    H, W = f.shape[:2]
    rng = np.random.default_rng(int(e["start"] * 100))
    layer = np.zeros_like(f)
    x0, y0, x1, y1 = e.get("face", [0.3, 0.15, 0.7, 0.45])
    n = 0
    while n < 14:
        x, y, ph = rng.random(3)
        if x0 - 0.06 < x < x1 + 0.06 and y0 - 0.05 < y < y1 + 0.05:
            continue
        n += 1
        r = int(W * 0.022 * max(0, math.sin((t - e["start"]) * 5 + ph * 6.3)))
        if r > 2:
            c = (int(x * W), int(y * H))
            for ax in ((r, max(1, r // 7)), (max(1, r // 7), r)):
                cv2.ellipse(layer, c, ax, 0, 0, 360, (215, 240, 255), -1, cv2.LINE_AA)
    return cv2.add(f, cv2.add(layer, cv2.GaussianBlur(layer, (0, 0), 6)))


def panels(f: np.ndarray, e: dict[str, Any], t: float, face: tuple[float, float]) -> np.ndarray:
    """Three stacked rows, all centred on the face: live, closer, and black and white."""
    H, W = f.shape[:2]
    out = np.full_like(f, 14)
    k = ease((t - e["start"]) / 0.45)
    gap = int(H * 0.006)
    ph = (H - 2 * gap) // 3
    for n, z in enumerate((1.0, 1.3, 1.1)):
        src = zoom(f, z, face[0], face[1])
        y0 = int(np.clip(face[1] * H - ph * 0.45, 0, H - ph))
        row = src[y0 : y0 + ph]
        if n == 2:
            row = cv2.cvtColor(cv2.cvtColor(row, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        dx = int((1 - k) * W * (1 if n % 2 else -1))
        shown = np.full_like(row, 14)
        if dx >= 0:
            shown[:, dx:] = row[:, : W - dx]
        else:
            shown[:, : W + dx] = row[:, -dx:]
        out[n * (ph + gap) : n * (ph + gap) + ph] = shown
    return out


def render_plan(
    src: str,
    plan: dict[str, Any],
    out: str,
    mattes_cache: Optional[str] = None,
    *,
    allow_preview: bool = False,
    mirror_horizontal: bool = False,
    hook_text: str = "",
    render_hook_banner: bool = False,
    subscribe_cta: bool = False,
    subscribe_text: str = "Subscribe for more",
) -> str:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg executable not found on PATH.")

    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {src}")

    fps = cap.get(5) or 30.0
    W, H = int(cap.get(3)) // 2 * 2, int(cap.get(4)) // 2 * 2
    ev = plan["events"]
    cuts = plan.get("cuts", [])
    of = lambda kind: [e for e in ev if e["type"] == kind]
    grade = Grade(W, H, plan.get("grade", {}))
    mattes = Mattes(mattes_cache)

    Path(out).parent.mkdir(parents=True, exist_ok=True)
    stderr_tmp = tempfile.TemporaryFile()
    ff = subprocess.Popen(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{W}x{H}",
            "-r",
            f"{fps:.6f}",
            "-i",
            "-",
            "-i",
            src,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0?",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            out,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=stderr_tmp,
        **no_window_kwargs(),
    )

    from app.services.fx_renderer import _draw_hook_banner, _draw_subscribe_cta

    plug: dict[str, tuple[Any, list[str], dict[str, Any]]] = {}
    history: list[np.ndarray] = []
    for e in of("plugin"):
        card_path = Path(plugins.paths(e["id"])[0])
        card = json.loads(card_path.read_text(encoding="utf-8"))
        plug[e["id"]] = (
            plugins.load_render(e["id"], require_approval=not (allow_preview and e.get("preview"))),
            list(card.get("needs") or []),
            dict(card.get("params") or {}),
        )

    i = 0
    snaps: dict[int, np.ndarray] = {}
    past: list[tuple[np.ndarray, np.ndarray]] = []
    total = (cap.get(7) or 1) / fps
    try:
        while True:
            ok, raw = cap.read()
            if not ok:
                break
            if raw.shape[1] != W or raw.shape[0] != H:
                raw = cv2.resize(raw, (W, H), interpolation=cv2.INTER_AREA)
            if mirror_horizontal:
                raw = cv2.flip(raw, 1)
            t = i / fps
            graded = grade(raw)
            f = graded.copy() if plug else graded
            for e in of("behind_text"):
                if e["start"] <= t < e["end"]:
                    f = behind_text(f, mattes.get(i, raw, cuts, fps), e, t)
            fx = [e for e in ev if e["type"] in ("color_pop", "depth", "outline", "echo") and e["start"] <= t < e["end"]]
            if fx:
                mask = mattes.get(i, raw, cuts, fps)
                past = (past + [(f, mask)])[-11:] if fx[0]["type"] == "echo" else []
                f = person_fx(f, mask, fx[0], t, past)
            for e in of("plugin"):
                if e["start"] <= t < e["end"]:
                    render_fn, needs, params = plug[e["id"]]
                    face = e.get("face")
                    if "face" in needs and face is None:
                        from .faces import face as read_face

                        r = read_face(cv2.resize(raw, (540, int(540 * H / W))))
                        face = r and r["box"]
                    beat = max([math.exp(-(t - b) / 0.15) for b in plan.get("beats", []) if t >= b], default=0.0)
                    dur_ev = max(0.01, float(e["end"]) - float(e["start"]))
                    ctx = {
                        "mask": mattes.get(i, raw, cuts, fps) if "mask" in needs else None,
                        "face": face,
                        "t": t - e["start"],
                        "dur": dur_ev,
                        "past": list(history),
                        "beat": beat,
                        "params": dict(params),
                    }
                    f = plugins.apply(render_fn, f, (t - e["start"]) / dur_ev, ctx)
            if plug:
                history = (history + [graded])[-12:]
            for e in of("panels"):
                if e["start"] <= t < e["end"]:
                    f = panels(f, e, t, tuple(e.get("anchor", (0.5, 0.3))))  # type: ignore[arg-type]
            z, anchor = 1.0, (0.5, 0.3)
            for e in of("push"):
                if e["start"] <= t < e["end"]:
                    z *= 1 + e.get("amount", 0.08) * math.sin(math.pi / 2 * (t - e["start"]) / max(0.01, e["end"] - e["start"]))
                    anchor = tuple(e.get("anchor", anchor))  # type: ignore[assignment]
            for e in of("pull"):
                if e["start"] <= t < e["end"]:
                    z *= 1 + e.get("amount", 0.08) * (1 - ease((t - e["start"]) / max(0.01, e["end"] - e["start"])))
                    anchor = tuple(e.get("anchor", anchor))  # type: ignore[assignment]
            for e in of("punch"):
                if 0 <= t - e["at"] < 0.5:
                    z *= 1 + e.get("amount", 0.06) * math.exp(-(t - e["at"]) / 0.13)
            dx, blur, flash = 0.0, 0, 0.0
            for e in of("transition"):
                d = t - e["at"]
                if abs(d) < 0.2:
                    p = 1 - abs(d) / 0.2
                    if e.get("style") == "whip":
                        dx += (-1 if d < 0 else 1) * W * 0.10 * p * p
                        blur = max(blur, int(W * 0.11 * p * p))
                        z *= 1 + 0.06 * p
                    elif e.get("style") == "zoom":
                        z *= 1 + 0.22 * p ** 3
                        flash = max(flash, 0.22 * p * p)
                    else:
                        flash = max(flash, 0.75 * p ** 3)
            if z != 1 or dx:
                f = zoom(f, z, anchor[0], anchor[1], dx)
            if blur > 2:
                f = cv2.blur(f, (blur, 1))
            for e in of("leak"):
                if e["start"] <= t < e["end"]:
                    u = (t - e["start"]) / max(0.01, e["end"] - e["start"])
                    f = leak(f, e.get("strength", 0.5) * math.sin(math.pi * u), u)
            for n, e in enumerate(of("polaroid")):
                if e["start"] <= t < e["end"]:
                    if n not in snaps:
                        pick = raw
                        if "snap" in e:
                            c2 = cv2.VideoCapture(src)
                            c2.set(cv2.CAP_PROP_POS_FRAMES, int(e["snap"] * fps))
                            ok2, got = c2.read()
                            c2.release()
                            if ok2 and got is not None:
                                if got.shape[1] != W or got.shape[0] != H:
                                    got = cv2.resize(got, (W, H), interpolation=cv2.INTER_AREA)
                                if mirror_horizontal:
                                    got = cv2.flip(got, 1)
                                pick = got
                        snaps[n] = grade(pick)
                    f = polaroid(snaps[n], f, e, t)
            for e in of("sparkles"):
                if e["start"] <= t < e["end"]:
                    f = sparkles(f, e, t)
            for e in of("reveal"):
                if e["start"] <= t < e["end"]:
                    g = cv2.cvtColor(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
                    edge = ease((t - e["start"]) / max(0.01, e["end"] - e["start"])) * 1.3 - 0.15
                    m = np.clip((edge - (np.arange(W)[None, :] / W * 0.8 + np.arange(H)[:, None] / H * 0.2)) * 10 + 0.5, 0, 1)[..., None]
                    f = (g * (1 - m) + f * m).astype(np.uint8)
            for e in of("bars"):
                if e["start"] <= t < e["end"]:
                    f = bars(f, e, t)
            for e in of("caption"):
                if e["start"] <= t < e["end"]:
                    f = caption(f, e, t)
            if flash:
                f = cv2.addWeighted(f, 1 - flash, np.full_like(f, (215, 238, 255)), flash, 0)
            fade = min(1.0, t / 0.25 + 0.15, (total - t) / 0.35)
            if fade < 1.0:
                f = (f * max(0.0, fade)).astype(np.uint8)

            if render_hook_banner and hook_text:
                f = _draw_hook_banner(f, hook_text, t)
            if subscribe_cta and total > 1.0 and t >= max(0.0, total - 2.5):
                cta_prog = (t - max(0.0, total - 2.5)) / max(0.1, total - max(0.0, total - 2.5))
                f = _draw_subscribe_cta(f, subscribe_text, cta_prog)

            assert ff.stdin is not None
            ff.stdin.write(np.ascontiguousarray(f).tobytes())
            i += 1
    finally:
        cap.release()
        if ff.stdin is not None:
            try:
                ff.stdin.close()
            except Exception:
                pass
        rc = ff.wait()
        stderr_tmp.seek(0)
        err = stderr_tmp.read().decode("utf-8", errors="replace")
        stderr_tmp.close()

    if rc != 0 or i == 0:
        raise RuntimeError(f"edit_engine FFmpeg encode failed (frames={i}): {err[-300:]}")
    return out
