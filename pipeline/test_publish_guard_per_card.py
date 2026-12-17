"""publish_guard 'override fix undone' is scoped per card (PR #1094 false positives)."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import publish_guard as g  # noqa: E402


def data_js(insights, deep=None):
    return ("// Auto-generated data file\n\nconst dashboardData = {\n  schemaVersion: 2,\n"
            "  generatedAt: \"2026-12-13T05:00:00\",\n  priceSnapshot: {\"QQQ\": {\"price\": 1}},\n"
            "  mainContent: " + json.dumps({"insights": insights}) + ",\n"
            "  deepDives: " + json.dumps(deep or {}) + ",\n"
            "  archive: {\"insights\": [], \"overton\": []}\n};\n")


TARGET = {"id": 601, "podcast_episode_id": 590, "title": "Town", "summary": "OpenAI shipped it."}


class TestPerCardOverrideGuard(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.site = self.root / "site"
        self.pipe = self.root / "pipeline"
        (self.site / "data").mkdir(parents=True)
        self.pipe.mkdir()
        (self.pipe / "summary_overrides.json").write_text(json.dumps({
            "summaries": [{"insight_id": 601, "podcast_episode_id": 590,
                           "replacements": [["open AI", "OpenAI"]]}],
        }))
        (self.pipe / "guest_overrides.json").write_text("{}")
        (self.site / "data" / "data.js").write_text(data_js([TARGET]))
        self.baseline = {"HEAD": {"data/data.js": (self.site / "data" / "data.js").read_text()}}

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_guard(self):
        return g.check_overrides(self.site, self.pipe, self.baseline)

    def test_raw_string_on_unrelated_new_card_does_not_block(self):
        new_card = {"id": 781, "podcast_episode_id": 771, "title": "New", "summary": "the open AI debate"}
        (self.site / "data" / "data.js").write_text(data_js([TARGET, new_card]))
        self.assertEqual(self.run_guard(), [])

    def test_raw_string_on_unrelated_new_deep_dive_does_not_block(self):
        deep = {"790": {"id": 780, "insight_id": 790, "podcast_episode_id": 780,
                       "episode_evidence": "anthropic and open AI"}}
        (self.site / "data" / "data.js").write_text(data_js([TARGET], deep))
        self.assertEqual(self.run_guard(), [])

    def test_undone_fix_on_target_card_still_blocks(self):
        undone = dict(TARGET, summary="open AI shipped it.")
        (self.site / "data" / "data.js").write_text(data_js([undone]))
        reasons = self.run_guard()
        self.assertTrue(any("summaries[601]" in r and "own card" in r for r in reasons), reasons)

    def test_undone_fix_in_target_deep_dive_still_blocks(self):
        base_deep = {"601": {"id": 590, "insight_id": 601, "podcast_episode_id": 590, "overview": "OpenAI"}}
        (self.site / "data" / "data.js").write_text(data_js([TARGET], base_deep))
        self.baseline = {"HEAD": {"data/data.js": (self.site / "data" / "data.js").read_text()}}
        bad_deep = {"601": dict(base_deep["601"], overview="open AI")}
        (self.site / "data" / "data.js").write_text(data_js([TARGET], bad_deep))
        reasons = self.run_guard()
        self.assertTrue(any("summaries[601]" in r for r in reasons), reasons)


if __name__ == "__main__":
    unittest.main()
