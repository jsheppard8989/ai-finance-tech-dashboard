"""How this site is built: pipeline strip on index.html.

Dec 16, 2026, 7:16 PM CT: concept 1 pipeline strip approved.
Dec 16, 2026, 9:49 PM CT (Jared): drop the hero tagline and the About block, merge the About text
into the strip blurb, one chip per bot starting with Wendy, each chip opens a detail panel.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

PIPELINE = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE))
REPO = PIPELINE.parent
SITE = REPO / "site"
INDEX = SITE / "index.html"
STRIP = SITE / "data" / "pipeline_strip.json"

# bot id, chip name, role, avatar
EXPECTED = [
    ("wendy", "Wendy", "Chief of staff", "av_wendy.webp"),
    ("ditka", "Ditka89", "Podcast finder", "av_ditka.webp"),
    ("ric", "Ric Rations", "Weekly recap", "av_ric.webp"),
    ("scout", "Scout", "Deep research", "av_scout.webp"),
    ("gandolf", "G(ai)ndolf", "Editor", "av_gandolf.webp"),
    ("redteam", "Red Team", "Scores and checks", "av_redteam.webp"),
    ("tony", "Tony B", "Publisher", "av_tony.webp"),
]

LEAD = (
    "Jared questions and signs off; AI bot team finds podcasts worth hearing, writes summaries worth reading, "
    "and researches topics worth understanding. Work checked and published here. The focus is where AI, energy and finance meet: "
    "what is getting scarce, and what is getting abundant. Who wins next?"
)

PANELS = {
    "wendy": ("Wendy · Chief of staff",
              "Runs the team for Jared. Sets priorities, routes work between the bots and brings Jared the decisions only he can make.",
              "every day", "the team's plan and Jared's approvals log."),
    "ditka": ("Ditka89 · Podcast finder",
              "Scans the podcast feeds, picks the episodes worth reading and writes the summaries, so a long episode becomes a few-minute read.",
              "as new episodes come out", "podcast cards and deep dives."),
    "ric": ("Ric Rations · Weekly recap",
            "Writes a plain-English recap of the week in markets and what the podcasts said about it, ending with a few angles worth researching.",
            "weekly", "the weekly market recap."),
    "scout": ("Scout · Deep research",
              "Takes an angle Jared picks from the recap and builds a sourced research piece on it.",
              "when Jared picks an angle", "dated research pieces."),
    "gandolf": ("G(ai)ndolf · Editor",
                "Edits everything before it ships: real speaker names, plain language, correct dates and quotes, no sponsor reads or transcript leftovers.",
                "every piece, plus a daily sweep of the site", "edits and fix lists for publishing."),
    "redteam": ("Red Team · Scores and checks",
                "Scores each episode on its own, separately from the bot that picked it, and checks facts, names and sources before anything goes live.",
                "before every publish", "episode scores and a pass/fix verdict."),
    "tony": ("Tony B · Publisher",
             "The only bot that ships. Merges the checked changes and keeps the site's plumbing running.",
             "nightly batch, urgent fixes same day", "the live site."),
}


class _Strip(HTMLParser):
    """Collects the bot chips (button.step) and detail panels (div.bot-panel) inside #how-built."""

    def __init__(self):
        super().__init__()
        self.chips = []
        self.panels = []
        self._chip = None
        self._panel = None
        self._field = None
        self._target = None
        self.in_section = False
        self.depth = 0
        self.section_imgs = []
        self.detail_hidden = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag == "section" and a.get("id") == "how-built":
            self.in_section = True
            self.depth = 1
            return
        if self.in_section and tag == "section":
            self.depth += 1
        if not self.in_section:
            return
        if tag == "img":
            self.section_imgs.append(a.get("src", ""))
        if tag == "button" and "step" in cls:
            self._chip = {"tag": tag, "bot": a.get("data-bot"), "type": a.get("type"),
                          "expanded": a.get("aria-expanded"), "controls": a.get("aria-controls"),
                          "img": None, "who": "", "role": "", "counts": {}}
            self.chips.append(self._chip)
        if tag == "div" and "bot-detail" in cls:
            self.detail_hidden = "hidden" in a
        if tag == "div" and "bot-panel" in cls:
            self._panel = {"bot": a.get("data-bot"), "hidden": "hidden" in a, "title": "", "text": ""}
            self.panels.append(self._panel)
        if self._chip is not None:
            if tag == "img":
                self._chip["img"] = a.get("src", "")
            if "data-ps" in a:
                self._chip["_ps"] = a["data-ps"]
                self._chip["counts"].setdefault(a["data-ps"], "")
            for f in ("who", "role"):
                if f in cls:
                    self._field, self._target = f, self._chip
        if self._panel is not None and tag == "h3":
            self._field, self._target = "title", self._panel

    def handle_endtag(self, tag):
        if tag in ("span", "h3", "div", "p"):
            if self._chip is not None and tag == "span" and self._field in ("who", "role"):
                self._field = None
            if tag == "span" and self._chip is not None:
                self._chip.pop("_ps", None)
        if tag == "button":
            self._chip = None
            self._field = None
        if tag == "h3" and self._panel is not None:
            self._field = None
        if self.in_section and tag == "section":
            self.depth -= 1
            if self.depth == 0:
                self.in_section = False

    def handle_data(self, data):
        if self._chip is not None:
            if self._field in ("who", "role") and self._target is self._chip:
                self._chip[self._field] += data.strip()
            if self._chip.get("_ps"):
                self._chip["counts"][self._chip["_ps"]] += data.strip()
        if self._panel is not None:
            if self._field == "title":
                self._panel["title"] += data.strip()
            else:
                self._panel["text"] += data


def _parse():
    p = _Strip()
    p.feed(INDEX.read_text(encoding="utf-8"))
    return p


def _section(html):
    i = html.index('id="how-built"')
    return html[i:html.index("</section>", i)]


def test_seven_bot_chips_each_bot_once_wendy_first():
    chips = _parse().chips
    assert [c["bot"] for c in chips] == [e[0] for e in EXPECTED]
    for chip, (bot, name, role, avatar) in zip(chips, EXPECTED):
        assert chip["who"] == name, (bot, chip["who"])
        assert chip["role"] == role, (bot, chip["role"])
        assert chip["img"].endswith(avatar), (bot, chip["img"])
        assert (SITE / chip["img"].lstrip("./")).exists(), chip["img"]
    # each avatar appears on exactly one chip
    chip_imgs = [c["img"] for c in chips]
    assert len(set(chip_imgs)) == 7


def test_chips_are_accessible_buttons_with_detail_panels():
    p = _parse()
    for c in p.chips:
        assert c["type"] == "button", c["bot"]
        assert c["expanded"] == "false", c["bot"]
        assert c["controls"] == "bot-detail", c["bot"]
    assert [x["bot"] for x in p.panels] == [e[0] for e in EXPECTED]
    assert p.detail_hidden is True
    assert all(x["hidden"] for x in p.panels)
    html = INDEX.read_text(encoding="utf-8")
    assert "'Escape'" in html and "aria-expanded" in html


def test_detail_panel_copy_is_verbatim():
    for panel in _parse().panels:
        title, what, cadence, output = PANELS[panel["bot"]]
        assert panel["title"] == title
        text = re.sub(r"\s+", " ", panel["text"])
        assert what in text, panel["bot"]
        assert f"Cadence: {cadence}. Output: {output}" in text, panel["bot"]


def test_live_counts_stay_on_the_chips_that_had_them():
    chips = {c["bot"]: c for c in _parse().chips}
    assert set(chips["ditka"]["counts"]) == {"find", "summarize"}
    assert set(chips["gandolf"]["counts"]) == {"edit"}
    assert set(chips["redteam"]["counts"]) == {"score", "check"}
    assert set(chips["tony"]["counts"]) == {"publish"}
    for bot in ("wendy", "ric", "scout"):
        assert chips[bot]["counts"] == {}


def test_tony_avatar_only_on_tony_chip():
    p = _parse()
    assert [c["bot"] for c in p.chips if "av_tony" in (c["img"] or "")] == ["tony"]


def test_tagline_and_about_removed_lead_merged_signoff_dropped():
    html = INDEX.read_text(encoding="utf-8")
    assert "built and run by a team of bots." not in html
    assert 'id="about"' not in html and "about-block" not in html
    assert '<header style="position: relative;">' in html
    assert "<h1>AI, Finance, Tech: Scarcity &amp; Abundance</h1>" in html
    sec = _section(html)
    assert LEAD in sec
    assert "six steps" not in sec
    assert "runs the desk" not in sec and "signoff" not in html
    assert "Long &amp; Short" in html
    assert '<h2 id="how-built-heading">Site Flow</h2>' in html
    # the old heading text survives only in 2 HTML/CSS comments, which stay unchanged
    assert ">How this site is built<" not in html


def test_live_counts_and_as_of_dates_present():
    data = json.loads(STRIP.read_text(encoding="utf-8"))
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["as_of_date"])
    assert data["generated_at"]
    chips = {c["bot"]: c for c in _parse().chips}
    keys = {("ditka", "find"): "feeds", ("ditka", "summarize"): "summaries_week", ("redteam", "score"): "scored_week",
            ("gandolf", "edit"): "summaries_library", ("tony", "publish"): "publishes_week"}
    for (bot, ps), key in keys.items():
        c = data["counts"][key]
        assert isinstance(c["value"], int) and c["value"] > 0, key
        assert c["as_of"], key
        assert chips[bot]["counts"][ps] == str(c["value"]), (bot, ps, chips[bot]["counts"][ps], c["value"])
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
    sec = _section(html)
    assert not re.search(r"\bbets?\b", sec, re.I)
    assert "price target" not in sec.lower()
    assert "/workspace/" not in html


# ---- Dec 16 2026 plumbing: refresh_pipeline_strip.py sources metadata + refresh hook ----
REFRESH = PIPELINE / "refresh_pipeline_strip.py"
WORKFLOW = REPO / ".github" / "workflows" / "market-data.yml"
COUNT_KEYS = ("feeds", "summaries_week", "summaries_library", "scored_week", "publishes_week")


def test_refresh_script_writes_sources_for_every_count(tmp_path):
    import refresh_pipeline_strip as rps
    out = tmp_path / "pipeline_strip.json"
    res = rps.refresh(as_of=date(2026, 12, 16), out_path=out)
    assert set(res["sources"]) == set(COUNT_KEYS)
    for k in COUNT_KEYS:
        s = res["sources"][k]
        assert s["source"] and s["method"], k
        assert s["value"] == res["counts"][k]["value"], k
    assert json.loads(out.read_text())["sources"]["feeds"]["source"] == "podcast_feeds.txt"


def test_committed_strip_sources_match_counts():
    data = json.loads(STRIP.read_text(encoding="utf-8"))
    assert "sources" in data, "run pipeline/refresh_pipeline_strip.py"
    for k in COUNT_KEYS:
        assert data["sources"][k]["value"] == data["counts"][k]["value"], k


def test_refresh_is_deterministic_ignoring_stamps(tmp_path):
    import refresh_pipeline_strip as rps
    a = rps.refresh(as_of=date(2026, 12, 16), out_path=tmp_path / "a.json")
    b = rps.refresh(as_of=date(2026, 12, 16), out_path=tmp_path / "b.json")
    assert rps._without_stamps(a) == rps._without_stamps(b)
    before = (tmp_path / "a.json").read_text()
    rps.refresh(as_of=date(2026, 12, 16), out_path=tmp_path / "a.json")
    assert (tmp_path / "a.json").read_text() == before  # no timestamp-only rewrite


def test_unsourced_count_is_marked_unavailable_not_faked(tmp_path, monkeypatch):
    import pipeline_strip as ps
    import refresh_pipeline_strip as rps
    monkeypatch.setattr(ps, "count_scored", lambda *a, **k: None)
    res = rps.refresh(as_of=date(2026, 12, 16), out_path=tmp_path / "none.json")
    assert res["counts"]["scored_week"]["value"] is None
    assert res["counts"]["scored_week"]["unavailable"] is True
    assert res["sources"]["scored_week"]["status"] == "unavailable"


def test_refresh_hook_is_wired():
    assert REFRESH.exists()
    assert "refresh_pipeline_strip" in (PIPELINE / "export_data.py").read_text()
    wf = WORKFLOW.read_text()
    assert "pipeline/refresh_pipeline_strip.py" in wf
    assert "site/data/pipeline_strip.json" in wf
    assert "fetch-depth: 0" in wf


def test_homepage_hides_unavailable_counts():
    html = INDEX.read_text(encoding="utf-8")
    assert "v.value == null" in html and "box.hidden = true" in html
