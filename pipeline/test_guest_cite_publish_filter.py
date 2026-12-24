"""Homepage guest-card cites must use publish=true episodes only."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

from guest_cite_publish_filter import (  # noqa: E402
    apply_home_guest_cite_filter,
    build_publish_catalog,
    cite_is_published,
    filter_home_pundit_cites,
)
from home_bundle import HOME_PUNDITS, build_home_bundle, parse_dashboard_js  # noqa: E402


def _pundit(name, title, **kw):
    row = {
        "id": kw.pop("id", hash(name) % 10000),
        "name": name,
        "last_episode_title": title,
        "last_podcast_name": kw.pop("podcast", "Show"),
        "last_episode_date": kw.pop("date", "2026-12-20"),
        "last_proof_cite": kw.pop("cite", f"Show • 2026-12-20 • {title}"),
        "last_proof_snippet": kw.pop("snippet", "A quote."),
        "last_main_idea": kw.pop("idea", "A thesis."),
        "supporting_takeaway": kw.pop("takeaway", "Extra."),
        "mention_score": 2,
        "mention_score_decayed": 1.5,
        "bio": "Bio",
        "known_for": "Known",
    }
    row.update(kw)
    return row


def _ep(eid, title, publish, date="2026-12-01", podcast="Show", thesis="Thesis"):
    return {
        "id": eid,
        "episode_title": title,
        "podcast_name": podcast,
        "episode_date": date,
        "publish": publish,
        "investment_thesis": thesis,
        "key_takeaways": ["First takeaway", "Second"],
    }


def test_keeps_published_cite_unchanged():
    summaries = [_ep(10, "Alice on Widgets", True, date="2026-12-10")]
    pundits = [_pundit("Alice", "Alice on Widgets", date="2026-12-10")]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] == "Alice on Widgets"
    assert out[0]["last_proof_cite"]
    assert out[0]["bio"] == "Bio"


def test_replaces_unpublished_cite_with_latest_published():
    summaries = [
        _ep(2, "Bob: Eve of Something", False, date="2026-12-20"),
        _ep(1, "Bob on Older Topic", True, date="2026-11-01", thesis="Older thesis"),
    ]
    pundits = [_pundit("Bob", "Bob: Eve of Something", date="2026-12-20", idea="New unpublished")]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] == "Bob on Older Topic"
    assert out[0]["last_episode_date"] == "2026-11-01"
    assert out[0]["last_main_idea"] == "Older thesis"
    assert "Bob on Older Topic" in (out[0]["last_proof_cite"] or "")
    assert out[0]["last_proof_snippet"] is None  # snippet was from unpublished ep
    assert out[0]["name"] == "Bob"
    assert out[0]["mention_score_decayed"] == 1.5


def test_drops_cite_when_no_published_episode():
    summaries = [_ep(5, "Carol Only Once", False, date="2026-12-15")]
    pundits = [_pundit("Carol", "Carol Only Once")]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["name"] == "Carol"
    assert out[0]["last_episode_title"] is None
    assert out[0]["last_podcast_name"] is None
    assert out[0]["last_episode_date"] is None
    assert out[0]["last_proof_cite"] is None
    assert out[0]["last_proof_snippet"] is None
    assert out[0]["last_main_idea"] is None
    assert out[0]["bio"] == "Bio"
    assert out[0]["known_for"] == "Known"


def test_held_out_title_not_in_catalog_is_unpublished():
    # New episodes held by the gate never appear in summaries/archive.
    summaries = [_ep(9, "Someone Else", True)]
    pundits = [_pundit("Melvin Johnson", "Gemini Is at the Frontier. Now Comes the Product Race.")]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] is None


def test_does_not_match_name_only_in_summary_body():
    summaries = [
        _ep(7, "Unrelated Title About Safety", True, date="2026-12-01"),
    ]
    summaries[0]["summary"] = "Meanwhile Sam Altman was in San Francisco."
    pundits = [_pundit("Sam Altman", "Sam Altman: Unpublished", date="2026-12-20")]
    catalog = build_publish_catalog(summaries)
    # Force unpublished current cite
    assert not cite_is_published("Sam Altman: Unpublished", catalog)
    out = filter_home_pundit_cites(pundits, catalog)
    assert out[0]["last_episode_title"] is None


def test_does_not_fuzzy_match_similar_last_names():
    # "Christian Keil" must not attach to a Paul Christiano episode.
    summaries = [
        _ep(
            11,
            "Paul Christiano – We could be 12 months away from AIs that can overthrow the government",
            True,
            date="2026-11-16",
        ),
        _ep(12, "The Big Ideas Shaping 2027", False, date="2026-12-16"),
    ]
    pundits = [_pundit("Christian Keil", "The Big Ideas Shaping 2027")]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] is None


def test_prefers_appearance_list_over_title_scan():
    summaries = [
        _ep(3, "Dana Guest Spot", True, date="2026-10-01", thesis="From appearances"),
        _ep(4, "Dana Mentioned In Title Somehow", True, date="2026-11-01", thesis="From title scan"),
    ]
    pundits = [_pundit(
        "Dana",
        "Dana: Brand New Unpublished",
        _appearance_episodes=[
            {"episode_id": 99, "episode_title": "Dana: Brand New Unpublished", "episode_date": "2026-12-20"},
            {"episode_id": 3, "episode_title": "Dana Guest Spot", "episode_date": "2026-10-01",
             "investment_thesis": "From appearances"},
        ],
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] == "Dana Guest Spot"
    assert out[0]["last_main_idea"] == "From appearances"
    assert "_appearance_episodes" not in out[0]


def test_home_bundle_filters_pundits_not_full_roster():
    summaries = [
        _ep(1, "Eve on Published", True, date="2026-11-01"),
        _ep(2, "Eve: Unpublished", False, date="2026-12-20"),
    ]
    full_pundits = [
        _pundit("Eve", "Eve: Unpublished", id=1, date="2026-12-20"),
        _pundit("Frank", "Frank Published", id=2, date="2026-12-19"),
    ]
    summaries.append(_ep(8, "Frank Published", True, date="2026-12-19"))
    data = {
        "schemaVersion": 2,
        "generatedAt": "t",
        "chartsVersion": None,
        "priceSnapshot": {},
        "mainContent": {"insights": []},
        "deepDives": {},
        "archive": {"insights": []},
        "pundits": full_pundits + [_pundit(f"P{i}", f"P{i} ep", id=100 + i) for i in range(20)],
        "suggestedTerms": [],
        "podcastGuests": [],
        "portfolio": {},
    }
    # Mark filler cites published so they do not all clear.
    for i in range(20):
        summaries.append(_ep(100 + i, f"P{i} ep", True))
    bundle = build_home_bundle(data, summaries=summaries)
    assert len(bundle["pundits"]) == HOME_PUNDITS
    assert bundle["pundits"][0]["name"] == "Eve"
    assert bundle["pundits"][0]["last_episode_title"] == "Eve on Published"
    # Full roster input unchanged (filter deep-copies).
    assert data["pundits"][0]["last_episode_title"] == "Eve: Unpublished"


@pytest.mark.skipif(
    not (ROOT / "site" / "data" / "home_data.js").is_file(),
    reason="committed site data not present",
)
def test_live_home_pundits_all_cites_are_publish_true_or_empty():
    site = ROOT / "site" / "data"
    home = parse_dashboard_js((site / "home_data.js").read_text(encoding="utf-8"))
    summaries = json.loads((site / "podcast_summaries.json").read_text(encoding="utf-8"))
    archive = json.loads((site / "archive.json").read_text(encoding="utf-8"))
    catalog = build_publish_catalog(summaries, archive)
    for p in home.get("pundits") or []:
        title = (p.get("last_episode_title") or "").strip()
        if not title:
            continue
        assert cite_is_published(title, catalog), (p.get("name"), title)


@pytest.mark.skipif(
    not (ROOT / "site" / "data" / "data.js").is_file(),
    reason="committed site data not present",
)
def test_reexport_home_bundle_matches_committed_home_pundit_cites():
    site = ROOT / "site" / "data"
    full = parse_dashboard_js((site / "data.js").read_text(encoding="utf-8"))
    home = parse_dashboard_js((site / "home_data.js").read_text(encoding="utf-8"))
    rebuilt = build_home_bundle(full, site_data_dir=site)
    assert [p.get("name") for p in rebuilt["pundits"]] == [p.get("name") for p in home["pundits"]]
    assert [p.get("last_episode_title") for p in rebuilt["pundits"]] == [
        p.get("last_episode_title") for p in home["pundits"]
    ]
    # Full data.js roster keeps its original (possibly unpublished) cites.
    full_top = copy.deepcopy(full["pundits"][:HOME_PUNDITS])
    assert [p.get("name") for p in full_top] == [p.get("name") for p in home["pundits"]]
