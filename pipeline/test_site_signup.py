"""Regression checks for the Kit newsletter signup card."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"

KIT_ACTION = "https://app.kit.com/forms/10236979/subscriptions"
KIT_EMBED = "scarcity-abundance.kit.com"
KIT_SCRIPT = (
    '<script async data-uid="7ac38e24ff" '
    'src="https://scarcity-abundance.kit.com/7ac38e24ff/index.js"></script>'
)
CSS_HREF = "./css/signup-card.css"
SIGNUP_COPY = "Get new research by email"

# Home + in-repo Research menu pages + the retired-page stubs + archive and Long & Short (all carry the signup card).
# Dec 4 2026: trade content left the site; the five retired trade URLs are stubs with the card.
RETIRED_PAGES = [
    "trades.html",
    "googl-call-spread.html",
    "tlt-call-spread.html",
    "lrcx-paid-to-wait.html",
    "mu-memory-cycle.html",
]
# Archive and Long & Short are app-style pages (no <main>/<footer>); the card sits at the end of .container.
APP_PAGES = [
    "archive.html",
    "debait.html",
]
ALWAYS_PAGES = [
    "index.html",
    "power-bottleneck.html",
    "compute-thesis.html",
    "healthcare.html",
    "qqq-filter.html",
] + RETIRED_PAGES + APP_PAGES


def _required_pages():
    """Every site page must carry the signup card."""
    pages = sorted(p.name for p in SITE.glob("*.html"))
    assert set(pages) == set(ALWAYS_PAGES), "new site page: add it to ALWAYS_PAGES"
    return pages


def _assert_native_kit_card(source: str, name: str) -> None:
    assert 'id="signup"' in source, name
    assert CSS_HREF in source, name
    assert KIT_ACTION in source, name
    assert 'method="post"' in source, name
    assert 'name="email_address"' in source, name
    assert 'data-sv-form="10236979"' in source, name
    assert 'data-uid="7ac38e24ff"' in source, name
    assert SIGNUP_COPY in source, name
    assert "New research pieces. Email only, unsubscribe anytime." in source, name
    assert "trade" not in source.split('id="signup"', 1)[1].split("</section>", 1)[0].lower(), name
    assert KIT_SCRIPT not in source, name
    assert KIT_EMBED not in source, name


def test_shared_signup_stylesheet_exists():
    css = (SITE / "css" / "signup-card.css").read_text(encoding="utf-8")
    assert "#signup.signup-card" in css
    assert ".signup-submit" in css
    assert ".signup-form" in css


def test_required_pages_have_native_kit_signup():
    for name in _required_pages():
        _assert_native_kit_card((SITE / name).read_text(encoding="utf-8"), name)


def test_home_signup_follows_market_commentary():
    """Dec 6 2026: the Market Commentary (summary card + modal) is front and center and the Kit card
    sits right below it, because the piece points readers to the form just below."""
    source = (SITE / "index.html").read_text(encoding="utf-8")
    signup_at = source.find('id="signup"')
    assert signup_at != -1
    assert 'id="scoreboard-summary"' not in source
    card_at = source.find('id="market-commentary"')
    assert 0 < card_at < signup_at < source.find('<div class="grid">')
    between = source[card_at:signup_at]
    assert 'id="latest-piece"' not in between  # nothing sits between the commentary and the signup card
    assert source.count('id="signup"') == 1 and source.count('id="signup-email"') == 1


def test_research_signup_sits_at_end_of_the_piece():
    for name in ALWAYS_PAGES:
        if name == "index.html" or name in APP_PAGES:
            continue
        source = (SITE / name).read_text(encoding="utf-8")
        assert source.find("</main>") < source.find('id="signup"') < source.find("<footer>"), name


def test_archive_and_debait_signup_sits_before_the_disclaimer():
    for name in APP_PAGES:
        source = (SITE / name).read_text(encoding="utf-8")
        assert source.count('id="signup"') == 1, name
        assert source.count('id="signup-email"') == 1, name
        assert source.find('id="signup"') < source.find('class="site-disclaimer"'), name


def test_no_kit_embed_script_on_any_site_page():
    for page in SITE.glob("*.html"):
        source = page.read_text(encoding="utf-8")
        assert KIT_SCRIPT not in source, page.name
        assert KIT_EMBED not in source, page.name


def test_page_shell_includes_signup_for_new_research_pages():
    shell = (ROOT / "docs" / "research" / "mu" / "page_shell.html").read_text(encoding="utf-8")
    _assert_native_kit_card(shell, "page_shell.html")
    assert shell.find("</main>") < shell.find('id="signup"') < shell.find("<footer>")
