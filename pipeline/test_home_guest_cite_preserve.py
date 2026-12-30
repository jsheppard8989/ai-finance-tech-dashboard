"""Missing pundit_appearances.json must not silently wipe homepage guest cites."""
from __future__ import annotations

import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

from guest_cite_publish_filter import _CITE_FIELDS  # noqa: E402
from home_bundle import (  # noqa: E402
    build_home_bundle,
    parse_dashboard_js,
    render_home_js,
    write_home_bundle,
)
import publish_guard as g  # noqa: E402


def _pundit(pid, name, *, idea="Thesis", title="Ep Title", score=1.0):
    return {
        "id": pid,
        "name": name,
        "mention_score_decayed": score,
        "last_main_idea": idea,
        "last_episode_title": title,
        "last_podcast_name": "Show",
        "last_episode_date": "2026-12-01",
        "last_proof_cite": f"Show • 2026-12-01 • {title}",
        "last_proof_snippet": "Quote",
        "supporting_takeaway": "Take",
        "bio": "Bio",
    }


def _cleared(pid, name, *, score=1.0):
    row = _pundit(pid, name, idea=None, title=None, score=score)
    for f in _CITE_FIELDS:
        row[f] = None
    return row


def _full_data(pundits):
    return {
        "schemaVersion": 2,
        "generatedAt": "2026-12-30T00:00:00",
        "chartsVersion": None,
        "priceSnapshot": {"QQQ": {"price": 1}},
        "mainContent": {"insights": []},
        "deepDives": {},
        "suggestedTerms": [],
        "podcastGuests": [],
        "pundits": pundits,
        "portfolio": {},
        "archive": {"insights": []},
    }


def test_rebuild_without_sidecar_keeps_committed_cites(tmp_path):
    """Export without pundit_appearances.json must preserve prior home_data.js cites."""
    site = tmp_path / "data"
    site.mkdir()
    prior_pundits = [
        _pundit(78, "Martin Casado", idea="Casado thesis", title="Casado ep", score=4.9),
        _cleared(54, "Jim Bianco", score=3.4),
        _pundit(47, "Michael Howell", idea="Howell thesis", title="Howell ep", score=2.3),
    ] + [_cleared(900 + i, f"Guest {i}", score=1.0) for i in range(9)]
    assert len(prior_pundits) == 12

    prior_home = {
        "schemaVersion": 2,
        "generatedAt": "2026-12-29T00:00:00",
        "chartsVersion": None,
        "homeBundle": True,
        "priceSnapshot": {"QQQ": {"price": 1}},
        "tickerScores": [],
        "mainContent": {"insights": []},
        "deepDives": {},
        "suggestedTerms": [],
        "podcastGuests": [],
        "pundits": prior_pundits,
        "portfolio": {},
    }
    (site / "home_data.js").write_text(render_home_js(prior_home), encoding="utf-8")
    (site / "podcast_summaries.json").write_text("[]", encoding="utf-8")
    assert not (site / "pundit_appearances.json").is_file()

    # Fresh export scores differ; cite fields on source rows look filled but filter
    # would clear them without the sidecar.
    export_pundits = []
    for p in prior_pundits:
        row = dict(p)
        row["mention_score_decayed"] = round(float(p["mention_score_decayed"]) - 0.1, 2)
        if p["id"] in (78, 47):
            row["last_main_idea"] = "Would-be wiped thesis"
            row["last_episode_title"] = "Would-be wiped ep"
        export_pundits.append(row)

    buf = io.StringIO()
    with redirect_stdout(buf):
        size = write_home_bundle(_full_data(export_pundits), site / "home_data.js", site_data_dir=site)
    assert size > 0
    warn = buf.getvalue()
    assert "pundit_appearances.json" in warn
    assert "WARN" in warn.upper() or "warn" in warn

    out = parse_dashboard_js((site / "home_data.js").read_text(encoding="utf-8"))
    by_id = {p["id"]: p for p in out["pundits"]}
    assert by_id[78]["last_main_idea"] == "Casado thesis"
    assert by_id[78]["last_episode_title"] == "Casado ep"
    assert by_id[47]["last_main_idea"] == "Howell thesis"
    assert by_id[54]["last_main_idea"] is None
    # Scores still come from the fresh export, not the prior home file.
    assert by_id[78]["mention_score_decayed"] == pytest.approx(4.8)


def test_build_home_bundle_without_sidecar_preserves_prior_cites():
    prior = [_pundit(1, "A"), _cleared(2, "B")] + [_cleared(10 + i, f"X{i}") for i in range(10)]
    export = []
    for p in prior:
        row = dict(p)
        for f in _CITE_FIELDS:
            row[f] = None  # filter would leave these cleared without appearances
        export.append(row)
    bundle = build_home_bundle(
        _full_data(export),
        appearance_by_id=None,
        prior_home_pundits=prior,
    )
    assert bundle["pundits"][0]["last_main_idea"] == "Thesis"
    assert bundle["pundits"][1]["last_main_idea"] is None


def _home_js(pundits):
    body = {
        "schemaVersion": 2,
        "generatedAt": "2026-12-30T00:00:00",
        "homeBundle": True,
        "priceSnapshot": {"QQQ": {"price": 1}},
        "tickerScores": [],
        "mainContent": {"insights": []},
        "deepDives": {},
        "suggestedTerms": [],
        "podcastGuests": [],
        "pundits": pundits,
        "portfolio": {},
    }
    return render_home_js(body)


def test_publish_guard_blocks_wiped_home_guest_cites(tmp_path):
    """Without the sidecar, a home_data.js that wiped all cites vs baseline must fail."""
    site = tmp_path / "site"
    pipe = tmp_path / "pipeline"
    (site / "data").mkdir(parents=True)
    pipe.mkdir()
    (pipe / "summary_overrides.json").write_text("{}")
    (pipe / "guest_overrides.json").write_text("{}")
    (pipe / "trap_home_override.json").write_text("{}")

    cited = [_pundit(78, "Martin Casado"), _pundit(47, "Michael Howell")] + [
        _cleared(100 + i, f"G{i}") for i in range(10)
    ]
    wiped = [_cleared(p["id"], p["name"], score=p["mention_score_decayed"]) for p in cited]

    baseline_home = _home_js(cited)
    candidate_home = _home_js(wiped)
    (site / "data" / "home_data.js").write_text(candidate_home, encoding="utf-8")
    (site / "data" / "data.js").write_text(
        "const dashboardData = {\n  schemaVersion: 2,\n"
        '  generatedAt: "2026-12-30T00:00:00",\n'
        '  priceSnapshot: {"QQQ": {"price": 1}},\n'
        "  tickerScores: [],\n  archive: {\"insights\": []}\n};\n",
        encoding="utf-8",
    )
    (site / "trap-map.html").write_text(
        '<details class="ev" id="tsla"></details>'
        "<script>(function(){function o(){var h=decodeURIComponent((location.hash||'').slice(1));"
        "if(!h)return;var e=document.getElementById(h);if(e&&e.tagName==='DETAILS'){e.open=true;"
        "e.scrollIntoView();}}window.addEventListener('hashchange',o);o();})();</script>"
    )
    assert not (site / "data" / "pundit_appearances.json").is_file()

    baselines = {
        "HEAD": {
            "trap-map.html": (site / "trap-map.html").read_text(encoding="utf-8"),
            "data/home_data.js": baseline_home,
            "data/data.js": (site / "data" / "data.js").read_text(encoding="utf-8"),
        }
    }
    ok, reasons = g.run_publish_guard(site, pipe, tmp_path, baselines=baselines)
    assert ok is False
    assert any("guest cite" in r.lower() or "homepage guest" in r.lower() or "home_data" in r.lower()
               for r in reasons), reasons


def test_publish_guard_allows_preserved_cites_without_sidecar(tmp_path):
    site = tmp_path / "site"
    pipe = tmp_path / "pipeline"
    (site / "data").mkdir(parents=True)
    pipe.mkdir()
    (pipe / "summary_overrides.json").write_text("{}")
    (pipe / "guest_overrides.json").write_text("{}")
    (pipe / "trap_home_override.json").write_text("{}")

    cited = [_pundit(78, "Martin Casado"), _pundit(47, "Michael Howell")] + [
        _cleared(100 + i, f"G{i}") for i in range(10)
    ]
    home = _home_js(cited)
    (site / "data" / "home_data.js").write_text(home, encoding="utf-8")
    (site / "data" / "data.js").write_text(
        "const dashboardData = {\n  schemaVersion: 2,\n"
        '  generatedAt: "2026-12-30T00:00:00",\n'
        '  priceSnapshot: {"QQQ": {"price": 1}},\n'
        "  tickerScores: [],\n  archive: {\"insights\": []}\n};\n",
        encoding="utf-8",
    )
    (site / "trap-map.html").write_text(
        '<details class="ev" id="tsla"></details>'
        "<script>(function(){function o(){var h=decodeURIComponent((location.hash||'').slice(1));"
        "if(!h)return;var e=document.getElementById(h);if(e&&e.tagName==='DETAILS'){e.open=true;"
        "e.scrollIntoView();}}window.addEventListener('hashchange',o);o();})();</script>"
    )
    baselines = {
        "HEAD": {
            "trap-map.html": (site / "trap-map.html").read_text(encoding="utf-8"),
            "data/home_data.js": home,
            "data/data.js": (site / "data" / "data.js").read_text(encoding="utf-8"),
        }
    }
    ok, reasons = g.run_publish_guard(site, pipe, tmp_path, baselines=baselines)
    assert ok is True, reasons


def _summaries(n_true: int, n_false: int = 0, n_null: int = 0):
    rows = []
    i = 1
    for _ in range(n_true):
        rows.append({"id": i, "episode_title": f"T{i}", "publish": True}); i += 1
    for _ in range(n_false):
        rows.append({"id": i, "episode_title": f"F{i}", "publish": False}); i += 1
    for _ in range(n_null):
        rows.append({"id": i, "episode_title": f"N{i}"}); i += 1
    return rows


def _guard_site(tmp_path, summaries, baseline_summaries=None):
    site = tmp_path / "site"
    pipe = tmp_path / "pipeline"
    (site / "data").mkdir(parents=True)
    pipe.mkdir()
    (pipe / "summary_overrides.json").write_text("{}")
    (pipe / "guest_overrides.json").write_text("{}")
    (pipe / "trap_home_override.json").write_text("{}")
    (site / "data" / "podcast_summaries.json").write_text(json.dumps(summaries), encoding="utf-8")
    (site / "data" / "data.js").write_text(
        "const dashboardData = {\n  schemaVersion: 2,\n"
        '  generatedAt: "2026-12-30T00:00:00",\n'
        '  priceSnapshot: {"QQQ": {"price": 1}},\n'
        "  tickerScores: [],\n  archive: {\"insights\": []}\n};\n",
        encoding="utf-8",
    )
    (site / "trap-map.html").write_text(
        '<details class="ev" id="tsla"></details>'
        "<script>(function(){function o(){var h=decodeURIComponent((location.hash||'').slice(1));"
        "if(!h)return;var e=document.getElementById(h);if(e&&e.tagName==='DETAILS'){e.open=true;"
        "e.scrollIntoView();}}window.addEventListener('hashchange',o);o();})();</script>"
    )
    base_text = json.dumps(baseline_summaries if baseline_summaries is not None else summaries)
    baselines = {
        "HEAD": {
            "trap-map.html": (site / "trap-map.html").read_text(encoding="utf-8"),
            "data/data.js": (site / "data" / "data.js").read_text(encoding="utf-8"),
            "data/podcast_summaries.json": base_text,
        }
    }
    return site, pipe, baselines


def test_publish_guard_blocks_publish_true_wiped_to_zero(tmp_path):
    site, pipe, baselines = _guard_site(
        tmp_path,
        summaries=_summaries(0, n_false=3, n_null=100),
        baseline_summaries=_summaries(178, n_false=82, n_null=350),
    )
    ok, reasons = g.run_publish_guard(site, pipe, tmp_path, baselines=baselines)
    assert ok is False
    assert any("publish: true" in r.lower() or "publish true" in r.lower() for r in reasons), reasons


def test_publish_guard_blocks_publish_true_drop_over_20pct(tmp_path):
    # baseline 100 true -> 20% floor is 80; 79 must block
    site, pipe, baselines = _guard_site(
        tmp_path,
        summaries=_summaries(79, n_false=10, n_null=10),
        baseline_summaries=_summaries(100, n_false=10, n_null=10),
    )
    ok, reasons = g.run_publish_guard(site, pipe, tmp_path, baselines=baselines)
    assert ok is False
    assert any("publish" in r.lower() and ("20" in r or "drop" in r.lower()) for r in reasons), reasons


def test_publish_guard_allows_small_publish_true_drop(tmp_path):
    site, pipe, baselines = _guard_site(
        tmp_path,
        summaries=_summaries(90, n_false=10, n_null=10),
        baseline_summaries=_summaries(100, n_false=10, n_null=10),
    )
    ok, reasons = g.run_publish_guard(site, pipe, tmp_path, baselines=baselines)
    assert ok is True, reasons
