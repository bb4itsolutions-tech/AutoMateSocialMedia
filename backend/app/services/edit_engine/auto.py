"""Video-driven director, no Gemini. It measures the clip, writes a plan and renders it."""

from __future__ import annotations

import argparse
import colorsys
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Optional

import cv2
import numpy as np

from app.config import settings
from app.services.win_subprocess import no_window_kwargs
from . import plugins
from .faces import face as read_face


def _history_path() -> Path:
    p = Path(settings.VIDEOS_DIR).resolve().parent
    p.mkdir(parents=True, exist_ok=True)
    return p / "edit_engine_history.json"


def audio(path: str) -> dict[str, Any]:
    pcm = np.frombuffer(
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            **no_window_kwargs(),
        ).stdout,
        dtype="<f4",
    )
    if len(pcm) < 16000:
        return {"silent": True, "beats": [], "pace": 0.0}
    rms = np.array([np.sqrt(np.mean(pcm[i : i + 800] ** 2)) for i in range(0, len(pcm) - 800, 800)])
    if np.percentile(rms, 95) < 0.01:
        return {"silent": True, "beats": [], "pace": 0.0}
    rise = np.maximum(0, np.diff(rms, prepend=rms[:1]))
    floor = max(np.percentile(rise, 85), 0.1 * rms.mean())
    hits = [
        (i * 0.05, float(rise[i]))
        for i in range(1, len(rise) - 1)
        if rise[i] > floor and rise[i] >= max(rise[i - 1], rise[i + 1])
    ]
    return {"silent": False, "beats": hits, "pace": len(hits) / (len(pcm) / 16000)}


def video(path: str) -> tuple[float, list[np.ndarray], list[float], list[float]]:
    cap = cv2.VideoCapture(path)
    fps = cap.get(5) or 30.0
    prev = None
    diffs: list[float] = []
    small: list[np.ndarray] = []
    try:
        while True:
            ok, f = cap.read()
            if not ok:
                break
            g = cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (108, 192)).astype(float)
            diffs.append(0.0 if prev is None else float(np.abs(g - prev).mean()))
            prev = g
            small.append(cv2.resize(f, (270, 480), interpolation=cv2.INTER_AREA))
    finally:
        cap.release()
    cuts: list[float] = []
    for i, d in enumerate(diffs):
        if d > 25 and d > 2.5 * np.median(diffs[max(0, i - 6) : i + 7]) and (not cuts or i / fps - cuts[-1] > 0.5):
            cuts.append(round(i / fps, 2))
    return fps, small, diffs, cuts


def look(img: np.ndarray, mask: np.ndarray) -> Optional[dict[str, Any]]:
    """Framing and free space from one frame and its person mask."""
    m = mask > 128
    rows = np.where(m.mean(1) > 0.04)[0]
    if m.mean() < 0.04 or not len(rows):
        return None
    H, W = m.shape
    top = rows[0]
    head = m[top : top + int(0.10 * H)]
    xs = np.where(head.any(0))[0]
    area = float(m.mean())
    close = area > 0.45 or (len(xs) and (xs[-1] - xs[0]) / W > 0.55)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return {
        "top": top / H,
        "x": float(np.mean(np.where(head)[1])) / W if np.where(head)[1].size else 0.5,
        "y": top / H + (0.17 if close else 0.09),
        "close": bool(close),
        "area": area,
        "sharp": float(cv2.Laplacian(gray, cv2.CV_64F)[m].var()),
    }


def band(mask: np.ndarray, img: np.ndarray, y: float) -> tuple[float, float]:
    """How much of the title strip she covers, and how bright the background there is."""
    H = mask.shape[0]
    s = slice(max(0, int((y - 0.045) * H)), int((y + 0.045) * H))
    free = mask[s] <= 128
    gray = cv2.cvtColor(img[s], cv2.COLOR_BGR2GRAY)
    return float(1 - free.mean()), float(gray[free].mean()) if free.any() else 0.0


def outfit_colour(img: np.ndarray, mask: np.ndarray) -> Optional[float]:
    lower = np.zeros(mask.shape, bool)
    lower[int(0.4 * mask.shape[0]) : int(0.75 * mask.shape[0])] = True
    px = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[(mask > 200) & lower]
    px = px[(px[:, 1] > 90) & (px[:, 2] > 40) & ~((px[:, 0] < 25) & (px[:, 1] < 170) & (px[:, 2] > 90))]  # skip skin
    if len(px) < 200:
        return None
    hist = np.bincount(px[:, 0], minlength=180)
    return int(hist.argmax()) / 180.0


def hexcol(h: float, l: float, s: float) -> str:
    return "#%02X%02X%02X" % tuple(int(v * 255) for v in colorsys.hls_to_rgb(h, l, s))


WORDS = {
    "warm": [("golden", "soft light, slow day"), ("glow", "that kind of light"), ("sunny", "easy does it")],
    "cool": [("breeze", "take it slow"), ("calm", "quiet kind of day"), ("drift", "nowhere to be")],
    "dark": [("midnight", "after hours"), ("mood", "lights down low")],
    "fast": [("energy", "keep it moving"), ("vibe", "turn it up")],
}


def speech(path: str) -> list[tuple[str, float, float]]:
    """Real spoken or sung words, translated to English. Needs faster-whisper."""
    from faster_whisper import WhisperModel  # type: ignore

    segs, _ = WhisperModel("small", compute_type="int8").transcribe(
        path, task="translate", word_timestamps=True, vad_filter=True
    )
    return [(w.word.strip(), w.start, w.end) for s in segs for w in s.words if w.probability > 0.5]


def word_captions(words: list[tuple[str, float, float]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    group: list[tuple[str, float, float]] = []
    for n, (w, a, b) in enumerate(words):
        group.append((w, a, b))
        nxt = words[n + 1][1] if n + 1 < len(words) else 1e9
        if len(group) == 4 or nxt - b > 0.5:
            out.append(
                {
                    "type": "caption",
                    "start": round(group[0][1], 2),
                    "end": round(min(nxt, group[-1][2] + 0.4), 2),
                    "text": " ".join(g[0] for g in group),
                    "style": "bold",
                }
            )
            group = []
    return out


def past_effects() -> list[list[str]]:
    try:
        return json.loads(_history_path().read_text(encoding="utf-8"))[-4:]
    except (OSError, ValueError):
        return []


def slots(shots: list[tuple[float, float]], beats: list[tuple[float, float]], longest: float = 2.6) -> list[tuple[float, float, int]]:
    """Cut long shots into short decision windows, preferring to split on a sound hit."""
    out: list[tuple[float, float, int]] = []
    for n, (a, b) in enumerate(shots):
        t = a
        while b - t > longest + 1.2:
            near = [(p, x) for x, p in beats if t + 1.6 <= x <= t + longest]
            nxt = max(near)[1] if near else t + 2.2
            out.append((t, nxt, n))
            t = nxt
        out.append((t, b, n))
    return out


def direct(
    path: str,
    title: Optional[str] = None,
    use_speech: Optional[bool] = None,
    matte_fn: Optional[Callable[[np.ndarray], np.ndarray]] = None,
    remember: bool = True,
) -> dict[str, Any]:
    if matte_fn is None:
        from .matte import matte as matte_fn

    fps, frames, diffs, cuts = video(path)
    if not frames:
        raise ValueError(f"Unreadable video: {path}")
    dur = len(frames) / fps
    snd = audio(path)
    seed = int(hashlib.md5(b"".join(f.tobytes() for f in frames[::30])).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)

    # 1. Read the clip: face about 4 times a second, body cutout once a window.
    cap = cv2.VideoCapture(path)
    faces: list[tuple[float, Optional[dict[str, Any]]]] = []
    i = 0
    step = max(1, round(fps / 4))
    try:
        while True:
            ok, f = cap.read()
            if not ok:
                break
            if i % step == 0:
                r = read_face(cv2.resize(f, (540, int(540 * f.shape[0] / f.shape[1]))))
                faces.append((i / fps, r))
            i += 1
    finally:
        cap.release()

    seen = [r for _, r in faces if r]
    talking = len(seen) > 4 and float(np.std([r["mouth"] for r in seen])) > 0.08

    wins: list[dict[str, Any]] = []
    for a, b, shot in slots(list(zip([0.0] + cuts, cuts + [dur])), snd["beats"]):
        fc = [(t, r) for t, r in faces if a <= t < b and r]
        total = max(1, sum(a <= t < b for t, _ in faces))
        samples: list[dict[str, Any]] = []
        for t in ([a + 0.15, (a + b) / 2, b - 0.15] if b - a > 1 else [(a + b) / 2]):
            im = frames[min(len(frames) - 1, int(t * fps))]
            mk = cv2.resize(matte_fn(im), (270, 480))
            s = look(im, mk)
            if s:
                samples.append({**s, "t": t, "mask": mk, "img": im})
        box = None
        if fc:  # union of every face position, so overlays stay clear all window
            bx = np.array([r["box"] for _, r in fc])
            box = [*bx[:, :2].min(0), *bx[:, 2:].max(0)]
        med = lambda key, d=0.0: float(np.median([r[key] for _, r in fc])) if fc else d
        wins.append(
            {
                "a": a,
                "b": b,
                "len": b - a,
                "shot": shot,
                "s": samples,
                "box": box,
                "face": len(fc) / total,
                "size": float(np.median([r["box"][3] - r["box"][1] for _, r in fc])) if fc else 0.0,
                "smile": med("smile"),
                "turn": float(np.ptp([r["turn"] for _, r in fc])) if fc else 1.0,
                "motion": float(np.median(diffs[int(a * fps) + 2 : int(b * fps) - 1] or [0])),
                "anchor": [round((box[0] + box[2]) / 2, 3), round((box[1] + box[3]) / 2, 3)] if box else [0.5, 0.3],
                "fc": fc,
            }
        )

    mean = np.mean([f.reshape(-1, 3).mean(0) for f in frames[::15]], axis=0)
    light, warm = float(mean.mean()), float(mean[2] - mean[0])
    motion_mid = float(np.median([w["motion"] for w in wins])) or 1.0
    fast = snd["pace"] > 2.2 and motion_mid > 7
    mood = "dark" if light < 80 else "fast" if fast else "warm" if warm > 6 else "cool"
    anys = next((s for w in wins for s in w["s"]), None)
    hue = outfit_colour(anys["img"], anys["mask"]) if anys else None
    if hue is None:
        hue = {"warm": 0.03, "cool": 0.57, "dark": 0.85, "fast": 0.92}[mood]

    if use_speech is None:
        use_speech = talking
    words: list[tuple[str, float, float]] = []
    if use_speech:
        try:
            words = speech(path)
        except Exception as exc:
            print("No captions from speech:", type(exc).__name__)
    events: list[dict[str, Any]] = word_captions(words)

    # 2. Where can a big title go without touching the face?
    def title_spot(w: dict[str, Any]) -> Optional[tuple[float, float, float]]:
        if not w["s"] or not w["box"] or w["len"] < 1.3:
            return None
        y = float(np.clip(min(s["top"] for s in w["s"]) - 0.02, 0.11, 0.2))
        if w["box"][1] < y + 0.045:
            return None
        cover = [band(s["mask"], s["img"], y) for s in w["s"]]
        if max(c for c, _ in cover) > 0.55:
            return None
        return y, float(np.mean([b for _, b in cover])), float(np.mean([c for c, _ in cover]))

    # 3. Score every technique for every window from what is actually on screen.
    hist = past_effects()
    worn = lambda kind: 0.7 ** sum(kind in h for h in hist)
    cand: list[tuple[float, int, str]] = []
    for n, w in enumerate(wins):
        L, m, sm, sz = w["len"], w["motion"] / motion_mid, w["smile"], w["size"]
        full = bool(w["s"]) and not any(s["close"] for s in w["s"])
        calm, steady = m < 1.1, w["face"] > 0.75 and w["turn"] < 0.25
        add = lambda kind, score: cand.append((score * worn(kind) * (0.85 + 0.3 * rng.random()), n, kind))
        spot = title_spot(w)
        if spot:
            add("behind_text", 2.4 - spot[2] + (0.8 if n == 0 else 0))
        if n == 0 and w["face"] > 0.5:
            add("reveal", 1.0)
        best = max((r["smile"] * (1 - r["blink"]) for _, r in w["fc"]), default=0)
        if full and best > 0.55 and dur > 8 and n:
            add("polaroid", 0.9 + best)
        if full and w["face"] > 0.6 and L > 1.2:
            add("color_pop", 1.0 + (0.3 if mood in ("fast", "dark") else 0))
            if calm:
                add("outline", 0.9 + (0.3 if mood == "fast" else 0))
        if steady and sz > 0.17 and calm:
            add("depth", 1.5)
        if m > 1.25 and L > 1.2:
            add("echo", 0.9 + min(1, m - 1))
        if sm > 0.7 and w["face"] > 0.7:
            add("sparkles", 0.6 + sm)
        if w["box"] and w["face"] > 0.8 and (w["turn"] > 0.2 or m > 1.2) and L > 1.4:
            add("panels", 1.3)
        if m > 1.1 and L > 2:
            add("bars", 1.0)
        if mood == "warm" and sz > 0.2:
            add("leak", 1.2)

    learned = {c["id"]: c for c in plugins.approved()}
    for cid, c in learned.items():  # approved references compete with the built-in looks
        when = c.get("when", {}) if isinstance(c.get("when"), dict) else {}
        for n, w in enumerate(wins):
            close = bool(w["s"]) and any(s["close"] for s in w["s"])
            m = w["motion"] / motion_mid
            if w["len"] < float(when.get("min_len", 1.2)):
                continue
            if when.get("needs_face") and w["face"] < 0.7:
                continue
            if (when.get("framing") == "close" and not close) or (when.get("framing") == "full" and close):
                continue
            if (when.get("motion") == "calm" and m > 1.1) or (when.get("motion") == "fast" and m < 1.2):
                continue
            cand.append((1.8 * worn(cid) * (0.85 + 0.3 * rng.random()), n, cid))

    # 4. Pick the best fits: one look per window, limited repeats, some windows left clean.
    limit = {
        "behind_text": 2,
        "polaroid": 1,
        "depth": 2,
        "sparkles": 1,
        "leak": 2,
        "color_pop": 1,
        "outline": 1,
        "echo": 1,
        "panels": 1,
        "bars": 1,
        "reveal": 1,
    }
    chosen: dict[int, str] = {}
    count: dict[str, int] = {}
    person_secs = 0.0
    target = max(1, round(len(wins) * 0.7))
    for score, n, kind in sorted(cand, reverse=True):
        if len(chosen) >= target:
            break
        if (
            (kind in learned and sum(k in learned for k in chosen.values()) >= 2)
            or n in chosen
            or count.get(kind, 0) >= limit.get(kind, 1)
            or score < 0.6
        ):
            continue
        if any(chosen.get(j) == kind for j in (n - 1, n + 1)):
            continue
        heavy = kind in ("color_pop", "depth", "outline", "echo")
        if heavy and person_secs + min(wins[n]["len"], 2.4) > 7:
            continue
        chosen[n] = kind
        count[kind] = count.get(kind, 0) + 1
        if heavy:
            person_secs += min(wins[n]["len"], 2.4)

    pool = list(WORDS[mood])
    if seen and float(np.median([r["smile"] for r in seen])) > 0.65:
        pool = pool + [("smile", "the easy kind"), ("joy", "little moments")]
    used_words = {x for h in hist for x in h}
    order = sorted(rng.permutation(len(pool)), key=lambda k: pool[k][0] in used_words)
    titles = 0
    used_text: list[str] = []
    for n, kind in sorted(chosen.items()):
        w = wins[n]
        a, b = round(w["a"] + 0.06, 2), round(w["b"] - 0.04, 2)
        e: dict[str, Any] = {"type": kind, "start": a, "end": b}
        if kind in learned:
            e.update(type="plugin", id=kind, end=round(min(b, a + float(learned[kind].get("length", 2))), 2))
        elif kind == "behind_text":
            spot_res = title_spot(w)
            assert spot_res is not None
            y, bright, _ = spot_res
            text, sub = pool[order[titles % len(pool)]]
            if title and not titles:
                text = title
            titles += 1
            used_text.append(text)
            e.update(text=text, y=round(y, 3), color=hexcol(hue, 0.24, 0.65) if bright > 140 else "#FFF3DC")
            if not words and w["box"] and w["box"][3] < 0.72:
                e["sub"] = sub
        elif kind == "polaroid":
            t, r = max(w["fc"], key=lambda p: p[1]["smile"] * (1 - p[1]["blink"]))
            snap = round(t, 2)
            t = max(min(t, w["b"] - 1.1), w["a"])
            e.update(
                snap=snap,
                start=round(t, 2),
                end=round(min(w["b"], t + 1.2), 2),
                crop_y=round(float(max(0, min(0.2, r["box"][1] - 0.14))), 3),
                label=["keep this one", "this smile", "saved"][int(rng.integers(3))],
            )
        elif kind in ("color_pop", "depth", "outline", "echo"):
            e["end"] = round(min(b, a + 2.4), 2)
        elif kind == "sparkles":
            e["face"] = [round(float(v), 3) for v in w["box"]]
        elif kind == "panels":
            e.update(end=round(min(b, a + 1.8), 2), anchor=w["anchor"])
        elif kind == "leak":
            e["strength"] = 0.5
        elif kind == "reveal":
            e["end"] = round(min(b, a + 0.9), 2)
        events.append(e)

    # Camera moves aim at the measured face. None under titles, freezes or split screens.
    for n, w in enumerate(wins):
        if chosen.get(n) in ("behind_text", "polaroid", "panels") or w["len"] < 1.2 or w["face"] < 0.6:
            continue
        if w["motion"] > 1.3 * motion_mid:
            continue
        kind = "pull" if n == len(wins) - 1 or (n + seed) % 3 == 0 else "push"
        events.append(
            {
                "type": kind,
                "start": round(w["a"], 2),
                "end": round(w["b"], 2),
                "amount": 0.09 if w["size"] > 0.2 else 0.06,
                "anchor": w["anchor"],
            }
        )

    styles = {
        "fast": ["whip", "zoom", "flash"],
        "warm": ["flash", "whip", "zoom"],
        "cool": ["whip", "flash"],
        "dark": ["zoom", "flash"],
    }[mood]
    for n, c in enumerate(cuts):
        events.append({"type": "transition", "at": c, "style": styles[(n + seed) % len(styles)]})
    gap, last = (0.9 if mood == "fast" else 1.6), -9.0
    if not words and not talking:
        thresh = float(np.percentile([p for _, p in snd["beats"]], 70)) if snd["beats"] else 0.0
        for t, p in snd["beats"]:
            if p >= thresh and t - last >= gap and 0.6 < t < dur - 0.6 and all(abs(t - c) > 0.35 for c in cuts):
                events.append({"type": "punch", "at": round(t, 2), "amount": 0.06 if mood == "fast" else 0.04})
                last = t

    grade = {
        "contrast": 0.3 if float(np.std(frames[len(frames) // 2])) < 65 else 0.2,
        "warmth": {"warm": 0.7, "cool": -0.25, "dark": 0.15, "fast": 0.35}[mood],
        "vignette": 0.28 if mood == "dark" else 0.2,
    }
    if remember:
        _history_path().write_text(
            json.dumps((hist + [sorted(set(chosen.values())) + used_text])[-8:], default=lambda v: v.item()),
            encoding="utf-8",
        )
    report = {
        "mood": mood,
        "talking": bool(talking),
        "shots": len(cuts) + 1,
        "windows": len(wins),
        "face_seen": round(len(seen) / max(1, len(faces)), 2),
        "silent": snd["silent"],
        "words": len(words),
        "picked": [f"{wins[n]['a']:.1f}s {k}" for n, k in sorted(chosen.items())],
    }
    return {"report": report, "beats": [t for t, _ in snd["beats"]], "grade": grade, "cuts": cuts, "events": events}
