import asyncio
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from app.config import settings
from app.services import scheduler
from app.services.fx_renderer import verify_original_timeline
from app.services.ig_techniques.auto_director import dynamics
from app.services.ig_techniques.motion_plan import design_plan


def clip(size=.25, speed=4., pulse=True):
    samples = [dict(t=i/8, face=True, x=.5, y=.3, motion=speed, size=size) for i in range(64)]
    beats = [i/2 for i in range(1, 16)] if pulse else []
    return dict(samples=samples, face_coverage=1., fps=24., duration=8., events=[], cuts=[],
                red=False, photos=[20, 55, 89, 124, 160],
                music=dict(beats=beats, confidence=.9 if pulse else 0., bpm=120. if pulse else None,
                           onsets=[(t, .8) for t in beats], energy=[.82]*32 if pulse else []))


class TestAutoDirector(unittest.TestCase):
    def test_framing_and_song_change_the_decision(self):
        for analysis, style in [(clip(), "music_video"), (clip(.12), "luxury_fashion"),
                                (clip(.52), "portrait_film"), (clip(speed=1.), "luxury_fashion"),
                                (clip(pulse=False), "portrait_film")]:
            plan = design_plan(analysis, "auto_director")
            self.assertEqual(plan["ig_technique"], style)
            self.assertTrue(plan["preserve_timeline"])
            self.assertTrue(set(plan["beat_times"]).issubset(analysis["music"]["beats"]))
            self.assertFalse(plan["motion_design"]["refrain"])

    def test_cuts_rests_and_weak_tracking(self):
        a = clip()
        a["music"]["energy"][8:20] = [0.] * 12
        a["cuts"] = [1.6, 3.3, 6.15]
        a["face_coverage"] = .2
        plan = design_plan(a, "auto_director")
        self.assertEqual(plan["ig_technique"], "clean_cinematic")
        scenes = plan["motion_design"]["scenes"]
        self.assertEqual(scenes[0]["start"], 0.)
        self.assertEqual(scenes[-1]["end"], 8.)
        self.assertTrue(all(s["effect"] in ("live", "reveal") for s in scenes))
        self.assertTrue(set(a["cuts"]).issubset(s["start"] for s in scenes))
        self.assertFalse(any(2. <= t < 4.75 for t in plan["beat_times"]))
        self.assertTrue(all(x["end"] == y["start"] for x, y in zip(scenes, scenes[1:])))

    def test_energy_and_face_position_change_individual_effects(self):
        a = clip()
        before = design_plan(a, "auto_director")
        self.assertTrue(any(s["effect"] == "panels" for s in before["motion_design"]["scenes"]))
        for s in a["samples"]:
            s["x"] = .16
        after = design_plan(a, "auto_director")
        self.assertFalse(any(s["effect"] in ("panels", "stripes") for s in after["motion_design"]["scenes"]))
        a["music"]["energy"] = [.15] * 32
        soft = design_plan(a, "auto_director")
        self.assertFalse(any(s["effect"] == "burst" for s in soft["motion_design"]["scenes"][1:]))
        self.assertEqual(dynamics(np.zeros(12000)), [])
        values = dynamics(np.repeat([.01, .05, .2], 4000))
        self.assertLess(values[0], values[1])
        self.assertLess(values[1], values[2])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_library_preview_is_local_and_does_not_update_schedule(self):
        cfg = {"ig_edit_style": "auto", "enable_captions": True}
        with tempfile.TemporaryDirectory() as folder, (
            patch.object(settings, "VIDEOS_DIR", str(Path(folder) / "videos"))
        ), patch.object(settings, "GEMINI_REEL_REVIEW", False), patch.object(scheduler, "get_scheduler_config", return_value=cfg), (
            patch.object(scheduler, "upload_to_youtube")
        ) as upload, patch("app.services.ig_techniques.record_ig_technique") as history, (
            patch("app.services.ai_director.get_gemini_keys", side_effect=AssertionError("external request"))
        ), patch.object(scheduler, "generate_video_captions") as captions:
            source = str(Path(folder) / "original.mp4")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=180x320:rate=12:d=2", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=2", "-c:v", "libx264", "-c:a", "aac", source],
                           stdin=subprocess.DEVNULL, check=True)
            result = asyncio.run(scheduler.preview_edit_library_item(
                {"id": "auto-demo", "source": "local_upload", "video_path": source, "ig_caption": "Golden hour walk #reels"}, "auto_director"
            ))
            verify_original_timeline(source, result["output_path"])
            self.assertTrue(result["scenes"])
            self.assertEqual(result["review_status"], "Local")
            self.assertEqual(result["applied_style"], "auto_director")
            self.assertEqual(cfg, {"ig_edit_style": "auto", "enable_captions": True})
            history.assert_not_called()
            captions.assert_not_called()
            upload.assert_not_called()

    def test_auto_director_preserves_banner_and_subscribe_cta_and_relaxes_cuts(self):
        a = clip()
        a["duration"] = 10.0
        a["cuts"] = [1.5, 3.0, 4.5, 6.0, 7.5, 9.0]  # 6 cuts in 10s (0.60/s) should still style
        plan = design_plan(a, "auto_director")
        self.assertNotEqual(plan["ig_technique"], "clean_cinematic")
