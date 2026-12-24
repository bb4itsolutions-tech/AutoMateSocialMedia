import asyncio
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from app.services.ai_director import generate_edit_plan
from app.services.fx_renderer import verify_original_timeline
from app.services.ig_techniques.motion_plan import STYLES, design_plan, rhythm
from app.services import scheduler
from app.config import settings


class MotionTests(unittest.TestCase):
    def test_missed_pulse_and_silence(self):
        beats = [(0.17 + i * .32, 1 if i % 2 == 0 else .35) for i in range(24) if i != 10]
        result = rhythm(beats, 8.0)
        self.assertAlmostEqual(result["bpm"], 93.75, delta=.5)
        self.assertTrue(any(abs(t - 3.37) < .03 for t in result["beats"]))
        self.assertEqual(rhythm([], 8)["beats"], [])

    def test_styles_fit_different_durations(self):
        for duration in (1.8, 8, 13, 32):
            analysis = dict(duration=duration, fps=24, photos=[2], events=[], red=False,
                            music={"beats": [], "onsets": []})
            for style in STYLES:
                plan = design_plan(analysis, style)
                marks = plan["motion_design"]["marks"]
                self.assertTrue(all(a < b for a, b in zip(marks, marks[1:])))
                self.assertEqual((marks[0], marks[-1]), (0, duration))
                self.assertTrue(plan["preserve_timeline"])
                self.assertEqual(plan["adds_duration_sec"], 0)
                self.assertEqual(plan["motion_design"]["title"], "MUSE")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_three_distinct_local_previews_without_network_or_upload(self):
        with tempfile.TemporaryDirectory() as folder, (
            patch.object(settings, "VIDEOS_DIR", str(Path(folder) / "videos"))
        ), patch.object(scheduler, "upload_to_youtube") as upload, (
            patch("app.services.ai_director.get_gemini_keys", side_effect=AssertionError("external request"))
        ), patch.object(scheduler, "generate_video_captions") as captions:
            source = str(Path(folder) / "original.mp4")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=180x320:rate=12:d=2", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=2", "-c:v", "libx264", "-c:a", "aac", source],
                           stdin=subprocess.DEVNULL, check=True)
            mask = np.zeros((768, 432), np.uint8)
            mask[115:, 90:340] = 255
            paths = []
            for style in STYLES:
                with patch("app.services.fx_renderer._PersonSegmenter.mask", return_value=mask):
                    result = asyncio.run(scheduler.preview_edit_library_item(
                        {"id": "demo", "video_path": source}, style, "hello"
                    ))
                self.assertEqual(result["technique"], style)
                verify_original_timeline(source, result["output_path"])
                paths.append(Path(result["output_path"]))
            self.assertEqual(len({p.read_bytes() for p in paths}), 3)
            upload.assert_not_called()
            captions.assert_not_called()
