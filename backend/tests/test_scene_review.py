import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from app.config import settings
from app.services.ai_director import generate_edit_plan
from app.services.ig_techniques import scene_review as review
from app.services.ig_techniques.creative_director import direct
from app.services.ig_techniques.motion_plan import design_plan
from app.services.ig_techniques.motion_design import MotionDesigner


def clip(activity="turn"):
    return dict(signature="scene",activity={"primary":activity},duration=10.,fps=20.,red=False,
                photos=[10,35,95,135,175],cuts=[],face_coverage=1.,
                samples=[dict(t=i/10,face=True,x=.5,y=.31,size=.26,motion=1.,frame=i*2)
                         for i in range(100)],
                events=[{"action":"turn","at":2.}],
                music=dict(energy=[.9]*40,sections=[],bpm=120.,confidence=.95,drive=.8,
                           mood="dramatic",onsets=[(i/2,.9) for i in range(1,20)],
                           beats=[i/2 for i in range(1,20)]))


class ReviewTests(unittest.TestCase):
    def test_no_automatic_gallery_including_secondary_effects(self):
        for activity in ("walk","turn","dance","seated","smile","exercise","portrait"):
            a = clip(activity)
            for mood in ("energetic","dramatic","playful","romantic"):
                a["music"]["mood"] = mood
                design = direct(a,[])["motion_design"]
                self.assertNotEqual(design["style"],"orbit_3d")
                for s in design["scenes"]:
                    self.assertNotIn(s["effect"],("gallery","orbit","iris","zoom"))
                    self.assertNotEqual(s["family"],"orbit_3d")
        self.assertEqual(design_plan(clip(),"orbit_3d")["motion_design"]["style"],"orbit_3d")

    def setUp(self):
        pin = review.sha256(b"test-only").hexdigest()
        guard = patch.object(settings, "GEMINI_REVIEW_KEY_SHA256", pin)
        guard.start()
        self.addCleanup(guard.stop)

    def test_only_pinned_key_is_allowed(self):
        with patch.multiple(settings, GEMINI_API_KEY="other", GEMINI_API_KEY_1_ENABLED=True,
                            GEMINI_API_KEY_2="test-only", GEMINI_API_KEY_2_ENABLED=True,
                            GEMINI_API_KEY_3_ENABLED=False):
            self.assertEqual(review.review_slot(), 2)
            with patch.object(settings, "GEMINI_API_KEY_2", "replaced"):
                self.assertIsNone(review.review_slot())
            with patch.object(settings, "GEMINI_API_KEY_2_ENABLED", False):
                self.assertIsNone(review.review_slot())
            with patch.object(settings, "GEMINI_REVIEW_KEY_SHA256", ""):
                self.assertIsNone(review.review_slot())

    def test_review_requires_opt_in_and_enabled_first_key(self):
        with patch.object(review,"storyboard") as frames, patch.object(settings,"GEMINI_REEL_REVIEW", False):
            review.review("local",clip())
            with patch.object(settings,"GEMINI_REEL_REVIEW",True), patch.object(settings,"GEMINI_API_KEY_1_ENABLED",False):
                review.review("local",clip())
            frames.assert_not_called()

    def test_gemini_guides_real_dispatch_and_protects_hold(self):
        a = clip()
        response = review.Review(moments=[
            dict(frame=1,action="smile",intent="hold",framing="close",confidence=.97),
            dict(frame=2,action="turn",intent="light",framing="medium",confidence=.94),
            dict(frame=3,action="walk",intent="follow",framing="medium",confidence=.22),
            dict(frame=30,action="walk",intent="follow",framing="medium",confidence=.97)])
        with patch("app.services.ig_techniques.motion_plan.analyze_motion",return_value=a), \
             patch.object(settings,"GEMINI_ENABLED",True), patch.object(settings,"GEMINI_API_KEY_1_ENABLED",True), \
             patch.object(settings,"GEMINI_REEL_REVIEW",True), patch.object(settings,"GEMINI_API_KEY","test-only"), \
             patch.object(review,"storyboard",return_value=[(i,b"") for i in (0,2,5,8)]), \
             patch.object(review,"ask",return_value=response) as call:
            plan = asyncio.run(generate_edit_plan("local",ig_edit_style="auto_director"))
            call.assert_called_once()
        self.assertEqual(len(a["observations"]),2)
        self.assertIn("Gemini",plan["ig_technique_reason"])
        scenes = plan["motion_design"]["scenes"]
        self.assertTrue(any(s["peak"]==5. and s["effect"]=="light" for s in scenes))
        self.assertTrue(all(s["effect"]=="live" for s in scenes if s["start"]<2.5 and s["end"]>1.5))

    def test_invalid_response_or_exhausted_quota_has_local_fallback(self):
        with patch.object(settings,"GEMINI_ENABLED",True), patch.object(settings,"GEMINI_API_KEY","test-only"), \
             patch.object(settings,"GEMINI_API_KEY_1_ENABLED",True), patch.object(settings,"GEMINI_REEL_REVIEW",True), \
             patch.object(review,"storyboard",return_value=[(i,b"") for i in range(5)]), \
             patch.object(review,"ask",side_effect=TimeoutError) as ask:
            a = clip()
            review.review("local",a)
            ask.assert_called_once()
            self.assertEqual(a["review_status"],"local fallback")
            self.assertEqual(direct(a,[])["beat_times"], direct(clip(),[])["beat_times"])

    def test_interactive_timeout_uses_only_pinned_key_and_reports_fallback(self):
        with patch.multiple(settings, GEMINI_ENABLED=True, GEMINI_REEL_REVIEW=True,
                            GEMINI_API_KEY="other", GEMINI_API_KEY_2="test-only", GEMINI_API_KEY_2_ENABLED=True), (
            patch.object(review, "storyboard", return_value=[(i, b"") for i in range(4)])
        ), patch.object(review, "ask", side_effect=review.TimeoutException("timeout")) as ask:
            for preview, timeout in [(True, 60000), (False, 20000)]:
                a = clip()
                review.review("local", a, is_preview=preview)
                self.assertEqual(ask.call_args.args[0], "test-only")
                self.assertEqual(ask.call_args.kwargs["timeout_ms"], timeout)
                self.assertIn("timed out", a["review_detail"])
                self.assertEqual(a["review_status"], "local fallback")
            self.assertEqual(ask.call_count, 2)

    def test_storyboard_size_limit_and_encoding(self):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d)/"frames.avi")
            writer = cv2.VideoWriter(path,cv2.VideoWriter_fourcc(*"MJPG"),5.,(320,560))
            for i in range(100):
                writer.write(np.full((560,320,3),i,dtype=np.uint8))
            writer.release()
            frames = review.storyboard(path,dict(clip(),duration=20.,fps=5.))
            self.assertEqual(len(frames),32)
            self.assertEqual(sorted(t for t,_ in frames),[t for t,_ in frames])
            for _,jpg in frames:
                self.assertLessEqual(max(cv2.imdecode(np.frombuffer(jpg,np.uint8),1).shape[:2]),448)

    def test_motion_renders_keep_full_frame(self):
        src = np.random.default_rng(12).integers(0,245,(320,180,3),dtype=np.uint8)
        for act in ("walk","dance","smile","turn","exercise","seated"):
            plan = direct(clip(act),[])
            designer = MotionDesigner("",180,320,plan)
            for s in designer.scenes:
                result = designer.render(src,(s["start"]+s["end"])/2,None)
                self.assertEqual(src.shape,result.shape)
                if s["effect"]=="live":
                    self.assertIs(result,src)
                else:
                    self.assertFalse(np.array_equal(result,src))
