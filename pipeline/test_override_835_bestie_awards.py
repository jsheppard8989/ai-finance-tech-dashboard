"""Jan 2 2027: All-In 835 Bestie Awards + Scout FAIL follow-ups for 830/837.

name_replacements skips quotes, so scoped summaries[] rules must rewrite ASR
before publish_guard counts global 'Open AI'. match_all_anchors requires id AND
title AND podcast_name. Same ordering lesson as insight 803 (Dec 23).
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
TITLE_835 = "All-In's 2026 Bestie Awards and Reactions to the US bombing Cuba"
POD_835 = "All-In with Chamath, Jason, Sacks & Friedberg"
TITLE_830 = "Max Levchin on the PayPal Mafia, Building Affirm, and AI's Blind Spot - [Invest Like the Best, EP.507]"
POD_830 = "Invest Like the Best with Patrick O'Shaughnessy"
TITLE_837 = "MacroVoices #565 Vincent Deluard: French Debt Crisis--Existential Threat to the EU?"
POD_837 = "Macro Voices"
OTHER_RAW = "Open AI acquired users andthropic acquired budgets forever"

LEVCHIN_TRUNC = (
    "I think as these questions no one thought to ask or no one had yet run into, become "
    "scarcer, it will fall to humans, at least for some long period of time to regenerate "
    "the supply of like, oh, I think that I thought of like, what if AI doesn't generate"
)
LEVCHIN_FULL = (
    LEVCHIN_TRUNC
    + " a lot of what if it needs an answer to a thing while it's proving a theorem, "
    "it'll get that answer if it's possible."
)
MAX_BENCH = (
    "I think the frontier models today on max bench 70 to 75 and what does that mean "
    "like contextualize that what remains so I value it models interacting with them"
)


def _summary_835(**extra):
    rec = {
        "id": 835,
        "podcast_name": POD_835,
        "episode_title": TITLE_835,
        "summary": (
            "The episode opens with the hosts treating the Bestie Awards as repetitive, "
            "while also reacting to a U.S. strike on Cuba. "
            "Two hosts, one host, and one host frame the Cuba action as an uncertain "
            "opening salvo, with the episode\u2019s narration saying CBS News reported "
            "four warehouses at a Havana shipyard were hit by F-35s, no deaths were "
            "reported so far, and one person was injured. "
            "The discussion also notes Trump saying the site was building attack drones. "
            f"The extraction says Anthropic was described as huge. "
            f"Hosts note that {RAW} in the awards segment. "
            f"Sanjay Murotra and Abdul El-Sai(d) are named."
        ),
        "key_takeaways": [
            "David Sacks says the biggest surprise in business was Anthropic overtaking OpenAI, and the hosts frame the crossover as OpenAI acquiring users while Anthropic acquired budgets.",
            "The extraction says Anthropic had an $80 billion revenue run rate as of October 31 and $200 billion in cash, which the hosts treat as evidence of exceptional execution.",
            "filler",
            "Chamath Palihapitiya names Micron and Sanjay Murotra as the best CEO and biggest business winner, citing revenue moving from $13.6 billion to $63.6 billion and gross margins of 87%.",
            "x",
            "y",
            "One host says Abdul El-Sai(d) from Michigan could become a major progressive presidential contender by 2028, while the episode also claims California’s Prop 40 drove out about $540 billion in combined wealth.",
        ],
        "key_takeaway": f"Takeaway: {RAW}.",
        "notable_quotes": [
            {"speaker": "David Sacks", "quote": "The biggest surprise in business was anthropic overtaking open AI."},
            {
                "speaker": "one host",
                "quote": (
                    "They then seemed to lose a tempo to anthropic, which then got off "
                    "the door first. Got his IPO done. OpenAI's IPO has been postponed until next year."
                ),
            },
        ],
    }
    rec.update(extra)
    return rec


def _insight_835():
    return {
        "id": 845,
        "insight_id": 845,
        "podcast_episode_id": 835,
        "title": TITLE_835,
        "source_name": POD_835,
        "summary": _summary_835()["summary"],
        "key_takeaways": list(_summary_835()["key_takeaways"]),
        "notable_quotes": copy.deepcopy(_summary_835()["notable_quotes"]),
    }


def _deep_835():
    return {
        "insight_id": 845,
        "podcast_episode_id": 835,
        "insight_title": TITLE_835,
        "source_name": POD_835,
        "overview": f"Panel discusses how {RAW}.",
        "episode_evidence": (
            "David Sacks: The biggest surprise in business was anthropic overtaking open AI.\n"
            "one host: They then seemed to lose a tempo to anthropic, which then got off the door first. Got his IPO done. OpenAI's IPO has been postponed until next year.\n"
            "Chamath Palihapitiya: And the stock almost 10 acts. I mean, went from like 30 bucks to like 250 bucks or something."
        ),
        "key_takeaways": [f"Evidence takeaway: {RAW}."],
    }


def _other_insight():
    return {
        "id": 835,
        "podcast_episode_id": 825,
        "title": "Do AI Models Know When They’re Cheating? — Daniel Balsam, Goodfire CTO",
        "source_name": "Latent Space: The AI Engineer Podcast",
        "summary": OTHER_RAW,
        "notable_quotes": [{"speaker": "Daniel Balsam", "quote": OTHER_RAW}],
        "key_takeaways": [OTHER_RAW],
    }


def _levchin_bundle():
    q0 = (
        "we've been added for 15 years about $200 billion of loans issued we've never "
        "charged the penny of late fees we've never compounded a penny of interest it's "
        "all simple interest so the interest is pretty disclosed pre-computed"
    )
    summary = {
        "id": 830,
        "podcast_name": POD_830,
        "episode_title": TITLE_830,
        "summary": "Levchin on Affirm.",
        "key_takeaways": ["x"],
        "notable_quotes": [
            {"speaker": "Max Levchin", "quote": q0},
            {"speaker": "Max Levchin", "quote": LEVCHIN_TRUNC},
        ],
    }
    insight = {
        "id": 840,
        "podcast_episode_id": 830,
        "title": TITLE_830,
        "source_name": POD_830,
        "summary": "Levchin on Affirm.",
        "notable_quotes": copy.deepcopy(summary["notable_quotes"]),
    }
    deep = {
        "insight_id": 840,
        "podcast_episode_id": 830,
        "insight_title": TITLE_830,
        "source_name": POD_830,
        "episode_evidence": (
            f'Max Levchin: "{q0}"\n'
            f'Max Levchin: "late fees should exist and things like under disclosed fees"\n'
            f'Max Levchin: "{LEVCHIN_TRUNC}"\n'
            f'Max Levchin: "{MAX_BENCH}"\n'
            'Max Levchin: "at PayPal we had this thing"'
        ),
    }
    return summary, insight, deep


def _deluard_bundle():
    gave = "The AI capital spending boom was epic. It contributed for a few quarters roughly half of US GDP growth. It is now over."
    summary = {
        "id": 837,
        "podcast_name": POD_837,
        "episode_title": TITLE_837,
        "summary": "Deluard on France.",
        "notable_quotes": [
            {
                "speaker": "Vincent Deluard",
                "quote": "This time, we don't have either a Fed put or a fiscal put, which is something that we haven't seen in generation.",
            },
            {"speaker": "Louis-Vincent Gave", "quote": gave},
        ],
    }
    insight = {
        "id": 846,
        "podcast_episode_id": 837,
        "title": TITLE_837,
        "source_name": POD_837,
        "notable_quotes": copy.deepcopy(summary["notable_quotes"]),
    }
    deep = {
        "insight_id": 846,
        "podcast_episode_id": 837,
        "insight_title": TITLE_837,
        "source_name": POD_837,
        "episode_evidence": (
            'Vincent Deluard: "It\'s a trade I recommended initially in the summer was a short euro against the yen and the one."\n'
            f'Vincent Deluard: "This time, we don\'t have either a Fed put or a fiscal put, which is something that we haven\'t seen in generation."\n'
            f'Louis-Vincent Gave: "{gave}"'
        ),
    }
    return summary, insight, deep


def _data_js(main_insight, deep, archive_insight):
    return (
        "// Auto-generated data file\n\nconst dashboardData = {\n"
        "  schemaVersion: 2,\n"
        '  generatedAt: "2027-01-02T12:00:00",\n'
        '  priceSnapshot: {"QQQ": {"price": 1}},\n'
        f"  mainContent: {json.dumps({'insights': [main_insight]})},\n"
        f"  deepDives: {json.dumps({str(deep.get('insight_id')): deep})},\n"
        f"  archive: {json.dumps({'insights': [archive_insight]})}\n"
        "};\n"
    )


def test_rule_present_and_and_anchored():
    ov = json.loads((PIPE / "summary_overrides.json").read_text(encoding="utf-8"))
    rules = [
        r for r in ov["summaries"]
        if r.get("podcast_episode_id") == 835 and r.get("match_all_anchors")
    ]
    assert len(rules) == 1, rules
    rule = rules[0]
    assert rule.get("podcast_name") == POD_835
    assert rule.get("insight_id") == 845
    assert rule.get("episode_title") == "Bestie Awards"
    assert [RAW, FIXED] in rule["replacements"]
    assert [HALF, FIXED] in rule["replacements"]
    assert ["Sanjay Murotra", "Sanjay Mehrotra"] in rule["replacements"]
    assert ["Abdul El-Sai(d)", "Abdul El-Sayed"] in rule["replacements"]
    assert ["10 acts", "10x"] in rule["replacements"]
    cuba_needles = [pair for pair in rule["replacements"] if "Two hosts, one host" in pair[0]]
    assert cuba_needles and all(pair[1] == "" for pair in cuba_needles)
    assert all("The hosts treat the Cuba action" not in pair[1] for pair in rule["replacements"])


def test_legacy_insight_id_420_does_not_touch_record_id_431():
    """Deep dive rows use their own id (420) for insight 431; legacy must not match id==insight_id."""
    # Shape matches Mac DB: deep_dive_content.id=420, insight_id=431, pe=416.
    deep_431 = {
        "id": 420,
        "insight_id": 431,
        "podcast_episode_id": 416,
        "insight_title": "Unrelated AAPL episode",
        "source_name": "Some Other Show",
        "overview": "AAPL analysis should survive.",
        "ticker_analysis": {
            "AAPL": {"role_in_thesis": "Primary", "analysis": "Keep me"},
            "MSFT": {"role_in_thesis": "Secondary", "analysis": "Also keep"},
        },
        "tickers_mentioned": ["AAPL", "MSFT"],
        "key_tickers": ["AAPL", "MSFT"],
    }
    before = copy.deepcopy(deep_431)
    export_data._apply_summary_overrides({"deepDives": {"431": deep_431}})
    assert deep_431 == before
    assert "AAPL" in deep_431["ticker_analysis"]
    assert "AAPL" in deep_431["tickers_mentioned"]
    # Direct matcher: legacy episode-id helper must not treat own id as insight_id.
    rule_420 = {
        "insight_id": 420,
        "podcast_episode_id": 405,
        "drop_tickers": ["AAPL"],
    }
    assert export_data._rule_matches_episode_id(deep_431, rule_420) is False


def test_match_all_anchors_podcast_name_exact_not_substring():
    """Substring podcast_name must fail match_all_anchors (exact after whitespace/quote norm)."""
    base = {
        "id": 835,
        "podcast_episode_id": 835,
        "podcast_name": "All-In with Chamath, Jason, Sacks & Friedberg Extra",
        "episode_title": TITLE_835,
        "title": TITLE_835,
        "source_name": "All-In with Chamath, Jason, Sacks & Friedberg Extra",
        "summary": RAW,
        "notable_quotes": [{"speaker": "x", "quote": RAW}],
    }
    export_data._apply_summary_overrides([base])
    assert "Anthropic acquired budgets" not in json.dumps(base)

    # Exact (with curly quotes / whitespace) still matches.
    ok = {
        "id": 835,
        "podcast_episode_id": 835,
        "podcast_name": "  All-In with Chamath, Jason, Sacks & Friedberg  ",
        "episode_title": TITLE_835,
        "title": TITLE_835,
        "source_name": "  All-In with Chamath, Jason, Sacks & Friedberg  ",
        "summary": RAW,
        "notable_quotes": [{"speaker": "x", "quote": RAW}],
    }
    export_data._apply_summary_overrides([ok])
    assert FIXED in ok["summary"]


def test_835_episode_id_not_satisfied_by_insight_id_845_or_latent_space_835():
    """Episode-id check is pe/summary-id only — never insight id 845 or Latent Space id 835."""
    # Latent Space insight whose own id is 835 (real collision with All-In episode id).
    latent = _other_insight()
    export_data._apply_summary_overrides([latent])
    assert latent["notable_quotes"][0]["quote"] == OTHER_RAW
    assert "Anthropic acquired budgets" not in json.dumps(latent)

    # Record that is insight 845 but not episode 835.
    only_insight = {
        "id": 845,
        "insight_id": 845,
        "podcast_episode_id": 999,
        "title": TITLE_835,
        "source_name": POD_835,
        "summary": RAW,
        "notable_quotes": [{"speaker": "x", "quote": RAW}],
    }
    export_data._apply_summary_overrides([only_insight])
    assert "Anthropic acquired budgets" not in json.dumps(only_insight)

    rule = {
        "insight_id": 845,
        "podcast_episode_id": 835,
        "episode_title": "Bestie Awards",
        "podcast_name": POD_835,
        "match_all_anchors": True,
    }
    assert export_data._match_all_anchors(latent, rule, title=latent["title"]) is False
    assert export_data._match_all_anchors(only_insight, rule, title=TITLE_835) is False


def test_match_all_anchors_requires_id_and_title_and_podcast():
    """Wrong title alone / wrong podcast_name / wrong id must not apply the 835 rule."""
    base = {
        "id": 835,
        "podcast_episode_id": 835,
        "podcast_name": POD_835,
        "episode_title": TITLE_835,
        "title": TITLE_835,
        "source_name": POD_835,
        "summary": RAW,
        "notable_quotes": [{"speaker": "x", "quote": RAW}],
    }
    # Happy path
    ok = copy.deepcopy(base)
    export_data._apply_summary_overrides([ok])
    assert FIXED in ok["summary"]

    # Wrong title, correct id+podcast — must NOT apply
    bad_title = copy.deepcopy(base)
    bad_title["episode_title"] = "Unrelated title"
    bad_title["title"] = "Unrelated title"
    export_data._apply_summary_overrides([bad_title])
    assert bad_title["summary"] == RAW or FIXED not in bad_title["notable_quotes"][0]["quote"]
    # name_replacements may still touch non-quote summary Open AI→OpenAI; phrase rewrite must not.
    assert "Anthropic acquired budgets" not in json.dumps(bad_title)

    # Wrong podcast_name, correct id+title — must NOT apply
    bad_pod = copy.deepcopy(base)
    bad_pod["podcast_name"] = "Some Other Show"
    bad_pod["source_name"] = "Some Other Show"
    export_data._apply_summary_overrides([bad_pod])
    assert "Anthropic acquired budgets" not in json.dumps(bad_pod)

    # Wrong id, correct title+podcast — must NOT apply
    bad_id = copy.deepcopy(base)
    bad_id["id"] = 9999
    bad_id["podcast_episode_id"] = 9999
    del bad_id["id"]
    bad_id["id"] = 9999
    export_data._apply_summary_overrides([bad_id])
    assert "Anthropic acquired budgets" not in json.dumps(bad_id)


def test_835_surfaces_fixed_other_episode_untouched():
    summary = _summary_835()
    insight = _insight_835()
    deep = _deep_835()
    other = _other_insight()
    payload = {
        "podcast_summaries": [summary],
        "archive": {"insights": [insight, other]},
        "mainContent": {"insights": [insight]},
        "deepDives": {"845": deep},
        "homeContent": {"insights": [insight]},
    }
    export_data._apply_summary_overrides(payload)

    fixed_blob = json.dumps([summary, insight, deep, payload["homeContent"]])
    for bad in (
        RAW,
        "Open AI",
        "andthropic",
        "Sanjay Murotra",
        "Abdul El-Sai(d)",
        "The extraction says",
        "Two hosts, one host, and one host",
        "The hosts treat the Cuba action",
        "narration saying",
        "narration says",
        "lose a tempo",
        "off the door",
        "10 acts",
        "anthropic overtaking open AI",
    ):
        assert bad not in fixed_blob, bad

    assert FIXED in summary["summary"]
    assert "Sanjay Mehrotra" in summary["summary"]
    assert "Abdul El-Sayed" in summary["key_takeaways"][6]
    assert not summary["key_takeaways"][1].startswith("The extraction")
    assert summary["notable_quotes"][0]["speaker"] == "Chamath Palihapitiya"
    assert "Anthropic overtaking OpenAI" in summary["notable_quotes"][0]["quote"]
    assert "lose the tempo to Anthropic" in summary["notable_quotes"][1]["quote"]
    assert "out the door first, got this IPO done" in summary["notable_quotes"][1]["quote"]
    assert "Chamath Palihapitiya says the biggest surprise" in summary["key_takeaways"][0]
    assert "10x" in deep["episode_evidence"]
    assert "Chamath Palihapitiya: The biggest surprise" in deep["episode_evidence"]
    assert "reacting to a U.S. strike on Cuba." in insight["summary"]
    assert "The discussion also notes Trump" in insight["summary"]
    assert "CBS News reported" not in insight["summary"]

    assert other["notable_quotes"][0]["quote"] == OTHER_RAW
    assert FIXED not in other["summary"]
    assert "andthropic" in other["notable_quotes"][0]["quote"]


def test_post_normalizer_form_also_fixed_on_non_quote_fields():
    rec = {
        "id": 835,
        "podcast_name": POD_835,
        "episode_title": TITLE_835,
        "summary": HALF,
        "key_takeaways": [HALF],
        "notable_quotes": [{"speaker": "one host", "quote": HALF}],
    }
    export_data._apply_summary_overrides([rec])
    assert "andthropic" not in json.dumps(rec)
    assert FIXED in rec["summary"]


def test_830_levchin_audio_fixes_and_drop_max_bench():
    summary, insight, deep = _levchin_bundle()
    export_data._apply_summary_overrides([summary, insight, deep])
    blob = json.dumps([summary, insight, deep])
    assert "added for 15 years" not in blob
    assert "at it for 15 years" in blob
    assert "charged the penny" not in blob
    assert "charged a penny" in blob
    assert "late fees should exist" not in blob.replace("late fees shouldn't exist", "")
    assert "late fees shouldn't exist" in deep["episode_evidence"]
    # Truncated AI quote dropped (completion would be non-idempotent under substring replace).
    assert all("what if AI doesn't generate" not in (q.get("quote") or "")
               for q in summary["notable_quotes"])
    assert "what if AI doesn't generate" not in deep["episode_evidence"]
    assert "max bench" not in deep["episode_evidence"]
    assert "at PayPal we had this thing" in deep["episode_evidence"]
    once = copy.deepcopy([summary, insight, deep])
    export_data._apply_summary_overrides([summary, insight, deep])
    assert [summary, insight, deep] == once


def test_837_deluard_won_generation_gave_sentence():
    summary, insight, deep = _deluard_bundle()
    export_data._apply_summary_overrides([summary, insight, deep])
    blob = json.dumps([summary, insight, deep])
    assert "yen and the one" not in blob
    assert "yen and the won" in blob
    assert "seen in generation." not in blob
    assert "seen in a generation." in blob
    assert "It contributed a lot of the growth in profits." in blob
    assert "It contributed a lot of profits." not in blob
    assert summary["notable_quotes"][1]["quote"].count("It contributed") == 2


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
            _insight_835(),
            summary="clean",
            key_takeaways=["clean"],
            notable_quotes=[{"speaker": "one host", "quote": "clean"}],
        )
        clean_deep = dict(
            _deep_835(),
            overview="clean",
            episode_evidence="clean",
            key_takeaways=["clean"],
        )
        clean_summary = dict(
            _summary_835(),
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
        self._write_export(_insight_835(), _deep_835(), _summary_835())
        reasons = g.check_overrides(self.site, PIPE, self.baseline)
        self.assertTrue(
            any("name_replacements" in r and "Open AI" in r for r in reasons),
            reasons,
        )

    def test_overrides_then_publish_guard_passes(self):
        insight = _insight_835()
        deep = _deep_835()
        summary = _summary_835()
        export_data._apply_summary_overrides([summary, insight, deep])
        self._write_export(insight, deep, summary)
        for name in ("data.js", "home_data.js", "archive.json", "podcast_summaries.json"):
            text = (self.site / "data" / name).read_text(encoding="utf-8")
            self.assertNotIn("Open AI", text, name)
            self.assertNotIn("andthropic", text, name)
            self.assertIn(FIXED, text, name)
        reasons = g.check_overrides(self.site, PIPE, self.baseline)
        self.assertEqual(reasons, [])


if __name__ == "__main__":
    unittest.main()
