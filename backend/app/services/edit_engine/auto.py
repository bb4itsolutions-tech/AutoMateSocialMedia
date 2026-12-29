"""Video-driven director, no Gemini. Measures the clip, connects Lab learnings, chooses a distinct editorial archetype, writes a plan and renders it.
    python auto.py in.mp4 out.mp4 [--title WORD] [--speech] [--plan-only]"""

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

HERE = os.path.dirname(os.path.abspath(__file__))
_WIN_FLAGS = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}

try:
    from . import lab_bridge, plugins
    from .faces import face as read_face
except ImportError:
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import lab_bridge  # type: ignore[no-redef]
    import plugins  # type: ignore[no-redef]
    from faces import face as read_face  # type: ignore[no-redef]


def _history_path() -> Path:
    try:
        from app.config import settings

        p = Path(settings.VIDEOS_DIR).resolve().parent
    except Exception:
        p = Path(HERE).resolve().parents[3] / "data"
    p.mkdir(parents=True, exist_ok=True)
    return p / "edit_engine_history.json"


def audio(path: str) -> dict[str, Any]:
    pcm = np.frombuffer(
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            **_WIN_FLAGS,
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


def video(path: str) -> tuple[float, list[np.ndarray], list[float], list[np.ndarray], list[float]]:
    cap = cv2.VideoCapture(path)
    fps = cap.get(5) or 30.0
    prev = None
    prev_hist = None
    diffs: list[float] = []
    hdiffs: list[float] = []
    grays: list[np.ndarray] = []
    small: list[np.ndarray] = []
    try:
        while True:
            ok, f = cap.read()
            if not ok:
                break
            sm = cv2.resize(f, (270, 480), interpolation=cv2.INTER_AREA)
            small.append(sm)
            g = cv2.resize(cv2.cvtColor(sm, cv2.COLOR_BGR2GRAY), (108, 192)).astype(np.float32)
            grays.append(g)
            diffs.append(0.0 if prev is None else float(np.abs(g - prev).mean()))
            prev = g
            hsv = cv2.cvtColor(sm, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256]).flatten()
            hist /= float(np.linalg.norm(hist)) + 1e-6
            hdiffs.append(0.0 if prev_hist is None else float(1.0 - np.dot(hist, prev_hist)))
            prev_hist = hist
    finally:
        cap.release()
    cuts: list[float] = []
    for i, d in enumerate(diffs):
        loc_med = float(np.median(diffs[max(0, i - 6) : i + 7])) or 1.0
        is_hard_cut = d > 22 and d > 2.4 * loc_med
        is_color_cut = d > 13.5 and hdiffs[i] > 0.26 and d > 2.8 * loc_med
        if (is_hard_cut or is_color_cut) and (not cuts or i / fps - cuts[-1] > 0.55):
            cuts.append(round(i / fps, 2))
    return fps, small, diffs, grays, cuts


def look(img: np.ndarray, mask: np.ndarray) -> Optional[dict[str, Any]]:
    """Framing, silhouette head box, and free space from one frame and its person mask."""
    m = mask > 128
    rows = np.where(m.mean(1) > 0.04)[0]
    if m.mean() < 0.04 or not len(rows):
        return None
    H, W = m.shape
    top = int(rows[0])
    bot = int(rows[-1])
    span_h = max(1, bot - top)
    head_h = max(int(0.09 * H), min(int(0.20 * H), int(0.20 * span_h)))
    head = m[top : min(H, top + head_h)]
    xs = np.where(head.any(0))[0]
    area = float(m.mean())
    hx = float(np.mean(np.where(head)[1])) / W if np.where(head)[1].size else 0.5
    hw = float((xs[-1] - xs[0]) / W) if len(xs) > 1 else 0.20
    close = bool(len(xs) > 1 and hw > 0.62 and top / H < 0.05)
    hw_clamped = float(np.clip(hw, 0.12, 0.48))
    hy0 = float(top / H)
    hy1 = float(min(0.95, hy0 + (0.28 if close else 0.17)))
    head_box = [
        float(np.clip(hx - hw_clamped * 0.5, 0.04, 0.90)),
        hy0,
        float(np.clip(hx + hw_clamped * 0.5, 0.10, 0.96)),
        hy1,
    ]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return {
        "top": top / H,
        "x": hx,
        "y": top / H + (0.17 if close else 0.09),
        "close": close,
        "area": area,
        "head_box": head_box,
        "sharp": float(cv2.Laplacian(gray, cv2.CV_64F)[m].var()),
    }


def band(mask: np.ndarray, img: np.ndarray, y: float, half_h: float = 0.05) -> tuple[float, float]:
    """How much of a horizontal title strip she covers, and how bright the free background there is."""
    H = mask.shape[0]
    s = slice(max(0, int((y - half_h) * H)), max(1, int((y + half_h) * H)))
    free = mask[s] <= 128
    gray = cv2.cvtColor(img[s], cv2.COLOR_BGR2GRAY)
    return float(1 - free.mean()), float(gray[free].mean()) if free.any() else float(gray.mean())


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
    "warm": [
        ("golden", "soft light, slow day"),
        ("serene", "effortless grace"),
        ("radiant", "that kind of light"),
        ("dreamy", "quiet golden mood"),
    ],
    "cool": [
        ("breeze", "take it slow"),
        ("poise", "quiet kind of day"),
        ("velvet", "calm & timeless"),
        ("drift", "nowhere to be"),
    ],
    "dark": [
        ("midnight", "after hours"),
        ("allure", "lights down low"),
        ("mystic", "shadow & glow"),
    ],
    "fast": [
        ("rhythm", "keep it moving"),
        ("electric", "pure main energy"),
        ("iconic", "every single beat"),
    ],
}

HERO_MOVES = {
    "behind_text", "breakout", "panels", "polaroid", "color_pop", "parallax",
    "phone_mockup", "outline", "echo", "pull_back", "freeze", "paper_cut",
    "doodle_boil", "depth", "neon", "spotlight", "speed_ramp", "boomerang",
    "clone", "magnify", "double_exposure", "duotone", "iris", "mirror",
}

MOVE_LABELS: dict[str, str] = {
    "behind_text": "3D depth title",
    "breakout": "3D frame breakout",
    "panels": "3-panel portrait split",
    "polaroid": "Smile Polaroid card",
    "color_pop": "Selective color pop",
    "parallax": "3D depth parallax",
    "phone_mockup": "Floating studio frame",
    "outline": "Crisp subject outline",
    "echo": "Motion trail echo",
    "pull_back": "Eye-line pull-back",
    "freeze": "Sticker pose freeze",
    "paper_cut": "Paper-cut collage",
    "doodle_boil": "Animated doodle rim",
    "depth": "Creamy portrait bokeh",
    "neon": "Neon rim glow",
    "spotlight": "Stage spotlight cutout",
    "speed_ramp": "Velocity speed-ramp",
    "boomerang": "Beat boomerang",
    "stutter": "Rhythm stutter",
    "clone": "Side subject clones",
    "magnify": "Detail magnifier",
    "double_exposure": "Double exposure blend",
    "duotone": "Editorial duotone",
    "iris": "Cinema iris reveal",
    "mirror": "Symmetry mirror",
    "leak": "Warm light sweep",
    "sparkles": "Starlight accents",
    "particles": "Floating bokeh",
    "ref_mask": "Lab learned wipe",
    "ref_curve": "Lab motion curve",
    "ref_wipe": "Lab divider reveal",
    "ref_cutout": "Lab cutout entrance",
}

ARCHETYPE_TITLES: dict[str, str] = {
    "magazine_3d": "3D Magazine Depth",
    "glamour_keepsake": "Glamour Keepsake",
    "studio_cutout": "3D Parallax & Cutout",
    "triptych_motion": "Cinema Triptych",
    "rhythm_velocity": "Beat Velocity & Echo",
    "editorial_collage": "Editorial Collage",
    "noir_spotlight": "Spotlight & Duo-Glow",
    "lab_signature": "Lab Learned Style",
}

ARCHETYPE_BOOSTS: dict[str, set[str]] = {
    "magazine_3d": {"behind_text", "breakout", "color_pop", "depth"},
    "glamour_keepsake": {"polaroid", "pull_back", "depth", "freeze", "sparkles"},
    "studio_cutout": {"parallax", "phone_mockup", "outline", "color_pop", "clone"},
    "triptych_motion": {"panels", "speed_ramp", "echo", "clone", "behind_text"},
    "rhythm_velocity": {"speed_ramp", "boomerang", "stutter", "echo", "neon", "panels"},
    "editorial_collage": {"paper_cut", "doodle_boil", "magnify", "pull_back", "iris", "outline"},
    "noir_spotlight": {"spotlight", "double_exposure", "duotone", "neon", "depth"},
    "lab_signature": {"parallax", "breakout", "behind_text", "color_pop", "panels", "speed_ramp"},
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
        return json.loads(_history_path().read_text(encoding="utf-8"))[-6:]
    except (OSError, ValueError):
        return []


def slots(
    shots: list[tuple[float, float]], beats: list[tuple[float, float]], longest: float = 2.6
) -> list[tuple[float, float, int]]:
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


def analyze_clip(
    path: str,
    matte_fn: Optional[Callable[[np.ndarray], np.ndarray]] = None,
) -> dict[str, Any]:
    """Measure framing, facial expressions, person silhouettes, motion, cuts, and audio beats once per clip."""
    if matte_fn is None:
        try:
            from .matte import matte as matte_fn
        except ImportError:
            from matte import matte as matte_fn  # type: ignore[no-redef]

    fps, frames, diffs, grays, cuts = video(path)
    if not frames:
        raise ValueError(f"Unreadable video: {path}")
    dur = len(frames) / fps
    snd = audio(path)
    seed = int(hashlib.md5(b"".join(f.tobytes() for f in frames[:: max(1, len(frames) // 12)])).hexdigest()[:8], 16)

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

    effective_cuts: list[float] = []
    for c in cuts:
        if not effective_cuts or c - effective_cuts[-1] >= 1.25:
            effective_cuts.append(c)

    wins: list[dict[str, Any]] = []
    for a, b, shot in slots(list(zip([0.0] + effective_cuts, effective_cuts + [dur])), snd["beats"]):
        fc = [(t, r) for t, r in faces if a <= t < b and r]
        total = max(1, sum(a <= t < b for t, _ in faces))
        sample_ts = [a + 0.15, (a + b) / 2, b - 0.15] if b - a > 1 else [(a + b) / 2]
        samples: list[dict[str, Any]] = []
        for t in sample_ts:
            idx_f = min(len(frames) - 1, max(0, int(t * fps)))
            im = frames[idx_f]
            mk = cv2.resize(matte_fn(im), (270, 480))
            s = look(im, mk)
            if s:
                samples.append({**s, "t": t, "idx": idx_f, "mask": mk, "img": im})

        box: Optional[list[float]] = None
        if fc:
            bx = np.array([r["box"] for _, r in fc])
            box = [float(v) for v in (*bx[:, :2].min(0), *bx[:, 2:].max(0))]
        elif samples:
            hbx = np.array([s["head_box"] for s in samples])
            box = [float(v) for v in (*hbx[:, :2].min(0), *hbx[:, 2:].max(0))]

        subj_m, bg_m = 0.0, 0.0
        if samples:
            mid_s = samples[len(samples) // 2]
            i0 = max(1, min(len(grays) - 1, mid_s["idx"]))
            g_diff = np.abs(grays[i0] - grays[i0 - 1])
            m_small = cv2.resize(mid_s["mask"], (108, 192)) > 128
            if m_small.any():
                subj_m = float(g_diff[m_small].mean())
            if (~m_small).any():
                bg_m = float(g_diff[~m_small].mean())

        med = lambda key, d=0.0: float(np.median([r[key] for _, r in fc])) if fc else d
        subj_cov = len(samples) / max(1, len(sample_ts))
        face_cov = len(fc) / total
        face_h = float(np.median([r["box"][3] - r["box"][1] for _, r in fc])) if fc else 0.0
        face_w = float(np.median([r["box"][2] - r["box"][0] for _, r in fc])) if fc else 0.0
        win_size = face_h if fc else (float(np.median([s["head_box"][3] - s["head_box"][1] for s in samples])) if samples else 0.0)

        is_tight_close = (face_h > 0.31) or (not fc and bool(samples) and any(s["close"] for s in samples))
        is_wide_full = (0 < face_h < 0.17) or (not fc and bool(samples) and max(s["area"] for s in samples) < 0.38)
        scale = "closeup" if is_tight_close else ("full_body" if is_wide_full else "medium")

        best_smile = max((r["smile"] * (1 - r["blink"]) for _, r in fc), default=0.0)
        eye_anchor = (
            [round((box[0] + box[2]) / 2, 3), round(box[1] + 0.38 * (box[3] - box[1]), 3)]
            if box
            else [0.5, 0.28]
        )
        wins.append(
            {
                "a": a,
                "b": b,
                "len": b - a,
                "shot": shot,
                "s": samples,
                "box": box,
                "scale": scale,
                "best_smile": best_smile,
                "face": face_cov,
                "face_w": face_w,
                "subject": max(face_cov, subj_cov * 0.85),
                "size": win_size,
                "smile": med("smile"),
                "turn": float(np.ptp([r["turn"] for _, r in fc])) if fc else 0.25,
                "motion": float(np.median(diffs[int(a * fps) + 2 : int(b * fps) - 1] or [0])),
                "subj_motion": subj_m,
                "bg_motion": bg_m,
                "anchor": eye_anchor,
                "fc": fc,
            }
        )

    sampled_frames = frames[:: max(1, len(frames) // 16)]
    mean = np.mean([f.reshape(-1, 3).mean(0) for f in sampled_frames], axis=0)
    light, warm = float(mean.mean()), float(mean[2] - mean[0])
    motion_mid = float(np.median([w["motion"] for w in wins])) or 1.0
    fast = (snd["pace"] > 2.4 and motion_mid > 5.8) or motion_mid > 7.5
    mood = "dark" if light < 80 else "fast" if fast else "warm" if warm > 6 else "cool"
    anys = next((s for w in wins for s in w["s"]), None)
    hue = outfit_colour(anys["img"], anys["mask"]) if anys else None
    if hue is None:
        hue = {"warm": 0.05, "cool": 0.57, "dark": 0.85, "fast": 0.92}[mood]

    for w in wins:
        m = w["motion"] / motion_mid
        cam_steady = w["bg_motion"] <= max(6.0, 0.95 * motion_mid)
        subj_active = w["subj_motion"] > max(3.8, 1.18 * max(1.0, w["bg_motion"]))
        if (fast or snd["pace"] > 2.6) and (subj_active or m > 1.22):
            action = "dance_energy"
        elif w["turn"] > 0.18 or (subj_active and cam_steady):
            action = "turn_or_sway"
        elif not cam_steady or m > 1.15:
            action = "walk_or_pan"
        elif w["best_smile"] > 0.62 and w["face"] > 0.65:
            action = "smile_moment"
        else:
            action = "calm_pose"
        w["action"] = action
        w["cam_steady"] = cam_steady
        w["subj_active"] = subj_active

    return {
        "path": path,
        "fps": fps,
        "dur": dur,
        "cuts": cuts,
        "snd": snd,
        "seed": seed,
        "faces": faces,
        "seen": seen,
        "talking": talking,
        "wins": wins,
        "light": light,
        "warm": warm,
        "motion_mid": motion_mid,
        "fast": fast,
        "mood": mood,
        "hue": hue,
    }


def _score_archetypes(
    clip: dict[str, Any],
    worn: Callable[[str], float],
    lab_ctx: dict[str, Any],
    *,
    ignore_history: bool = False,
) -> dict[str, float]:
    wins = clip["wins"]
    dur = clip["dur"]
    cuts = clip["cuts"]
    snd = clip["snd"]
    mood = clip["mood"]
    fast = clip["fast"]
    motion_mid = clip["motion_mid"]

    clip_best_smile = max((w["best_smile"] for w in wins), default=0.0)
    clip_max_turn = max((w["turn"] for w in wins), default=0.0)
    full_ratio = sum(w["scale"] == "full_body" for w in wins) / max(1, len(wins))
    med_ratio = sum(w["scale"] == "medium" for w in wins) / max(1, len(wins))
    close_ratio = sum(w["scale"] == "closeup" for w in wins) / max(1, len(wins))
    dance_ratio = sum(w["action"] == "dance_energy" for w in wins) / max(1, len(wins))
    walk_ratio = sum(w["action"] == "walk_or_pan" for w in wins) / max(1, len(wins))
    cuts_per_sec = len(cuts) / max(1.0, dur)
    w_fn = (lambda _: 1.0) if ignore_history else worn

    scores = {
        "magazine_3d": (
            1.36 + 0.48 * med_ratio + 0.35 * full_ratio + (0.20 if motion_mid < 5.2 else 0.0)
        ) * w_fn("arch:magazine_3d"),
        "glamour_keepsake": (
            1.20 + (0.72 if clip_best_smile > 0.65 else 0.12) + 0.25 * med_ratio + (0.14 if mood == "warm" else 0.0)
        ) * w_fn("arch:glamour_keepsake"),
        "studio_cutout": (
            1.32 + 0.65 * full_ratio + 0.32 * med_ratio + 0.25 * walk_ratio + (0.18 if motion_mid < 6.2 else 0.0)
        ) * w_fn("arch:studio_cutout"),
        "triptych_motion": (
            1.28 + (0.62 if clip_max_turn > 0.18 else 0.12) + (0.36 if len(cuts) >= 1 else 0.0) + 0.20 * med_ratio
        ) * w_fn("arch:triptych_motion"),
        "rhythm_velocity": (
            1.14 + (0.88 if fast or dance_ratio > 0.25 or cuts_per_sec > 0.38 or snd["pace"] > 2.65 else 0.18 if len(cuts) >= 2 else 0.0)
        ) * w_fn("arch:rhythm_velocity"),
        "editorial_collage": (
            1.28 + 0.58 * full_ratio + 0.38 * med_ratio + (0.26 if mood in ("cool", "warm") and not fast else 0.0)
        ) * w_fn("arch:editorial_collage"),
        "noir_spotlight": (
            1.22 + 0.68 * close_ratio + 0.24 * med_ratio + (0.65 if mood in ("dark", "cool") else 0.14)
        ) * w_fn("arch:noir_spotlight"),
    }
    if lab_ctx.get("has_lab"):
        ref_sc = float(lab_ctx.get("reference_score") or 0.55)
        plug_bonus = 0.40 if lab_ctx.get("approved_plugins") else 0.0
        scores["lab_signature"] = (1.34 + 0.68 * ref_sc + plug_bonus) * w_fn("arch:lab_signature")
    return scores


def direct_from_analysis(
    clip: dict[str, Any],
    *,
    title: Optional[str] = None,
    use_speech: Optional[bool] = None,
    remember: bool = True,
    avoid_top_banner: bool = False,
    archetype_override: Optional[str] = None,
    exclude_moves: Optional[set[str]] = None,
    force_lab: bool = False,
    variant_salt: int = 0,
) -> dict[str, Any]:
    path = clip["path"]
    dur = clip["dur"]
    cuts = clip["cuts"]
    snd = clip["snd"]
    seed = clip["seed"] + variant_salt * 7919
    rng = np.random.default_rng(seed)
    faces = clip["faces"]
    seen = clip["seen"]
    talking = clip["talking"]
    wins = clip["wins"]
    light = clip["light"]
    motion_mid = clip["motion_mid"]
    fast = clip["fast"]
    mood = clip["mood"]
    hue = clip["hue"]

    if use_speech is None:
        use_speech = talking
    words: list[tuple[str, float, float]] = []
    if use_speech:
        try:
            words = speech(path)
        except Exception as exc:
            print("No captions from speech:", type(exc).__name__)
    events: list[dict[str, Any]] = word_captions(words)

    def title_spot(w: dict[str, Any], win_idx: int = 0) -> Optional[tuple[float, float, float]]:
        if not w["s"] or not w["box"] or w["len"] < 1.3 or w["scale"] == "closeup":
            return None
        min_top = min(s["top"] for s in w["s"])
        face_top, face_bot = w["box"][1], w["box"][3]
        if min_top >= 0.14 and not (avoid_top_banner and win_idx == 0):
            y_a = float(np.clip(min_top - 0.02, 0.16 if avoid_top_banner else 0.12, 0.22))
            if face_top >= y_a + 0.045:
                cov_a = [band(s["mask"], s["img"], y_a, 0.045) for s in w["s"]]
                if max(c for c, _ in cov_a) <= 0.52:
                    return y_a, float(np.mean([b for _, b in cov_a])), float(np.mean([c for c, _ in cov_a]))
        if face_bot <= 0.52:
            y_b = float(np.clip(face_bot + 0.11, 0.45, 0.60))
            cov_b = [band(s["mask"], s["img"], y_b, 0.06) for s in w["s"]]
            mean_c = float(np.mean([c for c, _ in cov_b]))
            if 0.12 <= mean_c <= 0.78 and max(c for c, _ in cov_b) <= 0.84:
                return y_b, float(np.mean([b for _, b in cov_b])), mean_c * 0.65
        return None

    hist = past_effects()
    worn = lambda tag: 0.42 ** sum(tag in h for h in hist)
    cuts_per_sec = len(cuts) / max(1.0, dur)
    avg_face_cov = float(np.mean([w["face"] for w in wins])) if wins else 0.0
    med_face_w = float(np.median([w["face_w"] for w in wins if w["face_w"] > 0] or [0.18]))

    is_lab_arch = archetype_override == "lab_signature" or force_lab
    lab_ctx = lab_bridge.resolve_lab_context(
        face_cov=avg_face_cov,
        face_width=med_face_w,
        motion_mid=motion_mid,
        cuts_per_sec=cuts_per_sec,
        snd_pace=float(snd["pace"]),
        dur=dur,
        worn_fn=worn,
        force_lab=is_lab_arch,
        clip_seed=clip["seed"],
    )

    arch_scores = _score_archetypes(clip, worn, lab_ctx)
    if archetype_override and archetype_override in ARCHETYPE_TITLES:
        archetype = archetype_override
    else:
        archetype = max(arch_scores.items(), key=lambda kv: kv[1] * (0.90 + 0.20 * rng.random()))[0]
    arch_boosts = ARCHETYPE_BOOSTS.get(archetype, ARCHETYPE_BOOSTS["magazine_3d"])
    excluded = set(exclude_moves or ())
    lab_drops = set(lab_ctx.get("drop_moves") or ())
    lab_boosts: dict[str, float] = dict(lab_ctx.get("boost_moves") or {})

    cand: list[tuple[float, int, str]] = []
    window_tags: list[str] = []
    for n, w in enumerate(wins):
        L, m, sm, sz = w["len"], w["motion"] / motion_mid, w["smile"], w["size"]
        subj = w["subject"]
        scale = w["scale"]
        full = scale == "full_body"
        not_close = scale != "closeup"
        calm = m < 1.15
        cam_steady = w["cam_steady"]
        subj_active = w["subj_active"]
        steady = w["face"] > 0.68 and w["turn"] < 0.28
        best = w["best_smile"]
        action = w["action"]
        window_tags.append(f"{w['a']:.1f}s {scale}/{action}")

        def add(kind: str, score: float) -> None:
            if kind in lab_drops:
                return
            ex_mult = 0.18 if kind in excluded else 1.0
            a_boost = 1.48 if kind in arch_boosts else 0.94
            l_boost = float(lab_boosts.get(kind, 1.0))
            w_mult = 1.0 if archetype_override else worn(kind)
            cand.append((score * a_boost * l_boost * ex_mult * w_mult * (0.90 + 0.20 * rng.random()), n, kind))

        roll = lambda base: base + 0.26 * rng.random()

        spot = title_spot(w, n)
        if spot:
            add("behind_text", 2.05 - spot[2] * 0.45 + (0.32 if n == 0 else 0))

        if n == 0 and w["box"] and 0.10 < sz < 0.29 and w["face"] > 0.68:
            add("pull_back", roll(1.48))

        if not_close and subj > 0.66 and L > 1.32 and (w["box"] is None or w["box"][3] <= 0.45):
            add("breakout", roll(1.62))

        if not_close and subj > 0.62 and L > 1.25:
            add("color_pop", roll(1.50))
            if cam_steady:
                add("parallax", roll(1.52))
                add("clone", roll(1.30))
            if w["face"] > 0.65 and (calm or fast):
                add("outline", roll(1.34))
            if calm:
                add("spotlight", roll(1.38 if mood in ("dark", "cool") else 1.18))
                add("double_exposure", roll(1.28 if mood in ("dark", "cool") else 1.10))
                add("duotone", roll(1.22 if mood in ("cool", "fast") else 1.06))
        if subj > 0.62 and sz > 0.11 and calm:
            add("depth", 1.60 if scale == "closeup" else 1.38)
        if w["box"] and w["face"] > 0.72 and L > 1.35:
            add("magnify", roll(1.32 if not_close else 1.05))
            if n == 0 or n == len(wins) - 1:
                add("iris", roll(1.20))

        if w["box"] and w["face"] > 0.72 and L > 1.35 and (action in ("turn_or_sway", "dance_energy") or len(wins) >= 3):
            add("panels", roll(1.56))
        if (action in ("turn_or_sway", "walk_or_pan", "dance_energy") or m > 1.06) and L > 1.42:
            add("speed_ramp", 1.36 + min(0.55, max(0.0, m - 1)))
        if (action in ("turn_or_sway", "dance_energy") or subj_active) and L > 1.2:
            add("echo", 1.30 + min(0.55, max(0.0, m - 1)))
        if (action in ("dance_energy", "turn_or_sway") or fast) and L > 1.45 and snd["beats"]:
            add("boomerang", roll(1.26))
            add("stutter", roll(1.18))
            if not_close:
                add("neon", roll(1.24))

        if not_close and best > 0.56 and w["fc"] and dur >= 7.5 and n > 0:
            add("polaroid", 1.18 + best * 0.75)
        if not_close and best > 0.65 and w["face"] > 0.72 and L > 1.2 and n > 0:
            add("freeze", 1.05 + best * 0.62)
        if n > 0 and not_close and w["face"] > 0.70 and dur >= 8.0:
            add("phone_mockup", roll(1.24))
        if not_close and cam_steady and w["face"] > 0.66 and calm and L > 1.3:
            add("paper_cut", roll(1.26 if full else 1.14))
            add("doodle_boil", roll(1.28 if full else 1.16))

        if mood in ("warm", "cool") and sz > 0.13:
            add("leak", 0.96 if mood == "warm" else 0.84)
        if (sm > 0.55 or action == "smile_moment") and w["face"] > 0.65:
            add("sparkles", 0.68 + sm * 0.48)
        if mood in ("warm", "cool") and calm and w["box"] and not_close:
            add("particles", roll(0.92))

        if title:
            if w["face"] > 0.8:
                add("face_tag", roll(1.1))
            if not_close:
                add("headline_wall", roll(1.4))
                add("cover_story", roll(1.4))
            if w["box"] and w["box"][3] < 0.6 and steady:
                add("glass_type", roll(1.3))

    learned = dict(lab_ctx.get("approved_plugins") or {})
    for cid, c in learned.items():
        when = c.get("when", {}) if isinstance(c.get("when"), dict) else {}
        for n, w in enumerate(wins):
            close = w["scale"] == "closeup"
            m = w["motion"] / motion_mid
            if w["len"] < float(when.get("min_len", 1.2)):
                continue
            if when.get("needs_face") and w["face"] < 0.68:
                continue
            if (when.get("framing") == "close" and not close) or (when.get("framing") == "full" and close):
                continue
            if (when.get("motion") == "calm" and m > 1.20) or (when.get("motion") == "fast" and m < 1.10):
                continue
            base_plug = 3.15 if archetype == "lab_signature" else 2.45
            ex_m = 0.25 if cid in excluded else 1.0
            cand.append((base_plug * ex_m * worn(cid) * (0.90 + 0.20 * rng.random()), n, cid))

    limit = {k: 1 for k in (
        "behind_text", "polaroid", "depth", "sparkles", "leak", "color_pop", "outline",
        "echo", "panels", "bars", "reveal", "breakout", "freeze", "speed_ramp", "rewind",
        "clone", "spotlight", "magnify", "grid", "shake", "rgb_glitch", "bg_swap", "parallax",
        "face_tag", "neon", "double_exposure", "comic", "duotone", "vhs", "old_film",
        "particles", "mirror", "tilt_shift", "iris", "tile_flip", "before_after", "boomerang",
        "stutter", "phone_mockup", "headline_wall", "doodle_boil", "cover_story", "glass_type",
        "paper_cut", "pull_back",
    )}
    time_kinds = {"freeze", "speed_ramp", "rewind", "boomerang", "stutter"}
    ambient_only = {"leak", "sparkles", "particles"}
    chosen: dict[int, str] = {}
    count: dict[str, int] = {}
    person_secs = 0.0
    time_moves_picked = 0
    ambient_picked = 0
    max_for_dur = 3 if dur <= 12 else 4 if dur <= 20 else 5
    target = min(max_for_dur, max(2 if len(wins) >= 2 else 1, round(len(wins) * 0.68)))

    for score, n, kind in sorted(cand, reverse=True):
        if len(chosen) >= target:
            break
        if (
            (kind in learned and sum(k in learned for k in chosen.values()) >= 2)
            or n in chosen
            or count.get(kind, 0) >= limit.get(kind, 1)
            or score < 0.35
        ):
            continue
        if kind in ambient_only and ambient_picked >= 1:
            continue
        if kind in time_kinds and time_moves_picked >= 1:
            continue
        if any(chosen.get(j) == kind for j in (n - 1, n + 1)):
            continue
        heavy = kind in (
            "color_pop", "depth", "outline", "echo", "breakout", "clone", "spotlight",
            "bg_swap", "parallax", "neon", "double_exposure", "headline_wall", "cover_story", "paper_cut",
        )
        if heavy and person_secs + min(wins[n]["len"], 2.4) > 7.5:
            continue
        chosen[n] = kind
        count[kind] = count.get(kind, 0) + 1
        if kind in ambient_only:
            ambient_picked += 1
        if kind in time_kinds:
            time_moves_picked += 1
        if heavy:
            person_secs += min(wins[n]["len"], 2.4)

    pool = list(WORDS[mood])
    if seen and float(np.median([r["smile"] for r in seen])) > 0.65:
        pool = pool + [("radiant", "the easy kind"), ("bliss", "little moments")]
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
            spot_res = title_spot(w, n)
            assert spot_res is not None
            y, bright, _ = spot_res
            text, sub = pool[order[titles % len(order)]]
            if title and not titles:
                text = title
            titles += 1
            used_text.append(text)
            text_col = hexcol(hue, 0.22, 0.72) if bright > 165 else "#FFF4D6"
            e.update(text=text, y=round(y, 3), color=text_col)
            if not words and w["box"] and y < 0.30 and w["box"][3] < 0.72:
                e["sub"] = sub
        elif kind == "polaroid":
            t, r = max(w["fc"], key=lambda p: p[1]["smile"] * (1 - p[1]["blink"]))
            snap = round(t, 2)
            t = max(min(t, w["b"] - 1.1), w["a"])
            e.update(
                snap=snap,
                start=round(t, 2),
                end=round(min(w["b"], t + 1.25), 2),
                crop_y=round(float(max(0, min(0.2, r["box"][1] - 0.14))), 3),
                label=["keep this one", "this smile", "saved"][int(rng.integers(3))],
            )
        elif kind in ("color_pop", "depth", "outline", "echo"):
            e["end"] = round(min(b, a + 2.4), 2)
        elif kind == "sparkles":
            e["face"] = [round(float(v), 3) for v in (w["box"] or [0.3, 0.15, 0.7, 0.45])]
        elif kind == "panels":
            e.update(end=round(min(b, a + 1.85), 2), anchor=w["anchor"])
        elif kind == "freeze":
            e.update(end=round(min(b, a + 1.1), 2), label=title or "")
        elif kind == "breakout":
            e["end"] = round(min(b, a + 2.4), 2)
            if w["box"]:
                e["face"] = [round(float(v), 3) for v in w["box"]]
        elif kind in ("clone", "spotlight", "speed_ramp", "rewind"):
            e["end"] = round(min(b, a + 2.4), 2)
        elif kind == "magnify":
            e.update(end=round(min(b, a + 1.8), 2), face=[round(float(v), 3) for v in (w["box"] or [0.35, 0.15, 0.65, 0.35])])
        elif kind == "grid":
            e["end"] = round(min(b, a + 1.6), 2)
        elif kind == "shake":
            e["end"] = round(min(b, a + 0.7), 2)
        elif kind == "rgb_glitch":
            e["end"] = round(min(b, a + 0.6), 2)
        elif kind in (
            "bg_swap", "parallax", "neon", "double_exposure", "comic", "duotone", "vhs", "old_film",
            "particles", "mirror", "tilt_shift", "before_after", "boomerang", "stutter", "tile_flip", "iris", "face_tag",
        ):
            e["end"] = round(
                min(b, a + (1.4 if kind in ("comic", "boomerang", "stutter", "tile_flip", "iris", "mirror") else 2.2)),
                2,
            )
            if w["box"]:
                e["face"] = [round(float(v), 3) for v in w["box"]]
            if kind == "particles":
                e["kind"] = {"warm": "petals", "cool": "snow"}.get(mood, "bokeh")
            if kind == "face_tag":
                e["label"] = title
        elif kind in (
            "phone_mockup", "headline_wall", "doodle_boil", "cover_story", "glass_type", "paper_cut", "pull_back",
        ):
            e["end"] = round(min(b, a + (1.35 if kind == "pull_back" else 2.2)), 2)
            if w["box"]:
                e["face"] = [round(float(v), 3) for v in w["box"]]
            if kind in ("headline_wall", "cover_story", "glass_type"):
                e["text"] = title
        elif kind == "leak":
            e["strength"] = 0.45
        elif kind == "reveal":
            e["end"] = round(min(b, a + 0.9), 2)
        events.append(e)

    # Inject active Lab Reference learned transitions:
    # - Always in `lab_signature` (up to 2 learned wipes/curves/cutouts)
    # - Automatically in standard auto-schedule mode (`archetype_override is None`) when fit >= 0.54
    # - Omitted on non-Lab explicit comparison cuts so all 3 comparison cuts look maximally distinct!
    ref_profile = lab_ctx.get("reference_profile")
    ref_accents: list[dict[str, Any]] = []
    allow_ref_injection = (
        archetype == "lab_signature"
        or (archetype_override is None and float(lab_ctx.get("reference_score") or 0.0) >= 0.54)
    )
    if ref_profile is not None and allow_ref_injection:
        heavy_frame_wins = {n for n, k in chosen.items() if k in ("polaroid", "panels", "freeze", "phone_mockup", "breakout")}
        ref_accents = lab_bridge.build_reference_accents(
            ref_profile,
            wins=wins,
            cuts=cuts,
            beats=snd["beats"],
            dur=dur,
            occupied_windows=heavy_frame_wins,
            max_accents=2 if archetype == "lab_signature" else 1,
        )
        events.extend(ref_accents)

    # Throttle cut transitions on pre-edited rapid montages (>0.45 cuts/sec) so they don't strobe
    styles = {
        "fast": ["through", "whip", "spin", "flash"],
        "warm": ["through", "whip", "flash"],
        "cool": ["whip", "through"],
        "dark": ["zoom", "flash"],
    }[mood]
    min_cut_gap = 2.2 if cuts_per_sec > 0.45 else 0.6
    last_tr = -9.0
    for n, c in enumerate(cuts):
        if any(abs(c - float(ra["start"])) < 0.45 for ra in ref_accents):
            continue
        if c - last_tr >= min_cut_gap and 0.4 < c < dur - 0.4:
            events.append({"type": "transition", "at": c, "style": styles[(n + seed) % len(styles)]})
            last_tr = c

    busy_spans = [(wins[n]["a"], wins[n]["b"]) for n in chosen] + [(ra["start"], ra["end"]) for ra in ref_accents]
    gap, last = (1.6 if mood == "fast" else 2.4), -9.0
    if not words and not talking and snd["beats"]:
        thresh = float(np.percentile([p for _, p in snd["beats"]], 80))
        for t, p in snd["beats"]:
            in_busy = any(sa - 0.15 <= t <= sb + 0.15 for sa, sb in busy_spans)
            if not in_busy and p >= thresh and t - last >= gap and 0.7 < t < dur - 0.7 and all(abs(t - c) > 0.4 for c in cuts):
                events.append({"type": "punch", "at": round(t, 2), "amount": 0.032 if mood == "fast" else 0.024})
                last = t

    # Keep 100% untouched original pixels on normal exposure; micro-lift ONLY if genuinely dark (zero vignette!)
    if light < 60:
        grade = {"contrast": 0.05, "warmth": 0.05, "vignette": 0.0}
    else:
        grade = {"contrast": 0.0, "warmth": 0.0, "vignette": 0.0}

    used_lab_tags: list[str] = []
    if ref_accents and ref_profile is not None:
        used_lab_tags.append(f"ref:{ref_profile.get('id')}")

    if remember:
        _history_path().write_text(
            json.dumps(
                (hist + [sorted(set(chosen.values())) + used_text + used_lab_tags + [f"arch:{archetype}"]])[-10:],
                default=lambda v: v.item(),
            ),
            encoding="utf-8",
        )

    picked_labels = [
        f"{wins[n]['a']:.1f}s {k} ({wins[n]['scale']}/{wins[n]['action']})"
        for n, k in sorted(chosen.items())
    ]
    for ra in ref_accents:
        picked_labels.append(f"{ra['start']:.1f}s {ra['type']} ({ra.get('ref_name', 'Lab')})")

    move_summary_parts = [
        MOVE_LABELS.get(k, learned[k].get("name", k) if k in learned else k.replace("_", " ").title())
        for _, k in sorted(chosen.items())
    ]
    for ra in ref_accents:
        lbl = MOVE_LABELS.get(ra["type"], "Lab transition")
        if lbl not in move_summary_parts:
            move_summary_parts.insert(0, lbl)

    arch_title = ARCHETYPE_TITLES.get(archetype, archetype.replace("_", " ").title())
    if archetype == "lab_signature" and ref_profile is not None:
        arch_title = f"Lab · {str(ref_profile.get('name') or 'Reference')[:26]}"

    lab_applied = ""
    if ref_accents and ref_profile is not None:
        lab_applied = f"Reference Lab: {ref_profile.get('name')}"
    elif any(k in learned for k in chosen.values()):
        p_names = [learned[k].get("name", k) for k in chosen.values() if k in learned]
        lab_applied = "Learned Plugin: " + ", ".join(p_names)
    elif lab_ctx.get("summary_label"):
        lab_applied = str(lab_ctx["summary_label"])

    report = {
        "archetype": archetype,
        "cut_title": arch_title,
        "cut_summary": " · ".join(dict.fromkeys(move_summary_parts))[:110] or "Clean beat-synced flow",
        "lab_applied": lab_applied,
        "mood": mood,
        "talking": bool(talking),
        "shots": len(cuts) + 1,
        "windows": len(wins),
        "face_seen": round(len(seen) / max(1, len(faces)), 2),
        "subject_seen": round(float(np.mean([w["subject"] for w in wins])) if wins else 0.0, 2),
        "silent": snd["silent"],
        "words": len(words),
        "scenes": window_tags,
        "picked": picked_labels,
        "chosen_moves": [k for _, k in sorted(chosen.items())],
    }
    return {"report": report, "beats": [t for t, _ in snd["beats"]], "grade": grade, "cuts": cuts, "events": events}


def direct(
    path: str,
    title: Optional[str] = None,
    use_speech: Optional[bool] = None,
    matte_fn: Optional[Callable[[np.ndarray], np.ndarray]] = None,
    remember: bool = True,
    avoid_top_banner: bool = False,
    archetype_override: Optional[str] = None,
) -> dict[str, Any]:
    clip = analyze_clip(path, matte_fn=matte_fn)
    return direct_from_analysis(
        clip,
        title=title,
        use_speech=use_speech,
        remember=remember,
        avoid_top_banner=avoid_top_banner,
        archetype_override=archetype_override,
    )


def direct_three_cuts(
    path: str,
    *,
    avoid_top_banner: bool = False,
    matte_fn: Optional[Callable[[np.ndarray], np.ndarray]] = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Analyze `path` ONCE and build 3 genuinely distinct, video-tailored & Lab-connected candidate cuts."""
    clip = analyze_clip(path, matte_fn=matte_fn)
    rng = np.random.default_rng(clip["seed"])
    cuts_per_sec = len(clip["cuts"]) / max(1.0, clip["dur"])
    avg_face_cov = float(np.mean([w["face"] for w in clip["wins"]])) if clip["wins"] else 0.0
    med_face_w = float(np.median([w["face_w"] for w in clip["wins"] if w["face_w"] > 0] or [0.18]))
    hist = past_effects()
    worn = lambda tag: 0.65 ** sum(tag in h for h in hist)

    lab_ctx = lab_bridge.resolve_lab_context(
        face_cov=avg_face_cov,
        face_width=med_face_w,
        motion_mid=clip["motion_mid"],
        cuts_per_sec=cuts_per_sec,
        snd_pace=float(clip["snd"]["pace"]),
        dur=clip["dur"],
        worn_fn=worn,
        force_lab=True,
        clip_seed=clip["seed"],
    )

    base_scores = _score_archetypes(clip, worn, lab_ctx, ignore_history=False)
    # Stratified 3-family selection + per-clip content seed guarantees diverse 3-edit sets across videos!
    editorial_family = ["magazine_3d", "glamour_keepsake", "editorial_collage", "studio_cutout"]
    dynamic_family = ["triptych_motion", "rhythm_velocity", "noir_spotlight", "studio_cutout", "editorial_collage"]

    def _pick_from(pool_keys: list[str], already: set[str], salt_off: int) -> Optional[str]:
        local_rng = np.random.default_rng(clip["seed"] + salt_off * 104729)
        options = [k for k in pool_keys if k in base_scores and k not in already]
        if not options:
            return None
        return max(options, key=lambda k: base_scores[k] * (0.76 + 0.48 * local_rng.random()))

    picked_styles: list[str] = []
    if clip["talking"]:
        picked_styles.append("kinetic_text")

    p1 = _pick_from(editorial_family, set(picked_styles), 1)
    if p1:
        picked_styles.append(p1)
    p2 = _pick_from(dynamic_family, set(picked_styles), 2)
    if p2 and len(picked_styles) < 3:
        picked_styles.append(p2)

    if len(picked_styles) < 3 and "lab_signature" in base_scores and float(lab_ctx.get("reference_score") or 0.0) >= 0.45:
        # Include Lab Learned Style on ~2/3 of clips or whenever approved plugins exist, rotating cleanly on the rest
        if lab_ctx.get("approved_plugins") or (clip["seed"] % 3 != 0):
            picked_styles.append("lab_signature")

    all_ranked = sorted(
        base_scores.keys(),
        key=lambda k: base_scores[k] * (0.78 + 0.44 * rng.random()),
        reverse=True,
    )
    for arch_key in all_ranked:
        if len(picked_styles) >= 3:
            break
        if arch_key not in picked_styles:
            picked_styles.append(arch_key)

    used_hero_moves: set[str] = set()
    specs: list[dict[str, Any]] = []
    for idx, style_key in enumerate(picked_styles[:3]):
        if style_key == "kinetic_text":
            specs.append({
                "style": "kinetic_text",
                "cut_title": "Kinetic Speech Typography",
                "cut_summary": "Offline word-synced 3D kinetic typography behind speaker",
                "plan": None,
            })
            continue
        plan = direct_from_analysis(
            clip,
            use_speech=False,
            remember=False,
            avoid_top_banner=avoid_top_banner,
            archetype_override=style_key,
            exclude_moves=set(used_hero_moves),
            force_lab=(style_key == "lab_signature"),
            variant_salt=idx + 1,
        )
        rep = plan["report"]
        for mv in rep.get("chosen_moves") or []:
            if mv in HERO_MOVES or mv in (lab_ctx.get("approved_plugins") or {}):
                used_hero_moves.add(mv)
        specs.append({
            "style": style_key,
            "cut_title": rep["cut_title"],
            "cut_summary": rep["cut_summary"],
            "lab_applied": rep.get("lab_applied") or "",
            "plan": plan,
        })
    return clip, specs


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--title")
    ap.add_argument("--speech", action="store_true", default=None)
    ap.add_argument("--archetype", default="")
    ap.add_argument("--plan-only", action="store_true")
    ap.add_argument("--no-remember", action="store_true")
    ap.add_argument("--mirror", action="store_true")
    ap.add_argument("--hook-text", default="")
    ap.add_argument("--subscribe-text", default="")
    a = ap.parse_args()
    plan = direct(
        a.src,
        a.title,
        a.speech,
        remember=not (a.plan_only or a.no_remember),
        avoid_top_banner=bool(a.hook_text),
        archetype_override=a.archetype or None,
    )
    plan_path = a.out + ".plan.json"
    with open(plan_path, "w", encoding="utf-8") as pf:
        json.dump(plan, pf, indent=1, default=lambda v: v.item())
    print(plan["report"])
    if not a.plan_only:
        cmd = [sys.executable, os.path.join(HERE, "engine.py"), a.src, plan_path, a.out]
        if a.mirror:
            cmd.append("--mirror")
        if a.hook_text:
            cmd.extend(["--hook-text", a.hook_text])
        if a.subscribe_text:
            cmd.extend(["--subscribe-text", a.subscribe_text])
        subprocess.run(cmd, check=True, **_WIN_FLAGS)
