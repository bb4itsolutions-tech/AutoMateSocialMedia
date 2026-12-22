"""Technique #2: 3D Depth-Tunnel Spatial Lyrics (inspired by reference Video-68635.mp4).

Words live on tilted planes in a pinhole-camera space. Each one starts close to the lens
(huge, blurred, mostly off-screen), flies across the frame into a free slot beside the
subject, then keeps drifting with the camera. Near words pass in front of the subject,
settled words pass behind.

Visual craft:
- Thin, airy geometric sans-serif typography (Poppins Light / Century Gothic / Segoe UI Light)
  with adaptive contrast color and soft atmospheric halo (zero dark box, zero heavy block font).
- Tracks background camera motion across frames via optical flow so settled words stay anchored
  in 3D scene space and ease aside if the subject walks into their slot.
- Final payoff word floats centered in the upper sky/horizon (like "lifetime" in Video-68635.mp4).
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
import re
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

_FONTS_DIR = Path(__file__).resolve().parent.parent.parent / "fonts"

_THIN_FONT_CANDIDATES = (
    str(_FONTS_DIR / "Poppins-Light.ttf"),
    "/usr/share/fonts/truetype/google-fonts/Poppins-Light.ttf",
    "C:/Windows/Fonts/GOTHIC.TTF",       # Century Gothic — closest match to Video-68635.mp4
    "C:/Windows/Fonts/segoeuil.ttf",     # Segoe UI Light
    "C:/Windows/Fonts/calibril.ttf",     # Calibri Light
    "C:/Windows/Fonts/corbell.ttf",      # Corbel Light
    str(_FONTS_DIR / "Montserrat-Medium.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-ExtraLight.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)

_POETIC_FALLBACK_PHRASES: tuple[list[str], ...] = (
    ["slow", "down", "and", "feel", "this", "quiet", "moment"],
    ["let", "the", "light", "find", "you", "here", "today"],
    ["some", "moments", "stay", "soft", "in", "your", "mind"],
    ["breathe", "in", "the", "calm", "of", "this", "day"],
    ["peace", "of", "mind", "in", "every", "step", "ahead"],
)

_SLOTS: tuple[tuple[float, float, int], ...] = (
    (0.18, 0.25, -1),
    (0.82, 0.32, 1),
    (0.17, 0.43, -1),
    (0.83, 0.50, 1),
)


def _load_thin_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fp in _THIN_FONT_CANDIDATES:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _format_lyric_word(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9'\-]", "", (raw or "").strip())
    if not cleaned:
        return ""
    low = cleaned.lower()
    if low == "i":
        return "I"
    return low[:14]


def extract_whisper_lyric_cues(video_path: str, duration: float, max_words: int = 11) -> list[dict[str, Any]]:
    """Try local faster-whisper word timestamps when clear English/Latin vocals exist."""
    try:
        from app.services.lab_studio import _get_whisper_model

        model = _get_whisper_model()
        segments, info = model.transcribe(
            video_path,
            word_timestamps=True,
            vad_filter=True,
            beam_size=1,
        )
        lang = str(getattr(info, "language", "") or "").lower()
        lang_prob = float(getattr(info, "language_probability", 0.0) or 0.0)
        if lang != "en" or lang_prob < 0.70:
            logger.info(
                "Whisper lyric cues skipped for %s (lang=%s, prob=%.2f)",
                video_path,
                lang or "unknown",
                lang_prob,
            )
            return []
        raw_words: list[dict[str, Any]] = []
        end_limit = max(2.5, duration - 1.8)
        for seg in segments:
            if getattr(seg, "no_speech_prob", 0.0) > 0.65:
                continue
            for w_obj in getattr(seg, "words", None) or []:
                if float(getattr(w_obj, "probability", 1.0) or 0.0) < 0.35:
                    continue
                w_str = _format_lyric_word(getattr(w_obj, "word", ""))
                t_start = float(getattr(w_obj, "start", 0.0))
                if not w_str or t_start > end_limit:
                    continue
                # Skip rapid duplicates < 0.35s apart so the 3D space stays airy & legible
                if raw_words and (t_start - float(raw_words[-1]["at"])) < 0.35:
                    continue
                raw_words.append({"word": w_str, "at": round(t_start, 2)})
                if len(raw_words) >= max_words:
                    break
            if len(raw_words) >= max_words:
                break
        return raw_words if len(raw_words) >= 4 else []
    except Exception as exc:
        logger.debug("Whisper lyric extraction skipped for %s: %s", video_path, exc)
        return []


def build_depth_word_cues(
    duration: float,
    gemini_words: Optional[list[dict[str, Any]]] = None,
    whisper_words: Optional[list[dict[str, Any]]] = None,
    ig_caption: str = "",
    seed_key: str = "",
) -> list[dict[str, Any]]:
    """Assemble 6-11 clean timed lowercase words + final centered sky hero word."""
    end_cap = max(3.2, min(duration - 1.8, 12.5))
    cleaned: list[dict[str, Any]] = []

    source_list = gemini_words if (gemini_words and len(gemini_words) >= 4) else whisper_words
    if source_list:
        for entry in source_list:
            if isinstance(entry, dict):
                w = _format_lyric_word(str(entry.get("word") or entry.get("text") or ""))
                try:
                    at = float(entry.get("at", entry.get("start", -1.0)))
                except (TypeError, ValueError):
                    at = -1.0
            else:
                w = _format_lyric_word(str(entry))
                at = -1.0
            if not w:
                continue
            cleaned.append({"word": w, "at": at})
        cleaned = cleaned[:11]

    if len(cleaned) < 4:
        # Derive calm poetic phrase from caption if clean English, else curated calm fallback
        cap_line = re.sub(r"#\S+|@\S+", "", (ig_caption or "").splitlines()[0] if ig_caption else "").strip()
        cap_words = [_format_lyric_word(tok) for tok in cap_line.split()]
        cap_words = [w for w in cap_words if w and len(w) <= 11]
        if 4 <= len(cap_words) <= 10 and not any(
            bad in cap_line.lower() for bad in ("follow", "link in bio", "part ", "watch till", "subscribe")
        ):
            chosen_words = cap_words
        else:
            idx = sum(ord(c) for c in (seed_key or ig_caption or "peace")) % len(_POETIC_FALLBACK_PHRASES)
            chosen_words = list(_POETIC_FALLBACK_PHRASES[idx])
        cleaned = [{"word": w, "at": -1.0} for w in chosen_words]

    # Fill missing or crowded timestamps evenly across [0.35s .. end_cap]
    n = len(cleaned)
    has_valid_times = all(0.0 <= float(c["at"]) <= duration for c in cleaned)
    if not has_valid_times:
        span = max(2.8, end_cap - 0.35)
        step = span / max(1, n - 1)
        for i, c in enumerate(cleaned):
            c["at"] = round(0.35 + i * step, 2)
    else:
        cleaned.sort(key=lambda c: float(c["at"]))
        # Enforce gentle minimum spacing of 0.35s so words never stack on top of each other
        last_t = -1.0
        for c in cleaned:
            t = max(0.25, min(end_cap, float(c["at"])))
            if last_t >= 0.0 and (t - last_t) < 0.35:
                t = min(end_cap, last_t + 0.35)
            c["at"] = round(t, 2)
            last_t = t

    # Side slots (screen x, screen y, side). A word retires when its slot is needed again.
    cues: list[dict[str, Any]] = []
    for i, c in enumerate(cleaned):
        is_hero = i == n - 1
        sx, sy, side = (0.50, 0.13, 0) if is_hero else _SLOTS[i % len(_SLOTS)]
        at = float(c["at"])
        if i == 0 and at <= 0.5:
            at = -0.35  # already flying in on the first frame
        cues.append({
            "word": c["word"],
            "at": at,
            "sx": sx,
            "sy": sy,
            "side": side,
            "until": None,
            "is_hero": is_hero,
        })
    for i, cue in enumerate(cues[:-1]):
        later = [d for d in cues[i + 1 : -1] if d["sx"] == cue["sx"] and d["sy"] == cue["sy"]]
        if later:
            cue["until"] = later[0]["at"]
    return cues


def _word_sprite(word: str, color: tuple, halo: tuple, font_px: int = 230) -> np.ndarray:
    """BGRA float sprite: crisp glyphs plus a soft halo in the `halo` colour."""
    font = _load_thin_font(font_px)
    bb = font.getbbox(word)
    pad = int(font_px * 0.22)
    mask = Image.new("L", (bb[2] - bb[0] + 2 * pad, bb[3] - bb[1] + 2 * pad), 0)
    ImageDraw.Draw(mask).text((pad - bb[0], pad - bb[1]), word, font=font, fill=255)
    core = np.array(mask, np.float32) / 255.0
    glow = np.clip(cv2.GaussianBlur(core, (0, 0), font_px * 0.045) * 1.6, 0, 1) * 0.65
    alpha = core + glow * (1 - core)
    rgb = (
        np.array(color, np.float32) * core[..., None]
        + np.array(halo, np.float32) * (glow * (1 - core))[..., None]
    )
    rgb /= np.maximum(alpha, 1e-4)[..., None]
    out = np.dstack([rgb, alpha * 255.0]).astype(np.float32)
    out[..., :3][alpha < 1e-3] = halo
    return out


def _hq_person_mask():
    """Full-body matting if `rembg` is installed; otherwise None (caller's mask is used)."""
    try:
        from rembg import new_session, remove  # type: ignore

        session = new_session("u2net_human_seg")
    except Exception as exc:
        logger.info("rembg unavailable, using the default person mask: %s", exc)
        return None

    def run(frame_bgr: np.ndarray) -> np.ndarray:
        rgb = Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
        return np.array(remove(rgb, session=session, only_mask=True))

    return run


class DepthLyricsTunnelRenderer:
    """Perspective-projected flying words, with camera tracking and depth-aware occlusion.

    Call render_frame() for EVERY frame, in order: camera motion is measured between calls.
    """

    ENTRY_SEC = 1.5    # flight time from the lens to the slot
    Z_START = 0.20     # depth at spawn (rest depth is 1.0), so ~5x larger

    def __init__(
        self,
        width: int,
        height: int,
        cues: list[dict[str, Any]],
        vanishing_x: float = 0.50,
        vanishing_y: float = 0.50,
    ) -> None:
        self.w, self.h = int(width), int(height)
        self.vx = float(np.clip(vanishing_x, 0.36, 0.64)) * self.w
        self.vy = float(np.clip(vanishing_y, 0.42, 0.58)) * self.h
        self.cues = list(cues or [])
        self.mask_fn = _hq_person_mask()
        self._cam = np.eye(3)
        self._prev_gray: Optional[np.ndarray] = None
        self._placed: dict[int, dict[str, Any]] = {}
        self._style: Optional[tuple[tuple, tuple]] = None
        self._mask: Optional[np.ndarray] = None

    # -- analysis of the footage -------------------------------------------------
    def _track_camera(self, frame: np.ndarray, mask: np.ndarray) -> None:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if self._prev_gray is not None:
            bg = ((cv2.dilate(mask, np.ones((31, 31), np.uint8)) < 60) * 255).astype(np.uint8)
            pts = cv2.goodFeaturesToTrack(self._prev_gray, 400, 0.01, 8, mask=bg)
            if pts is not None and len(pts) >= 12:
                nxt, ok, _ = cv2.calcOpticalFlowPyrLK(self._prev_gray, gray, pts, None)
                mat, _ = cv2.estimateAffinePartial2D(pts[ok == 1], nxt[ok == 1])
                if mat is not None:
                    self._cam = np.vstack([mat, [0, 0, 1]]) @ self._cam
        self._prev_gray = gray

    def _pick_style(self, frame: np.ndarray, mask: np.ndarray) -> tuple[tuple, tuple]:
        """Text and halo colour (BGR) taken from the background behind the words."""
        top = frame[: self.h // 2][mask[: self.h // 2] < 60]
        if top.size == 0:
            top = frame[: self.h // 2].reshape(-1, 3)
        med = np.median(top, axis=0).astype(np.uint8)
        hue, sat, val = (int(v) for v in cv2.cvtColor(med.reshape(1, 1, 3), cv2.COLOR_BGR2HSV)[0, 0])

        def bgr(h: int, s: int, v: int) -> tuple:
            px = np.array([[[h, s, v]]], np.uint8)
            return tuple(int(c) for c in cv2.cvtColor(px, cv2.COLOR_HSV2BGR)[0, 0])

        if val > 170:  # bright backdrop: deep shade of its hue, light halo
            return bgr((hue - 8) % 180, min(230, sat + 110), 105), (235, 244, 255)
        return (178, 228, 255), (30, 100, 165)  # dark backdrop: warm cream, amber halo

    def _place(self, idx: int, mask: np.ndarray) -> dict[str, Any]:
        """Fix a word's slot and size once, using the free space beside the subject."""
        cue = self.cues[idx]
        side = int(cue.get("side", 0))
        sx, sy = float(cue["sx"]) * self.w, float(cue["sy"]) * self.h
        sprite = _word_sprite(str(cue["word"]), *self._style)
        aspect = sprite.shape[1] / sprite.shape[0]
        if side == 0:
            width = min(0.86 * self.w, 0.17 * self.h * aspect)
        else:
            band = mask[int(sy - 0.04 * self.h) : int(sy + 0.04 * self.h)]
            cols = np.where((band > 128).any(axis=0))[0]
            gap = 0.36 * self.w
            if cols.size:
                gap = cols.min() if side < 0 else self.w - cols.max()
            width = float(np.clip(gap, 0.22 * self.w, 0.36 * self.w))
            width = min(width, 0.12 * self.h * aspect)  # keep short words from towering
            centre = max(width / 2 + 0.01 * self.w, min(gap, 0.36 * self.w) / 2)
            sx = centre if side < 0 else self.w - centre
        frame_no = len(self._placed)
        return {"sprite": sprite, "home": sx, "sx": sx, "sy": sy, "width": width, "cam": self._cam.copy(), "n": frame_no}

    def _make_way(self, cue: dict[str, Any], st: dict[str, Any], mask: np.ndarray) -> None:
        """Ease a side word toward its edge when the subject walks into it, and back after."""
        side = int(cue.get("side", 0))
        if not side:
            return
        sy, half = st["sy"], st["width"] / 2
        band = mask[int(sy - 0.04 * self.h) : int(sy + 0.04 * self.h)]
        cols = np.where((band > 128).any(axis=0))[0]
        inner = st["home"] - side * half  # edge of the word that faces the subject
        overlap = 0.0
        if cols.size:
            overlap = inner - cols.min() if side < 0 else cols.max() - inner
        # Keep settled words inside the frame margins when easing aside.
        room = (st["home"] if side < 0 else self.w - st["home"]) - 1.04 * half
        target = st["home"] + side * float(np.clip(overlap, 0, max(0.0, room)))
        st["sx"] += 0.12 * (target - st["sx"])

    # -- projection --------------------------------------------------------------
    def _depth(self, cue: dict[str, Any], t: float) -> tuple[float, float, float]:
        """(depth, entry progress 0..1, opacity) at time t."""
        d = t - float(cue["at"])
        p = float(np.clip(d / self.ENTRY_SEC, 0, 1))
        e = p * p * (3 - 2 * p)  # eases the sweep across the screen
        # Depth grows steadily (like a real dolly), then the word keeps receding.
        z = self.Z_START + (1 - self.Z_START) * p + 0.07 * max(0.0, d - self.ENTRY_SEC)
        alpha = float(np.clip(d / 0.08, 0, 1))
        until = cue.get("until")
        if until is not None and t > float(until):
            r = min(1.0, (t - float(until)) / 0.7)
            z *= 1 + 1.6 * r * r
            alpha *= 1 - r
        return z, e, alpha

    def _quad(self, cue: dict[str, Any], st: dict[str, Any], t: float) -> np.ndarray:
        """Project the four corners of the word's 3D plane to the screen."""
        z, e, _ = self._depth(cue, t)
        rel = self._cam @ np.linalg.inv(st["cam"])
        zoom = float(np.clip(math.hypot(rel[0, 0], rel[1, 0]), 0.75, 1.18))
        moved = rel @ [st["sx"], st["sy"], 1.0]
        sx = st["sx"] + 0.35 * (moved[0] - st["sx"])
        sy = st["sy"] + 0.35 * (moved[1] - st["sy"])
        z /= zoom
        if not int(cue.get("side", 0)):  # keep the closing word inside the frame
            sy = max(sy, st["sy"])
            z = max(z, min(1.0, self._depth(cue, t)[0]))
        f = float(self.w)
        side = int(cue.get("side", 0))
        half_w = st["width"] / f / 2
        half_h = half_w * st["sprite"].shape[0] / st["sprite"].shape[1]
        # Start big on the far side of the frame (below the face) and sweep into the slot.
        start_x = self.w * (0.5 - 0.22 * side)
        start_y = self.h * (0.70 if side else 0.02)
        cx = start_x + (sx - start_x) * e
        cy = start_y + (sy - start_y) * e
        x0, y0 = (cx - self.vx) * z / f, (cy - self.vy) * z / f
        if side:
            yaw = math.radians(40 + 8 * (1 - e))
            pitch = 0.0
            half_w /= math.cos(math.radians(30))  # offset some of the foreshortening
        else:
            yaw = 0.0
            pitch = math.radians(55 * (1 - e) + 8)
        near = min(1.0, max(z, 0.55))
        quad = []
        for u, v in ((-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h)):
            px = x0 + u * math.cos(yaw)
            py = y0 + v * math.cos(pitch)
            pz = max(0.45 * z, z - (side * u * math.sin(yaw) + v * math.sin(pitch)) * near)
            quad.append((self.vx + f * px / pz, self.vy + f * py / pz))
        return np.float32(quad)

    def _layer(self, cue: dict[str, Any], st: dict[str, Any], t: float) -> np.ndarray:
        """Warped alpha+colour layer, motion-blurred while the word is moving fast."""
        spr = st["sprite"]
        sh, sw = spr.shape[:2]
        corners = np.float32([(0, 0), (sw, 0), (sw, sh), (0, sh)])
        fast = (t - float(cue["at"])) < self.ENTRY_SEC * 0.75
        samples = [t - 0.028, t - 0.014, t] if fast else [t]
        acc = np.zeros((self.h, self.w, 4), np.float32)
        for ts in samples:
            mat = cv2.getPerspectiveTransform(corners, self._quad(cue, st, ts))
            warped = cv2.warpPerspective(spr, mat, (self.w, self.h), flags=cv2.INTER_LINEAR)
            acc[..., :3] += warped[..., :3] * warped[..., 3:4]
            acc[..., 3] += warped[..., 3]
        acc[..., :3] /= np.maximum(acc[..., 3:4], 1e-3)
        acc[..., 3] /= len(samples)
        return acc

    def render_frame(
        self,
        frame_bgr: np.ndarray,
        t_sec: float,
        person_mask: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        if not self.cues:
            return frame_bgr
        if self.mask_fn is not None:
            person_mask = self.mask_fn(frame_bgr)
        if person_mask is None or person_mask.shape[:2] != (self.h, self.w):
            person_mask = np.zeros((self.h, self.w), np.uint8)
        soft = np.clip((person_mask.astype(np.float32) / 255.0 - 0.35) / 0.4, 0, 1)
        if self._mask is not None:
            soft = 0.8 * soft + 0.2 * self._mask  # steadier edges between frames
        self._mask = soft
        self._track_camera(frame_bgr, person_mask)
        if self._style is None:
            self._style = self._pick_style(frame_bgr, person_mask)

        live = []
        for idx, cue in enumerate(self.cues):
            if t_sec < float(cue["at"]):
                continue
            z, _, alpha = self._depth(cue, t_sec)
            if alpha <= 0.01:
                continue
            if idx not in self._placed:
                self._placed[idx] = self._place(idx, person_mask)
            self._make_way(cue, self._placed[idx], person_mask)
            live.append((z, idx, alpha))

        out = frame_bgr.astype(np.float32)
        for z, idx, alpha in sorted(live, reverse=True):  # farthest first
            layer = self._layer(self.cues[idx], self._placed[idx], t_sec)
            if z < 0.7:  # shallow depth of field close to the lens
                layer = cv2.GaussianBlur(layer, (0, 0), (0.7 - z) * 6 + 0.01)
            a = layer[..., 3] / 255.0 * alpha
            behind = float(np.clip((z - 0.72) / 0.2, 0, 1))  # near words cross in front
            a = (a * (1 - soft * behind))[..., None]
            out = out * (1 - a) + layer[..., :3] * a
        return np.clip(out, 0, 255).astype(np.uint8)


def build_depth_lyrics_renderer(
    width: int,
    height: int,
    config: dict[str, Any],
) -> DepthLyricsTunnelRenderer:
    return DepthLyricsTunnelRenderer(
        width=width,
        height=height,
        cues=list(config.get("cues") or []),
        vanishing_x=float(config.get("vanishing_x", 0.50)),
        vanishing_y=float(config.get("vanishing_y", 0.50)),
    )
