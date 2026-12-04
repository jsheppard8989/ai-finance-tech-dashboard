"""Checks for site/tlt-call-spread.html (Ric's TLT note, verbatim except public line swaps)."""
import re
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
PAGE = SITE / "tlt-call-spread.html"
NOTE = Path("/workspace/cos/trade_notes/TLT_2026-11-23.md")
TITLE = "TLT Jan 15, 2027 81/88 call spread ×90, opened Mon Nov 23, 2026"
NAV_LABEL = "TLT Jan 15, 2027 81/88 call spread ×90"
PUBLIC_OWNER = "Owner: Ric Santori · Id: RIC-1123-TLT · Paper only · Booked Nov 23, 2026, 9:15 AM CT"
PUBLIC_SOURCES = "Sources: entry quotes taken Nov 23, 2026, 9:16 AM CT (Robinhood, read-only); fills per the scoreboard fill rule."
# Public-page wording (G sweep 2026-12-03 A4). The private note keeps the earlier phrasing.
PUBLIC_SWAPS = (
    ("That's under the $20,000 cap.", "That's under our $20,000 limit per trade."),
    ("The 81 long strike sits at the money", "The 81 call we bought was right at TLT's price at entry"),
    ("Both legs passed the liquidity bar, at 1.8% and 6.1% of mid.", "Both options were easy enough to trade: the buy-sell gap was 1.8% and 6.1% of the midpoint."),
    ("Early-assignment risk on the short 88 call is low.", "The chance we are made to deliver TLT early on the 88 call we sold is low."),
)


def _src():
    return PAGE.read_text(encoding="utf-8")


def _text(s):
    return re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", s, flags=re.S)


def test_tlt_page_copies_the_note_verbatim():
    src = _src()
    note = NOTE.read_text(encoding="utf-8").strip()
    lines = [ln.strip() for ln in note.splitlines() if ln.strip()]
    assert lines[0] == f"# {TITLE}"
    # Tag-strip can leave a space where **bold** ended (e.g. "$13,200.00**, the").
    page_text = re.sub(r"\s+", " ", _text(src))
    page_text = re.sub(r"\s+([,.;:])", r"\1", page_text)
    for line in lines:
        expected = line[2:].strip() if line.startswith("# ") else line
        expected = expected.replace("**", "")
        if expected.startswith("Owner:"):
            expected = PUBLIC_OWNER
        elif expected.startswith("Sources:"):
            expected = PUBLIC_SOURCES
        for src, dst in PUBLIC_SWAPS:
            expected = expected.replace(src, dst)
        assert expected in page_text, expected
    assert "/workspace" not in src and "paper_book" not in src
    assert f"<title>{TITLE}</title>" in src
    assert f"<h1>{TITLE}</h1>" in src


def test_tlt_page_nav_and_writeup_link():
    src = _src()
    assert "data-research-menu" in src and "./js/research-nav.js" in src
    nav_js = (SITE / "js" / "research-nav.js").read_text(encoding="utf-8")
    assert f"label: '{NAV_LABEL}', href: 'tlt-call-spread.html'" in nav_js
    assert f'<a href="tlt-call-spread.html">{NAV_LABEL}</a>' in src
    for page in (
        "index.html",
        "healthcare.html",
        "compute-thesis.html",
        "mu-memory-cycle.html",
        "qqq-filter.html",
        "lrcx-paid-to-wait.html",
        "power-bottleneck.html",
        "archive.html",
        "debait.html",
        "trades.html",
        "tlt-call-spread.html",
        "googl-call-spread.html",
    ):
        html = (SITE / page).read_text(encoding="utf-8")
        assert f'<a href="tlt-call-spread.html">{NAV_LABEL}</a>' in html, page
