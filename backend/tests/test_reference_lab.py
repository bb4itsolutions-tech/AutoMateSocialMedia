import asyncio
import io
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from app.config import settings
from app.services import pipeline, scheduler
from app.services.ig_techniques import reference_lab as lab
from app.services.local_library import save_uploaded_local_file


def analysis():
    hits = [(n+.1, .95) for n in range(10)]
    return dict(duration=10., fps=30., aspect=.5625, events=[], cuts=[], photos=[1,3,8,12,22],
                face_coverage=1., red=False, music=dict(bpm=100, onsets=hits, beats=[t for t,_ in hits]),
                samples=[dict(t=i/8, face=True, x=.5, y=.29, size=.15, motion=3.) for i in range(80)])


class TestReferenceLab(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        p = patch.object(settings, "VIDEOS_DIR", str(self.root / "videos"))
        p.start()
        self.addCleanup(p.stop)
        self.profile = dict(version=1, name="Example", id="example", duration=15., face_size=.15,
                            bpm=94., active=False, events=[
                                dict(at=t, effect=e, direction=1, span=.45, name=lab.EFFECTS[e])
                                for t,e in [(1.5,"rise"), (4.5,"slide"), (4.5,"tilt"), (9.,"wipe")]])

    def test_promotion_matching_and_rollback(self):
        from app.routers.reference_lab import activate, Activation
        lab.save_profile(self.profile)
        a = analysis()
        self.assertIsNone(lab.select_reference(a))
        activate("example", Activation(active=True))
        plan = lab.select_reference(a)
        self.assertEqual(plan["beat_times"], [1.1,3.1,6.1])
        self.assertEqual(plan["motion_design"]["scenes"][2]["tilt"],1)
        self.assertTrue(plan["preserve_timeline"])
        self.assertEqual(plan["adds_duration_sec"],0)
        for s in a["samples"]:
            s["size"] = .6
        self.assertIsNone(lab.select_reference(a))
        activate("example", Activation(active=False))
        self.assertIsNone(lab.select_reference(analysis()))
        self.assertFalse((self.root / "schedule_queue.json").exists())

    def test_source_routing(self):
        self.assertTrue(pipeline.instagram_job("https://www.instagram.com/reel/a/"))
        self.assertFalse(pipeline.instagram_job("https://youtube.com/shorts/1"))
        for platform in ("instagram", "youtube", "local"):
            item = save_uploaded_local_file("clip.mp4", io.BytesIO(b"sample"), platform)
            url = "lib://" + item["id"] + "/clip.mp4"
            self.assertEqual(pipeline.instagram_job(url), platform == "instagram")

    def test_manual_upload_directs_once_and_verifies_preview(self):
        self.assertEqual(scheduler.get_scheduler_config()["ig_edit_style"], "edit_engine")
        source = self.root / "original.mp4"
        source.write_bytes(b"source")
        job = SimpleNamespace(video_path=str(source), instagram_url="https://instagram.com/reel/a/")
        auto_cfg = {**scheduler.get_scheduler_config(), "ig_edit_style": "auto_director"}
        with patch.object(scheduler, "get_scheduler_config", return_value=auto_cfg), (
            patch("app.services.ai_director.generate_edit_plan", return_value={})
        ) as generate, (
            patch("app.services.fx_renderer.render_ai_effects")
        ) as render, patch("app.services.fx_renderer.verify_original_timeline") as verify:
            job.video_path = asyncio.run(pipeline.prepare_studio_upload(job))
            generate.assert_awaited_once_with(video_path=str(source), ig_edit_style="auto_director")
            self.assertEqual(asyncio.run(pipeline.prepare_studio_upload(job)), job.video_path)
            render.assert_awaited_once()
            self.assertEqual(verify.call_count,2)
            verify.side_effect = RuntimeError("duration mismatch")
            with self.assertRaises(RuntimeError):
                asyncio.run(pipeline.prepare_studio_upload(job))
            job.instagram_url = "https://youtu.be/a"
            self.assertEqual(asyncio.run(pipeline.prepare_studio_upload(job)), job.video_path)

    def test_missing_frames_and_silence_decline_reference(self):
        a = analysis()
        a["face_coverage"] = .15
        self.assertEqual(lab.match_score(a, self.profile),0.)
        a = analysis()
        a["music"]["onsets"] = []
        self.assertEqual(lab.match_score(a, self.profile),0.)
        self.assertIsNone(lab.adapted_plan(a, self.profile, .5))
