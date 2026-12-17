"""The home-page Liquidity Pulse history chart rebuilds the score in the browser
(site/js/liquidity-model.js). Keep it in step with the published latest score."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
NODE = shutil.which("node")

SCRIPT = """
const fs = require('fs');
const L = require(process.argv[1]);
const rows = L.computeHistory(L.parseCsv(fs.readFileSync(process.argv[2], 'utf8')));
const last = rows[rows.length - 1];
console.log(JSON.stringify({ n: rows.length, date: last.date, score: last.score, band: last.band }));
"""


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_js_history_latest_score_matches_published_ticker():
    ticker = json.loads((SITE / "data" / "liquidity_ticker.json").read_text())
    if ticker.get("stale") or not isinstance(ticker.get("score"), int):
        pytest.skip("ticker is stale or unavailable")
    out = subprocess.run(
        [NODE, "-e", SCRIPT, str(SITE / "js" / "liquidity-model.js"),
         str(SITE / "data" / "_raw" / "liquidity_ticker_history.csv")],
        capture_output=True, text=True, check=True,
    ).stdout
    got = json.loads(out)
    assert got["n"] > 100
    assert got["score"] == ticker["score"]
    assert got["band"] == ticker["band"]


def test_home_page_wires_history_chart():
    html = (SITE / "index.html").read_text()
    # The ticker strip (with its History button) left the home page on Dec 16, 2026;
    # the chart scripts/CSS stay wired so the chart can come back later.
    for needle in ("js/liquidity-model.js", "js/liquidity-chart.js", "css/liquidity-chart.css"):
        assert needle in html
    assert "app.kit.com/forms/10236979/subscriptions" in html
