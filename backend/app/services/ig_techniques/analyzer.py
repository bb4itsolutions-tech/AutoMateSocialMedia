"""Fast local Computer Vision analyzer for Instagram Reels.

Runs OpenCV + MediaPipe Selfie Segmenter (~1.5-2.5s per clip, zero API cost) to detect:
- Scene cuts (shot boundaries)
- Framing & person cleanliness per shot (solo_full_body, solo_mid, closeup, group, occluded)
- Sharpest pose/turn peak timestamp suitable for freeze-frame cutout edits
- Open negative space (left/right) so editorial title stickers never cover the subject's face
- Outfit-harmonized editorial color palette
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Curated magazine / CapCut-Pro scrapbook palettes (bg_hex, badge_bg_hex, badge_text_hex, sticker_hexes, avoid_hue_ranges)
# Hue ranges are OpenCV HSV hue [0..179] representing outfit hues that would clash with this background.
EDITORIAL_PALETTES: list[dict[str, Any]] = [
    {
        "id": "chartreuse_cobalt",
        "name": "Chartreuse & Cobalt (Editorial Pop)",
        "bg_hex": "#C8D62E",
        "badge_bg_hex": "#1D4ED8",
        "badge_text_hex": "#F8FAFC",
        "sticker_hexes": ["#2563EB", "#60A5FA", "#FACC15", "#FFFFFF"],
        "tape_hex": "#FDE68A",
        "avoid_hues": [(22, 48)],  # avoid yellow-green outfits blending into chartreuse
    },
    {
        "id": "warm_cream_berry",
        "name": "Warm Cream & Berry",
        "bg_hex": "#EFE5CF",
        "badge_bg_hex": "#9F1239",
        "badge_text_hex": "#FFFBEB",
        "sticker_hexes": ["#BE123C", "#D97706", "#334155", "#FFFFFF"],
        "tape_hex": "#FDE047",
        "avoid_hues": [(14, 30)],  # avoid beige/cream outfits if low saturation
    },
    {
        "id": "sky_editorial_coral",
        "name": "Sky Pastel & Ink",
        "bg_hex": "#A8CEEB",
        "badge_bg_hex": "#1E293B",
        "badge_text_hex": "#FEF08A",
        "sticker_hexes": ["#F97316", "#1D4ED8", "#FACC15", "#FFFFFF"],
        "tape_hex": "#FEF3C7",
        "avoid_hues": [(90, 128)],  # avoid blue outfits blending into sky
    },
    {
        "id": "blush_espresso",
        "name": "Dusty Rose & Espresso",
        "bg_hex": "#EBC2C6",
        "badge_bg_hex": "#3B1D2A",
        "badge_text_hex": "#FFF1F2",
        "sticker_hexes": ["#9D174D", "#F59E0B", "#1E293B", "#FFFFFF"],
        "tape_hex": "#FDE68A",
        "avoid_hues": [(155, 179), (0, 10)],  # avoid pink/red outfits
    },
    {
        "id": "sage_terracotta",
        "name": "Sage Paper & Terracotta",
        "bg_hex": "#B7CCB3",
        "badge_bg_hex": "#9A3412",
        "badge_text_hex": "#FFF7ED",
        "sticker_hexes": ["#C2410C", "#1E3A8A", "#FBBF24", "#FFFFFF"],
        "tape_hex": "#FEF08A",
        "avoid_hues": [(36, 85)],  # avoid green outfits
    },
    {
        "id": "lavender_indigo",
        "name": "Soft Lilac & Indigo",
        "bg_hex": "#CFC4EA",
        "badge_bg_hex": "#312E81",
        "badge_text_hex": "#FEF9C3",
        "sticker_hexes": ["#4F46E5", "#EC4899", "#FACC15", "#FFFFFF"],
        "tape_hex": "#FDE68A",
        "avoid_hues": [(122, 156)],  # avoid purple/lilac outfits
    },
]


def _load_face_cascade() -> Optional[cv2.CascadeClassifier]:
    try:
        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if cascade_path.is_file():
            clf = cv2.CascadeClassifier(str(cascade_path))
            if not clf.empty():
                return clf
    except Exception:
        pass
    return None


class _FastPersonSegmenter:
    """Lightweight MediaPipe Tasks SelfieSegmenter for video analysis."""

    def __init__(self) -> None:
        self._seg = None
        model_path = Path(__file__).resolve().parent.parent.parent.parent / "models" / "selfie_segmenter.tflite"
        try:
            if model_path.is_file():
                from mediapipe.tasks import python as mp_python  # type: ignore
                from mediapipe.tasks.python import vision  # type: ignore

                options = vision.ImageSegmenterOptions(
                    base_options=mp_python.BaseOptions(model_asset_path=str(model_path)),
                    output_confidence_masks=True,
                    output_category_mask=False,
                )
                self._seg = vision.ImageSegmenter.create_from_options(options)
        except Exception as exc:
            logger.warning("IG analyzer MediaPipe init failed: %s", exc)
            self._seg = None

    def mask(self, frame_bgr: np.ndarray) -> np.ndarray:
        h, w = frame_bgr.shape[:2]
        if self._seg is not None:
            import mediapipe as mp  # type: ignore

            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            res = self._seg.segment(mp_img)
            if res.confidence_masks:
                prob = np.squeeze(res.confidence_masks[0].numpy_view())
                m = (prob > 0.62).astype(np.uint8) * 255
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, kernel)
                m = cv2.morphologyEx(m, cv2.MORPH_OPEN, kernel)
                return m
        return np.zeros((h, w), dtype=np.uint8)

    def close(self) -> None:
        if self._seg is not None:
            try:
                self._seg.close()
            except Exception:
                pass


def _pick_outfit_palette(
    frame_bgr: np.ndarray,
    person_mask: np.ndarray,
    bbox: tuple[int, int, int, int],
    recent_palettes: Optional[list[str]] = None,
    seed_key: str = "",
) -> dict[str, Any]:
    """Extract subject's dominant outfit hue/lightness and pick a harmonious, non-clashing palette."""
    x, y, bw, bh = bbox
    h, w = frame_bgr.shape[:2]
    # Sample torso/dress band (32% to 78% of person bbox height)
    ty0 = max(0, min(h - 1, int(y + bh * 0.32)))
    ty1 = max(ty0 + 1, min(h, int(y + bh * 0.78)))
    tx0 = max(0, min(w - 1, int(x + bw * 0.12)))
    tx1 = max(tx0 + 1, min(w, int(x + bw * 0.88)))

    roi_bgr = frame_bgr[ty0:ty1, tx0:tx1]
    roi_mask = person_mask[ty0:ty1, tx0:tx1] > 128
    pixels = roi_bgr[roi_mask] if roi_mask.any() else roi_bgr.reshape(-1, 3)

    dom_hue: Optional[int] = None
    is_bright_neutral = False
    is_dark_neutral = False
    if len(pixels) >= 20:
        sample = pixels[:: max(1, len(pixels) // 400)].reshape(-1, 1, 3)
        hsv = cv2.cvtColor(sample, cv2.COLOR_BGR2HSV).reshape(-1, 3)
        mean_sat = float(np.mean(hsv[:, 1]))
        mean_val = float(np.mean(hsv[:, 2]))
        if mean_sat < 42:
            if mean_val > 165:
                is_bright_neutral = True
            elif mean_val < 85:
                is_dark_neutral = True
        else:
            sat_pixels = hsv[hsv[:, 1] >= 40]
            if len(sat_pixels) > 0:
                hist, _ = np.histogram(sat_pixels[:, 0], bins=36, range=(0, 180))
                dom_hue = int(np.argmax(hist) * 5 + 2)

    recent_set = list(recent_palettes or [])
    scored: list[tuple[float, dict[str, Any]]] = []
    for pal in EDITORIAL_PALETTES:
        score = 1.0
        # Penalize if outfit hue clashes with background hue
        if dom_hue is not None:
            for lo, hi in pal.get("avoid_hues", []):
                if lo <= dom_hue <= hi:
                    score -= 0.75
                    break
        # White/cream dress pops super cleanly on chartreuse_cobalt (exact Dg62TNfpCeG look!)
        if is_bright_neutral:
            if pal["id"] == "chartreuse_cobalt":
                score += 0.45
            elif pal["id"] == "warm_cream_berry":
                score -= 0.55
        # Dark/black outfit pops cleanly on warm cream, blush, or chartreuse
        if is_dark_neutral and pal["id"] in {"chartreuse_cobalt", "warm_cream_berry", "blush_espresso"}:
            score += 0.25
        # Anti-repetition penalty for recently used palettes
        if pal["id"] in recent_set[:1]:
            score -= 0.50
        elif pal["id"] in recent_set[:3]:
            score -= 0.25
        # Deterministic per-video tie-breaker so equal-scoring palettes vary across videos
        if seed_key:
            digest = hashlib.md5(f"{seed_key}:{pal['id']}".encode("utf-8")).hexdigest()[:6]
            score += (int(digest, 16) / float(0xFFFFFF)) * 0.08
        scored.append((score, pal))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    chosen = scored[0][1]
    return {
        "id": chosen["id"],
        "name": chosen["name"],
        "bg_hex": chosen["bg_hex"],
        "badge_bg_hex": chosen["badge_bg_hex"],
        "badge_text_hex": chosen["badge_text_hex"],
        "sticker_hexes": list(chosen["sticker_hexes"]),
        "tape_hex": chosen["tape_hex"],
        "outfit_hue": dom_hue,
    }


def _evaluate_candidate_frame(
    frame_bgr: np.ndarray,
    ts: float,
    duration: float,
    segmenter: _FastPersonSegmenter,
    face_clf: Optional[cv2.CascadeClassifier],
) -> dict[str, Any]:
    """Evaluate a single video frame for solo-person clarity, sharpness, framing, and open space."""
    h, w = frame_bgr.shape[:2]
    mask = segmenter.mask(frame_bgr)
    fg = (mask > 128).astype(np.uint8)
    fg_ratio = float(fg.mean())

    # Background cleanliness & split-screen checks (for 3D Depth-Tunnel Lyrics suitability)
    gray_full = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    upper_open = 1.0 - float(fg[: max(1, int(h * 0.40)), :].mean())
    side_fg = 0.5 * (
        float(fg[int(h * 0.15) : int(h * 0.75), : max(1, int(w * 0.25))].mean())
        + float(fg[int(h * 0.15) : int(h * 0.75), min(w - 1, int(w * 0.75)) :].mean())
    )
    side_open = 1.0 - side_fg
    upper_edges = cv2.Canny(gray_full[: max(1, int(h * 0.38)), :], 60, 150)
    upper_edge_density = float((upper_edges > 0).mean())
    row_diff = np.abs(np.diff(gray_full.astype(np.float32), axis=0)).mean(axis=1)
    mid_rows = row_diff[int(h * 0.35) : int(h * 0.70)]
    split_seam = float(mid_rows.max() / (float(np.median(row_diff)) + 1.0)) if len(mid_rows) else 0.0

    # Connected component analysis to confirm 1 dominant cohesive silhouette
    num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(fg)
    if num_labels <= 1 or fg_ratio < 0.04:
        return {
            "ts": round(ts, 2),
            "framing": "empty",
            "fg_ratio": round(fg_ratio, 3),
            "upper_open": round(upper_open, 3),
            "side_open": round(side_open, 3),
            "upper_edge": round(upper_edge_density, 3),
            "split_seam": round(split_seam, 2),
            "subject_cx_norm": 0.50,
            "subject_cy_norm": 0.52,
            "solo_score": 0.0,
            "clean_solo": False,
        }

    areas = stats[1:, cv2.CC_STAT_AREA]
    max_idx = int(np.argmax(areas)) + 1
    max_area = int(stats[max_idx, cv2.CC_STAT_AREA])
    total_fg = int(fg.sum())
    dominant_ratio = max_area / max(1, total_fg)

    bx = int(stats[max_idx, cv2.CC_STAT_LEFT])
    by = int(stats[max_idx, cv2.CC_STAT_TOP])
    bw = int(stats[max_idx, cv2.CC_STAT_WIDTH])
    bh = int(stats[max_idx, cv2.CC_STAT_HEIGHT])
    bbox_w_ratio = bw / max(1.0, float(w))
    bbox_h_ratio = bh / max(1.0, float(h))

    # Solidity of dominant person silhouette
    dom_mask = (labels == max_idx).astype(np.uint8) * 255
    contours, _ = cv2.findContours(dom_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    solidity = 0.0
    if contours:
        largest_c = max(contours, key=cv2.contourArea)
        hull = cv2.convexHull(largest_c)
        hull_area = float(cv2.contourArea(hull))
        if hull_area > 1.0:
            solidity = float(cv2.contourArea(largest_c)) / hull_area

    # Face detection (detects group shots + locates face so badges stay away from face!)
    faces: list[tuple[int, int, int, int]] = []
    if face_clf is not None:
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        raw_faces = face_clf.detectMultiScale(
            gray,
            scaleFactor=1.12,
            minNeighbors=5,
            minSize=(max(24, w // 14), max(24, w // 14)),
        )
        for fx, fy, fw, fh in raw_faces:
            # Keep faces with meaningful presence
            if fw * fh >= (w * h * 0.004):
                faces.append((int(fx), int(fy), int(fw), int(fh)))

    # Count distinct separated faces (merge overlapping boxes)
    distinct_faces: list[tuple[int, int, int, int]] = []
    for f in sorted(faces, key=lambda r: r[2] * r[3], reverse=True):
        fcx, fcy = f[0] + f[2] * 0.5, f[1] + f[3] * 0.5
        if all(abs(fcx - (d[0] + d[2] * 0.5)) > max(f[2], d[2]) * 0.7 or abs(fcy - (d[1] + d[3] * 0.5)) > max(f[3], d[3]) * 0.7 for d in distinct_faces):
            distinct_faces.append(f)

    # Check if secondary huge person blob exists
    sorted_areas = sorted([int(a) for a in areas], reverse=True)
    second_blob_ratio = (sorted_areas[1] / max(1, max_area)) if len(sorted_areas) >= 2 else 0.0

    # Framing classification
    if len(distinct_faces) >= 2 or dominant_ratio < 0.70 or second_blob_ratio > 0.35:
        framing = "group"
    elif fg_ratio > 0.62 or bbox_w_ratio > 0.90:
        framing = "closeup"
    elif fg_ratio < 0.11 or bbox_h_ratio < 0.42 or solidity < 0.50:
        framing = "occluded"
    elif bbox_h_ratio >= 0.62 and fg_ratio <= 0.55:
        framing = "solo_full_body"
    else:
        framing = "solo_mid"

    # Sharpness inside dominant person bbox (Laplacian variance)
    roi_gray = cv2.cvtColor(frame_bgr[by : by + bh, bx : bx + bw], cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(roi_gray, cv2.CV_64F).var()) if roi_gray.size > 0 else 0.0
    sharp_norm = min(1.0, sharpness / 240.0)

    # Compute open negative space in upper-left vs upper-right (y = 14%..48%)
    y0_ns, y1_ns = int(h * 0.14), int(h * 0.48)
    left_occ = float(fg[y0_ns:y1_ns, int(w * 0.04) : int(w * 0.46)].mean())
    right_occ = float(fg[y0_ns:y1_ns, int(w * 0.54) : int(w * 0.96)].mean())
    if left_occ <= right_occ:
        badge_side = "left"
        badge_x_norm = 0.25
        open_space = 1.0 - left_occ
    else:
        badge_side = "right"
        badge_x_norm = 0.75
        open_space = 1.0 - right_occ

    # Place badge vertically in the cleanest upper-mid band away from face
    badge_y_norm = 0.28
    if distinct_faces:
        fx, fy, fw, fh = distinct_faces[0]
        face_cy = (fy + fh * 0.5) / max(1.0, float(h))
        if face_cy < 0.28:
            badge_y_norm = 0.34
        elif face_cy > 0.42:
            badge_y_norm = 0.22

    # Clean solo score (prefers crisp, well-framed solo shots in the 1.2s..5.0s hook sweet spot)
    clean_solo = framing in {"solo_full_body", "solo_mid"}
    hook_window_bonus = 1.0 if (1.0 <= ts <= min(5.5, duration * 0.60)) else 0.65
    solo_score = 0.0
    if clean_solo:
        solo_score = (
            0.35 * dominant_ratio
            + 0.25 * min(1.0, solidity / 0.75)
            + 0.20 * sharp_norm
            + 0.20 * min(1.0, open_space / 0.75)
        ) * hook_window_bonus

    subject_cx_norm = round(float(np.clip((bx + bw * 0.5) / max(1.0, float(w)), 0.35, 0.65)), 3)
    subject_cy_norm = round(float(np.clip((by + bh * 0.45) / max(1.0, float(h)), 0.44, 0.58)), 3)

    return {
        "ts": round(ts, 2),
        "framing": framing,
        "fg_ratio": round(fg_ratio, 3),
        "dominant_ratio": round(dominant_ratio, 3),
        "solidity": round(solidity, 3),
        "bbox_norm": [
            round(bx / w, 3),
            round(by / h, 3),
            round(bw / w, 3),
            round(bh / h, 3),
        ],
        "bbox_px": (bx, by, bw, bh),
        "face_count": len(distinct_faces),
        "sharpness": round(sharpness, 1),
        "badge_side": badge_side,
        "badge_x_norm": round(badge_x_norm, 3),
        "badge_y_norm": round(badge_y_norm, 3),
        "open_space": round(open_space, 3),
        "upper_open": round(upper_open, 3),
        "side_open": round(side_open, 3),
        "upper_edge": round(upper_edge_density, 3),
        "split_seam": round(split_seam, 2),
        "subject_cx_norm": subject_cx_norm,
        "subject_cy_norm": subject_cy_norm,
        "clean_solo": clean_solo,
        "solo_score": round(solo_score, 3),
    }


def analyze_ig_video(
    video_path: str,
    audio_peaks: Optional[list[float]] = None,
    recent_palettes: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Analyze an Instagram video for scene cuts, framing, best solo pose peak, and outfit palette."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return {
            "duration": 10.0,
            "fps": 30.0,
            "scene_cuts": [],
            "shots": [(0.0, 10.0)],
            "primary_framing": "empty",
            "solo_frame_ratio": 0.0,
            "is_split_screen": False,
            "has_clean_solo": False,
            "best_freeze": None,
            "fits_depth_tunnel": False,
            "depth_profile": {},
            "palette": EDITORIAL_PALETTES[0],
            "motion_pace": "slow",
        }

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration = (total_frames / fps) if (fps > 0 and total_frames > 0) else 10.0

    # Pass 1: Fast 4fps scan for scene cuts and average motion
    sample_step = max(1, int(round(fps / 4.0)))
    prev_hist = None
    prev_gray = None
    scene_cuts: list[float] = []
    motion_vals: list[float] = []
    motion_samples: list[tuple[float, float]] = []
    opening_saturation = []
    frame_idx = 0

    while True:
        ret = cap.grab()
        if not ret:
            break
        if frame_idx % sample_step == 0:
            ok, raw = cap.retrieve()
            if not ok or raw is None:
                break
            ts = frame_idx / fps
            small = cv2.resize(raw, (160, 284), interpolation=cv2.INTER_AREA)
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            if ts < 1:
                opening_saturation.append(float(hsv[:, :, 1].mean()))
            hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
            cv2.normalize(hist, hist)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

            if prev_hist is not None and prev_gray is not None:
                corr = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL))
                diff_m = float(np.mean(cv2.absdiff(gray, prev_gray)))
                motion_vals.append(diff_m)
                if corr < 0.62 and (not scene_cuts or (ts - scene_cuts[-1]) >= 0.75):
                    scene_cuts.append(round(ts, 2))
                elif corr >= 0.62:
                    motion_samples.append((diff_m, round(ts - sample_step / (2 * fps), 3)))
            prev_hist = hist
            prev_gray = gray
        frame_idx += 1

    # Build shot intervals from cuts
    boundaries = [0.0] + [c for c in scene_cuts if 0.5 < c < duration - 0.5] + [round(duration, 2)]
    shots: list[tuple[float, float]] = [
        (round(boundaries[i], 2), round(boundaries[i + 1], 2))
        for i in range(len(boundaries) - 1)
        if boundaries[i + 1] - boundaries[i] >= 0.4
    ] or [(0.0, round(duration, 2))]

    # Pass 2: Sample candidate frames inside valid shots to locate best solo pose peak
    candidate_timestamps: list[float] = []
    for s0, s1 in shots:
        slen = s1 - s0
        if slen < 0.9:
            continue
        # Stay at least 0.35s away from cut boundaries and 0.8s from start / 1.0s from end
        lo = max(s0 + 0.35, 0.85)
        hi = min(s1 - 0.35, duration - 1.0)
        if hi <= lo:
            continue
        # Sample up to 3 points per shot (cap total candidates <= 12 for speed)
        if slen >= 3.5:
            pts = [lo + (hi - lo) * frac for frac in (0.25, 0.55, 0.80)]
        elif slen >= 1.8:
            pts = [lo + (hi - lo) * frac for frac in (0.35, 0.70)]
        else:
            pts = [(lo + hi) * 0.5]
        for pt in pts:
            candidate_timestamps.append(round(pt, 2))
        if len(candidate_timestamps) >= 12:
            break

    if not candidate_timestamps and duration >= 2.2:
        candidate_timestamps = [round(min(1.6, duration * 0.35), 2)]

    segmenter = _FastPersonSegmenter()
    face_clf = _load_face_cascade()
    evaluated: list[tuple[dict[str, Any], np.ndarray, np.ndarray]] = []
    try:
        for ts in candidate_timestamps[:12]:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(ts * fps)))
            ok, raw = cap.read()
            if not ok or raw is None:
                continue
            small = cv2.resize(raw, (360, int(round(360 * raw.shape[0] / max(1, raw.shape[1])))), interpolation=cv2.INTER_AREA)
            info = _evaluate_candidate_frame(small, ts, duration, segmenter, face_clf)
            mask = segmenter.mask(small) if info.get("clean_solo") else np.zeros(small.shape[:2], dtype=np.uint8)
            evaluated.append((info, small, mask))
    finally:
        segmenter.close()
        cap.release()

    # Select best solo pose peak (with optional beat-peak snap boost)
    peaks = list(audio_peaks or [])
    best_tuple: Optional[tuple[dict[str, Any], np.ndarray, np.ndarray]] = None
    best_total = 0.0
    for info, small, mask in evaluated:
        if not info.get("clean_solo"):
            continue
        score = float(info.get("solo_score", 0.0))
        if any(abs(float(info["ts"]) - p) <= 0.55 for p in peaks):
            score += 0.12
        if score > best_total:
            best_total = score
            best_tuple = (info, small, mask)

    # Determine dominant framing + global open-space / clutter / split-screen metrics
    framing_counts: dict[str, int] = {}
    clean_solo_frames = 0
    fg_vals: list[float] = []
    up_open_vals: list[float] = []
    side_open_vals: list[float] = []
    up_edge_vals: list[float] = []
    seam_vals: list[float] = []
    cx_vals: list[float] = []
    cy_vals: list[float] = []
    for info, _, _ in evaluated:
        fr = str(info.get("framing", "empty"))
        framing_counts[fr] = framing_counts.get(fr, 0) + 1
        if info.get("clean_solo"):
            clean_solo_frames += 1
        if "fg_ratio" in info:
            fg_vals.append(float(info["fg_ratio"]))
        if "upper_open" in info:
            up_open_vals.append(float(info["upper_open"]))
        if "side_open" in info:
            side_open_vals.append(float(info["side_open"]))
        if "upper_edge" in info:
            up_edge_vals.append(float(info["upper_edge"]))
        if "split_seam" in info:
            seam_vals.append(float(info["split_seam"]))
        if "subject_cx_norm" in info:
            cx_vals.append(float(info["subject_cx_norm"]))
        if "subject_cy_norm" in info:
            cy_vals.append(float(info["subject_cy_norm"]))

    primary_framing = max(framing_counts.items(), key=lambda kv: kv[1])[0] if framing_counts else "empty"
    solo_frame_ratio = clean_solo_frames / max(1, len(evaluated))
    avg_fg = float(np.mean(fg_vals)) if fg_vals else 0.5
    avg_upper_open = float(np.mean(up_open_vals)) if up_open_vals else 0.0
    avg_side_open = float(np.mean(side_open_vals)) if side_open_vals else 0.0
    avg_upper_edge = float(np.mean(up_edge_vals)) if up_edge_vals else 0.2
    max_split_seam = float(np.max(seam_vals)) if seam_vals else 0.0
    is_split_screen = max_split_seam >= 15.0

    # Strict video-fit gate for Scrapbook Freeze: reject split-screens and mostly-closeup clips
    best_freeze: Optional[dict[str, Any]] = None
    palette = dict(EDITORIAL_PALETTES[0])
    scrapbook_allowed = (
        not is_split_screen
        and best_tuple is not None
        and float(best_tuple[0].get("solo_score", 0.0)) >= 0.72
        and (primary_framing in {"solo_full_body", "solo_mid"} or solo_frame_ratio >= 0.45)
    )
    if scrapbook_allowed and best_tuple is not None:
        b_info, b_frame, b_mask = best_tuple
        # Snap freeze timestamp gently to a nearby beat peak if inside same shot
        freeze_ts = float(b_info["ts"])
        containing_shot = next(((s0, s1) for s0, s1 in shots if s0 <= freeze_ts <= s1), (0.0, duration))
        for p in sorted(peaks, key=lambda beat: abs(beat - freeze_ts)):
            if abs(p - freeze_ts) <= 0.25 and containing_shot[0] + 0.35 <= p <= containing_shot[1] - 0.9:
                freeze_ts = round(p, 2)
                break
        palette = _pick_outfit_palette(
            b_frame,
            b_mask,
            b_info["bbox_px"],
            recent_palettes=recent_palettes,
            seed_key=Path(video_path).stem,
        )
        best_freeze = {
            "ts": round(freeze_ts, 2),
            "framing": b_info["framing"],
            "solo_score": b_info["solo_score"],
            "badge_side": b_info["badge_side"],
            "badge_x_norm": b_info["badge_x_norm"],
            "badge_y_norm": b_info["badge_y_norm"],
            "open_space": b_info["open_space"],
            "bbox_norm": b_info["bbox_norm"],
        }

    # Strict video-fit gate for 3D Depth-Tunnel Lyrics (Technique #2 — Video-68635.mp4):
    # Requires clean open sky/horizon/corridor space, low backdrop clutter, no split-screen, enough duration.
    fits_depth_tunnel = (
        not is_split_screen
        and duration >= 5.0
        and avg_fg <= 0.50
        and avg_upper_open >= 0.65
        and avg_side_open >= 0.62
        and avg_upper_edge <= 0.095
    )
    depth_score = 0.0
    if fits_depth_tunnel:
        clutter_bonus = max(0.0, 1.0 - (avg_upper_edge / 0.10))
        fg_bonus = max(0.0, 1.0 - (avg_fg / 0.55))
        depth_score = round(
            0.35 * avg_upper_open
            + 0.25 * avg_side_open
            + 0.25 * clutter_bonus
            + 0.15 * fg_bonus,
            3,
        )

    vx_norm = round(float(np.median(cx_vals)) if cx_vals else 0.50, 3)
    vy_norm = round(float(np.median(cy_vals)) if cy_vals else 0.52, 3)
    depth_profile = {
        "fits": fits_depth_tunnel,
        "score": depth_score,
        "avg_fg": round(avg_fg, 3),
        "upper_open": round(avg_upper_open, 3),
        "side_open": round(avg_side_open, 3),
        "upper_edge": round(avg_upper_edge, 3),
        "split_seam": round(max_split_seam, 2),
        "vanishing_x": vx_norm,
        "vanishing_y": vy_norm,
    }

    motion_peaks = []
    for movement, timestamp in sorted(motion_samples, reverse=True):
        if movement > 2 and all(abs(timestamp - t) > 1.1 for t in motion_peaks):
            motion_peaks.append(timestamp)
        if len(motion_peaks) >= 8:
            break
    avg_motion = float(np.mean(motion_vals)) if motion_vals else 0.0
    motion_pace = "slow" if avg_motion < 6.5 else ("medium" if avg_motion < 14.0 else "fast")

    return {
        "duration": round(duration, 2),
        "fps": round(fps, 2),
        "scene_cuts": scene_cuts,
        "shot_count": len(shots),
        "shots": shots,
        "primary_framing": primary_framing,
        "solo_frame_ratio": round(solo_frame_ratio, 3),
        "is_split_screen": is_split_screen,
        "has_clean_solo": best_freeze is not None,
        "best_freeze": best_freeze,
        "fits_depth_tunnel": fits_depth_tunnel,
        "depth_profile": depth_profile,
        "palette": palette,
        "motion_pace": motion_pace,
        "avg_motion": round(avg_motion, 2),
        "motion_peaks": motion_peaks,
        "opening_saturation": float(np.mean(opening_saturation)) if opening_saturation else 0,
    }
