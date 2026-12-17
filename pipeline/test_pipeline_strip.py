"""How this site is built: pipeline strip on index.html (Jared approved Dec 16, 2026, 7:16 PM CT)."""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

import pytest

PIPELINE = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE))
REPO = PIPELINE.parent
SITE = REPO / "site"
INDEX = SITE / "index.html"
STRIP = SITE / "data" / "pipeline_strip.json"

EXPECTED = [
    ("find", "Find", "Ditka89", "av_ditka.webp"),
    ("summarize", "Summarize", "Ditka89", "av_ditka.webp"),
    ("score", "Score", "Red Team", "av_redteam.webp"),
    ("edit", "Edit", "G(ai)ndolf", "av_gandolf.webp"),
    ("check", "Check", "Red Team", "av_redteam.webp"),
    ("publish", "Publish", "Tony B", "av_tony.webp"),
]


class _Steps(HTMLParser):
    def __init__(self):
        super().__init__()
        self.steps = []
        self._cur = None
        self._field = None
        self.in_section = False
        self.section_imgs = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "section" and a.get("id") == "how-built":
            self.in_section = True
            self.depth = 1
            return
        if self.in_section and tag == "section":
            self.depth += 1
        if not self.in_section:
            return
        if tag == "div" and "step" in (a.get("class") or "").split():
            self._cur = {"stage": a.get("data-stage"), "img": None, "alt": None, "verb": "", "who": "", "num": ""}
            self.steps.append(self._cur)
        if tag == "img":
            self.section_imgs.append(a.get("src", ""))
            if self._cur is not None:
                self._cur["img"] = a.get("src", "")
                self._cur["alt"] = a.get("alt", "")
        if tag == "div" and self._cur is not None and "step" not in (a.get("class") or "").split() and                 not set((a.get("class") or "").split()) & {"verb", "who", "num", "lbl", "step-asof", "n"}:
            self._cur = None  # left the step (e.g. the Wendy sign-off)
        if tag == "div" and self._cur is not None:
            cls = (a.get("class") or "").split()
            for f in ("verb", "who", "num"):
                if f in cls:
                    self._field = f

    def handle_endtag(self, tag):
        if tag == "div":
            self._field = None
        if self.in_section and tag == "section":
            self.depth -= 1
            if self.depth == 0:
                self.in_section = False

    def handle_data(self, data):
        if self._cur is not None and self._field:
            self._cur[self._field] += data.strip()


def _parse():
    p = _Steps()
    p.feed(INDEX.read_text(encoding="utf-8"))
    return p


def test_six_stages_in_approved_order_with_roles():
    steps = _parse().steps
    assert len(steps) == 6
    for step, (stage, verb, who, avatar) in zip(steps, EXPECTED):
        assert step["stage"] == stage
        assert step["verb"] == verb
        assert step["who"].startswith(who), (stage, step["who"])
        assert step["img"].endswith(avatar), (stage, step["img"])
        assert (SITE / step["img"].lstrip("./")).exists(), step["img"]


def test_tony_avatar_only_on_publish():
    p = _parse()
    tony_steps = [s["stage"] for s in p.steps if "av_tony" in (s["img"] or "")]
    assert tony_steps == ["publish"]
    assert sum("av_tony" in src for src in p.section_imgs) == 1
    summarize = next(s for s in p.steps if s["stage"] == "summarize")
    assert "Tony" not in summarize["who"] and "Tony" not in (summarize["alt"] or "")
    assert "automated pipeline" in summarize["who"]


def test_strip_sits_after_about_and_nav_keeps_long_and_short():
    html = INDEX.read_text(encoding="utf-8")
    assert html.index('id="about"') < html.index('id="how-built"')
    assert "Long &amp; Short" in html
    assert "How this site is built" in html


def test_live_counts_and_as_of_dates_present():
    data = json.loads(STRIP.read_text(encoding="utf-8"))
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["as_of_date"])
    assert data["generated_at"]
    steps = {s["stage"]: s for s in _parse().steps}
    keys = {"find": "feeds", "summarize": "summaries_week", "score": "scored_week",
            "edit": "summaries_library", "publish": "publishes_week"}
    for stage, key in keys.items():
        c = data["counts"][key]
        assert isinstance(c["value"], int) and c["value"] > 0, key
        assert c["as_of"], key
        assert steps[stage]["num"] == str(c["value"]), (stage, steps[stage]["num"], c["value"])
    html = INDEX.read_text(encoding="utf-8")
    assert 'id="how-built-asof"' in html and "Counts as of" in html
    assert html.count("step-asof") >= 5
    assert "pipeline_strip.json" in html


def test_counts_match_repo_sources():
    import pipeline_strip as ps
    data = json.loads(STRIP.read_text(encoding="utf-8"))
    as_of = date.fromisoformat(data["as_of_date"])
    feeds = ps.count_feeds()
    assert data["counts"]["feeds"]["value"] == feeds["value"]
    summ = ps.count_summaries(as_of)
    assert data["counts"]["summaries_library"]["value"] == summ["library"]["value"]
    assert data["counts"]["summaries_week"]["value"] == summ["week"]["value"]


def test_builder_keeps_previous_value_when_source_missing(tmp_path, monkeypatch):
    import pipeline_strip as ps
    out = tmp_path / "pipeline_strip.json"
    prev = {"counts": {"scored_week": {"value": 24, "as_of": "2026-12-16T19:18:02-06:00"}}}
    out.write_text(json.dumps(prev))
    monkeypatch.setattr(ps, "count_scored", lambda *a, **k: None)
    res = ps.build(as_of=date(2026, 12, 17), out_path=out)
    assert res["counts"]["scored_week"]["value"] == 24
    assert res["counts"]["scored_week"]["carried_forward"] is True
    assert res["window"] == {"start": "2026-12-11", "end": "2026-12-17", "days": 7}


def test_no_bet_or_trade_words_in_strip():
    html = INDEX.read_text(encoding="utf-8")
    sec = html[html.index('id="how-built"'):html.index("</section>", html.index('id="how-built"'))]
    assert not re.search(r"\bbets?\b", sec, re.I)
    assert "price target" not in sec.lower()
