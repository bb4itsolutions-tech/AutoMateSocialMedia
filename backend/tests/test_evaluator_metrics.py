import unittest

from app.services.evaluator.metrics import score_timeline


class TestEvaluatorMetrics(unittest.TestCase):
    def _good_timeline(self) -> dict:
        return {
            "language": "telugu",
            "caption_script": "native",
            "video_duration_sec": 10.0,
            "lines": [
                {
                    "beat": 1,
                    "scene_start": 0.0,
                    "scene_end": 5.0,
                    "voice_start": 0.2,
                    "voice_end": 4.5,
                    "speed_ratio": 1.0,
                    "text": "హాయ్! గుడ్ మార్నింగ్! బయట వర్షం.",
                },
                {
                    "beat": 2,
                    "scene_start": 5.0,
                    "scene_end": 10.0,
                    "voice_start": 5.1,
                    "voice_end": 9.4,
                    "speed_ratio": 1.04,
                    "text": "సరే సరే, coffee తాగుదాం పదండి!",
                },
            ],
        }

    def test_passing_timeline(self) -> None:
        res = score_timeline(self._good_timeline())
        self.assertTrue(res["passed"])
        self.assertEqual(res["passed_checks"], 7)
        self.assertEqual(res["failures"], [])

    def test_catches_start_drift_and_overrun(self) -> None:
        tl = self._good_timeline()
        tl["lines"][0]["voice_start"] = 0.9
        tl["lines"][0]["voice_end"] = 5.6
        res = score_timeline(tl)
        self.assertFalse(res["passed"])
        checks = {f["check"] for f in res["failures"]}
        self.assertIn("start_drift", checks)
        self.assertIn("overrun", checks)

    def test_catches_silence_speed_coverage_and_cutoff(self) -> None:
        tl = self._good_timeline()
        tl["lines"][0]["voice_end"] = 2.0
        tl["lines"][1]["voice_start"] = 4.2
        tl["lines"][1]["voice_end"] = 10.5
        tl["lines"][1]["speed_ratio"] = 1.18
        res = score_timeline(tl)
        self.assertFalse(res["passed"])
        checks = {f["check"] for f in res["failures"]}
        self.assertIn("silence", checks)
        self.assertIn("speed_ratio", checks)
        self.assertIn("cut_off_ending", checks)

    def test_catches_unexpected_script_words_but_allows_english_loanwords(self) -> None:
        tl = self._good_timeline()
        tl["lines"][1]["text"] = "ఇప్పుడు randomword మాట్లాడదాం"
        res = score_timeline(tl)
        self.assertFalse(res["passed"])
        self.assertEqual(res["failures"][0]["check"], "script_purity")
        self.assertEqual(res["failures"][0]["beat"], 2)

    def test_judge_json_parser_handles_fences(self) -> None:
        from app.services.evaluator.judge import _parse_judge_json

        raw = '```json\n{"beats": [{"beat": 1, "matches_screen": 5, "natural_telugu": 4, "problem": "", "suggestion": ""}], "summary": "Good"}\n```'
        parsed = _parse_judge_json(raw)
        self.assertEqual(parsed["beats"][0]["matches_screen"], 5)
        self.assertEqual(parsed["summary"], "Good")


if __name__ == "__main__":
    unittest.main()
