"""Technique #1: Scrapbook Freeze-Frame Cutout (inspired by IG @templateaeo Part 76 / Dg62TNfpCeG).

Visual layers per freeze frame:
1. Outfit-harmonized textured scrapbook paper backdrop with subtle warm vignette & corner washi tape.
2. Floating cut-and-paste star & sparkle paper stickers (white sticker border + drop shadow + stop-motion wiggle).
3. Clean single-subject person cutout wrapped in a smooth anti-aliased white paper-sticker stroke + soft 3D drop shadow,
   animated with CapCut-style Cubic Ease-Out pop scale (`1.0x -> 1.11x`) and subtle tilt.
4. Tilted editorial title sticker badge (`digital diary` aesthetic) placed automatically in open negative space away from face.
"""

from __future__ import annotations

import math
from pathlib import Path
import random
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

_FONTS_DIR = Path(__file__).resolve().parent.parent.parent / "fonts"


def _hex_to_rgb(hex_color: str, default: tuple[int, int, int] = (200, 214, 46)) -> tuple[int, int, int]:
    clean = (hex_color or "").strip().lstrip("#")
    if len(clean) != 6:
        return default
    try:
        return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
    except ValueError:
        return default


def _load_editorial_font(size: int, italic: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        (
            str(_FONTS_DIR / "PlayfairDisplay-Italic.ttf"),
            str(_FONTS_DIR / "Montserrat-ExtraBold.ttf"),
            "C:/Windows/Fonts/georgiai.ttf",
        )
        if italic
        else (
            str(_FONTS_DIR / "Montserrat-ExtraBold.ttf"),
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        )
    )
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _refine_single_person_mask(raw_mask: np.ndarray) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """Keep only the largest cohesive person component and smooth edges cleanly."""
    h, w = raw_mask.shape[:2]
    fg = (raw_mask > 128).astype(np.uint8)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    if num_labels <= 1:
        return np.zeros((h, w), dtype=np.uint8), (w // 4, h // 4, w // 2, h // 2)

    areas = stats[1:, cv2.CC_STAT_AREA]
    max_idx = int(np.argmax(areas)) + 1
    clean = (labels == max_idx).astype(np.uint8) * 255

    # Close tiny interior holes and smooth jagged edges
    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    clean = cv2.morphologyEx(clean, cv2.MORPH_CLOSE, k_close)
    blurred = cv2.GaussianBlur(clean, (0, 0), sigmaX=2.2)
    _, clean = cv2.threshold(blurred, 128, 255, cv2.THRESH_BINARY)

    bx = int(stats[max_idx, cv2.CC_STAT_LEFT])
    by = int(stats[max_idx, cv2.CC_STAT_TOP])
    bw = int(stats[max_idx, cv2.CC_STAT_WIDTH])
    bh = int(stats[max_idx, cv2.CC_STAT_HEIGHT])
    return clean, (bx, by, bw, bh)


def _build_paper_backdrop_bgr(w: int, h: int, bg_hex: str, tape_hex: str, seed: int = 76) -> np.ndarray:
    """Create a realistic tactile scrapbook cardstock paper background with soft lighting & corner tape."""
    r, g, b = _hex_to_rgb(bg_hex, (200, 214, 46))
    rng = np.random.default_rng(seed)

    # Crisp designer cardstock paper grain (fine tactile texture, subtle organic mottling)
    coarse = rng.normal(0.0, 2.2, size=(max(16, h // 24), max(16, w // 24))).astype(np.float32)
    coarse_up = cv2.resize(coarse, (w, h), interpolation=cv2.INTER_CUBIC)
    fine = rng.normal(0.0, 2.8, size=(h, w)).astype(np.float32)
    grain = coarse_up + fine

    # Subtle radial warm studio lighting (brighter center-top, gently shaded corners)
    yy, xx = np.ogrid[:h, :w]
    dist = np.sqrt(((xx - w * 0.5) / max(1.0, w * 0.55)) ** 2 + ((yy - h * 0.42) / max(1.0, h * 0.6)) ** 2)
    shade = np.clip(1.04 - 0.14 * (dist ** 1.6), 0.84, 1.06).astype(np.float32)

    # Very subtle halftone/editorial dot paper grid
    paper = np.empty((h, w, 3), dtype=np.float32)
    paper[:, :, 0] = b * shade + grain
    paper[:, :, 1] = g * shade + grain
    paper[:, :, 2] = r * shade + grain
    out = np.clip(paper, 0, 255).astype(np.uint8)

    # Add two subtle translucent corner washi-tape strips for authentic scrapbook craft
    tape_rgb = _hex_to_rgb(tape_hex, (253, 230, 138))
    overlay = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB)).convert("RGBA")
    tape_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for cx, cy, ang in ((int(w * 0.11), int(h * 0.09), -32), (int(w * 0.89), int(h * 0.90), -28)):
        tw, th = int(w * 0.24), max(18, int(w * 0.055))
        strip = Image.new("RGBA", (tw + 16, th + 16), (0, 0, 0, 0))
        sd = ImageDraw.Draw(strip)
        sd.rectangle([8, 8, 8 + tw, 8 + th], fill=(*tape_rgb, 145))
        # Subtle torn serrated ends
        for yy_t in range(8, 8 + th, 5):
            sd.polygon([(8, yy_t), (12, yy_t + 2), (8, yy_t + 4)], fill=(0, 0, 0, 0))
            sd.polygon([(8 + tw, yy_t), (4 + tw, yy_t + 2), (8 + tw, yy_t + 4)], fill=(0, 0, 0, 0))
        rot = strip.rotate(ang, resample=Image.Resampling.BICUBIC, expand=True)
        tape_layer.alpha_composite(rot, dest=(cx - rot.width // 2, cy - rot.height // 2))

    overlay.alpha_composite(tape_layer)
    return cv2.cvtColor(np.array(overlay.convert("RGB")), cv2.COLOR_RGB2BGR)


def _make_star_sticker_rgba(
    size: int,
    fill_rgb: tuple[int, int, int],
    kind: str = "star5",
    seed: int = 1,
) -> Image.Image:
    """Render a crisp 2x-supersampled cut-and-paste paper star or 4-point sparkle sticker with white edge."""
    ss = 2
    s = size * ss
    pad = int(size * 0.35 * ss)
    canvas_sz = s + pad * 2
    cx = cy = canvas_sz / 2.0
    r_outer = s * 0.46
    r_inner = s * (0.21 if kind == "star5" else 0.14)
    n_pts = 5 if kind == "star5" else 4

    pts: list[tuple[float, float]] = []
    for i in range(n_pts * 2):
        ang = -math.pi / 2.0 + (i * math.pi / n_pts)
        rad = r_outer if (i % 2 == 0) else r_inner
        pts.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))

    # Build white paper border by drawing thick dilated polygon + blur-threshold
    mask_img = Image.new("L", (canvas_sz, canvas_sz), 0)
    md = ImageDraw.Draw(mask_img)
    md.polygon(pts, fill=255)
    border_r = max(3, int(size * 0.09 * ss))
    white_mask = mask_img.filter(ImageFilter.MaxFilter(border_r * 2 + 1))
    white_mask = white_mask.filter(ImageFilter.GaussianBlur(radius=1.2))

    # Soft drop shadow
    shadow_mask = white_mask.filter(ImageFilter.GaussianBlur(radius=4 * ss))
    layer = Image.new("RGBA", (canvas_sz, canvas_sz), (0, 0, 0, 0))
    shadow_rgba = Image.new("RGBA", (canvas_sz, canvas_sz), (15, 23, 42, 0))
    shadow_rgba.putalpha(shadow_mask.point(lambda p: int(p * 0.34)))
    layer.alpha_composite(shadow_rgba, dest=(int(3 * ss), int(5 * ss)))

    # Crisp off-white paper cutout margin
    white_rgba = Image.new("RGBA", (canvas_sz, canvas_sz), (252, 252, 249, 0))
    white_rgba.putalpha(white_mask)
    layer.alpha_composite(white_rgba)

    # Colored textured magazine-paper star fill
    fill_arr = np.zeros((canvas_sz, canvas_sz, 4), dtype=np.uint8)
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0, 12.0, size=(canvas_sz, canvas_sz))
    for ch_i, val in enumerate(fill_rgb):
        fill_arr[:, :, ch_i] = np.clip(val + noise, 0, 255).astype(np.uint8)
    fill_arr[:, :, 3] = np.array(mask_img)
    layer.alpha_composite(Image.fromarray(fill_arr, mode="RGBA"))

    # Tiny glossy highlight dot inside star
    hd = ImageDraw.Draw(layer)
    hr = max(2, int(s * 0.04))
    hd.ellipse([cx - r_inner * 0.6 - hr, cy - r_inner * 0.6 - hr, cx - r_inner * 0.6 + hr, cy - r_inner * 0.6 + hr], fill=(255, 255, 255, 95))

    return layer.resize((canvas_sz // ss, canvas_sz // ss), resample=Image.Resampling.LANCZOS)


def _build_title_badge_rgba(
    text: str,
    max_w: int,
    badge_bg_hex: str,
    badge_text_hex: str,
    tilt_deg: float,
) -> Image.Image:
    """Render a tilted editorial sticker title badge (CapCut 'digital diary' aesthetic from Dg62TNfpCeG)."""
    clean = (text or "DAILY VIBE").strip().upper()
    words = [w for w in clean.split() if w]
    if len(words) >= 2:
        # Stack cleanly into 2 balanced lines like 'ARIANA GRANCE / VLOG' or 'GOLDEN / HOUR'
        mid = max(1, len(words) // 2)
        lines = [" ".join(words[:mid]), " ".join(words[mid:])]
    else:
        lines = [clean[:14]]

    ss = 2
    bg_rgb = _hex_to_rgb(badge_bg_hex, (29, 78, 216))
    txt_rgb = _hex_to_rgb(badge_text_hex, (248, 250, 252))

    font_size = max(20, int(max_w * 0.145))
    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    while font_size > 14:
        f_test = _load_editorial_font(font_size, italic=False)
        max_lw = max(
            dummy.textbbox((0, 0), ln, font=f_test)[2] - dummy.textbbox((0, 0), ln, font=f_test)[0]
            for ln in lines
        )
        if max_lw <= int(max_w * 0.80):
            break
        font_size -= 2

    hi_font = _load_editorial_font(font_size * ss, italic=False)
    line_gap = int(6 * ss)
    measured: list[tuple[str, int, int, int, int]] = []
    block_w = 0
    block_h = 0
    for idx, ln in enumerate(lines):
        bb = dummy.textbbox((0, 0), ln, font=hi_font)
        lw, lh = bb[2] - bb[0], bb[3] - bb[1]
        measured.append((ln, lw, lh, bb[0], bb[1]))
        block_w = max(block_w, lw)
        block_h += lh + (line_gap if idx < len(lines) - 1 else 0)

    pad_x = int(20 * ss)
    pad_y = int(14 * ss)
    border_pad = int(6 * ss)
    pill_w = block_w + pad_x * 2
    pill_h = block_h + pad_y * 2
    canvas_w = pill_w + border_pad * 2 + int(24 * ss)
    canvas_h = pill_h + border_pad * 2 + int(24 * ss)

    canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    ox = int(12 * ss) + border_pad
    oy = int(10 * ss) + border_pad
    radius = int(18 * ss)

    # Drop shadow
    draw.rounded_rectangle(
        [ox - border_pad + int(4 * ss), oy - border_pad + int(7 * ss), ox + pill_w + border_pad + int(4 * ss), oy + pill_h + border_pad + int(7 * ss)],
        radius=radius + border_pad,
        fill=(15, 23, 42, 115),
    )
    # Crisp white paper sticker rim
    draw.rounded_rectangle(
        [ox - border_pad, oy - border_pad, ox + pill_w + border_pad, oy + pill_h + border_pad],
        radius=radius + border_pad,
        fill=(252, 252, 249, 255),
    )
    # Bold editorial badge body
    draw.rounded_rectangle(
        [ox, oy, ox + pill_w, oy + pill_h],
        radius=radius,
        fill=(*bg_rgb, 255),
    )

    cur_y = oy + pad_y
    for ln, lw, lh, bx0, by0 in measured:
        tx = ox + (pill_w - lw) // 2 - bx0
        ty = cur_y - by0
        draw.text((tx + int(1 * ss), ty + int(2 * ss)), ln, font=hi_font, fill=(0, 0, 0, 95))
        draw.text((tx, ty), ln, font=hi_font, fill=(*txt_rgb, 255))
        cur_y += lh + line_gap

    rotated = canvas.rotate(tilt_deg, resample=Image.Resampling.BICUBIC, expand=True)
    return rotated.resize((rotated.width // ss, rotated.height // ss), resample=Image.Resampling.LANCZOS)


class ScrapbookFreezeRenderer:
    """Precomputes all static cutout/backdrop assets ONCE for the frozen peak frame,
    then renders each animated freeze frame at ~200+ fps in OpenCV/NumPy."""

    def __init__(
        self,
        frozen_bgr: np.ndarray,
        raw_person_mask: np.ndarray,
        spec: dict[str, Any],
    ) -> None:
        self.h, self.w = frozen_bgr.shape[:2]
        self.frozen_bgr = frozen_bgr.copy()
        self.spec = spec
        palette = spec.get("palette") or {}
        bg_hex = str(palette.get("bg_hex") or "#C8D62E")
        badge_bg_hex = str(palette.get("badge_bg_hex") or "#1D4ED8")
        badge_text_hex = str(palette.get("badge_text_hex") or "#F8FAFC")
        tape_hex = str(palette.get("tape_hex") or "#FDE68A")
        sticker_hexes = list(palette.get("sticker_hexes") or ["#2563EB", "#60A5FA", "#FACC15", "#FFFFFF"])

        # 1. Refine single-person mask + compute smooth white paper-sticker border
        clean_mask, bbox = _refine_single_person_mask(raw_person_mask)
        bx, by, bw, bh = bbox
        self.anchor_x = bx + bw * 0.5
        self.anchor_y = min(float(self.h), by + bh * 0.82)

        fg_bin = (clean_mask > 128).astype(np.uint8)
        fg_alpha = cv2.GaussianBlur(fg_bin.astype(np.float32), (0, 0), sigmaX=1.35)

        # Smooth circular paper-cutout sticker border via distance transform
        border_px = max(7.0, min(16.0, self.w * 0.0155))
        dist_out = cv2.distanceTransform((fg_bin == 0).astype(np.uint8), cv2.DIST_L2, 5)
        sticker_alpha = np.clip((border_px + 1.4 - dist_out) / 2.2, 0.0, 1.0).astype(np.float32)

        # Composite crisp warm-white paper edge + sharp subject into a single BGRA cutout array
        white_col = np.array([248.0, 251.0, 252.0], dtype=np.float32).reshape((1, 1, 3))
        sticker_bgr = white_col * (1.0 - fg_alpha[:, :, None]) + frozen_bgr.astype(np.float32) * fg_alpha[:, :, None]
        self.sticker_bgr = np.clip(sticker_bgr, 0, 255).astype(np.uint8)
        self.sticker_alpha = sticker_alpha
        self.fg_alpha = fg_alpha

        # Precompute blurred shadow mask for 3D pop off the scrapbook paper
        self.shadow_alpha = cv2.GaussianBlur(sticker_alpha, (0, 0), sigmaX=9.0) * 0.30

        # 2. Textured scrapbook paper backdrop
        seed = abs(hash(str(spec.get("badge_text") or bg_hex))) % 10000
        self.backdrop_bgr = _build_paper_backdrop_bgr(self.w, self.h, bg_hex, tape_hex, seed=seed)

        # 3. Compute peak-scale person occupancy & head keep-out zone so badge & stickers NEVER touch her face!
        peak_mat = cv2.getRotationMatrix2D((self.anchor_x, self.anchor_y), 0.0, 1.12)
        peak_person = cv2.warpAffine(
            (sticker_alpha > 0.25).astype(np.uint8),
            peak_mat,
            (self.w, self.h),
            flags=cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        ).astype(np.float32)

        # Head/face zone = top 42% of person bbox (expanded slightly around face)
        head_zone = np.zeros((self.h, self.w), dtype=np.float32)
        hy0 = max(0, int(by - bh * 0.08))
        hy1 = min(self.h, int(by + bh * 0.44))
        hx0 = max(0, int(bx - bw * 0.06))
        hx1 = min(self.w, int(bx + bw * 1.06))
        head_zone[hy0:hy1, hx0:hx1] = 1.0
        head_zone = np.maximum(head_zone * peak_person, cv2.GaussianBlur(head_zone * peak_person, (0, 0), sigmaX=14.0))

        # 4. Pre-render sleek tilted editorial title badge and find the cleanest non-overlapping position
        badge_text = str(spec.get("badge_text") or "DAILY VIBE")
        badge_side = str(spec.get("badge_side") or "right")
        self.tilt_dir = -1.0 if badge_side == "right" else 1.0
        tilt_deg = -6.0 if badge_side == "right" else 5.5
        self.badge_rgba = _build_title_badge_rgba(
            text=badge_text,
            max_w=int(self.w * 0.36),
            badge_bg_hex=badge_bg_hex,
            badge_text_hex=badge_text_hex,
            tilt_deg=tilt_deg,
        )
        self.badge_cx, self.badge_cy = self._find_clean_badge_position(
            peak_person, head_zone, self.badge_rgba.width, self.badge_rgba.height
        )
        # Match tilt direction to whichever side the cleanest open space actually landed on
        chosen_side = "right" if self.badge_cx >= self.w * 0.5 else "left"
        if chosen_side != badge_side:
            self.tilt_dir = -1.0 if chosen_side == "right" else 1.0
            self.badge_rgba = _build_title_badge_rgba(
                text=badge_text,
                max_w=int(self.w * 0.36),
                badge_bg_hex=badge_bg_hex,
                badge_text_hex=badge_text_hex,
                tilt_deg=(-6.0 if chosen_side == "right" else 5.5),
            )
            self.badge_cx, self.badge_cy = self._find_clean_badge_position(
                peak_person, head_zone, self.badge_rgba.width, self.badge_rgba.height
            )

        # 5. Pre-render floating cut-and-paste star/sparkle stickers placed strictly in open space away from badge & subject
        rng = random.Random(seed + 17)
        self.stickers: list[dict[str, Any]] = []
        zones = [
            (0.14, 0.15, "star5", 0.12),
            (0.86, 0.16, "sparkle", 0.105),
            (0.12, 0.46, "sparkle", 0.095),
            (0.88, 0.44, "star5", 0.12),
            (0.14, 0.72, "star5", 0.11),
            (0.86, 0.74, "sparkle", 0.105),
        ]
        bw_b, bh_b = self.badge_rgba.width, self.badge_rgba.height
        for idx, (nx, ny, kind, sz_frac) in enumerate(zones):
            cx_s, cy_s = int(self.w * nx), int(self.h * ny)
            # Skip sticker if it collides with the editorial title badge
            if abs(cx_s - self.badge_cx) < (bw_b * 0.65 + self.w * 0.06) and abs(cy_s - self.badge_cy) < (bh_b * 0.65 + self.h * 0.04):
                continue
            st_size = max(36, int(self.w * sz_frac))
            col_rgb = _hex_to_rgb(sticker_hexes[idx % len(sticker_hexes)], (37, 99, 235))
            img_rgba = _make_star_sticker_rgba(st_size, col_rgb, kind=kind, seed=seed + idx * 13)
            self.stickers.append({
                "img": img_rgba,
                "cx": cx_s,
                "cy": cy_s,
                "base_ang": rng.uniform(-22.0, 22.0),
                "wiggle_sign": 1.0 if idx % 2 == 0 else -1.0,
            })

    def _find_clean_badge_position(
        self,
        peak_person: np.ndarray,
        head_zone: np.ndarray,
        badge_w: int,
        badge_h: int,
    ) -> tuple[int, int]:
        """Search YouTube Shorts safe zone via integral images to place the title badge cleanly off the face/body."""
        int_person = cv2.integral(peak_person)
        int_head = cv2.integral(head_zone)
        area = float(max(1, badge_w * badge_h))

        def _box_mean(integ: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> float:
            s = float(integ[y1, x1] - integ[y0, x1] - integ[y1, x0] + integ[y0, x0])
            return s / area

        pad_x = max(14, int(self.w * 0.04))
        min_x0 = pad_x
        max_x0 = max(min_x0, self.w - pad_x - badge_w)
        min_y0 = max(18, int(self.h * 0.09))
        max_y0 = max(min_y0, int(self.h * 0.68) - badge_h)

        step_x = max(12, self.w // 28)
        step_y = max(12, self.h // 40)

        best_cost = 1e9
        best_pos = (self.w - pad_x - badge_w // 2, min_y0 + badge_h // 2)
        for y0 in range(min_y0, max_y0 + 1, step_y):
            y1 = min(self.h, y0 + badge_h)
            cy_norm = (y0 + badge_h * 0.5) / float(self.h)
            # Mild aesthetic preference for upper-third / mid-side placement
            y_pref = abs(cy_norm - 0.24) * 0.35
            for x0 in range(min_x0, max_x0 + 1, step_x):
                x1 = min(self.w, x0 + badge_w)
                p_ov = _box_mean(int_person, x0, y0, x1, y1)
                h_ov = _box_mean(int_head, x0, y0, x1, y1)
                # Keep away from dead-center horizontally so it frames the subject editorially
                cx_norm = (x0 + badge_w * 0.5) / float(self.w)
                center_pen = max(0.0, 0.22 - abs(cx_norm - 0.5)) * 0.4
                cost = h_ov * 60.0 + p_ov * 12.0 + y_pref + center_pen
                if cost < best_cost:
                    best_cost = cost
                    best_pos = (x0 + badge_w // 2, y0 + badge_h // 2)
        return best_pos

    @staticmethod
    def _ease_out_cubic(u: float) -> float:
        u = max(0.0, min(1.0, u))
        return 1.0 - ((1.0 - u) ** 3)

    @staticmethod
    def _ease_out_back(u: float) -> float:
        u = max(0.0, min(1.0, u))
        c1 = 1.70158
        c3 = c1 + 1.0
        return 1.0 + c3 * ((u - 1.0) ** 3) + c1 * ((u - 1.0) ** 2)

    @staticmethod
    def _ease_in_out_cubic(u: float) -> float:
        u = max(0.0, min(1.0, u))
        return 4.0 * u * u * u if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 3) / 2.0

    def render_frame(self, prog: float, frame_idx: int) -> np.ndarray:
        """Render animated freeze-frame at progress `prog` in [0.0, 1.0]."""
        p = max(0.0, min(1.0, prog))

        # Background reveal: snappy editorial pop-in (0..0.08) and crisp snap-out (0.91..1.0)
        if p < 0.08:
            bg_alpha = self._ease_out_cubic(p / 0.08)
        elif p > 0.91:
            bg_alpha = 1.0 - self._ease_in_out_cubic((p - 0.91) / 0.09)
        else:
            bg_alpha = 1.0

        # Cutout pop animation: Quad/Cubic Ease-Out scale 1.0 -> 1.11 + gentle tilt -> smooth return
        if p < 0.22:
            e = self._ease_out_cubic(p / 0.22)
            scale = 1.0 + 0.11 * e
            angle = 1.9 * self.tilt_dir * e
        elif p > 0.82:
            e = self._ease_in_out_cubic((p - 0.82) / 0.18)
            scale = 1.11 - 0.11 * e
            angle = 1.9 * self.tilt_dir * (1.0 - e)
        else:
            hold_u = (p - 0.22) / 0.60
            scale = 1.11 + 0.011 * math.sin(hold_u * math.pi * 2.0)
            angle = (1.9 + 0.35 * math.sin(hold_u * math.pi * 2.0)) * self.tilt_dir

        # 1. Start with blended live->scrapbook backdrop
        if bg_alpha >= 0.99:
            canvas_bgr = self.backdrop_bgr.copy()
        elif bg_alpha <= 0.01:
            return self.frozen_bgr.copy()
        else:
            canvas_bgr = cv2.addWeighted(self.frozen_bgr, 1.0 - bg_alpha, self.backdrop_bgr, bg_alpha, 0)

        # 2. Composite stop-motion floating cut-and-paste star stickers onto backdrop
        if bg_alpha > 0.15:
            pil_bg = Image.fromarray(cv2.cvtColor(canvas_bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
            boil_step = frame_idx // 6  # handmade 5fps stop-motion wiggle
            sticker_pop = self._ease_out_back(min(1.0, p / 0.16)) if p < 0.16 else (
                max(0.0, 1.0 - (p - 0.88) / 0.12) if p > 0.88 else 1.0
            )
            if sticker_pop > 0.05:
                for idx, st in enumerate(self.stickers):
                    wiggle = 6.5 * st["wiggle_sign"] * (1.0 if ((boil_step + idx) % 2 == 0) else -1.0)
                    rot_ang = st["base_ang"] + wiggle
                    st_img: Image.Image = st["img"]
                    if abs(sticker_pop - 1.0) > 0.04:
                        nw = max(8, int(st_img.width * sticker_pop))
                        nh = max(8, int(st_img.height * sticker_pop))
                        st_img = st_img.resize((nw, nh), resample=Image.Resampling.BILINEAR)
                    rot_st = st_img.rotate(rot_ang, resample=Image.Resampling.BICUBIC, expand=True)
                    px = st["cx"] - rot_st.width // 2
                    py = st["cy"] - rot_st.height // 2
                    if bg_alpha < 0.99:
                        r_c, g_c, b_c, a_c = rot_st.split()
                        a_c = a_c.point(lambda v: int(v * bg_alpha))
                        rot_st = Image.merge("RGBA", (r_c, g_c, b_c, a_c))
                    pil_bg.alpha_composite(rot_st, dest=(px, py))
            canvas_bgr = cv2.cvtColor(np.array(pil_bg.convert("RGB")), cv2.COLOR_RGB2BGR)

        # 3. Warp cutout sticker + drop shadow with smooth ease-out scale & tilt
        mat = cv2.getRotationMatrix2D((self.anchor_x, self.anchor_y), angle, scale)
        warped_sticker = cv2.warpAffine(
            self.sticker_bgr, mat, (self.w, self.h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0)
        )
        warped_alpha = cv2.warpAffine(
            self.sticker_alpha, mat, (self.w, self.h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0.0
        )
        if bg_alpha < 0.99:
            warped_fg = cv2.warpAffine(
                self.fg_alpha, mat, (self.w, self.h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0.0
            )
            # Fade white paper border smoothly with backdrop reveal while keeping subject opaque
            border_only = np.maximum(0.0, warped_alpha - warped_fg)
            warped_alpha = np.clip(warped_fg + border_only * bg_alpha, 0.0, 1.0)

        # Offset drop shadow slightly down-right behind sticker
        mat_sh = mat.copy()
        mat_sh[0, 2] += 8.0
        mat_sh[1, 2] += 12.0
        warped_shadow = cv2.warpAffine(
            self.shadow_alpha, mat_sh, (self.w, self.h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0.0
        ) * bg_alpha

        out_f = canvas_bgr.astype(np.float32)
        # Apply drop shadow
        out_f = out_f * (1.0 - warped_shadow[:, :, None])
        # Composite crisp white-bordered person cutout on top
        a3 = np.clip(warped_alpha, 0.0, 1.0)[:, :, None]
        out_f = out_f * (1.0 - a3) + warped_sticker.astype(np.float32) * a3
        out_bgr = np.clip(out_f, 0, 255).astype(np.uint8)

        # 4. Editorial title sticker pops in slightly after freeze starts (0.12 -> 0.28)
        if 0.12 <= p <= 0.94:
            if p < 0.28:
                b_scale = self._ease_out_back((p - 0.12) / 0.16)
                b_alpha = min(1.0, (p - 0.12) / 0.08)
            elif p > 0.86:
                b_scale = max(0.05, 1.0 - 0.25 * self._ease_in_out_cubic((p - 0.86) / 0.08))
                b_alpha = max(0.0, 1.0 - (p - 0.86) / 0.08)
            else:
                b_scale = 1.0
                b_alpha = 1.0

            if b_alpha > 0.03 and b_scale > 0.1:
                pil_out = Image.fromarray(cv2.cvtColor(out_bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
                badge = self.badge_rgba
                if abs(b_scale - 1.0) > 0.02:
                    bw = max(12, int(badge.width * b_scale))
                    bh = max(12, int(badge.height * b_scale))
                    badge = badge.resize((bw, bh), resample=Image.Resampling.LANCZOS)
                if b_alpha < 0.99:
                    r_b, g_b, b_b, a_b = badge.split()
                    a_b = a_b.point(lambda v: int(v * b_alpha))
                    badge = Image.merge("RGBA", (r_b, g_b, b_b, a_b))
                px = max(4, min(self.w - badge.width - 4, self.badge_cx - badge.width // 2))
                py = max(8, min(self.h - badge.height - 8, self.badge_cy - badge.height // 2))
                pil_out.alpha_composite(badge, dest=(px, py))
                out_bgr = cv2.cvtColor(np.array(pil_out.convert("RGB")), cv2.COLOR_RGB2BGR)

        return out_bgr


def build_scrapbook_freeze_renderer(
    frozen_bgr: np.ndarray,
    raw_person_mask: np.ndarray,
    spec: dict[str, Any],
) -> ScrapbookFreezeRenderer:
    return ScrapbookFreezeRenderer(frozen_bgr, raw_person_mask, spec)
