"""Regression checks: Kit signups retired, one LinkedIn "connect" box at the bottom of the home page.

Dec 16 2026 (Jared, decisions.md 18:59 CT): email signups are retired; one "open to connect"-style
box at the bottom of the main page. 7:05 PM CT update (Jared/Wendy, via parent): no Kit form and no
email input at all; the connect box links to Jared's LinkedIn, and LinkedIn is linked in the header.

Exception: site/power-bottleneck.html is frozen and still carries its old Kit signup card. It is left
untouched until Jared decides, so it is excluded from the "no Kit" checks below.
"""
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"

LINKEDIN = "https://www.linkedin.com/in/jared-sheppard-8268374"
KIT_EMBED = "scarcity-abundance.kit.com"
KIT_SCRIPT = (
    '<script async data-uid="7ac38e24ff" '
    'src="https://scarcity-abundance.kit.com/7ac38e24ff/index.js"></script>'
)
CSS_HREF = "./css/signup-card.css"
HERO = "AI, finance and tech research, built and run by a team of bots."
ABOUT = (
    "This site is Jared Sheppard's research desk, run by a team of AI bots he directs. The bots find the podcasts worth reading, write the summaries and research, check each other's work and publish it here; Jared sets the questions and signs off. The focus is where AI, energy and finance meet: what is getting scarce, and what is getting abundant."
)
CONNECT_HEADING = "Same questions? Different bots? Let's compare notes."

FROZEN_PAGES = ["power-bottleneck.html"]
RETIRED_PAGES = [
    "trades.html",
    "googl-call-spread.html",
    "tlt-call-spread.html",
    "lrcx-paid-to-wait.html",
    "mu-memory-cycle.html",
]
OTHER_PAGES = ["stranded-chips.html", "ai-borrowers.html", "compute-thesis.html", "healthcare.html", "qqq-filter.html", "archive.html", "debait.html"] + RETIRED_PAGES
ALL_PAGES = ["index.html"] + FROZEN_PAGES + OTHER_PAGES
NON_FROZEN_PAGES = ["index.html"] + OTHER_PAGES

KIT_MARKERS = (
    "10236979", "kit.com", "convertkit", "ck.page", "data-sv-form", "data-uid=\"7ac38e24ff\"",
    'type="email"', 'name="email_address"', 'id="signup-email"', CSS_HREF,
)
PROMPT_MARKERS = (
    "get new research by email",
    "in your inbox",
    "sign up by email",
    "unsubscribe anytime",
    "to-signup",
    "join the newsletter",
    "get weekly emails",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _connect_card(source: str) -> str:
    return source.split('id="signup"', 1)[1].split("</section>", 1)[0]


def test_page_inventory_is_known():
    pages = sorted(p.name for p in SITE.glob("*.html"))
    assert set(pages) == set(ALL_PAGES), "new site page: add it to OTHER_PAGES so it is checked for Kit forms"


def test_no_kit_or_email_signup_on_any_non_frozen_page():
    for name in NON_FROZEN_PAGES:
        low = _read(SITE / name).lower()
        for marker in KIT_MARKERS:
            if name == "index.html" and marker == CSS_HREF:
                continue  # the home connect box reuses the card styling; power page (frozen) still uses it too
            assert marker.lower() not in low, (name, marker)
        assert "<form" not in low or "kit" not in low, name


def test_no_inbox_or_newsletter_prompts_on_any_non_frozen_page():
    for name in NON_FROZEN_PAGES:
        low = _read(SITE / name).lower()
        for marker in PROMPT_MARKERS:
            assert marker not in low, (name, marker)


def test_no_kit_forms_in_site_scripts():
    for js in (SITE / "js").glob("*.js"):
        low = _read(js).lower()
        for marker in ("kit.com", "10236979", "convertkit", "inbox", "sign up by email", "to-signup"):
            assert marker not in low, (js.name, marker)


def test_home_has_one_connect_box_linking_to_linkedin():
    source = _read(SITE / "index.html")
    assert source.count('id="signup"') == 1
    card = _connect_card(source)
    assert CONNECT_HEADING in card
    assert f'href="{LINKEDIN}"' in card
    assert "<form" not in card and "<input" not in card
    assert "trade" not in card.lower()
    assert not re.search(r"subscrib|newsletter|unsubscribe|inbox", card, re.I)


def test_home_connect_box_is_at_the_bottom_not_above_the_fold():
    source = _read(SITE / "index.html")
    signup_at = source.find('id="signup"')
    assert signup_at != -1
    for marker in ("<h1", 'id="market-commentary"', '<div class="grid">', 'class="disclaimer"'):
        at = source.find(marker)
        assert 0 < at < signup_at, marker
    tail = source[source.find("</section>", signup_at) + len("</section>"):]
    tail = tail[: tail.find("<!-- Chart Modal -->")]
    assert 'class="back-to-top"' in tail
    assert "<section" not in tail and 'class="card' not in tail


def test_home_header_nav_links_linkedin():
    source = _read(SITE / "index.html")
    nav = source.split('<nav class="site-nav"', 1)[1].split("</nav>", 1)[0]
    assert f'href="{LINKEDIN}"' in nav
    # hero wording: h1 kept. Dec 16 2026, 9:49 PM CT (Jared): hero tagline and About block removed;
    # the About text is merged into the "How this site is built" blurb (checked in test_pipeline_strip.py).
    assert "<h1>AI, Finance, Tech: Scarcity &amp; Abundance</h1>" in source
    assert f'<p class="subtitle">{HERO}</p>' not in source
    assert 'id="about"' not in source


def test_no_kit_embed_script_on_any_site_page():
    for page in SITE.glob("*.html"):
        source = _read(page)
        assert KIT_SCRIPT not in source, page.name
        assert KIT_EMBED not in source, page.name


def test_page_shell_template_has_no_signup():
    shell = _read(ROOT / "docs" / "research" / "mu" / "page_shell.html").lower()
    for marker in KIT_MARKERS + PROMPT_MARKERS:
        assert marker.lower() not in shell, marker


def test_exported_commentary_has_no_signup_section(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / "pipeline"))
    import export_commentary as ec

    out = tmp_path / "latest.json"
    baked = tmp_path / "index.html"
    baked.write_text(_read(SITE / "index.html"), encoding="utf-8")
    ec.main(["--out", str(out), "--bake", str(baked)])
    for text in (out.read_text(encoding="utf-8"), baked.read_text(encoding="utf-8")):
        assert "Get new research by email" not in text
        assert "signup form" not in text.lower()
