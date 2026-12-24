from pathlib import Path
import tempfile
import unittest

import cv2
import numpy as np

from app.config import settings
from app.services.ai_director import _critic_refine_edl, _fallback_edl
from app.services.ig_techniques import (
    EDITORIAL_PALETTES,
    TECHNIQUE_REGISTRY,
    build_depth_lyrics_renderer,
    build_depth_word_cues,
    build_scrapbook_freeze_renderer,
    get_recent_ig_techniques,
    record_ig_technique,
    select_ig_technique,
)


class TestIGTechniques(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_videos_dir = settings.VIDEOS_DIR
        videos_dir = Path(self._tmp.name) / "data" / "videos"
        videos_dir.mkdir(parents=True, exist_ok=True)
        settings.VIDEOS_DIR = str(videos_dir)

    def tearDown(self) -> None:
        settings.VIDEOS_DIR = self._orig_videos_dir
        self._tmp.cleanup()

    def test_selects_scrapbook_freeze_for_clean_solo_clip_without_extending_duration(self) -> None:
        analysis = {
            "duration": 10.5,
            "primary_framing": "solo_full_body",
            "has_clean_solo": True,
            "best_freeze": {
                "ts": 1.8,
                "framing": "solo_full_body",
                "solo_score": 0.91,
                "badge_side": "right",
                "badge_x_norm": 0.75,
                "badge_y_norm": 0.28,
                "open_space": 0.85,
                "bbox_norm": [0.22, 0.12, 0.50, 0.82],
            },
            "palette": EDITORIAL_PALETTES[0],
        }
        plan = select_ig_technique(
            analysis,
            preferred_style="auto",
            hook_text="Golden hour mountain stroll",
            ig_caption="Saree vibes in the sun",
        )
        self.assertEqual(plan["technique"], "scrapbook_freeze")
        self.assertEqual(plan["adds_duration_sec"], 0.0)
        self.assertLess(plan["freeze_inserts"][0]["duration_sec"], 1.0)
        self.assertEqual(len(plan["freeze_inserts"]), 1)
        self.assertEqual(plan["freeze_inserts"][0]["at_sec"], 1.8)
        self.assertTrue(bool(plan["badge_text"]))

    def test_skips_scrapbook_freeze_for_group_or_occluded_clips(self) -> None:
        for framing in ("group", "occluded", "closeup"):
            analysis = {
                "duration": 12.0,
                "primary_framing": framing,
                "has_clean_solo": False,
                "best_freeze": None,
                "palette": EDITORIAL_PALETTES[0],
            }
            plan = select_ig_technique(analysis, preferred_style="auto")
            self.assertEqual(plan["technique"], "clean_cinematic")
            self.assertEqual(plan["freeze_inserts"], [])
            self.assertEqual(plan["adds_duration_sec"], 0.0)

    def test_clean_minimal_override_disables_freeze(self) -> None:
        analysis = {
            "duration": 10.0,
            "primary_framing": "solo_mid",
            "has_clean_solo": True,
            "best_freeze": {
                "ts": 1.5,
                "framing": "solo_mid",
                "solo_score": 0.9,
                "badge_side": "left",
                "badge_x_norm": 0.25,
                "badge_y_norm": 0.25,
                "open_space": 0.8,
                "bbox_norm": [0.3, 0.1, 0.45, 0.8],
            },
            "palette": EDITORIAL_PALETTES[1],
        }
        plan = select_ig_technique(analysis, preferred_style="clean_minimal")
        self.assertEqual(plan["technique"], "clean_cinematic")
        self.assertEqual(plan["freeze_inserts"], [])

    def test_records_and_reads_anti_repetition_history(self) -> None:
        record_ig_technique("scrapbook_freeze", palette_id="chartreuse_cobalt", job_id="j1", title_badge="SAREE VIBE")
        record_ig_technique("clean_cinematic", palette_id="warm_cream_berry", job_id="j2")
        recent = get_recent_ig_techniques(limit=5)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0]["technique"], "clean_cinematic")
        self.assertEqual(recent[1]["technique"], "scrapbook_freeze")
        self.assertIn("scrapbook_freeze", TECHNIQUE_REGISTRY)

    def test_scrapbook_freeze_renderer_produces_valid_frames_and_avoids_head(self) -> None:
        h, w = 640, 360
        frame = np.full((h, w, 3), (80, 120, 160), dtype=np.uint8)
        mask = np.zeros((h, w), dtype=np.uint8)
        # Draw a centered standing silhouette
        cv2.ellipse(mask, (w // 2, int(h * 0.55)), (w // 5, int(h * 0.36)), 0, 0, 360, 255, -1)

        renderer = build_scrapbook_freeze_renderer(
            frame,
            mask,
            {"badge_text": "GOLDEN HOUR", "badge_side": "right", "palette": EDITORIAL_PALETTES[0]},
        )
        # Badge should be placed cleanly away from dead-center head
        self.assertGreater(abs(renderer.badge_cx - w // 2), 35)
        for p in (0.0, 0.15, 0.5, 0.9, 1.0):
            out = renderer.render_frame(p, int(p * 60))
            self.assertEqual(out.shape, (h, w, 3))
            self.assertEqual(out.dtype, np.uint8)

    def test_selects_depth_lyrics_tunnel_for_clean_open_horizon_clip(self) -> None:
        analysis = {
            "duration": 10.5,
            "primary_framing": "empty",
            "has_clean_solo": False,
            "best_freeze": None,
            "is_split_screen": False,
            "fits_depth_tunnel": True,
            "depth_profile": {
                "fits": True,
                "score": 0.91,
                "upper_open": 0.92,
                "side_open": 0.88,
                "upper_edge": 0.045,
                "vanishing_x": 0.50,
                "vanishing_y": 0.51,
            },
            "palette": EDITORIAL_PALETTES[0],
        }
        plan = select_ig_technique(
            analysis,
            preferred_style="auto",
            gemini_depth_words=[
                {"word": "I", "at": 0.4},
                {"word": "hope", "at": 0.9},
                {"word": "you", "at": 1.4},
                {"word": "find", "at": 2.0},
                {"word": "peace", "at": 2.7},
                {"word": "lifetime", "at": 4.2},
            ],
        )
        self.assertEqual(plan["technique"], "depth_lyrics_tunnel")
        self.assertTrue(plan["suppress_hook_banner"])
        self.assertEqual(plan["freeze_inserts"], [])
        self.assertIsNotNone(plan["depth_lyrics"])
        self.assertEqual(len(plan["depth_lyrics"]["cues"]), 6)
        self.assertTrue(plan["depth_lyrics"]["cues"][-1]["is_hero"])

    def test_split_screen_video_skips_both_signature_techniques(self) -> None:
        analysis = {
            "duration": 13.0,
            "primary_framing": "group",
            "has_clean_solo": True,
            "best_freeze": {"ts": 2.0, "framing": "solo_full_body", "solo_score": 0.9, "badge_side": "right", "badge_x_norm": 0.75, "badge_y_norm": 0.25, "bbox_norm": [0.2, 0.1, 0.5, 0.8]},
            "is_split_screen": True,
            "fits_depth_tunnel": True,
            "depth_profile": {"fits": True, "score": 0.9},
            "palette": EDITORIAL_PALETTES[0],
        }
        plan = select_ig_technique(analysis, preferred_style="auto")
        self.assertEqual(plan["technique"], "clean_cinematic")
        self.assertEqual(plan["freeze_inserts"], [])
        self.assertIsNone(plan["depth_lyrics"])

    def test_video_and_vibe_override_mechanical_round_robin(self) -> None:
        # Even right after 1 scrapbook_freeze upload, a genuine fashion pose video STILL gets scrapbook_freeze!
        record_ig_technique("scrapbook_freeze", palette_id="chartreuse_cobalt", job_id="prev1")
        fashion_analysis = {
            "duration": 10.5,
            "primary_framing": "solo_full_body",
            "has_clean_solo": True,
            "best_freeze": {
                "ts": 1.8,
                "framing": "solo_full_body",
                "solo_score": 0.92,
                "badge_side": "right",
                "badge_x_norm": 0.75,
                "badge_y_norm": 0.28,
                "open_space": 0.85,
                "bbox_norm": [0.22, 0.12, 0.50, 0.82],
            },
            "fits_depth_tunnel": False,
            "is_split_screen": False,
            "palette": EDITORIAL_PALETTES[0],
        }
        plan = select_ig_technique(
            fashion_analysis,
            preferred_style="auto",
            gemini_choice="scrapbook_freeze",
            gemini_video_style="fashion_pose",
            gemini_reason="Full-body saree lookbook pose fits Scrapbook Freeze.",
        )
        self.assertEqual(plan["technique"], "scrapbook_freeze")

        # And if Gemini judges a solo video's vibe should stay clean (e.g. intense gym/candid), respect clean_cinematic!
        plan_clean = select_ig_technique(
            fashion_analysis,
            preferred_style="auto",
            gemini_choice="clean_cinematic",
            gemini_video_style="high_energy_action",
            gemini_reason="Fast gym workout looks sharpest clean without a freeze pause.",
        )
        self.assertEqual(plan_clean["technique"], "clean_cinematic")

    def test_preview_ignores_upload_history_and_3_streak_guard_only_in_autopilot(self) -> None:
        for i in range(3):
            record_ig_technique("scrapbook_freeze", palette_id="chartreuse_cobalt", job_id=f"prev{i}")
        analysis = {
            "duration": 12.0,
            "primary_framing": "solo_full_body",
            "has_clean_solo": True,
            "best_freeze": {
                "ts": 2.0,
                "framing": "solo_full_body",
                "solo_score": 0.90,
                "badge_side": "right",
                "badge_x_norm": 0.75,
                "badge_y_norm": 0.28,
                "open_space": 0.85,
                "bbox_norm": [0.22, 0.12, 0.50, 0.82],
            },
            "fits_depth_tunnel": False,
            "is_split_screen": False,
            "palette": EDITORIAL_PALETTES[1],
        }
        # Preview evaluates purely on THIS video's vibe (ignores upload history)
        prev_plan = select_ig_technique(
            analysis,
            preferred_style="auto",
            gemini_choice="scrapbook_freeze",
            ignore_history=True,
        )
        self.assertEqual(prev_plan["technique"], "scrapbook_freeze")

        # Auto-Pilot steps down only after 3 identical signature effects in a row
        ap_plan = select_ig_technique(
            analysis,
            preferred_style="auto",
            gemini_choice="scrapbook_freeze",
            ignore_history=False,
        )
        self.assertEqual(ap_plan["technique"], "clean_cinematic")

    def test_critic_refine_never_forces_giant_text_behind(self) -> None:
        fb = _fallback_edl(10.0, "auto", "Golden hour stroll")
        refined = _critic_refine_edl(fb, 10.0, [2.0, 5.0])
        effects = {s.get("effect") for s in refined.get("segments", [])}
        self.assertNotIn("text_behind", effects)
        self.assertNotIn("scribble_outline", effects)

    def test_depth_lyrics_renderer_renders_occluded_3d_frames(self) -> None:
        h, w = 640, 360
        frame = np.full((h, w, 3), (60, 75, 90), dtype=np.uint8)
        mask = np.zeros((h, w), dtype=np.uint8)
        cv2.ellipse(mask, (w // 2, int(h * 0.58)), (w // 7, int(h * 0.24)), 0, 0, 360, 255, -1)
        cues = build_depth_word_cues(
            10.0,
            gemini_words=[
                {"word": "I", "at": 0.3},
                {"word": "hope", "at": 0.8},
                {"word": "you", "at": 1.3},
                {"word": "find", "at": 1.9},
                {"word": "peace", "at": 2.6},
                {"word": "lifetime", "at": 4.2},
            ],
        )
        renderer = build_depth_lyrics_renderer(w, h, {"cues": cues, "vanishing_x": 0.5, "vanishing_y": 0.52})
        # Step through frames in order so camera tracking & mask smoothing run naturally
        out = frame
        for step_t in (0.4, 1.0, 1.6, 2.2, 2.8, 3.4, 4.5):
            out = renderer.render_frame(frame, t_sec=step_t, person_mask=mask)
            self.assertEqual(out.shape, (h, w, 3))
            self.assertEqual(out.dtype, np.uint8)
        # Background outside mask should brighten from warm cream text + halo
        outside_diff = float(np.abs(out.astype(np.float32) - frame.astype(np.float32))[mask == 0].mean())
        self.assertGreater(outside_diff, 0.2)
        # Center of settled person silhouette should stay untouched (settled words pass behind)
        inside_diff = float(np.abs(out.astype(np.float32) - frame.astype(np.float32))[h // 2 + 20, w // 2].mean())
        self.assertLess(inside_diff, 1.0)


if __name__ == "__main__":
    unittest.main()
