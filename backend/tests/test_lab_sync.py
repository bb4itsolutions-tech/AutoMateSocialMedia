"""Automated zero-quota tests for YouTube Lab video length, scene keyframes, script word budget, and voice sync."""

from __future__ import annotations

import asyncio
import glob
import json
import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.lab_studio import (
    _extract_scene_keyframes,
    _tighten_long_pauses,
    generate_lab_voice,
    generate_script_from_video,
)
from app.services.narrator import detect_video_scenes, probe_video_info


def _make_wav_with_gap(path: Path, seg1_sec: float = 4.0, gap_sec: float = 2.0, seg2_sec: float = 5.0, sr: int = 24000) -> None:
    """Create a synthetic 24kHz mono WAV with two voiced segments separated by a 2.0s silent gap."""
    t1 = np.linspace(0, seg1_sec, int(seg1_sec * sr), endpoint=False, dtype=np.float32)
    t2 = np.linspace(0, seg2_sec, int(seg2_sec * sr), endpoint=False, dtype=np.float32)
    s1 = (np.sin(2 * np.pi * 220 * t1) * 7000).astype(np.int16)
    gap = np.zeros(int(gap_sec * sr), dtype=np.int16)
    s2 = (np.sin(2 * np.pi * 260 * t2) * 7000).astype(np.int16)
    pcm = np.concatenate([s1, gap, s2])
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestLabVideoScriptVoiceSync(unittest.TestCase):
    def _sample_video(self) -> Path:
        vids = sorted(glob.glob(str(BACKEND_DIR / "data" / "lab_previews" / "src_*.mp4")))
        self.assertTrue(vids, "No sample src_*.mp4 found in backend/data/lab_previews/")
        return Path(vids[-1])

    def test_video_length_scenes_and_keyframes(self) -> None:
        video = self._sample_video()
        info = probe_video_info(str(video))
        self.assertGreater(info["duration"], 5.0)
        scenes = detect_video_scenes(str(video), info["duration"], min_scene_sec=3.5, max_scenes=12)
        self.assertGreaterEqual(len(scenes), 2)
        self.assertEqual(scenes[0]["start_sec"], 0.0)
        self.assertAlmostEqual(scenes[-1]["end_sec"], round(info["duration"], 2), delta=0.5)

        kfs = _extract_scene_keyframes(video, scenes[:4])
        self.assertEqual(len(kfs), min(4, len(scenes)))
        for _sc, jpg in kfs:
            self.assertTrue(jpg.startswith(b"\xff\xd8"), "Expected valid JPEG keyframe bytes")

    def test_tighten_long_pauses_caps_gap_under_half_sec(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src_wav = Path(td) / "with_gap.wav"
            out_wav = Path(td) / "tight.wav"
            _make_wav_with_gap(src_wav, seg1_sec=4.0, gap_sec=2.0, seg2_sec=5.0)
            ok, max_gap = _tighten_long_pauses(src_wav, out_wav, max_pause_sec=0.45, keep_breath_sec=0.22)
            self.assertTrue(ok)
            self.assertLessEqual(max_gap, 0.45)

    def test_script_word_budget_rebalance_zero_quota(self) -> None:
        video = self._sample_video()
        info = probe_video_info(str(video))
        dur = float(info["duration"])
        expected_words = round(dur * 2.15)

        # Mock Gemini: 1st call returns short 50% script, 2nd call (rebalance) returns full ~100% script
        call_idx = {"n": 0}

        class _FakeModels:
            def generate_content(self, model, contents, config=None):
                import re as _re
                call_idx["n"] += 1
                prompt_txt = "\n".join(c for c in contents if isinstance(c, str)) if isinstance(contents, list) else str(contents)
                spans = _re.findall(r"Chapter\s+(\d+)\s+\((\d+\.\d+)s\s*->\s*(\d+\.\d+)s", prompt_txt)
                if call_idx["n"] == 1:
                    beats = [
                        {
                            "beat": int(b_id),
                            "start_sec": float(s_t),
                            "end_sec": float(e_t),
                            "characters": "Young woman",
                            "emotion": "warm_cozy",
                            "visual_summary": "Scene action",
                            "narration": "ఇది చాలా బాగుంది కదా ఫ్రెండ్స్ చూద్దాం.",
                        }
                        for b_id, s_t, e_t in spans
                    ]
                    payload = {"story_overview": {"theme": "Test"}, "hook": beats[0]["narration"], "beats": beats}
                else:
                    beats = []
                    for b_id, s_t, e_t in spans:
                        s_dur = max(3.0, float(e_t) - float(s_t))
                        n_w = max(5, round(s_dur * 2.10))
                        words = ["ఈ", "రోజు", "వాతావరణం", "చాలా", "హాయిగా", "ఉంది", "మరి"] * ((n_w // 7) + 2)
                        beats.append({
                            "beat": int(b_id),
                            "start_sec": float(s_t),
                            "end_sec": float(e_t),
                            "characters": "Young woman",
                            "emotion": "warm_cozy",
                            "visual_summary": "Scene action",
                            "narration": " ".join(words[:n_w]),
                        })
                    payload = {"beats": beats}
                return SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                self.models = _FakeModels()
                self.files = SimpleNamespace(delete=lambda **kw: None)

        with (
            patch("app.services.gemini_pool.get_gemini_keys", return_value=["fake-key"]),
            patch("app.services.gemini_pool.is_model_exhausted_today", return_value=False),
            patch("app.services.gemini_pool.record_gemini_usage"),
            patch("app.services.lab_studio.genai.Client", _FakeClient),
        ):
            res = asyncio.run(
                generate_script_from_video(str(video), language="telugu", duration_sec=int(dur), use_keyframes=True)
            )

        self.assertGreaterEqual(res["word_count"], int(expected_words * 0.85))
        self.assertAlmostEqual(res["video_duration_sec"], dur, delta=0.5)

    def test_voice_sync_and_duration_zero_quota(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_tts_wav = Path(td) / "tts.wav"
            _make_wav_with_gap(fake_tts_wav, seg1_sec=4.0, gap_sec=2.0, seg2_sec=5.0)
            pcm_bytes = fake_tts_wav.read_bytes()[44:]  # strip 44-byte WAV header

            class _FakeModels:
                def generate_content(self, model, contents, config=None):
                    part = SimpleNamespace(inline_data=SimpleNamespace(data=pcm_bytes))
                    cand = SimpleNamespace(content=SimpleNamespace(parts=[part]))
                    return SimpleNamespace(candidates=[cand])

            class _FakeClient:
                def __init__(self, *args, **kwargs):
                    self.models = _FakeModels()

            beats = [
                {"beat": 1, "start_sec": 0.0, "end_sec": 4.2, "emotion": "warm_cozy", "narration": "హాయ్ ఫ్రెండ్స్ ఈ రోజు చాలా బాగుంది."},
                {"beat": 2, "start_sec": 4.2, "end_sec": 9.5, "emotion": "cute_excited", "narration": "మరిన్ని విశేషాలు ఇప్పుడు చూసేద్దాం రండి."},
            ]
            with (
                patch("app.services.gemini_pool.get_gemini_keys", return_value=["fake-key"]),
                patch("app.services.gemini_pool.is_model_exhausted_today", return_value=False),
                patch("app.services.gemini_pool.record_gemini_usage"),
                patch("app.services.lab_studio.genai.Client", _FakeClient),
            ):
                res = asyncio.run(
                    generate_lab_voice(
                        text="\n\n".join(b["narration"] for b in beats),
                        voice="gemini:Leda",
                        rate=5,
                        pitch=2,
                        volume_db=3.0,
                        cuteness=20,
                        allow_edge_fallback=False,
                        language="telugu",
                        target_duration_sec=9.5,
                        auto_fit_to_video=True,
                        beats=beats,
                        use_whisper_sync=False,
                    )
                )

            out_p = Path(res["audio_path"])
            try:
                self.assertLessEqual(res["max_gap_sec"], 0.45)
                self.assertGreaterEqual(res["audio_duration_sec"], 7.5)
                self.assertLessEqual(res["audio_duration_sec"], 10.5)
                self.assertTrue(res["aligned_to_scenes"])
            finally:
                out_p.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
