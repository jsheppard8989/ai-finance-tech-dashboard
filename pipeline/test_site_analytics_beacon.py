"""Every public page (and the new-piece template) carries the Cloudflare Web Analytics beacon."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = sorted((ROOT / "site").glob("*.html")) + [ROOT / "docs" / "research" / "mu" / "page_shell.html"]
SRC = "https://static.cloudflareinsights.com/beacon.min.js"
TOKEN_RE = re.compile(r'data-cf-beacon=\'\{"token": "([^"]+)"\}\'')


def test_every_page_has_exactly_one_beacon_with_a_placeholder_or_real_token():
    for page in PAGES:
        source = page.read_text(encoding="utf-8")
        assert source.count(SRC) == 1, page.name
        match = TOKEN_RE.search(source)
        assert match, page.name
        token = match.group(1)
        # TODO (Jared/Wendy): swap the placeholder for the real Cloudflare Web Analytics token on every page.
        assert token == "CF_BEACON_TOKEN_PLACEHOLDER" or re.fullmatch(r"[0-9a-f]{32}", token), (page.name, token)
        assert source.find(SRC) < source.rfind("</body>"), page.name


def test_all_pages_use_the_same_token():
    tokens = {TOKEN_RE.search(p.read_text(encoding="utf-8")).group(1) for p in PAGES}
    assert len(tokens) == 1, tokens
