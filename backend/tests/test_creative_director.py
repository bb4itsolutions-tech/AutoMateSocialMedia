import asyncio
from datetime import date, datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from fastapi import HTTPException

from app.routers import youtube
from app.services.ig_techniques import edit_history as ledger
from app.services.ig_techniques.creative_director import direct, recipe
from app.services.ig_techniques.motion_design import MotionDesigner
from app.services.ig_techniques.performance_scan import classify, song_character


def footage(action="turn", mood="energetic", size=.23):
    beats = [i / 2 for i in range(1, 21)]
    return dict(
        activity={"primary": action}, signature="test",
        samples=[dict(t=i/8, motion=3., x=.5, y=.3, face=True, size=size) for i in range(88)],
        music=dict(beats=beats, confidence=.9, bpm=120, mood=mood, drive=.8, sections=[],
                   energy=[.88]*44, onsets=[(beat, .9) for beat in beats]),
        face_coverage=1., duration=11., fps=24., cuts=[], red=False, photos=[13, 74, 118, 149, 212],
        events=[dict(at=2., action=action)])


def select(a, rows=None):
    return direct(a, rows=rows or [], use_references=False)


class Signals(unittest.TestCase):
    def test_joint_trajectories(self):
        for action, values in [
            ("walk", {"step": [-.12, .12]}),
            ("dance", {"sway": [-.8, .8]}),
            ("seated", {"bend": [90, 95], "knee": [93, 91]}),
            ("turn", {"turn": [-.7, .7], "elbow": [75, 145]}),
            ("exercise", {"elbow": [75, 145], "lean": [.65, .62]}),
            ("sit_or_stand", {"bend": [100, 165], "hip": [.78, .58]}),
            ("smile", {"smile": [.81, .78]}),
        ]:
            with self.subTest(action=action):
                data = [dict(motion=2., **{key: v[i//4] for key, v in values.items()})
                        for i in range(8)] * 3
                self.assertEqual(classify(data)[0], action)

    def test_no_evidence(self):
        self.assertEqual(song_character(np.zeros(16000), {"energy": []})["mood"], "quiet")
        self.assertEqual(classify([{"motion": 0.}]*10), ("portrait", {}))


class Selection(unittest.TestCase):
    def test_flat_frames_switch_back_to_source_until_next_shot(self):
        p = select(footage("exercise"))
        designer = MotionDesigner("", 90, 160, p)
        image = np.arange(160*90*3, dtype=np.uint8).reshape(160, 90, 3)
        with patch.object(designer, "_compose", return_value=np.zeros_like(image)) as compose:
            self.assertIs(designer.render(image, .1, None), image)
            self.assertIs(designer.render(image, .2, None), image)
            compose.assert_called_once()
        self.assertEqual(designer.fallback_shots, {0})

    def test_frequent_smiles_leave_room_for_other_edits(self):
        a = footage("smile", size=.45)
        a["events"] = [dict(action="smile", at=i/2) for i in range(21)]
        for s in a["samples"]:
            s["smile"] = .97 if s["t"] == 3 else .7
        plan = select(a)
        self.assertGreaterEqual(len(set(recipe(plan)["sequence"])), 3)
        key = next(s for s in plan["motion_design"]["scenes"] if s["start"]<=3<s["end"])
        self.assertIn(key["effect"], ("live", "detail"))

    def test_rotation_and_timing(self):
        a = footage()
        first = recipe(select(a))
        self.assertEqual(first, recipe(select(a)))
        self.assertGreater(len(first["families"]), 1)
        second = recipe(select(a, [first]))
        self.assertNotEqual(first["sequence"], second["sequence"])
        for result in (first, second):
            self.assertEqual(result["marks"][0], 0.)
            self.assertEqual(result["marks"][-1], a["duration"])
            self.assertEqual(result["marks"], sorted(set(result["marks"])))
        for plan in [select(a), select(a, [first])]:
            self.assertTrue(plan["beat_times"])
            self.assertTrue(set(plan["beat_times"]) <= set(a["music"]["beats"]))
            for scene in plan["motion_design"]["scenes"]:
                if scene["effect"] != "live":
                    self.assertIn(scene["peak"], plan["beat_times"])
                    self.assertAlmostEqual((scene["end"]+scene["start"])/2, scene["peak"], places=3)

    def test_song_changes_pacing_and_color(self):
        first = recipe(select(footage()))
        second = recipe(select(footage(mood="emotional")))
        self.assertNotEqual(first["marks"], second["marks"])
        self.assertNotEqual(first["palette"], second["palette"])

    def test_exercise_and_tracking_limits(self):
        a = footage("exercise")
        with patch("app.services.ig_techniques.creative_director.matching_references") as lab:
            p = recipe(direct(a, []))
            lab.assert_not_called()
        self.assertIn("action", p["sequence"])
        self.assertTrue(set(p["sequence"]) <= {"live", "contrast", "action"})
        a = footage()
        a["face_coverage"] = .2
        self.assertTrue(set(recipe(select(a))["sequence"]) <= {"reveal", "live", "duotone"})

    def test_movement_and_source_cuts(self):
        for act in ("walk", "dance"):
            a = footage(act)
            a["cuts"] = [3.7]
            rows = []
            for _ in range(4):
                p = recipe(select(a, rows))
                self.assertIn(3.7, p["marks"])
                self.assertFalse(set(p["sequence"]) & {"print", "panels", "stripes", "negative"})
                rows.append(p)


class Learning(unittest.TestCase):
    def test_first_week_once_for_matching_public_uploads(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ledger, "_file", return_value=Path(tmp)/"history.json"):
            video = Path(tmp)/"directed_test.mp4"
            ledger.save_studio(video, select(footage()))
            ledger.remember({}, path=video)
            self.assertEqual(ledger.history("ig1"), [])
            for vid, channel in (("other", "ig2"), ("private", "ig1"), ("new", "ig1"), ("ready", "ig1")):
                ledger.remember(dict(youtube_id=vid, channel_id=channel), path=video)
            self.assertEqual(len(ledger.history("ig1")), 3)
            stats = {k: {"published": "2026-11-01T14:00:00Z"} for k in ["other", "ready"]}
            stats["new"] = {"published": "2026-11-09"}
            service = MagicMock()
            query = service.reports.return_value.query
            query.return_value.execute.return_value = dict(
                columnHeaders=[dict(name=k) for k in ("engagedViews", "averageViewPercentage", "averageViewDuration")],
                rows=[[150, 97.3, 10.7]])
            for expected in (1, 0):
                self.assertEqual(ledger.sync_retention(service, "ig1", stats, date(2026,11,11)), expected)
            query.assert_called_once()
            self.assertEqual(query.call_args.kwargs["filters"], "video==ready")
            self.assertEqual(query.call_args.kwargs["endDate"], "2026-11-07")
            self.assertEqual(ledger.history("ig1")[-1]["retention"]["percentage"], 97.3)

    def test_bias_shrinks_small_samples(self):
        a = footage()
        def row(style, pct):
            return dict(recipe(select(a)), style=style, retention=dict(engaged=250, percentage=pct))
        rows = [row("music_video", 105), row("portrait_film", 57)] * 3
        self.assertFalse(ledger.retention_bias(rows[:-1], a))
        bias = ledger.retention_bias(rows, a)
        self.assertTrue(0 < bias["music_video"] <= .18)
        self.assertTrue(-.18 <= bias["portrait_film"] < 0)
        self.assertFalse(ledger.retention_bias(rows, dict(a, duration=25)))
        for r in rows:
            r["retention"]["engaged"] = 40
        self.assertFalse(ledger.retention_bias(rows, a))

    def test_wrong_analytics_channel_never_replaces_credentials(self):
        state = dict(created_at=datetime.now(timezone.utc), analytics=True, channel_slot="ig")
        with patch.dict(youtube._oauth_states, {"test": state}), \
             patch.object(youtube, "_build_client_config"), patch.object(youtube, "Flow"), \
             patch.object(youtube, "_load_channels_meta", return_value={"ig":{"channel_id":"ig1"}}), \
             patch.object(youtube, "_fetch_channel_info", return_value={"channel_id":"ig2"}), \
             patch.object(Path, "write_text") as write:
            with self.assertRaises(HTTPException) as error:
                asyncio.run(youtube.youtube_callback(code="fake", state="test", error=None))
            self.assertEqual(error.exception.status_code, 400)
            write.assert_not_called()
