import asyncio
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import numpy as np

from app.services.beat_sync import accent_weight, detect_beats, plan_accents
from app.services.fx_renderer import _render_fx_sync, verify_original_timeline
from app.services import scheduler


class TestBeatSync(unittest.TestCase):
    def test_off_grid_attacks_and_silence(self):
        pcm = np.zeros(16000 * 5, dtype=np.float32)
        self.assertEqual(detect_beats(pcm), [])
        hits = np.arange(0.37, 4.9, 0.5)
        for t in hits:
            i = round(16000 * t)
            pcm[i:i + 640] = np.hanning(640) * np.sin(np.arange(640) * 0.05)
        detected = [t for t, _ in detect_beats(pcm)]
        for t in hits:
            self.assertLess(min(abs(t - observed) for observed in detected), 0.035)

    def test_accents_avoid_cuts_and_follow_action(self):
        edl = {"vibe": "ai_girl"}
        plan_accents(edl, {"scene_cuts": [2.0]}, 9, [(0.7, 0.8), (2.01, 5), (4, 1), (4.5, 0.8)],
                     [{"at": 4.52, "action": "smile"}])
        self.assertEqual(edl["beat_times"], [0.7, 4.5])
        for cue in edl["segments"]:
            self.assertFalse(cue["start"] < 2 < cue["end"])
            self.assertAlmostEqual(accent_weight(cue, cue["start"]), 0)
            self.assertAlmostEqual(accent_weight(cue, cue["peak"]), 1)
            self.assertAlmostEqual(accent_weight(cue, cue["end"]), 0)
        self.assertEqual(edl["segments"][-1]["action"], "smile")

    def test_tight_shots_and_quiet_clips(self):
        quiet = {"vibe": "minimal"}
        plan_accents(quiet, {}, 1.4, [])
        self.assertEqual(quiet["duration"], 1.4)
        self.assertEqual(quiet["beat_times"], [])
        self.assertEqual(quiet["segments"][0]["effect"], "glide")
        action = {"vibe": "hype"}
        portrait = dict(action)
        plan_accents(action, {}, 6, [(1.0, 1.0)])
        plan_accents(portrait, {"primary_framing": "closeup"}, 6, [(1.0, 1.0)])
        self.assertLess(portrait["segments"][0]["intensity"], action["segments"][0]["intensity"])

    def test_color_reveal_is_optional(self):
        for minimal in (True, False):
            edl = {"vibe": "auto", "minimal_edit": minimal}
            plan_accents(edl, {"opening_saturation": 120}, 6, [(0.81, 1.0)])
            cue = edl["segments"][0]
            self.assertEqual(bool(cue.get("color_reveal")), not minimal)
            self.assertTrue(edl["suppress_hook_banner"])

    def test_failing_edit_never_returns_original_for_upload(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(scheduler, "_probe_duration", return_value=5),
            patch.object(scheduler, "render_ai_effects", new=AsyncMock(side_effect=RuntimeError("encode failed"))),
        ):
            with self.assertRaisesRegex(RuntimeError, "encode failed"):
                asyncio.run(scheduler._prepare_edited_assets(
                    {"id": "test", "video_path": "original.mp4"}, {"enable_ai_fx": False}, "", Path(root)
                ))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_song_unchanged_even_with_pose_card_and_unequal_track_lengths(self):
        with tempfile.TemporaryDirectory() as root:
            source, output = (str(Path(root) / f"{name}.mp4") for name in ("src", "edit"))
            for seconds in (1.7, 2.25, None):
                args = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc2=s=180x320:rate=24:d=2"]
                if seconds:
                    args.extend(["-f", "lavfi", "-i", f"sine=frequency=330:duration={seconds}", "-c:a", "aac"])
                subprocess.run(args + ["-c:v", "libx264", source], stdin=subprocess.DEVNULL, check=True)
                edl = {"vibe": "auto", "freeze_inserts": [{"at_sec": 0.5, "duration_sec": 0.75}]}
                plan_accents(edl, {}, 2.0, [(0.6, 1.0)])
                self.assertEqual(edl["beat_times"], [])
                with patch("app.services.fx_renderer._PersonSegmenter.mask", side_effect=lambda f: np.full(f.shape[:2], 255, np.uint8)):
                    _render_fx_sync(source, output, edl)
                verify_original_timeline(source, output)
