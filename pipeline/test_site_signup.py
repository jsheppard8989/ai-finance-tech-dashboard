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

# Home + in-repo Research menu pages + the retired-page stubs (they keep the signup card).
# Dec 4 2026: trade content left the site; the five retired trade URLs are stubs with the card.
RETIRED_PAGES = [
    "trades.html",
    "googl-call-spread.html",
    "tlt-call-spread.html",
    "lrcx-paid-to-wait.html",
    "mu-memory-cycle.html",
]
ALWAYS_PAGES = [
    "index.html",
    "power-bottleneck.html",
    "compute-thesis.html",
    "healthcare.html",
    "qqq-filter.html",
] + RETIRED_PAGES
SKIP_PAGES = [
    "archive.html",
    "debait.html",
]


def _required_pages():
    """Every site page except archive/debait must carry the signup card."""
    pages = sorted(p.name for p in SITE.glob("*.html") if p.name not in SKIP_PAGES)
    assert set(pages) == set(ALWAYS_PAGES), "new site page: add it to ALWAYS_PAGES (or SKIP_PAGES)"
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


def test_every_kit_form_carries_its_page_source_tag():
    """Signups are counted by piece: each form has data-kit-tag=<page slug> and a hidden fields[source] with the
    same value. TODO (Jared/Wendy): a custom field with key 'source' must exist in Kit, or the value is dropped."""
    shell = ROOT / "docs" / "research" / "mu" / "page_shell.html"
    # Retired trade stubs share one neutral slug ("retired"); the template carries a placeholder to replace per piece.
    slugs = {p: ("home" if p.name == "index.html" else "retired" if p.name in RETIRED_PAGES else p.stem)
             for p in SITE.glob("*.html")}
    slugs[shell] = "new-piece-slug"
    for path, slug in slugs.items():
        source = path.read_text(encoding="utf-8")
        forms = [f for f in source.split("<form")[1:] if KIT_ACTION in f.split(">", 1)[0]]
        if not forms:  # archive/debait carry no card on main; any form added later must be tagged
            assert path.name in ("archive.html", "debait.html"), path.name
            continue
        for form in forms:
            form = form.split("</form>", 1)[0]
            assert f'data-kit-tag="{slug}"' in form, path.name
            assert f'<input type="hidden" name="fields[source]" value="{slug}">' in form, path.name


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
        if name == "index.html":
            continue
        source = (SITE / name).read_text(encoding="utf-8")
        assert source.find("</main>") < source.find('id="signup"') < source.find("<footer>"), name


def test_signup_is_not_on_held_or_archive_pages():
    for name in SKIP_PAGES:
        source = (SITE / name).read_text(encoding="utf-8")
        assert 'id="signup"' not in source, name
        assert KIT_EMBED not in source, name
        assert "app.kit.com/forms/10236979" not in source, name
        assert CSS_HREF not in source, name


def test_no_kit_embed_script_on_any_site_page():
    for page in SITE.glob("*.html"):
        source = page.read_text(encoding="utf-8")
        assert KIT_SCRIPT not in source, page.name
        assert KIT_EMBED not in source, page.name


def test_page_shell_includes_signup_for_new_research_pages():
    shell = (ROOT / "docs" / "research" / "mu" / "page_shell.html").read_text(encoding="utf-8")
    _assert_native_kit_card(shell, "page_shell.html")
    assert shell.find("</main>") < shell.find('id="signup"') < shell.find("<footer>")
