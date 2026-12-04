"""Regression checks for the shared Research dropdown (the Trades dropdown was retired Dec 4, 2026)."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RESEARCH_NAV = ROOT / "site" / "js" / "research-nav.js"
RETIRED_STUBS = (
    "trades.html",
    "googl-call-spread.html",
    "tlt-call-spread.html",
    "lrcx-paid-to-wait.html",
    "mu-memory-cycle.html",
)
TRADE_HREFS = ("trades.html", "lrcx-paid-to-wait.html", "mu-memory-cycle.html", "tlt-call-spread.html", "googl-call-spread.html")


def test_research_menu_has_mobile_viewport_containment_css():
    source = RESEARCH_NAV.read_text(encoding="utf-8")

    assert "@media(max-width:640px)" in source
    assert ".site-nav{position:relative}" in source
    assert ".nav-research{position:static}" in source
    assert "left:8px;right:8px" in source
    assert "max-width:calc(100vw - 16px)" in source
    assert "box-sizing:border-box" in source
    assert "white-space:normal;overflow-wrap:anywhere" in source


def test_research_menu_holds_theses_only_and_there_is_no_trades_menu():
    source = RESEARCH_NAV.read_text(encoding="utf-8")
    assert "var RESEARCH_PAGES = [" in source
    assert "href: 'power-bottleneck.html'" in source
    assert "href: 'compute-thesis.html'" in source
    assert "href: 'healthcare.html'" in source
    assert "href: 'qqq-filter.html'" in source
    assert "href: 'dc-buildout.html'" not in source
    assert "href: 'https://jsheppard8989.github.io/spacex-path/'" in source
    # Dec 4 2026 (Jared): no trade content on the public site, so no Trades dropdown.
    assert "TRADES_PAGES" not in source
    assert "nav-trades" not in source and "data-trades-menu" not in source
    for href in TRADE_HREFS:
        assert href not in source, href


def test_every_live_page_has_the_research_menu_and_no_trade_links():
    site = ROOT / "site"
    pages = sorted(p for p in site.glob("*.html") if p.name not in RETIRED_STUBS)
    assert pages
    for page in pages:
        html = page.read_text(encoding="utf-8")
        assert "data-research-menu" in html, page.name
        assert "data-trades-menu" not in html and "nav-trades" not in html, page.name
        assert "./js/research-nav.js" in html, page.name
        assert 'href="power-bottleneck.html">Who Owns the Energized Megawatt?</a>' in html, page.name
        for href in TRADE_HREFS:
            assert f'href="{href}"' not in html, (page.name, href)
        # DC Buildout was unpublished Dec 1, 2026; it must not appear in any page or menu.
        assert "dc-buildout.html" not in html, page.name
        # Debates stays out of the first menu slot.
        nav = html.split('<nav class="site-nav"', 1)[1].split("</nav>", 1)[0]
        assert nav.index("data-research-menu") < nav.index('href="debait.html"'), page.name


def test_retired_trade_urls_are_noindex_stubs_without_nav():
    site = ROOT / "site"
    for name in RETIRED_STUBS:
        html = (site / name).read_text(encoding="utf-8")
        assert "<title>This page has been retired</title>" in html, name
        assert '<meta name="robots" content="noindex, nofollow">' in html, name
        assert 'href="index.html">Go to the home page</a>' in html, name
        assert "http-equiv" not in html.lower(), name  # no auto-redirect: it would pull people off the signup card
        assert "site-nav" not in html and "research-nav.js" not in html, name
        for href in TRADE_HREFS:
            assert f'href="{href}"' not in html, (name, href)
