import asyncio
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services import scheduler
from app.services.edit_engine import check_edit, direct, learn, moves, plugins, render_plan, run_edit_engine
from app.services.edit_engine_runner import render_with_engine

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

            # 2. Library preview hook + HTTP router validation (edit_engine & kinetic_text)
            prev = asyncio.run(
                scheduler.preview_edit_library_item(
                    {"id": "ee-demo", "video_path": src, "ig_caption": "Sunset walk #reels"},
                    "edit_engine",
                )
            )
            self.assertEqual(prev["technique"], "edit_engine")
            self.assertTrue(Path(prev["output_path"]).is_file())
            self.assertIsInstance(prev["scenes"], list)

            client = TestClient(app)
            with patch("app.routers.library.get_library_item", return_value={"id": "ee-http", "video_path": src, "ig_caption": "Golden walk"}):
                r_prev = client.post("/api/library/ee-http/preview-edit?style=edit_engine&refrain=")
                self.assertEqual(r_prev.status_code, 200, r_prev.text)
                self.assertEqual(r_prev.json()["applied_style"], "edit_engine")
                r_vid = client.get("/api/library/ee-http/preview-video?style=edit_engine")
                self.assertEqual(r_vid.status_code, 200)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_all_33_classic_moves_and_kinetic_fallback(self) -> None:
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(settings, "VIDEOS_DIR", str(Path(folder) / "videos")),
            patch.object(plugins, "STORE", str(Path(folder) / "techniques")),
        ):
            src = str(Path(folder) / "clip.mp4")
            sheet_path = str(Path(folder) / "moves.jpg")
            _make_clip(src, seconds=2.6)

            # 1. Every move in moves.LOOKS & moves.TIME passes check_moves
            problems = check_edit.check_moves(src, sheet_path)
            self.assertEqual(problems, [], f"moves check failed: {problems}")
            self.assertTrue(Path(sheet_path).is_file())
            self.assertEqual(len(moves.LOOKS), 33)

            # 2. Render time-remap + classic moves plan through render_plan
            out_moves = str(Path(folder) / "out_moves.mp4")
            plan = {
                "events": [
                    {"type": "freeze", "start": 0.2, "end": 0.9, "label": "PAUSE"},
                    {"type": "phone_mockup", "start": 1.1, "end": 2.2},
                    {"type": "transition", "at": 1.05, "style": "through"},
                ],
                "cuts": [1.05],
                "beats": [0.5, 1.5],
                "grade": {"contrast": 0.2, "warmth": 0.3, "vignette": 0.2},
            }
            render_plan(src, plan, out_moves)
            self.assertEqual(check_edit.check_render(src, out_moves, str(Path(folder) / "render.jpg"), 0.0), [])

            # 3. kinetic_text on music-only / sine-wave clip falls back cleanly to edit_engine
            out_kin_fb = str(Path(folder) / "out_kin_fb.mp4")
            fb_res = asyncio.run(render_with_engine(src, out_kin_fb, style="kinetic_text", remember=False))
            self.assertEqual(fb_res["applied_style"], "edit_engine")
            self.assertTrue(Path(out_kin_fb).is_file())

            # 4. kinetic.py CLI with --script beach_lines.txt
            engine_dir = Path(plugins.HERE)
            out_kin_script = str(Path(folder) / "out_kin_script.mp4")
            r = subprocess.run(
                [
                    sys.executable,
                    str(engine_dir / "kinetic.py"),
                    src,
                    out_kin_script,
                    "--script",
                    str(engine_dir / "beach_lines.txt"),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(r.returncode, 0)
            self.assertTrue(Path(out_kin_script).is_file())

    def test_plugin_security_filter_and_smoke_test_and_approval(self) -> None:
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
                "length": 6.5,  # should be clamped to <= 2.4 by learn.save
                "needs": [],
                "when": {"framing": "any", "motion": "any", "needs_face": False, "min_len": 4.0},
            }
            attempts = iter([
                "```python\nimport os\ndef render(f, u, ctx): return f\n```",
                f"```python\n{_SAMPLE_PLUGIN_CODE}```",
            ])
            self.assertTrue(learn.build(card, lambda _prompt: next(attempts), tries=2))

            self.assertEqual(plugins.approved(), [])
            with self.assertRaises(PermissionError):
                plugins.load_render("warm_tint", require_approval=True)

            approved_card = learn.approve("warm_tint")
            self.assertLessEqual(approved_card["when"]["min_len"], 2.0)
            self.assertLessEqual(approved_card["length"], 2.4)
            self.assertIn("approved_sha", approved_card)
            self.assertEqual([c["id"] for c in plugins.approved()], ["warm_tint"])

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

            plan = direct(src, use_speech=False, remember=False)
            plugin_events = [e for e in plan["events"] if e.get("type") == "plugin"]
            self.assertTrue(any(e.get("id") == "sunset_wash" for e in plugin_events))

            render_plan(src, plan, out)
            self.assertTrue(Path(out).is_file())
            self.assertGreater(Path(out).stat().st_size, 1024)

            prev_out = str(Path(folder) / "cand_preview.mp4")
            learn.preview("sunset_wash", src, seconds=2.0, out_path=prev_out)
            self.assertTrue(Path(prev_out).is_file())

            r_del = client.delete("/api/lab/instagram/techniques/sunset_wash")
            self.assertEqual(r_del.status_code, 200)
            self.assertEqual(r_del.json()["techniques"], [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_three_edits_diversity_lab_bridge_quality_and_schedule_lock(self) -> None:
        import json
        import cv2
        import numpy as np
        from app.services import creative_previews
        from app.services.edit_engine.engine import Grade
        from app.services.fx_renderer import verify_original_timeline

        cfg = {
            "ig_edit_style": "edit_engine",
            "enable_ai_fx": True,
            "enable_captions": False,
            "subscribe_cta": True,
            "subscribe_text": "Subscribe for more",
            "ig_mirror_flip": False,
            "ig_autopilot_enabled": True,
            "ig_per_day": 2,
            "time_slots": ["09:00", "19:00"],
            "schedule_for_tomorrow": True,
        }
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(settings, "VIDEOS_DIR", str(Path(folder) / "data" / "videos")),
            patch.object(plugins, "STORE", str(Path(folder) / "data" / "techniques")),
            patch.object(scheduler, "get_scheduler_config", return_value=cfg),
        ):
            data_root = Path(folder) / "data"
            (data_root / "videos").mkdir(parents=True, exist_ok=True)
            lib_dir = data_root / "library" / "instagram" / "demo"
            lib_dir.mkdir(parents=True, exist_ok=True)

            # Point #3: Identity Grade leaves pixels 100% untouched & CRF 14 preserves high PSNR + timeline
            sample_frame = np.random.default_rng(7).integers(0, 256, (320, 180, 3), dtype=np.uint8)
            ident_grade = Grade(180, 320, {"contrast": 0.0, "warmth": 0.0, "vignette": 0.0})
            self.assertTrue(np.array_equal(sample_frame, ident_grade(sample_frame)))

            clip_a = str(lib_dir / "itema.mp4")
            clip_b = str(lib_dir / "itemb.mp4")
            # Clip A: calm bright warm tone, 4.5s
            subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=0xE8B892:s=180x320:r=20:d=4.5",
                    "-f", "lavfi", "-i", "sine=frequency=320:duration=4.5",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", clip_a,
                ],
                stdin=subprocess.DEVNULL,
                check=True,
            )
            # Clip B: dark fast multi-cut pattern, 4.5s
            subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=180x320:rate=20:d=4.5,eq=brightness=-0.35",
                    "-f", "lavfi", "-i", "sine=frequency=880:duration=4.5",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", clip_b,
                ],
                stdin=subprocess.DEVNULL,
                check=True,
            )

            clean_out = str(Path(folder) / "clean_pass.mp4")
            render_plan(clip_a, {"events": [], "cuts": [], "beats": [], "grade": {"contrast": 0, "warmth": 0, "vignette": 0}}, clean_out)
            verify_original_timeline(clip_a, clean_out)
            cap_orig = cv2.VideoCapture(clip_a)
            cap_enc = cv2.VideoCapture(clean_out)
            _, f0 = cap_orig.read()
            _, f1 = cap_enc.read()
            cap_orig.release()
            cap_enc.release()
            self.assertGreater(cv2.PSNR(f0, f1), 42.0)

            # Point #4: Save an active Reference Lab profile and verify Lab bridge applies it
            ref_dir = data_root / "ig_references"
            ref_dir.mkdir(parents=True, exist_ok=True)
            arrival_grid = [[round((r + c) / 30.0, 3) for c in range(12)] for r in range(20)]
            ref_profile = {
                "version": 2,
                "id": "abcdef1234567890abcd",
                "name": "Lab Test Reel",
                "duration": 10.0,
                "learned_count": 2,
                "visual_only": True,
                "bpm": None,
                "face_size": 0.18,
                "active": True,
                "events": [
                    {"at": 2.4, "effect": "mask", "name": "Learned wipe", "span": 0.5, "direction": 1, "arrival": arrival_grid},
                    {"at": 5.5, "effect": "wipe", "name": "White-line wipe", "span": 0.45, "confidence": 0.96, "direction": -1},
                ],
            }
            (ref_dir / "abcdef1234567890abcd.json").write_text(json.dumps(ref_profile), encoding="utf-8")

            item_a_meta = {
                "id": "itema",
                "source": "instagram",
                "video_path": clip_a,
                "filename": "itema.mp4",
                "ig_caption": "Warm sunset glow",
                "ig_username": "demo",
                "uploaded_to_youtube": False,
            }
            item_b_meta = {
                "id": "itemb",
                "source": "instagram",
                "video_path": clip_b,
                "filename": "itemb.mp4",
                "ig_caption": "Midnight rhythm",
                "ig_username": "demo",
                "uploaded_to_youtube": False,
            }
            (lib_dir / "itema.json").write_text(json.dumps(item_a_meta), encoding="utf-8")
            (lib_dir / "itemb.json").write_text(json.dumps(item_b_meta), encoding="utf-8")

            # Point #2: 3 edits produces 3 distinct styles per video AND varies across different videos
            cuts_a = creative_previews.render_smart_set(item_a_meta)
            cuts_b = creative_previews.render_smart_set(item_b_meta)
            self.assertEqual(len(cuts_a), 3)
            self.assertEqual(len(cuts_b), 3)
            styles_a = [c["applied_style"] for c in cuts_a]
            styles_b = [c["applied_style"] for c in cuts_b]
            self.assertEqual(len(set(styles_a)), 3)
            self.assertEqual(len(set(styles_b)), 3)
            self.assertNotEqual(styles_a, styles_b)
            self.assertTrue(any("lab_signature" == s or c.get("lab_applied") for s, c in zip(styles_a + styles_b, cuts_a + cuts_b)))

            # Point #1: Selecting cut #2 locks it for Schedule, queues it, and uploads that exact cut byte-for-byte
            picked_cut = cuts_a[1]
            client = TestClient(app)
            r_sel = client.post(
                "/api/library/itema/select-edit",
                json={
                    "source": "creative",
                    "style": picked_cut["applied_style"],
                    "cut_title": picked_cut["cut_title"],
                    "cut_summary": picked_cut["cut_summary"],
                },
            )
            self.assertEqual(r_sel.status_code, 200, r_sel.text)
            sel_body = r_sel.json()
            self.assertTrue(sel_body["queued"])
            self.assertEqual(sel_body["selected_edit"]["style"], picked_cut["applied_style"])

            # Schedule queue reflects the locked edit
            q_items = scheduler.list_scheduled_items()
            q_match = next((q for q in q_items if q.get("library_item_id") == "itema"), None)
            self.assertIsNotNone(q_match)
            self.assertEqual(q_match["selected_edit"]["cut_title"], picked_cut["cut_title"])

            # Scheduled upload prepares the EXACT locked MP4 byte-for-byte
            work_dir = Path(folder) / "sched_work"
            prepared_vid, _, prep_meta = asyncio.run(
                scheduler._prepare_edited_assets(item_a_meta, cfg, "", work_dir, is_preview=False)
            )
            self.assertTrue(prep_meta.get("selected_for_schedule"))
            self.assertEqual(prep_meta.get("applied_style"), picked_cut["applied_style"])
            expected_cut_mp4 = creative_previews.smart_directory(item_a_meta) / f"{picked_cut['applied_style']}.mp4"
            self.assertEqual(Path(prepared_vid).read_bytes(), expected_cut_mp4.read_bytes())

            # Clearing selection returns item to automatic mode
            r_clr = client.delete("/api/library/itema/select-edit")
            self.assertEqual(r_clr.status_code, 200)
            self.assertIsNone(r_clr.json()["selected_edit"])


if __name__ == "__main__":
    unittest.main()
