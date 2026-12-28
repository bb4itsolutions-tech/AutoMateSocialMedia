import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services import scheduler
from app.services.edit_engine import direct, learn, plugins, render_plan, run_edit_engine

_SAMPLE_PLUGIN_CODE = """import cv2
import numpy as np
import math

def render(frame, u, ctx):
    h, w = frame.shape[:2]
    k = math.sin(math.pi * max(0.0, min(1.0, u)))
    glow = np.full_like(frame, (30, 50, 90))
    return cv2.addWeighted(frame, 1.0 - 0.25 * k, glow, 0.25 * k, 0)
"""


def _make_clip(path: str, seconds: float = 2.5) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc2=size=180x320:rate=15:d={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", "libx264", "-c:a", "aac", path,
        ],
        stdin=subprocess.DEVNULL,
        check=True,
    )


class TestEditEngine(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_edit_engine_renders_preview_and_scheduler_without_gemini(self) -> None:
        cfg = {
            "ig_edit_style": "edit_engine",
            "enable_ai_fx": True,
            "enable_captions": False,
            "subscribe_cta": True,
            "subscribe_text": "Subscribe for more",
        }
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(settings, "VIDEOS_DIR", str(Path(folder) / "videos")),
            patch.object(plugins, "STORE", str(Path(folder) / "techniques")),
            patch.object(scheduler, "get_scheduler_config", return_value=cfg),
            patch("app.services.ai_director.get_gemini_keys", side_effect=AssertionError("no gemini allowed")),
        ):
            src = str(Path(folder) / "clip.mp4")
            out = str(Path(folder) / "out.mp4")
            _make_clip(src)

            # 1. Direct engine run
            res = run_edit_engine(
                src,
                out,
                use_speech=False,
                remember=False,
                hook_text="Golden hour glow",
                render_hook_banner=True,
                subscribe_cta=True,
            )
            self.assertTrue(Path(out).is_file())
            self.assertGreater(Path(out).stat().st_size, 1024)
            self.assertIn("mood", res["report"])
            self.assertIn("beats", res["plan"])

            # 2. Library preview hook
            prev = asyncio.run(
                scheduler.preview_edit_library_item(
                    {"id": "ee-demo", "video_path": src, "ig_caption": "Sunset walk #reels"},
                    "edit_engine",
                )
            )
            self.assertEqual(prev["technique"], "edit_engine")
            self.assertTrue(Path(prev["output_path"]).is_file())

    def test_plugin_security_filter_and_smoke_test_and_approval(self) -> None:
        # Reject unsafe code
        with self.assertRaises(ValueError):
            plugins.check("import os\ndef render(f, u, ctx): return f\n")
        with self.assertRaises(ValueError):
            plugins.check("from math import sin\ndef render(f, u, ctx): return f\n")
        with self.assertRaises(ValueError):
            plugins.check("import cv2\ndef render(f, u, ctx): open('x'); return f\n")
        with self.assertRaises(ValueError):
            plugins.check("import cv2\ndef render(f, u, ctx): return f.__class__\n")

        with tempfile.TemporaryDirectory() as folder, patch.object(plugins, "STORE", str(Path(folder) / "techniques")):
            card = {
                "id": "warm_tint",
                "name": "Warm Tint",
                "length": 1.6,
                "needs": [],
                "when": {"framing": "any", "motion": "any", "needs_face": False, "min_len": 1.0},
            }
            # Self-repair retry loop: first attempt fails check, second succeeds
            attempts = iter([
                "```python\nimport os\ndef render(f, u, ctx): return f\n```",
                f"```python\n{_SAMPLE_PLUGIN_CODE}```",
            ])
            self.assertTrue(learn.build(card, lambda _prompt: next(attempts), tries=2))

            # Unapproved candidate must be blocked unless require_approval=False
            self.assertEqual(plugins.approved(), [])
            with self.assertRaises(PermissionError):
                plugins.load_render("warm_tint", require_approval=True)

            # Approve -> now appears in approved()
            approved_card = learn.approve("warm_tint")
            self.assertIn("approved_sha", approved_card)
            self.assertEqual([c["id"] for c in plugins.approved()], ["warm_tint"])

            # Tampering after approval revokes trust automatically
            _, code_path = plugins.paths("warm_tint")
            Path(code_path).write_text(_SAMPLE_PLUGIN_CODE + "# tampered\n", encoding="utf-8")
            self.assertEqual(plugins.approved(), [])
            with self.assertRaises(PermissionError):
                plugins.load_render("warm_tint", require_approval=True)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_approved_plugin_selected_rendered_and_router_endpoints(self) -> None:
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(settings, "VIDEOS_DIR", str(Path(folder) / "videos")),
            patch.object(plugins, "STORE", str(Path(folder) / "techniques")),
        ):
            src = str(Path(folder) / "clip.mp4")
            out = str(Path(folder) / "out.mp4")
            _make_clip(src, seconds=3.0)

            card = {
                "id": "sunset_wash",
                "name": "Sunset Wash",
                "look": "Soft golden wash easing in and out",
                "length": 1.5,
                "needs": ["history"],
                "when": {"framing": "any", "motion": "any", "needs_face": False, "min_len": 1.0},
            }
            learn.save(card, _SAMPLE_PLUGIN_CODE)

            # FastAPI router endpoints under /api/lab/instagram/techniques
            client = TestClient(app)
            r = client.get("/api/lab/instagram/techniques")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(len(r.json()["techniques"]), 1)
            self.assertFalse(r.json()["techniques"][0]["approved"])

            r_code = client.get("/api/lab/instagram/techniques/sunset_wash/code")
            self.assertEqual(r_code.status_code, 200)
            self.assertIn("def render(", r_code.json()["code"])

            r_app = client.post("/api/lab/instagram/techniques/sunset_wash/approve")
            self.assertEqual(r_app.status_code, 200)
            self.assertTrue(r_app.json()["techniques"][0]["approved"])

            # Direct plan picks approved plugin and renders it cleanly without Gemini
            plan = direct(src, use_speech=False, remember=False)
            plugin_events = [e for e in plan["events"] if e.get("type") == "plugin"]
            self.assertTrue(any(e.get("id") == "sunset_wash" for e in plugin_events))

            render_plan(src, plan, out)
            self.assertTrue(Path(out).is_file())
            self.assertGreater(Path(out).stat().st_size, 1024)

            # Preview unapproved candidate directly via learn.preview
            prev_out = str(Path(folder) / "cand_preview.mp4")
            learn.preview("sunset_wash", src, seconds=2.0, out_path=prev_out)
            self.assertTrue(Path(prev_out).is_file())

            # Delete via router
            r_del = client.delete("/api/lab/instagram/techniques/sunset_wash")
            self.assertEqual(r_del.status_code, 200)
            self.assertEqual(r_del.json()["techniques"], [])


if __name__ == "__main__":
    unittest.main()
