"""Dec 16 2026 (Jared: "Trim the homepage, way too heavy").

index.html loads site/data/home_data.js (its cards, their deep dives, top pundits), not the
8+ MB data.js. These checks keep the homepage payload bounded and in step with data.js.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
sys.path.insert(0, str(ROOT / "pipeline"))

from home_bundle import (  # noqa: E402
    HOME_CARDS,
    HOME_PUNDITS,
    MAX_HOME_BUNDLE_BYTES,
    build_home_bundle,
    home_insight_ids,
    parse_dashboard_js,
    render_home_js,
)

# Everything index.html pulls on first load from site/data (scripts + fetched json), excluding
# images/charts. Was ~8.7 MB with data.js; keep it well under 1 MB.
MAX_HOME_DATA_PAYLOAD = 600_000


def _index() -> str:
    return (SITE / "index.html").read_text(encoding="utf-8")


def test_index_loads_home_bundle_not_full_data_js():
    html = _index()
    assert re.search(r'<script src="\./data/home_data\.js(\?v=\d+)?"></script>', html)
    assert not re.search(r'<script[^>]+src="\./data/data\.js', html)
    assert "./data/archive.json" not in html


def test_home_bundle_size_is_bounded():
    size = (SITE / "data" / "home_data.js").stat().st_size
    assert size <= MAX_HOME_BUNDLE_BYTES, size
    full = (SITE / "data" / "data.js").stat().st_size
    assert size * 10 < full, (size, full)


def test_homepage_first_load_data_payload_is_bounded():
    html = _index()
    files = {"data/home_data.js"}
    for m in re.finditer(r"""fetch\(\s*['"]\./((?:data/)?[\w./-]+\.json)""", html):
        files.add(m.group(1))
    # Dev-only pundits.json fallback runs only with DEBUG_SITE and an empty bundle.
    files.discard("data/pundits.json")
    total = sum((SITE / f).stat().st_size for f in files if (SITE / f).is_file())
    total += (SITE / "index.html").stat().st_size
    assert total <= MAX_HOME_DATA_PAYLOAD, (total, sorted(files))


def test_home_bundle_matches_data_js():
    full = parse_dashboard_js((SITE / "data" / "data.js").read_text(encoding="utf-8"))
    home = parse_dashboard_js((SITE / "data" / "home_data.js").read_text(encoding="utf-8"))
    assert home["homeBundle"] is True
    assert home["generatedAt"] == full["generatedAt"]
    assert home["mainContent"] == full["mainContent"]
    assert home["priceSnapshot"] == full["priceSnapshot"]
    # Homepage pundit cites are publish-filtered; names/order still match the top slice.
    assert [p.get("name") for p in home["pundits"]] == [p.get("name") for p in full["pundits"][:HOME_PUNDITS]]
    assert len(home["pundits"]) == HOME_PUNDITS
    assert "archive" not in home
    assert home["portfolio"] == {}
    for iid in home_insight_ids(full["mainContent"]):
        if iid in full["deepDives"]:
            assert home["deepDives"][iid] == full["deepDives"][iid], iid
    assert set(home["deepDives"]) <= set(full["deepDives"])
    # Regenerating from committed data.js + a real-export sidecar reproduces home_data.js.
    # pundit_appearances.json is gitignored; without it, cite regeneration cannot match.
    site_data = SITE / "data"
    if (site_data / "pundit_appearances.json").is_file():
        assert render_home_js(build_home_bundle(full, site_data_dir=site_data)) == (
            site_data / "home_data.js"
        ).read_text(encoding="utf-8")
    else:
        rebuilt = build_home_bundle(full, site_data_dir=site_data)
        assert [p.get("name") for p in rebuilt["pundits"]] == [
            p.get("name") for p in home["pundits"]
        ]


def test_build_home_bundle_keeps_only_home_items():
    insights = [
        {"id": i, "display_on_main": 1 if i < 14 else 0, "episode_release_date": f"2026-12-{i + 1:02d}"}
        for i in range(20)
    ]
    data = {
        "schemaVersion": 2, "generatedAt": "x", "chartsVersion": None,
        "priceSnapshot": {"QQQ": {"price": 1}}, "mainContent": {"insights": insights},
        "deepDives": {str(i): {"insight_id": i} for i in range(20)},
        "archive": {"insights": insights * 50}, "pundits": [{"name": str(i)} for i in range(500)],
        "suggestedTerms": [], "podcastGuests": [], "portfolio": {},
    }
    b = build_home_bundle(data)
    assert "archive" not in b
    assert len(b["pundits"]) == HOME_PUNDITS
    assert set(b["deepDives"]) == {str(i) for i in range(14)}
    ids = home_insight_ids(data["mainContent"])
    assert len(ids) == HOME_CARDS and ids[0] == "13"
    assert parse_dashboard_js(render_home_js(b)) == b


def test_homepage_cards_open_compact():
    # Dec 16 2026 (Jared, 7:16 PM CT): the compact card is now the new podcast card (thesis,
    # 3-4 bullets, one quote, Deep dive button); the full recap lives in the deep dive.
    html = _index()
    assert "renderPodcastCardHTML(insight, dateStr)" in html
    assert "#insights-container .pc-meat" in html
    assert "generatePodcastDeepDiveHTML(insight, deepDive)" in html


def test_cache_bump_covers_home_bundle(tmp_path, monkeypatch):
    import export_data

    page = tmp_path / "index.html"
    page.write_text('<script src="./data/home_data.js?v=1"></script><script src="./data/data.js?v=1"></script>')
    monkeypatch.setattr(export_data, "SITE_ROOT", tmp_path)
    export_data.bump_data_js_cache_in_site_html()
    out = page.read_text()
    assert re.search(r'\./data/home_data\.js\?v=\d{9,}', out) and re.search(r'\./data/data\.js\?v=\d{9,}', out)
    assert "?v=1\"" not in out
