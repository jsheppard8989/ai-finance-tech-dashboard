"""Dec 4 2026 (Jared): all trade content is off the public site.

Removed: the Trades nav item and dropdown, trades.html, the scoreboard (page card, JS, JSON), the
basket record, and the trade write-ups (GOOGL, TLT, LRCX, MU). Each retired URL is a noindex stub.
Research pieces keep their research but carry no position, strikes, entry/exit, P&L, ticker pick or
price target of ours. This test fails if any of that comes back.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
RETIRED_STUBS = {
    "trades.html",
    "googl-call-spread.html",
    "tlt-call-spread.html",
    "lrcx-paid-to-wait.html",
    "mu-memory-cycle.html",
}
TRADE_REFS = re.compile(
    r"trades\.html|googl-call-spread|tlt-call-spread|lrcx-paid-to-wait|mu-memory-cycle"
    r"|scoreboard\.(?:js|json)|data-scoreboard|scoreboard-summary|data-trades-menu|nav-trades|TRADES_PAGES"
    r"|portfolio\.json",
    re.I,
)
TRADE_COPY = re.compile(
    r"paper[- ]trade|paper basket|call (?:debit )?spread|put spread|\bmax (?:loss|gain)\b|breakeven"
    r"|trade updates|Paper-Trade Record",
    re.I,
)
# Third-party guest views in the podcast data are not our trades; only our own surfaces are scanned.
SCANNED_DATA = ("data/data.js", "data/home_data.js", "data/archive.json")


def _visible(html: str) -> str:
    html = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S)
    return re.sub(r"<[^>]+>", " ", html)


def test_removed_assets_are_gone():
    for rel in ("js/scoreboard.js", "data/scoreboard.json", "data/portfolio.json", "charts/mu", "charts/lrcx",
                "charts/healthcare/01.png"):
        assert not (SITE / rel).exists(), rel


def test_no_live_page_or_script_links_to_trade_content():
    for path in sorted(SITE.glob("*.html")):
        if path.name in RETIRED_STUBS:
            continue
        src = path.read_text(encoding="utf-8")
        assert not TRADE_REFS.search(src), (path.name, TRADE_REFS.search(src).group(0))
    for path in sorted((SITE / "js").glob("*.js")):
        src = path.read_text(encoding="utf-8")
        assert not TRADE_REFS.search(src), (path.name, TRADE_REFS.search(src).group(0))


def test_no_trade_copy_on_live_pages():
    for path in sorted(SITE.glob("*.html")):
        if path.name in RETIRED_STUBS:
            continue
        text = _visible(path.read_text(encoding="utf-8"))
        hit = TRADE_COPY.search(text)
        assert not hit, (path.name, hit.group(0))


def test_research_pieces_carry_no_ticker_pick_or_position():
    power = _visible((SITE / "power-bottleneck.html").read_text(encoding="utf-8"))
    for gone in ("we favor", "cleanest name", "$860", "$900", "call debit", "option chain"):
        assert gone not in power, gone
    home = (SITE / "index.html").read_text(encoding="utf-8")
    assert "We favor" not in home and "cleanest name" not in home


def test_basket_is_not_embedded_in_data_js():
    src = (SITE / "data" / "data.js").read_text(encoding="utf-8")
    assert re.search(r"\n\s*portfolio:\s*\{\}\s*\n", src)
    assert "healthcare-abundance-five" not in src
    home = (SITE / "data" / "home_data.js").read_text(encoding="utf-8")
    assert re.search(r"\n\s*portfolio:\s*\{\}\s*\n", home)
    assert "healthcare-abundance-five" not in home


def test_retired_urls_are_stubs_with_home_link_and_no_kit_form():
    for name in RETIRED_STUBS:
        src = (SITE / name).read_text(encoding="utf-8")
        assert "This page has been retired" in src and 'name="robots" content="noindex, nofollow"' in src, name
        assert 'href="index.html"' in src, name
        # Dec 16 2026: signups retired; stubs no longer carry the Kit form.
        assert "10236979" not in src and "app.kit.com" not in src, name
        assert not TRADE_COPY.search(_visible(src)), name


def test_no_sitemap_or_robots_lists_retired_urls():
    for name in ("sitemap.xml", "robots.txt"):
        path = SITE / name
        if path.exists():
            assert not TRADE_REFS.search(path.read_text(encoding="utf-8")), name


def test_deploy_workflow_does_not_publish_scoreboard_or_inject_trade_content():
    wf = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    assert "scoreboard" not in wf.lower() and "trades" not in wf.lower()
    latest = ROOT / "site" / "data" / "commentary" / "latest.json"
    if latest.exists():  # built in CI only; the committed posts feed it
        assert not TRADE_COPY.search(json.loads(latest.read_text(encoding="utf-8")).get("html", ""))
    for post in sorted((ROOT / "commentary").glob("*.md"))[-3:]:
        assert not TRADE_COPY.search(post.read_text(encoding="utf-8")), post.name


def test_scoreboard_refresh_job_is_retired():
    import refresh_scoreboard
    assert refresh_scoreboard.main([]) == 0
    assert not (SITE / "data" / "scoreboard.json").exists()
