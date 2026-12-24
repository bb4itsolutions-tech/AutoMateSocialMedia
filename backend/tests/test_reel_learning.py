import asyncio
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from fastapi import HTTPException

from app.config import settings
from app.routers import reference_lab as api
from app.services.ig_techniques import reference_lab as lab
from app.services.ig_techniques.learned_motion import MotionLearner, apply_curve, valid_curve
from app.services.ig_techniques.runway import Runway


def wipe(radial=True):
    h,w = 256,144
    y,x = np.mgrid[0:h,0:w]
    order = np.hypot(x/w-.5, y/h-.5)*1.41 if radial else (x/w+y/h)*.5
    learner = MotionLearner()
    for i in range(10):
        f = np.where(order <= i/9, 220, 12)
        learner.sample(1+i/12, cv2.cvtColor(f.astype(np.uint8), cv2.COLOR_GRAY2BGR))
    return next(e for e in learner.extract() if e["effect"]=="mask")


def analysis():
    return dict(duration=6., fps=24., aspect=.56, events=[], cuts=[], photos=[1,3,8,12,22],
                face_coverage=1., red=False, music=dict(bpm=100,confidence=.91,beats=[1.,1.8,3.,4.],
                                                     onsets=[(t,.9) for t in (1.,1.8,3.,4.)]),
                samples=[dict(t=i/8, face=True, x=.5, y=.29, size=.16, motion=3.) for i in range(48)])


class LearnedMotionTests(unittest.TestCase):
    def test_distinct_shapes_transfer_to_the_renderer(self):
        radial, diagonal = wipe(), wipe(False)
        self.assertTrue(valid_curve(radial))
        self.assertLess(radial["arrival"][10][6],radial["arrival"][1][1])
        self.assertGreater(diagonal["arrival"][10][6],diagonal["arrival"][1][1])
        output = []
        frame = np.random.default_rng(91).integers(0,255,(256,144,3),dtype=np.uint8)
        for cue in (radial,diagonal):
            p = dict(events=[cue],name="Example",id="id",duration=6.)
            plan = lab.adapted_plan(analysis(),p,.91)
            self.assertEqual(plan["beat_times"],[1.8])
            self.assertTrue(plan["preserve_timeline"])
            r = Runway.__new__(Runway)
            r.w, r.h, r.grid = 144,256,None
            r.scenes = plan["motion_design"]["scenes"]
            out = r.render(frame.copy(),1.8-cue["span"]*.55,0,.8,(.5,.33),None)
            self.assertEqual(out.shape,frame.shape)
            output.append(out)
        self.assertGreater(np.mean(cv2.absdiff(*output)),8.)

    def test_custom_camera_motion_and_malformed_curves(self):
        h,w = 256,144
        frame = np.random.default_rng(42).integers(28,220,(h,w,3),dtype=np.uint8)
        frame = cv2.GaussianBlur(frame,(3,3),.6)
        learner = MotionLearner()
        for i in range(10):
            t = i/9
            mat = cv2.getRotationMatrix2D((w/2,h/2),5*t*t,1+.15*t)
            learner.sample(i/12,cv2.warpAffine(frame,mat,(w,h),borderMode=cv2.BORDER_REFLECT))
        curve = next(e for e in learner.extract() if e["effect"]=="curve")
        self.assertTrue(valid_curve(curve))
        keys = curve["keys"]
        self.assertAlmostEqual(keys[-1][1],5.,delta=.45)
        self.assertAlmostEqual(keys[-1][0],np.log(1.15),delta=.025)
        self.assertFalse(np.array_equal(frame,apply_curve(frame,keys,.54,(.5,.3))))
        curve["at"] = 1.7
        profile = dict(events=[curve],name="Learned turn",id="turn",duration=6.)
        plan = lab.adapted_plan(analysis(),profile,.9)
        self.assertEqual(plan["motion_design"]["curves"][0]["start"],1.8)
        self.assertIn(1.8,plan["beat_times"])
        self.assertNotEqual(plan["ig_technique"],"reference_montage")
        keys[0][0] = float("nan")
        self.assertFalse(valid_curve(curve))
        self.assertFalse(valid_curve(dict(wipe(),arrival=[[1.]])))

    def test_no_fake_motion_from_single_cut(self):
        learner = MotionLearner()
        for i in range(20):
            learner.sample(i/12,np.full((256,144,3),12 if i<10 else 220,np.uint8))
        self.assertEqual(learner.extract(),[])


class LinkLearningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        p = patch.object(settings,"VIDEOS_DIR",str(self.root/"videos"))
        p.start()
        self.addCleanup(p.stop)
        self.url = "https://www.instagram.com/reel/aBCd_e-5/?igsh=discard"
        self.profile = dict(id="unique",version=2,name="Link",active=False,duration=6.,
                            face_size=.16,events=[wipe()],bpm=None,visual_only=True)

    def test_canonical_link_validation(self):
        self.assertEqual(api.reel_code(self.url),"aBCd_e-5")
        for bad in ["https://other.example/reel/abcde/","http://instagram.com/reel/abcdef/",
                    "https://instagram.com@other.example/reel/abcdef/", "https://instagram.com/user/"]:
            with self.assertRaises(HTTPException):
                api.reel_code(bad)

    def test_remote_import_is_isolated_visual_only_and_automatic(self):
        async def stream(url,folder,*,reference_visual_only):
            self.assertTrue(reference_visual_only)
            self.assertEqual(url,"https://www.instagram.com/reel/aBCd_e-5/")
            file = Path(folder)/"clip.mp4"
            file.write_bytes(b"video")
            return {"video_path":str(file)}
        with patch.object(api,"ytdlp_download",side_effect=stream), (
            patch.object(api,"analyze_reference",side_effect=lambda *args,**kwargs: copy.deepcopy(self.profile))
        ) as analyze:
            body = api.ReelLink(url=self.url)
            p = asyncio.run(api.learn_link(body))
            self.assertTrue(analyze.call_args.kwargs["visual_only"])
            self.assertTrue(p["active"])
            self.assertFalse(list(self.root.rglob("*.mp4")))
            self.assertFalse((self.root/"schedule_queue.json").exists())
            self.assertEqual(lab.select_reference(analysis())["beat_times"],[1.8])
            bad_match = analysis()
            bad_match["face_coverage"] = .2
            self.assertIsNone(lab.select_reference(bad_match))
            api.activate("unique",api.Activation(active=False))
            self.assertFalse(asyncio.run(api.learn_link(body))["active"])

    def test_local_copy_and_preview_only(self):
        root = self.root/"library"/"instagram"
        root.mkdir(parents=True)
        video = root/"local.mp4"
        video.write_bytes(b"local")
        (root/"local.json").write_text(json.dumps(dict(source="instagram",instagram_url=self.url,
                                                         video_path=str(video))))
        with patch.object(api,"ytdlp_download") as download, (
            patch.object(api,"analyze_reference",return_value=self.profile)
        ) as analyze:
            p = asyncio.run(api.learn_link(api.ReelLink(url=self.url,auto_apply=False)))
            self.assertFalse(p["active"])
            download.assert_not_awaited()
            self.assertFalse(analyze.call_args.kwargs["visual_only"])
            self.assertEqual(Path(analyze.call_args.args[0]),video)
            self.assertTrue(video.exists())
