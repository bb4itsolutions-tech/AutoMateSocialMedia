import asyncio
from datetime import datetime, timedelta, timezone
import json
import shutil
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from app.config import settings
from app.services import local_library, scheduler


class TestNextDayScheduler(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.videos_dir = self.data_dir / "videos"
        self.tokens_dir = self.data_dir / "tokens"
        self.videos_dir.mkdir(parents=True, exist_ok=True)
        self.tokens_dir.mkdir(parents=True, exist_ok=True)
        # Create dummy OAuth credentials file for ig slot
        (self.tokens_dir / "youtube_credentials.json").write_text("{}", encoding="utf-8")

        self._orig_videos_dir = settings.VIDEOS_DIR
        self._orig_tokens_dir = settings.TOKENS_DIR
        settings.VIDEOS_DIR = str(self.videos_dir)
        settings.TOKENS_DIR = str(self.tokens_dir)

    def tearDown(self) -> None:
        settings.VIDEOS_DIR = self._orig_videos_dir
        settings.TOKENS_DIR = self._orig_tokens_dir
        self._tmp.cleanup()

    def _add_lib_video(
        self,
        item_id: str,
        platform: str = "instagram",
        uploaded: bool = False,
        safety_status: str = "approved",
    ) -> dict:
        folder = local_library.library_dir() / platform / "creator"
        folder.mkdir(parents=True, exist_ok=True)
        vid = folder / f"{item_id}.mp4"
        vid.write_bytes(b"fake-mp4-data")
        meta = {
            "id": item_id,
            "source": platform,
            "instagram_url": f"https://www.instagram.com/reel/{item_id}/",
            "shortcode": item_id,
            "video_path": str(vid),
            "thumbnail_path": None,
            "filename": vid.name,
            "size_mb": 1.0,
            "ig_caption": f"Video {item_id}",
            "ig_username": "creator",
            "uploaded_to_youtube": uploaded,
            "youtube_url": f"https://youtu.be/{item_id}" if uploaded else None,
            "safety_status": safety_status,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        (folder / f"{item_id}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return meta

    def _local_today_tomorrow(self) -> tuple[str, str, str]:
        local_tz = datetime.now().astimezone().tzinfo or timezone.utc
        now_local = datetime.now(local_tz)
        today = now_local.strftime("%Y-%m-%d")
        tomorrow = (now_local + timedelta(days=1)).strftime("%Y-%m-%d")
        day_after = (now_local + timedelta(days=2)).strftime("%Y-%m-%d")
        return today, tomorrow, day_after

    def test_default_config_is_next_day_within_5am_to_9pm(self) -> None:
        cfg = scheduler.get_scheduler_config()
        self.assertTrue(cfg["schedule_for_tomorrow"])
        self.assertEqual(len(cfg["time_slots"]), 5)
        for slot in cfg["time_slots"]:
            hh, mm = (int(x) for x in slot.split(":"))
            mins = hh * 60 + mm
            self.assertGreaterEqual(mins, 5 * 60)
            self.assertLessEqual(mins, 21 * 60)

    def test_next_day_mode_assigns_all_5_slots_to_tomorrow(self) -> None:
        _, tomorrow, day_after = self._local_today_tomorrow()
        ids = [f"vid{i:02d}" for i in range(1, 8)]
        for vid_id in ids:
            self._add_lib_video(vid_id)

        added = scheduler.create_schedule_batch(item_ids=ids, per_day=5)
        self.assertEqual(len(added), 7)

        first_five = [x["publish_at_local"] for x in added[:5]]
        expected_tomorrow = [f"{tomorrow} {t}" for t in scheduler.DEFAULT_TIME_SLOTS]
        self.assertEqual(first_five, expected_tomorrow)

        next_two = [x["publish_at_local"] for x in added[5:]]
        expected_day_after = [f"{day_after} {t}" for t in scheduler.DEFAULT_TIME_SLOTS[:2]]
        self.assertEqual(next_two, expected_day_after)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_ig_upload_receives_verified_edit_with_original_audio(self) -> None:
        self._check_ig_render("auto", "beat_glide")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_auto_director_upload_receives_verified_edit(self) -> None:
        self._check_ig_render("auto_director", "reveal")

    def _check_ig_render(self, mode, expected_effect):
        from app.services.fx_renderer import verify_original_timeline

        scheduler.update_scheduler_config({"ig_autopilot_enabled": True, "enable_ai_fx": True, "ig_edit_style": mode})
        original = self._add_lib_video("beat_test")["video_path"]
        subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=180x320:rate=24:d=3",
            "-f", "lavfi", "-i", "aevalsrc=sin(2*PI*440*t)*lt(mod(t\\,0.5)\\,0.08):d=3",
            "-c:v", "libx264", "-c:a", "aac", original,
        ], check=True, stdin=subprocess.DEVNULL)
        scheduler.create_schedule_batch(item_ids=["beat_test"], per_day=5)

        async def fake_upload(**kwargs):
            rendered = kwargs["video_path"]
            self.assertNotEqual(original, rendered)
            self.assertNotEqual(Path(original).read_bytes(), Path(rendered).read_bytes())
            verify_original_timeline(original, rendered)
            return {"youtube_url": "https://youtu.be/test", "channel_id": "ch1"}

        with (
            patch("app.services.ai_director.get_gemini_keys", return_value=[]),
            patch("app.services.ig_techniques.analyze_ig_video", return_value={"primary_framing": "closeup"}),
            patch.object(scheduler, "generate_ai_thumbnail", new=AsyncMock()),
            patch.object(scheduler, "generate_metadata", new=AsyncMock(return_value={"ai_title": "Test", "ai_description": "", "ai_tags": []})),
            patch.object(scheduler, "upload_to_youtube", new=AsyncMock(side_effect=fake_upload)) as upload,
            patch.object(scheduler, "record_job_edit_recipe") as recipe,
            patch.object(scheduler, "find_manual_uploaded_job", return_value=None),
            patch.object(scheduler, "build_learning_context", return_value=""),
        ):
            self.assertEqual(asyncio.run(scheduler.process_due_scheduled_uploads()), 1)
            upload.assert_awaited_once()
            self.assertIn(expected_effect, recipe.call_args.kwargs["effects"])

    def test_steady_state_uploads_full_5_for_tomorrow_and_stops(self) -> None:
        _, tomorrow, _ = self._local_today_tomorrow()
        scheduler.update_scheduler_config({
            "ig_autopilot_enabled": True,
            "ig_per_day": 5,
            "schedule_for_tomorrow": True,
            "preupload_extra_on_quota": False,
        })
        ids = [f"steady{i:02d}" for i in range(1, 9)]
        for vid_id in ids:
            self._add_lib_video(vid_id)
        scheduler.create_schedule_batch(item_ids=ids, per_day=5)

        uploaded_slots: list[str] = []

        async def fake_upload(**kwargs):
            uploaded_slots.append(kwargs["publish_at"])
            return {"youtube_url": f"https://youtu.be/yt{len(uploaded_slots)}", "channel_id": "ch1"}

        with (
            patch.object(scheduler, "_prepare_edited_assets", new=AsyncMock(side_effect=lambda item, *a, **kw: (item["video_path"], None))),
            patch.object(scheduler, "generate_metadata", new=AsyncMock(return_value={"ai_title": "Test", "ai_description": "Desc", "ai_tags": ["shorts"]})),
            patch.object(scheduler, "upload_to_youtube", new=AsyncMock(side_effect=fake_upload)),
            patch.object(scheduler, "find_manual_uploaded_job", return_value=None),
            patch.object(scheduler, "build_learning_context", return_value=""),
        ):
            count = asyncio.run(scheduler.process_due_scheduled_uploads())

        self.assertEqual(count, 5)
        status = scheduler.get_scheduler_status()
        self.assertEqual(status["ig_uploads_today"], 5)
        self.assertEqual(status["ig_tomorrow_scheduled"], 5)

        q = scheduler._load_queue()
        tomorrow_uploaded = sorted(
            x["publish_at_local"] for x in q if x.get("status") == "uploaded_scheduled"
        )
        self.assertEqual(tomorrow_uploaded, [f"{tomorrow} {t}" for t in scheduler.DEFAULT_TIME_SLOTS])

    def test_transition_day_uses_remaining_quota_for_tomorrow_morning(self) -> None:
        today, tomorrow, _ = self._local_today_tomorrow()
        scheduler.update_scheduler_config({
            "ig_autopilot_enabled": True,
            "ig_per_day": 5,
            "schedule_for_tomorrow": True,
            "preupload_extra_on_quota": False,
        })
        # Simulate 4 videos already uploaded today for Today's afternoon/evening slots
        existing_queue = []
        for idx, slot in enumerate(("12:00", "14:30", "17:30", "20:00"), start=1):
            lib_id = f"done{idx}"
            self._add_lib_video(lib_id, uploaded=True)
            existing_queue.append({
                "id": f"qdone{idx}",
                "library_item_id": lib_id,
                "platform": "instagram",
                "video_path": str(local_library.library_dir() / "instagram" / "creator" / f"{lib_id}.mp4"),
                "publish_at_local": f"{today} {slot}",
                "publish_at_utc": "2026-12-16T12:00:00Z",
                "status": "uploaded_scheduled",
                "uploaded_on_local_date": today,
                "youtube_url": f"https://youtu.be/done{idx}",
            })
        scheduler._save_queue(existing_queue)

        # Add 3 fresh waiting videos
        for vid_id in ("next1", "next2", "next3"):
            self._add_lib_video(vid_id)
        scheduler.create_schedule_batch(item_ids=["next1", "next2", "next3"], per_day=5)

        with (
            patch.object(scheduler, "_prepare_edited_assets", new=AsyncMock(side_effect=lambda item, *a, **kw: (item["video_path"], None))),
            patch.object(scheduler, "generate_metadata", new=AsyncMock(return_value={"ai_title": "Test", "ai_description": "Desc", "ai_tags": ["shorts"]})),
            patch.object(scheduler, "upload_to_youtube", new=AsyncMock(return_value={"youtube_url": "https://youtu.be/new5", "channel_id": "ch1"})),
            patch.object(scheduler, "find_manual_uploaded_job", return_value=None),
            patch.object(scheduler, "build_learning_context", return_value=""),
        ):
            count = asyncio.run(scheduler.process_due_scheduled_uploads())

        # Exactly 1 upload done to reach 5/5 quota today, targeting tomorrow's earliest slot (06:00)!
        self.assertEqual(count, 1)
        status = scheduler.get_scheduler_status()
        self.assertEqual(status["ig_uploads_today"], 5)
        self.assertEqual(status["ig_today_scheduled"], 4)
        self.assertEqual(status["ig_tomorrow_scheduled"], 1)

        q = scheduler._load_queue()
        new_up = [x for x in q if x["library_item_id"] == "next1"][0]
        self.assertEqual(new_up["status"], "uploaded_scheduled")
        self.assertEqual(new_up["publish_at_local"], f"{tomorrow} {scheduler.DEFAULT_TIME_SLOTS[0]}")

    def test_blocked_item_immediately_backfills_freed_tomorrow_slot(self) -> None:
        _, tomorrow, _ = self._local_today_tomorrow()
        scheduler.update_scheduler_config({
            "ig_autopilot_enabled": True,
            "ig_per_day": 5,
            "schedule_for_tomorrow": True,
            "enable_safety_filter": True,
            "preupload_extra_on_quota": False,
        })
        ids = [f"safe{i:02d}" for i in range(1, 8)]
        for vid_id in ids:
            # Mark pending so safety filter actually runs
            self._add_lib_video(vid_id, safety_status="pending")
        scheduler.create_schedule_batch(item_ids=ids, per_day=5)

        async def fake_safety(video_path: str, **_kwargs):
            if "safe02.mp4" in video_path:
                return {"safe": False, "reason": "Test block"}
            return {"safe": True, "reason": "Clean"}

        counter = {"n": 0}

        async def fake_upload(**_kwargs):
            counter["n"] += 1
            return {"youtube_url": f"https://youtu.be/ok{counter['n']}", "channel_id": "ch1"}

        with (
            patch.object(scheduler, "review_video_safety", new=AsyncMock(side_effect=fake_safety)),
            patch.object(scheduler, "_prepare_edited_assets", new=AsyncMock(side_effect=lambda item, *a, **kw: (item["video_path"], None))),
            patch.object(scheduler, "generate_metadata", new=AsyncMock(return_value={"ai_title": "Test", "ai_description": "Desc", "ai_tags": ["shorts"]})),
            patch.object(scheduler, "upload_to_youtube", new=AsyncMock(side_effect=fake_upload)),
            patch.object(scheduler, "find_manual_uploaded_job", return_value=None),
            patch.object(scheduler, "build_learning_context", return_value=""),
        ):
            count = asyncio.run(scheduler.process_due_scheduled_uploads())

        self.assertEqual(count, 5)
        q = scheduler._load_queue()
        uploaded = [x for x in q if x["status"] == "uploaded_scheduled"]
        uploaded_slots = sorted(x["publish_at_local"] for x in uploaded)
        uploaded_libs = {x["library_item_id"] for x in uploaded}

        # safe02 blocked, so safe01, safe03, safe04, safe05, safe06 fill ALL 5 exact tomorrow slots!
        self.assertEqual(uploaded_slots, [f"{tomorrow} {t}" for t in scheduler.DEFAULT_TIME_SLOTS])
        self.assertNotIn("safe02", uploaded_libs)
        self.assertEqual(uploaded_libs, {"safe01", "safe03", "safe04", "safe05", "safe06"})

    def test_prunes_duplicates_and_heals_partial_tomorrow_gap(self) -> None:
        _, tomorrow, day_after = self._local_today_tomorrow()
        self._add_lib_video("dup_up", uploaded=True)
        self._add_lib_video("dup_wait", uploaded=False)
        self._add_lib_video("later1", uploaded=False)
        self._add_lib_video("later2", uploaded=False)
        self._add_lib_video("approved_was_blocked", uploaded=False, safety_status="approved")

        base_dir = local_library.library_dir() / "instagram" / "creator"
        queue = [
            {
                "id": "u1",
                "library_item_id": "dup_up",
                "platform": "instagram",
                "video_path": str(base_dir / "dup_up.mp4"),
                "publish_at_local": f"{tomorrow} 06:00",
                "publish_at_utc": "2099-01-01T00:00:00Z",
                "status": "uploaded_scheduled",
            },
            # Stale duplicate scheduled entry for already-uploaded item
            {
                "id": "u1_dup",
                "library_item_id": "dup_up",
                "platform": "instagram",
                "video_path": str(base_dir / "dup_up.mp4"),
                "publish_at_local": f"{day_after} 06:00",
                "publish_at_utc": "2099-01-02T00:00:00Z",
                "status": "scheduled",
            },
            # Stale blocked_review for an approved item
            {
                "id": "blk1",
                "library_item_id": "approved_was_blocked",
                "platform": "instagram",
                "video_path": str(base_dir / "approved_was_blocked.mp4"),
                "publish_at_local": f"{tomorrow} 09:30",
                "publish_at_utc": "2099-01-01T04:00:00Z",
                "status": "blocked_review",
            },
            # Duplicate waiting entries placed on day_after while tomorrow only has 1/5
            {
                "id": "w1",
                "library_item_id": "dup_wait",
                "platform": "instagram",
                "video_path": str(base_dir / "dup_wait.mp4"),
                "publish_at_local": f"{day_after} 09:30",
                "publish_at_utc": "2099-01-02T04:00:00Z",
                "status": "scheduled",
            },
            {
                "id": "w1_dup",
                "library_item_id": "dup_wait",
                "platform": "instagram",
                "video_path": str(base_dir / "dup_wait.mp4"),
                "publish_at_local": f"{day_after} 13:00",
                "publish_at_utc": "2099-01-02T07:30:00Z",
                "status": "scheduled",
            },
            {
                "id": "w2",
                "library_item_id": "later1",
                "platform": "instagram",
                "video_path": str(base_dir / "later1.mp4"),
                "publish_at_local": f"{day_after} 17:00",
                "publish_at_utc": "2099-01-02T11:30:00Z",
                "status": "scheduled",
            },
        ]
        scheduler._save_queue(queue)

        scheduler.normalize_schedule_if_needed("instagram")
        cleaned = scheduler._load_queue()
        ids_left = [x["id"] for x in cleaned]
        self.assertIn("u1", ids_left)
        self.assertNotIn("u1_dup", ids_left)
        self.assertNotIn("blk1", ids_left)
        self.assertNotIn("w1_dup", ids_left)

        # w1 and w2 should have been pulled into Tomorrow's open 09:30 and 13:00 slots!
        waiting_slots = sorted(x["publish_at_local"] for x in cleaned if x["status"] == "scheduled")
        self.assertEqual(waiting_slots, [f"{tomorrow} 09:30", f"{tomorrow} 13:00"])

    def test_extra_quota_preuploads_up_to_plus_two_ahead(self) -> None:
        scheduler.update_scheduler_config({
            "ig_autopilot_enabled": True,
            "ig_per_day": 5,
            "yt_api_daily_units": 12000,  # room for 7 uploads (7 * 1600 = 11200)
            "schedule_for_tomorrow": True,
            "preupload_extra_on_quota": True,
        })
        ids = [f"extra{i:02d}" for i in range(1, 10)]
        for vid_id in ids:
            self._add_lib_video(vid_id)
        scheduler.create_schedule_batch(item_ids=ids, per_day=5)

        counter = {"n": 0}

        async def fake_upload(**_kwargs):
            counter["n"] += 1
            return {"youtube_url": f"https://youtu.be/ex{counter['n']}", "channel_id": "ch1"}

        with (
            patch.object(scheduler, "_prepare_edited_assets", new=AsyncMock(side_effect=lambda item, *a, **kw: (item["video_path"], None))),
            patch.object(scheduler, "generate_metadata", new=AsyncMock(return_value={"ai_title": "Test", "ai_description": "Desc", "ai_tags": ["shorts"]})),
            patch.object(scheduler, "upload_to_youtube", new=AsyncMock(side_effect=fake_upload)),
            patch.object(scheduler, "find_manual_uploaded_job", return_value=None),
            patch.object(scheduler, "build_learning_context", return_value=""),
        ):
            count = asyncio.run(scheduler.process_due_scheduled_uploads())

        # 5 daily + 2 extra ahead into day+2 = 7
        self.assertEqual(count, 7)

    def test_legacy_same_day_mode_when_schedule_for_tomorrow_disabled(self) -> None:
        scheduler.update_scheduler_config({
            "ig_autopilot_enabled": True,
            "ig_per_day": 5,
            "schedule_for_tomorrow": False,
            "preupload_extra_on_quota": False,
            "time_slots": ["23:55"],
        })
        self._add_lib_video("same1")
        self._add_lib_video("same2")
        added = scheduler.create_schedule_batch(item_ids=["same1", "same2"], per_day=1)
        today, tomorrow, _ = self._local_today_tomorrow()
        local_tz = datetime.now().astimezone().tzinfo or timezone.utc
        now_local = datetime.now(local_tz)
        if now_local.hour < 23 or (now_local.hour == 23 and now_local.minute < 40):
            self.assertEqual(added[0]["publish_at_local"], f"{today} 23:55")
            self.assertEqual(added[1]["publish_at_local"], f"{tomorrow} 23:55")


if __name__ == "__main__":
    unittest.main()
