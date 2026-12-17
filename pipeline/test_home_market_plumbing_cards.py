"""Regression checks for retired home-page market plumbing cards and liquidity ticker."""
from pathlib import Path


HOME = Path(__file__).resolve().parents[1] / "site" / "index.html"


def test_home_page_omits_retired_cards_and_liquidity_ticker():
    source = HOME.read_text(encoding="utf-8")

    assert 'id="curve-widget"' not in source
    assert 'id="compute-forward-widget"' not in source
    assert 'id="compute-forward-chart"' not in source
    assert 'id="treasury-widget"' not in source
    assert 'id="treasury-expand"' not in source
    # Liquidity Pulse ticker taken off the homepage Dec 16, 2026 (kept for later).
    assert 'id="liquidity-ticker"' not in source
