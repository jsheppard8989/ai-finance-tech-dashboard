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
    pundits = [_pundit(
        "Alice",
        "Alice on Widgets",
        date="2026-12-10",
        _appearance_episodes=[
            {
                "episode_id": 10,
                "episode_title": "Alice on Widgets",
                "episode_date": "2026-12-10",
                "appearance_kind": "guest",
                "speaker_labels": ["Alice"],
            },
        ],
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] == "Alice on Widgets"
    assert out[0]["last_proof_cite"]
    assert out[0]["bio"] == "Bio"


def test_replaces_unpublished_cite_with_latest_published():
    summaries = [
        _ep(2, "Bob: Eve of Something", False, date="2026-12-20"),
        _ep(1, "Bob on Older Topic", True, date="2026-11-01", thesis="Older thesis"),
    ]
    pundits = [_pundit(
        "Bob",
        "Bob: Eve of Something",
        date="2026-12-20",
        idea="New unpublished",
        _appearance_episodes=[
            {
                "episode_id": 2,
                "episode_title": "Bob: Eve of Something",
                "episode_date": "2026-12-20",
                "appearance_kind": "guest",
                "speaker_labels": ["Bob"],
            },
            {
                "episode_id": 1,
                "episode_title": "Bob on Older Topic",
                "episode_date": "2026-11-01",
                "investment_thesis": "Older thesis",
                "appearance_kind": "guest",
                "speaker_labels": ["Bob"],
            },
        ],
    )]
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


def test_title_mention_alone_is_not_an_appearance():
    """Name in a published episode title is not a guest spot — do not cite it."""
    summaries = [
        _ep(
            431,
            "Sam Altman: Singularity Slow-Down, Emad Runs 18 Grokbots, Waymo Slashes Hardware 83% | EP #283",
            True,
            date="2026-08-27",
            podcast="Moonshots with Peter Diamandis",
        ),
        _ep(763, "Sam Altman: “We’re on the Eve of the Singularity”", False, date="2026-12-06"),
    ]
    # Current cite unpublished; catalog has a published title-mention episode.
    # Misspelled duplicate entities in the DB must not create a cite via title scan either.
    pundits = [_pundit(
        "Sam Altman",
        "Sam Altman: “We’re on the Eve of the Singularity”",
        date="2026-12-06",
        podcast="The a16z Show",
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["name"] == "Sam Altman"
    assert out[0]["last_episode_title"] is None
    assert out[0]["last_proof_cite"] is None
    assert out[0]["last_main_idea"] is None
    assert out[0]["last_proof_snippet"] is None
    assert out[0]["supporting_takeaway"] is None


def test_discussed_only_appearance_is_not_cited():
    """Panel discusses the person; they are not on the show as a guest/participant."""
    summaries = [
        _ep(
            249,
            "Pope Leo vs. AI, GPT 5.5 Beats Claude, and Sam Altman Walks Back Job Apocalypse | EP #259",
            True,
            date="2026-05-30",
            podcast="Moonshots with Peter Diamandis",
            thesis="Panel thesis about Altman",
        ),
        _ep(763, "Sam Altman: “We’re on the Eve of the Singularity”", False, date="2026-12-06"),
    ]
    pundits = [_pundit(
        "Sam Altman",
        "Sam Altman: “We’re on the Eve of the Singularity”",
        date="2026-12-06",
        _appearance_episodes=[
            {
                "episode_id": 763,
                "episode_title": "Sam Altman: “We’re on the Eve of the Singularity”",
                "episode_date": "2026-12-06",
                "podcast_name": "The a16z Show",
                "appearance_kind": "guest",
                "speaker_labels": ["Sam Altman"],
            },
            {
                "episode_id": 249,
                "episode_title": "Pope Leo vs. AI, GPT 5.5 Beats Claude, and Sam Altman Walks Back Job Apocalypse | EP #259",
                "episode_date": "2026-05-30",
                "podcast_name": "Moonshots with Peter Diamandis",
                "appearance_kind": "discussed",
                "investment_thesis": "Panel thesis about Altman",
            },
        ],
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] is None
    assert out[0]["last_main_idea"] is None


def test_clip_only_appearance_is_not_cited():
    """A played clip of the person is not an appearance on the show."""
    summaries = [
        _ep(50, "Chips in 2045 with Pushkar", True, date="2026-10-22", thesis="Clip episode thesis"),
        _ep(51, "Elon Real Interview", False, date="2026-11-01"),
    ]
    pundits = [_pundit(
        "Elon Musk",
        "Elon Real Interview",
        date="2026-11-01",
        _appearance_episodes=[
            {
                "episode_id": 50,
                "episode_title": "What will computer chips look like in 2045?",
                "episode_date": "2026-10-22",
                "appearance_kind": "clip",
                "investment_thesis": "Clip episode thesis",
            },
        ],
    )]
    # Also cover the known exclusion pair (clip played, not a guest).
    summaries[0]["episode_title"] = "What will computer chips look like in 2045?"
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] is None


def test_does_not_fuzzy_match_similar_last_names():
    # "Christian Keil" must not attach to a Paul Christiano episode via title scan.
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


def test_prefers_speaking_appearance_over_title_mention():
    summaries = [
        _ep(3, "Dana Guest Spot", True, date="2026-10-01", thesis="From appearances"),
        _ep(4, "Dana Mentioned In Title Somehow", True, date="2026-11-01", thesis="From title scan"),
    ]
    pundits = [_pundit(
        "Dana",
        "Dana: Brand New Unpublished",
        _appearance_episodes=[
            {
                "episode_id": 99,
                "episode_title": "Dana: Brand New Unpublished",
                "episode_date": "2026-12-20",
                "appearance_kind": "guest",
                "speaker_labels": ["Dana"],
            },
            {
                "episode_id": 3,
                "episode_title": "Dana Guest Spot",
                "episode_date": "2026-10-01",
                "investment_thesis": "From appearances",
                "appearance_kind": "guest",
                "speaker_labels": ["Dana"],
            },
            {
                "episode_id": 4,
                "episode_title": "Dana Mentioned In Title Somehow",
                "episode_date": "2026-11-01",
                "appearance_kind": "title_mention",
                "investment_thesis": "From title scan",
            },
        ],
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] == "Dana Guest Spot"
    assert out[0]["last_main_idea"] == "From appearances"
    assert "_appearance_episodes" not in out[0]


def test_published_title_mention_cite_is_cleared_without_speaking_appearance():
    """A card that already cites a published title-mention episode must drop that cite."""
    summaries = [
        _ep(
            431,
            "Sam Altman: Singularity Slow-Down, Emad Runs 18 Grokbots, Waymo Slashes Hardware 83% | EP #283",
            True,
            date="2026-08-27",
            podcast="Moonshots with Peter Diamandis",
            thesis="Panel thesis",
        ),
    ]
    pundits = [_pundit(
        "Sam Altman",
        "Sam Altman: Singularity Slow-Down, Emad Runs 18 Grokbots, Waymo Slashes Hardware 83% | EP #283",
        date="2026-08-27",
        podcast="Moonshots with Peter Diamandis",
        idea="Panel thesis",
        # Sidecar empty / title-only rows for a misspelled duplicate do not count.
        _appearance_episodes=[
            {
                "episode_id": 431,
                "episode_title": "Sam Altman: Singularity Slow-Down, Emad Runs 18 Grokbots, Waymo Slashes Hardware 83% | EP #283",
                "episode_date": "2026-08-27",
                "evidence": "title",
            },
        ],
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] is None
    assert out[0]["last_main_idea"] is None
    assert out[0]["last_proof_cite"] is None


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
    appearance_by_id = {
        1: [
            {
                "episode_id": 2,
                "episode_title": "Eve: Unpublished",
                "episode_date": "2026-12-20",
                "appearance_kind": "guest",
                "speaker_labels": ["Eve"],
            },
            {
                "episode_id": 1,
                "episode_title": "Eve on Published",
                "episode_date": "2026-11-01",
                "investment_thesis": "Thesis",
                "appearance_kind": "guest",
                "speaker_labels": ["Eve"],
            },
        ],
        2: [
            {
                "episode_id": 8,
                "episode_title": "Frank Published",
                "episode_date": "2026-12-19",
                "appearance_kind": "guest",
                "speaker_labels": ["Frank"],
            },
        ],
    }
    for i in range(20):
        appearance_by_id[100 + i] = [
            {
                "episode_id": 100 + i,
                "episode_title": f"P{i} ep",
                "episode_date": "2026-12-01",
                "appearance_kind": "guest",
                "speaker_labels": [f"P{i}"],
            },
        ]
    bundle = build_home_bundle(data, summaries=summaries, appearance_by_id=appearance_by_id)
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
    """Re-export must load pundit_appearances.json the same way write_home_bundle / real export does."""
    from home_bundle import write_home_bundle

    site = ROOT / "site" / "data"
    sidecar = site / "pundit_appearances.json"
    assert sidecar.is_file(), (
        "pundit_appearances.json must be present for re-export parity "
        "(real export writes this sidecar before home_data.js)"
    )
    full = parse_dashboard_js((site / "data.js").read_text(encoding="utf-8"))
    home = parse_dashboard_js((site / "home_data.js").read_text(encoding="utf-8"))
    # Same entry point as generate_website_js: write_home_bundle loads the sidecar from site/data.
    rebuilt = build_home_bundle(
        full,
        site_data_dir=site,
        appearance_by_id=json.loads(sidecar.read_text(encoding="utf-8")),
    )
    assert [p.get("name") for p in rebuilt["pundits"]] == [p.get("name") for p in home["pundits"]]
    assert [p.get("last_episode_title") for p in rebuilt["pundits"]] == [
        p.get("last_episode_title") for p in home["pundits"]
    ]
    # Full data.js roster keeps its original (possibly unpublished) cites.
    full_top = copy.deepcopy(full["pundits"][:HOME_PUNDITS])
    assert [p.get("name") for p in full_top] == [p.get("name") for p in home["pundits"]]
    # write_home_bundle must also see the sidecar (not only an explicit appearance_by_id kwarg).
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "home_data.js"
        write_home_bundle(full, out, site_data_dir=site)
        from_disk = parse_dashboard_js(out.read_text(encoding="utf-8"))
    assert [p.get("last_episode_title") for p in from_disk["pundits"]] == [
        p.get("last_episode_title") for p in home["pundits"]
    ]
