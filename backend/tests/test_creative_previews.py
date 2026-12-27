import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import settings
from app.services import creative_previews as preview
from app.services.ig_techniques.creative_cuts import CUTS, creative_plan


def analysis():
    return dict(duration=8., fps=30., red=True, face_coverage=.9, samples=[],
                activity={"primary": "turn"}, events=[dict(at=2.8, action="turn")],
                music=dict(beats=[], onsets=[[2.1,.6],[4.1,1.],[5.35,.6],[6.65,.5]],
                           mood="dramatic", bpm=94.))


class CreativeTests(unittest.TestCase):
    def test_peak_tracks_audio_and_activity_protects_framing(self):
        a=analysis()
        self.assertEqual(creative_plan(a,"cinema")["motion_design"]["marks"][2],4.1)
        a["music"]["onsets"][1][0]=3.6
        a["activity"]["primary"]="exercise"
        spec=creative_plan(a,"cinema")["motion_design"]
        self.assertFalse(spec["portrait"])
        self.assertEqual(spec["marks"][2],3.6)
        self.assertEqual(spec["scenes"][-1]["name"],"Wide finish")

    def test_distinct_plans_even_without_audio_hits(self):
        a=analysis()
        a["music"]["onsets"]=[]
        a["events"]=[]
        styles=set()
        for key in CUTS:
            plan=creative_plan(a,key)
            self.assertTrue(plan["preserve_timeline"])
            spec=plan["motion_design"]
            self.assertTrue(spec["source_quality"])
            self.assertEqual(spec["marks"],sorted(set(spec["marks"])))
            self.assertEqual(spec["marks"][-1],a["duration"])
            for s in spec["scenes"]:
                self.assertTrue(s["start"]<=s["peak"]<s["end"])
            styles.add(tuple(s["effect"] for s in spec["scenes"]))
        self.assertEqual(len(styles),3)

    def test_share_analysis_and_invalidate_when_original_changes(self):
        with tempfile.TemporaryDirectory() as root, patch.object(settings,"VIDEOS_DIR",root+"/videos"), (
            patch.object(preview,"analyze_motion",return_value=analysis())
        ) as scan, patch.object(preview,"review") as review, (
            patch.object(preview,"_render_fx_sync",side_effect=lambda _,p,plan: Path(p).write_bytes(b"cut"))
        ) as render:
            source=Path(root)/"original"
            source.write_bytes(b"video")
            item=dict(video_path=str(source),id="clip-1")
            self.assertIsNone(preview.saved(item))
            rows=preview.render_set(item)
            self.assertEqual(len(rows),3)
            self.assertEqual(rows,preview.render_set(item))
            scan.assert_called_once()
            review.assert_called_once()
            self.assertEqual(render.call_count,3)
            source.write_bytes(b"new video")
            self.assertIsNone(preview.saved(item))
            render.side_effect=RuntimeError("interrupted")
            with self.assertRaises(RuntimeError):
                preview.render_set(item)
            self.assertIsNone(preview.saved(item))
