"""New home page podcast card + deep dive (Jared, Dec 16 2026, 7:16 PM CT; decisions.md).

Card: show + named speaker, score badge (only when a score is on the card), thesis line,
3-4 bullets, one quote, Deep dive button. Deep dive: full summary, What's new, From the source,
What would change the view. No "Investment implication" and no ticker blocks on either.

Renders site/js/common.js in node against the real site/data/home_data.js cards.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

NODE = r"""
const fs = require('fs');
const vm = require('vm');
const ctx = { console, window: {} };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const data = require(process.argv[2]);
const extra = JSON.parse(process.argv[3]);
const ins = data.mainContent.insights.filter(i => i.display_on_main === 1).slice(0, 12);
const out = ins.map(i => {
  const dd = data.deepDives[String(i.id)] || null;
  return { id: i.id, card: ctx.renderPodcastCardHTML(i, 'Dec 16, 2026'),
           dd: ctx.generatePodcastDeepDiveHTML(i, dd), hasDD: !!dd,
           ddLegacyHasImpl: !!(dd && (dd.investment_thesis || Object.keys(dd.ticker_analysis || {}).length)) };
});
const scored = Object.assign({}, ins[0], { score: 72, top_pick: true });
const unscored = Object.assign({}, ins[0]); delete unscored.score; delete unscored.top_pick;
const injected = Object.assign({}, extra.item);
process.stdout.write(JSON.stringify({
  out,
  scored: ctx.renderPodcastCardHTML(scored, 'Dec 16, 2026'),
  unscored: ctx.renderPodcastCardHTML(unscored, 'Dec 16, 2026'),
  injectedCard: ctx.renderPodcastCardHTML(injected, 'Dec 16, 2026'),
  injectedDD: ctx.generatePodcastDeepDiveHTML(injected, extra.dd),
  speaker: ctx.podcastNamedSpeaker({ notable_quotes: [{ speaker: 'one host', quote: 'x' }, { speaker: 'Peter Diamandis (pd)', quote: 'y' }] }),
  sentences: ctx.splitSummarySentences('The U.S. Treasury sold $100 billion. Dr. Smith said 5% is likely. Next.'),
}));
"""

# Block labels the old deep dive used. Body text can legitimately say "positioning" (e.g. a
# falsifier about market positioning), so headings are checked separately.
BANNED = re.compile(r"Investment implication|Investment thesis|Key Tickers|Rationale:|Positioning:|ticker-box|Watchlist", re.I)
BANNED_HEAD = re.compile(r"implication|thesis|ticker|positioning|watchlist|catalyst", re.I)


def _render(extra: dict | None = None) -> dict:
    extra = extra or {"item": {}, "dd": {}}
    res = subprocess.run(
        ["node", "-e", NODE, str(SITE / "js" / "common.js"), str(SITE / "data" / "home_data.js"), json.dumps(extra)],
        capture_output=True, text=True, check=True, timeout=60,
    )
    return json.loads(res.stdout)


def _injected() -> dict:
    item = {
        "id": 9001, "title": "<script>x</script> Test episode", "source_name": "Test Show",
        "key_takeaway": "Thesis line here about grid power queues and data center timing.",
        "summary": ("Jane Doe says interconnection queues grew 30% in 2025 and now hold 2,600 GW of projects.\n\n"
                    "She adds that the median wait is about 5 years, up from 3 in 2015.\n\n"
                    "Doe says utilities filed for $40 billion of new transmission spending this year.\n\n"
                    "She also expects 12 states to change queue rules by 2027."),
        "notable_quotes": [{"speaker": "Jane Doe (jd)", "quote": "The queue is the bottleneck."}],
        "tickers_mentioned": ["NVDA"], "key_tickers": ["NVDA"],
    }
    dd = {
        "overview": "What is new is the timing gap.", "episode_evidence": "Jane Doe: Queues are long.\nJane Doe: Five years.",
        "falsification_tracks": ["By 2027-06-30, median queue time falls below 3 years."],
        "investment_thesis": "Buy the grid names.", "ticker_analysis": {"NVDA": {"rationale": "r", "positioning": "long"}},
        "key_tickers": ["NVDA"], "catalysts": ["2027: something"],
    }
    return {"item": item, "dd": dd}


def test_every_home_card_has_the_new_structure():
    r = _render()
    assert len(r["out"]) == 12
    for c in r["out"]:
        card = c["card"]
        assert card.startswith('<article class="pc"'), c["id"]
        assert 'class="pc-source"' in card and 'class="pc-title"' in card and 'class="pc-thesis"' in card
        n = len(re.findall(r"<li>", card))
        assert 3 <= n <= 4, (c["id"], n)
        assert card.count('class="pc-quote') == 1, c["id"]
        assert card.count('class="pc-dd-btn"') == 1 and "Deep dive" in card
        assert not BANNED.search(card), (c["id"], BANNED.search(card).group(0))


def test_every_home_deep_dive_has_new_sections_and_no_implication_or_tickers():
    r = _render()
    saw_legacy_impl = False
    for c in r["out"]:
        dd = c["dd"]
        heads = re.findall(r"<h4>(.*?)</h4>", dd)
        assert any("Full summary" in h for h in heads), c["id"]
        if c["hasDD"]:
            assert any("What&rsquo;s new" in h for h in heads), c["id"]
            assert any("From the source" in h for h in heads), c["id"]
            assert any("What would change the view" in h for h in heads), c["id"]
        assert not BANNED.search(dd), (c["id"], BANNED.search(dd).group(0))
        assert not any(BANNED_HEAD.search(h) for h in heads), (c["id"], heads)
        assert len(heads) <= 4, (c["id"], heads)
        saw_legacy_impl = saw_legacy_impl or c["ddLegacyHasImpl"]
    # The data still carries investment_thesis; the renderer must be what drops it.
    assert saw_legacy_impl


def test_implication_and_tickers_dropped_even_when_present_and_text_escaped():
    r = _render(_injected())
    card, dd = r["injectedCard"], r["injectedDD"]
    for html in (card, dd):
        assert "NVDA" not in html and "Buy the grid names" not in html and "positioning" not in html.lower()
        assert not BANNED.search(html)
        assert "<script>" not in html
    assert "&lt;script&gt;" in card
    assert "<b>Jane Doe:</b>" in card and "(jd)" not in card
    assert "2,600 GW" in card
    assert "By 2027-06-30" in dd and "<b>Jane Doe:</b> Queues are long." in dd


def test_score_badge_renders_only_when_scored():
    r = _render()
    assert 'class="pc-score pc-top-pick"' in r["scored"] and "<b>72</b>" in r["scored"] and "Top pick" in r["scored"]
    assert "pc-score" not in r["unscored"]


def test_named_speaker_skips_generic_hosts_and_abbrev_split():
    r = _render()
    assert r["speaker"] == "Peter Diamandis"
    assert r["sentences"] == ["The U.S. Treasury sold $100 billion.", "Dr. Smith said 5% is likely.", "Next."]


def test_index_uses_new_card_and_deep_dive_without_ticker_blocks():
    html = (SITE / "index.html").read_text(encoding="utf-8")
    assert "renderPodcastCardHTML(insight, dateStr)" in html
    assert "generatePodcastDeepDiveHTML(insight, deepDive)" in html
    assert "./js/common.js?v=20261216pc" in html
    for banned in ("Key Tickers", "Investment Implications", "investment_thesis", "ticker_analysis",
                   "generateDeepDiveHTML(", "tickers called out"):
        assert banned not in html, banned
    assert "./data/home_data.js" in html and "./data/data.js" not in html
