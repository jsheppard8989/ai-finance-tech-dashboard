"""Jan 2 2027: All-In ep 835 Bestie Awards quote ASR 'Open AI' / 'andthropic'.

name_replacements skips quotes, so a scoped summaries[] rule must rewrite the
phrase before publish_guard counts the global 'Open AI'→'OpenAI' pair. Same
ordering lesson as insight 803 (Dec 23): needle the raw pre-normalizer text.
"""
from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import export_data
import publish_guard as g

ROOT = Path(__file__).resolve().parent.parent
PIPE = ROOT / "pipeline"
RAW = "Open AI acquired users andthropic acquired budgets"
FIXED = "OpenAI acquired users, Anthropic acquired budgets"
HALF = "OpenAI acquired users andthropic acquired budgets"
TITLE = "All-In's 2026 Bestie Awards and Reactions to the US bombing Cuba"
PODCAST = "All-In with Chamath, Jason, Sacks & Friedberg"
OTHER_RAW = "Open AI acquired users andthropic acquired budgets forever"


def _summary_ep(raw=RAW):
    return {
        "id": 835,
        "podcast_name": PODCAST,
        "episode_title": TITLE,
        "summary": f"Hosts note that {raw} in the awards segment.",
        "key_takeaways": [f"Takeaway: {raw}."],
        "key_takeaway": f"Takeaway: {raw}.",
        "notable_quotes": [{"speaker": "one host", "quote": f"{raw}, the curves crossed"}],
    }


def _insight(raw=RAW):
    return {
        "id": 848,
        "podcast_episode_id": 835,
        "title": TITLE,
        "summary": f"Hosts note that {raw} in the awards segment.",
        "key_takeaways": [f"Takeaway: {raw}."],
        "notable_quotes": [{"speaker": "one host", "quote": f"{raw}, the curves crossed"}],
    }


def _deep_dive(raw=RAW):
    return {
        "insight_id": 848,
        "podcast_episode_id": 835,
        "episode_title": TITLE,
        "insight_title": TITLE,
        "overview": f"Panel discusses how {raw}.",
        "episode_evidence": f"one host: {raw}, the curves crossed",
        "key_takeaways": [f"Evidence takeaway: {raw}."],
    }


def _other_insight():
    return {
        "id": 835,
        "podcast_episode_id": 825,
        "title": "Do AI Models Know When They’re Cheating? — Daniel Balsam, Goodfire CTO",
        "summary": OTHER_RAW,
        "notable_quotes": [{"speaker": "Daniel Balsam", "quote": OTHER_RAW}],
        "key_takeaways": [OTHER_RAW],
    }


def _data_js(main_insight, deep, archive_insight):
    return (
        "// Auto-generated data file\n\nconst dashboardData = {\n"
        "  schemaVersion: 2,\n"
        '  generatedAt: "2027-01-02T12:00:00",\n'
        '  priceSnapshot: {"QQQ": {"price": 1}},\n'
        f"  mainContent: {json.dumps({'insights': [main_insight]})},\n"
        f"  deepDives: {json.dumps({'848': deep})},\n"
        f"  archive: {json.dumps({'insights': [archive_insight]})}\n"
        "};\n"
    )


def test_rule_present_and_anchored():
    ov = json.loads((PIPE / "summary_overrides.json").read_text(encoding="utf-8"))
    rules = [
        r for r in ov["summaries"]
        if r.get("podcast_episode_id") == 835 and "Bestie Awards" in (r.get("episode_title") or "")
    ]
    assert len(rules) == 1, rules
    rule = rules[0]
    assert rule.get("podcast_name") == PODCAST
    assert [RAW, FIXED] in rule["replacements"]
    # Post-normalizer twin (803-style) for non-quote surfaces.
    assert [HALF, FIXED] in rule["replacements"]


def test_835_surfaces_fixed_other_episode_untouched():
    summary = _summary_ep()
    insight = _insight()
    deep = _deep_dive()
    other = _other_insight()
    payload = {
        "podcast_summaries": [summary],
        "archive": {"insights": [insight, other]},
        "mainContent": {"insights": [insight]},
        "deepDives": {"848": deep},
        "homeContent": {"insights": [insight]},
    }
    export_data._apply_summary_overrides(payload)

    surfaces = [
        summary["summary"],
        summary["key_takeaway"],
        summary["key_takeaways"][0],
        summary["notable_quotes"][0]["quote"],
        insight["summary"],
        insight["key_takeaways"][0],
        insight["notable_quotes"][0]["quote"],
        deep["overview"],
        deep["episode_evidence"],
        deep["key_takeaways"][0],
        payload["homeContent"]["insights"][0]["notable_quotes"][0]["quote"],
    ]
    for text in surfaces:
        assert RAW not in text, text
        assert "Open AI" not in text, text
        assert "andthropic" not in text, text
        assert FIXED in text, text

    # Latent Space insight 835 (different podcast_episode_id): the Bestie-scoped
    # phrase rewrite must not fire. Quotes stay quote-protected ("Open AI" remains);
    # non-quote fields may still get the global name_replacements Open AI→OpenAI.
    assert other["notable_quotes"][0]["quote"] == OTHER_RAW
    assert FIXED not in other["summary"]
    assert FIXED not in other["key_takeaways"][0]
    assert FIXED not in other["notable_quotes"][0]["quote"]
    assert "andthropic" in other["summary"]
    assert "andthropic" in other["notable_quotes"][0]["quote"]


def test_post_normalizer_form_also_fixed_on_non_quote_fields():
    """803 lesson: if Open AI was already normalized outside quotes, still fix andthropic."""
    rec = {
        "id": 835,
        "podcast_name": PODCAST,
        "episode_title": TITLE,
        "summary": HALF,
        "key_takeaways": [HALF],
        "notable_quotes": [{"speaker": "one host", "quote": HALF}],
    }
    export_data._apply_summary_overrides([rec])
    blob = json.dumps(rec)
    assert "andthropic" not in blob
    assert FIXED in rec["summary"]
    assert FIXED in rec["key_takeaways"][0]
    assert FIXED in rec["notable_quotes"][0]["quote"]


class TestPublishGuard835(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.site = self.root / "site"
        (self.site / "data").mkdir(parents=True)
        (self.site / "trap-map.html").write_text(
            '<html><body><details class="ev" id="tsla"></details></body></html>',
            encoding="utf-8",
        )
        clean_insight = dict(
            _insight(),
            summary="clean",
            key_takeaways=["clean"],
            notable_quotes=[{"speaker": "one host", "quote": "clean"}],
        )
        clean_deep = dict(
            _deep_dive(),
            overview="clean",
            episode_evidence="clean",
            key_takeaways=["clean"],
        )
        clean_summary = dict(
            _summary_ep(),
            summary="clean",
            key_takeaway="clean",
            key_takeaways=["clean"],
            notable_quotes=[{"speaker": "one host", "quote": "clean"}],
        )
        (self.site / "data" / "data.js").write_text(
            _data_js(clean_insight, clean_deep, clean_insight), encoding="utf-8"
        )
        (self.site / "data" / "home_data.js").write_text(
            _data_js(clean_insight, clean_deep, clean_insight), encoding="utf-8"
        )
        (self.site / "data" / "archive.json").write_text(
            json.dumps({"insights": [clean_insight]}), encoding="utf-8"
        )
        (self.site / "data" / "podcast_summaries.json").write_text(
            json.dumps([clean_summary]), encoding="utf-8"
        )
        self.baseline = {
            "HEAD": {
                f"data/{p.name}": p.read_text(encoding="utf-8")
                for p in (self.site / "data").iterdir()
            }
        }

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _write_export(self, insight, deep, summary):
        (self.site / "data" / "data.js").write_text(
            _data_js(insight, deep, insight), encoding="utf-8"
        )
        (self.site / "data" / "home_data.js").write_text(
            _data_js(insight, deep, insight), encoding="utf-8"
        )
        (self.site / "data" / "archive.json").write_text(
            json.dumps({"insights": [insight]}), encoding="utf-8"
        )
        (self.site / "data" / "podcast_summaries.json").write_text(
            json.dumps([summary]), encoding="utf-8"
        )

    def test_raw_835_blocks_name_replacements_open_ai(self):
        self._write_export(_insight(), _deep_dive(), _summary_ep())
        reasons = g.check_overrides(self.site, PIPE, self.baseline)
        self.assertTrue(
            any("name_replacements" in r and "Open AI" in r for r in reasons),
            reasons,
        )
        joined = " | ".join(reasons)
        for rel in ("data.js", "home_data.js", "archive.json", "podcast_summaries.json"):
            self.assertIn(rel, joined, reasons)

    def test_overrides_then_publish_guard_passes(self):
        insight = _insight()
        deep = _deep_dive()
        summary = _summary_ep()
        # Same in-memory override pass export uses for every surface, including
        # the payloads that land in data.js / home_data.js.
        export_data._apply_summary_overrides([summary, insight, deep])
        self._write_export(insight, deep, summary)

        for name in ("data.js", "home_data.js", "archive.json", "podcast_summaries.json"):
            text = (self.site / "data" / name).read_text(encoding="utf-8")
            self.assertNotIn("Open AI", text, name)
            self.assertNotIn("andthropic", text, name)
            self.assertIn(FIXED, text, name)

        reasons = g.check_overrides(self.site, PIPE, self.baseline)
        self.assertEqual(reasons, [])

    def test_idempotent_on_already_fixed_text(self):
        insight = _insight()
        deep = _deep_dive()
        summary = _summary_ep()
        export_data._apply_summary_overrides([summary, insight, deep])
        once = copy.deepcopy([summary, insight, deep])
        export_data._apply_summary_overrides([summary, insight, deep])
        self.assertEqual([summary, insight, deep], once)


if __name__ == "__main__":
    unittest.main()
