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
    "and researches topics worth understanding. Work checked and published here. The focus is where People meet the future "
    "and navigate the scarce and distribute the abundance. Who wins next?"
)

PANELS = {
    # Dec 16 2026 11:46 PM CT voice pass (Jared): panel text / meta line. The "Cadence:"/"Output:" labels were dropped.
    "wendy": ("Wendy · Chief of staff",
              "Runs the team. Sets priorities, routes the work, brings Jared only his calls.",
              "Daily. The plan and the approvals log."),
    "ditka": ("Ditka89 · Podcast finder",
              "Scans the feeds. Picks what's worth hearing. Turns hours into minutes.",
              "As episodes drop. Cards and deep dives."),
    "ric": ("Ric Rations · Weekly recap",
            "The week in markets, in plain English. What the podcasts said. Angles worth digging into.",
            "Weekly. The market recap."),
    "scout": ("Scout · Deep research",
              "Jared picks the angle. Scout digs, sources, dates it.",
              "On Jared's pick. Research pieces."),
    "gandolf": ("G(ai)ndolf · Editor",
                "Edits everything before it ships. Real names, plain words, right dates. No filler.",
                "Every piece, plus a daily sweep. Edits and fix lists."),
    "redteam": ("Red Team · Scores and checks",
                "Grades what Ditka picks. Checks facts, names, sources. The picker never grades.",
                "Before every publish. A score and a pass or fix."),
    "tony": ("Tony B · Publisher",
             "The only bot that ships. Merges checked work. Keeps the lights on.",
             "Nightly; urgent fixes same day. The live site."),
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
        title, what, meta = PANELS[panel["bot"]]
        assert panel["title"] == title
        text = re.sub(r"\s+", " ", panel["text"])
        assert what in text, panel["bot"]
        assert meta in text, panel["bot"]
        assert "Cadence:" not in text and "Output:" not in text, panel["bot"]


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


# ---- Dec 16 2026 11:48 PM CT (Jared): live "Now" lines on the 7 team cards and panels ----
BOT_IDS = [b[0] for b in EXPECTED]


def _tn():
    import team_now
    return team_now


def test_now_fields_for_all_seven_bots():
    data = json.loads(STRIP.read_text(encoding="utf-8"))
    assert set(data["bots"]) == set(BOT_IDS)
    for bot, e in data["bots"].items():
        for k in ("now", "now_as_of", "now_source", "template", "show_now", "show_stamp", "inline_when"):
            assert k in e, (bot, k)
        assert e["now"] and e["now_source"], bot
        assert e["template"] in ("primary", "second", "fallback"), bot
        if e["template"] == "fallback":
            assert e["show_now"] is False, bot
            if e["now"].startswith("Last: "):
                assert e["show_stamp"] is True and e["now_as_of"], bot  # >7d quiet shows 'Last: {item} · {date}'
            else:
                assert e["show_stamp"] is False, bot
        else:
            assert e["show_now"] is True and e["now_as_of"], bot
    tony = data["bots"]["tony"]
    if tony["template"] == "primary":
        assert tony["inline_when"] is True and tony["show_stamp"] is False


def test_now_lines_rendered_on_every_card_and_panel():
    html = INDEX.read_text(encoding="utf-8")
    data = json.loads(STRIP.read_text(encoding="utf-8"))
    for bot in BOT_IDS:
        assert html.count(f'data-now="{bot}"') == 1, bot
        assert html.count(f'data-now-panel="{bot}"') == 1, bot
    for bot, e in data["bots"].items():
        shown = e["now"].replace('"', "&quot;")
        assert shown in html or e["now"] in html, bot
        if not e["show_now"]:
            m = re.search(r'data-now="' + bot + r'">(.*?)</span></button>', html, re.S)
            assert m and "Now:" not in m.group(1), bot


def test_title_cut_at_60_with_ellipsis():
    tn = _tn()
    long = "How Harbor Became the Standard for AI Agent Evals — Alex Shaw, Manifest"
    out = tn.cut_title(long)
    assert out.endswith("…") and len(out) <= 61
    assert tn.cut_title("Short title") == "Short title"
    assert tn.cut_title("x" * 60) == "x" * 60


def test_singular_and_plural():
    tn = _tn()
    assert tn.plural(1, "episode") == "1 episode"
    assert tn.plural(3, "episode") == "3 episodes"
    assert tn.plural(1, "page") == "1 page"
    assert tn.plural(1, "angle") == "1 angle"
    assert tn.plural(1, "update") == "1 update"


def test_older_than_7_days_uses_fallback_without_now(tmp_path):
    tn = _tn()
    from datetime import datetime
    cdir = tmp_path / "commentary"
    cdir.mkdir()
    (cdir / "2026-12-01.md").write_text("**Published Tue Dec 1, 2026, 6:00 PM CT.**\n", encoding="utf-8")
    now = datetime(2026, 12, 16, 23, 0, tzinfo=tn.ps.CT)
    e = tn.now_ric(now, cdir)
    assert e["template"] == "fallback" and e["show_now"] is False and e["show_stamp"] is True
    assert e["now"] == "Last: recap for week of Dec 1" and e["when"] == "Dec 1"
    (cdir / "2026-12-10.md").write_text("**Published Thu Dec 10, 2026, 8:09 PM CT.**\n", encoding="utf-8")
    e = tn.now_ric(now, cdir)
    assert e["template"] == "second" and e["show_now"] is True
    assert e["now"] == "recap for week of Dec 10 is out."


def test_privacy_filter_blocks_private_and_trade_text():
    tn = _tn()
    for bad in ["JG trade desk page", "paper book reset", "positions update", "ticker call", "a bet on AI",
                "/workspace/cos/decisions.md", "ANT stop hit", "100k cash"]:
        assert not tn.safe_text(bad), bad
        assert tn._entry("wendy", bad, None, "x", "second", tn.ps._now_ct()) is None, bad
    assert tn.safe_text("logged Jared's call on Dec 10 thesis too shallow.")
    blob = STRIP.read_text(encoding="utf-8") + INDEX.read_text(encoding="utf-8")
    bots = json.loads(STRIP.read_text(encoding="utf-8"))["bots"]
    for e in bots.values():
        assert tn.safe_text(e["now"]) and tn.safe_text(e["now_source"]), e
    assert "/workspace" not in json.dumps(bots)
    assert not re.search(r"\bbets?\b", json.dumps(bots), re.I)


def test_wendy_uses_latest_public_safe_heading_and_carries_forward_when_absent(tmp_path, monkeypatch):
    tn = _tn()
    from datetime import datetime
    f = tmp_path / "decisions.md"
    f.write_text(
        "## 2026-12-16 10:00 PM CT — voice pass + focus line\n"
        "## 2026-12-16 10:46 PM CT — JG trade desk page coming to Tony\n"
        "## 2026-12-16 11:00 PM CT — Jared: \"quoted call\"\n",
        encoding="utf-8")
    now = datetime(2026, 12, 16, 23, 30, tzinfo=tn.ps.CT)
    e = tn.now_wendy(now, f)
    assert e["now"] == "logged Jared's call on voice pass + focus line."
    assert tn.now_wendy(now, tmp_path / "missing.md") is None
    prev = {"wendy": dict(e)}
    bots = tn.build_bots(now=now, prev_bots=prev)
    assert set(bots) == set(BOT_IDS)


def test_when_text_relative_ct():
    tn = _tn()
    from datetime import datetime
    now = datetime(2026, 12, 16, 23, 30, tzinfo=tn.ps.CT)
    assert tn.when_text(datetime(2026, 12, 16, 21, 30, tzinfo=tn.ps.CT), now) == "2h ago"
    assert tn.when_text(datetime(2026, 12, 16, 9, 40, tzinfo=tn.ps.CT), now) == "today 9:40 AM CT"
    assert tn.when_text(datetime(2026, 12, 15, 22, 25, tzinfo=tn.ps.CT), now) == "Dec 15"


def test_wendy_skips_internal_critique_headings(tmp_path):
    tn = _tn()
    from datetime import datetime
    f = tmp_path / "decisions.md"
    f.write_text(
        "## 2026-12-16 11:30 PM CT — voice pass + focus line\n"
        "## 2026-12-16 11:51 PM CT — Ric Dec 10 recap contradiction\n"
        "## 2026-12-16 11:52 PM CT — Dec 10 thesis too shallow\n"
        "## 2026-12-16 11:53 PM CT — Publish guard broken on homepage\n"
        "## 2026-12-16 11:54 PM CT — Hotfix for failed deploy\n",
        encoding="utf-8")
    now = datetime(2026, 12, 16, 23, 59, tzinfo=tn.ps.CT)
    e = tn.now_wendy(now, f)
    assert e["now"] == "logged Jared's call on voice pass + focus line."
    for word in ("contradiction", "Shallow", "broken", "bug", "error", "wrong", "failure", "plumbing",
                 "hotfix", "revert", "complaint", "audit"):
        assert tn.INTERNAL_RE.search(word), word
    assert not tn.INTERNAL_RE.search("team cards live detail")
    live = json.loads(STRIP.read_text(encoding="utf-8"))["bots"]["wendy"]["now"]
    assert not tn.INTERNAL_RE.search(live), live


def test_client_replaces_stale_now_line_with_fallback():
    html = INDEX.read_text(encoding="utf-8")
    assert "(now - t) > 7 * 86400e3)) {" in html
    assert "FALLBACK[bot]" in html and "show_now: false" in html
    assert "stale: keep the rendered line" not in html


def test_scout_older_than_7_days_shows_last_published_piece(tmp_path):
    # Wendy (Dec 17 2026, follow-up on PR #1132): Scout >7d shows 'Last: {title}' + date, not the data-less quiet line.
    tn = _tn()
    from datetime import datetime
    site = tmp_path / "site"
    site.mkdir()
    (site / "power-bottleneck.html").write_text(
        "<title>Who Owns the Energized Megawatt?</title><p>Updated Nov 30, 2026: lead fix</p>", encoding="utf-8")
    (site / "compute-thesis.html").write_text(
        "<title>Who Keeps the Profit from the AI Compute Shortage</title><p>Revised Oct 24, 2026</p>", encoding="utf-8")
    now = datetime(2026, 12, 16, 23, 30, tzinfo=tn.ps.CT)
    e = tn.now_scout(now, site)
    assert e["template"] == "fallback" and e["show_now"] is False and e["show_stamp"] is True
    assert e["now"] == "Last: Who Owns the Energized Megawatt?"
    assert e["when"] == "Nov 30" and e["now_as_of"].startswith("2026-11-30")
    assert "digging" not in e["now"]
    # within 7 days the normal 'published' line is unchanged
    e = tn.now_scout(datetime(2026, 12, 3, 12, 0, tzinfo=tn.ps.CT), site)
    assert e["template"] == "second" and e["now"] == 'published "Who Owns the Energized Megawatt?".'
    live = json.loads(STRIP.read_text(encoding="utf-8"))["bots"]["scout"]
    if live["template"] == "fallback":
        assert live["now"].startswith("Last: "), live
    html = INDEX.read_text(encoding="utf-8")
    assert "digging for the next piece." not in html.replace("Angles worth digging into.", "")


def test_client_scout_stale_line_becomes_last_piece():
    html = INDEX.read_text(encoding="utf-8")
    assert "bot === 'scout'" in html
    assert "'Last: ' + pm[1]" in html
