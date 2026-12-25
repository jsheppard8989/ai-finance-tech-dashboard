"""Homepage guest-card cites must use publish=true speaking appearances only."""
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
    is_speaking_guest_appearance,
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


def _export_appearance(eid, title, *, date="2026-12-01", podcast="Show",
                       evidence="show_notes", thesis=None, show_notes=None):
    """Row shaped like the real export's pundit_appearances.json entries."""
    row = {
        "episode_id": eid,
        "episode_title": title,
        "podcast_name": podcast,
        "episode_date": date,
        "evidence": evidence,
        "speaker_labels": [],
    }
    if thesis is not None:
        row["investment_thesis"] = thesis
    if show_notes is not None:
        row["show_notes"] = show_notes
    return row


def test_keeps_published_cite_unchanged():
    summaries = [_ep(10, "Alice on Widgets", True, date="2026-12-10")]
    pundits = [_pundit(
        "Alice",
        "Alice on Widgets",
        date="2026-12-10",
        _appearance_episodes=[
            _export_appearance(10, "Alice on Widgets", date="2026-12-10", evidence="show_notes"),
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
            _export_appearance(2, "Bob: Eve of Something", date="2026-12-20", evidence="show_notes"),
            _export_appearance(
                1, "Bob on Older Topic", date="2026-11-01",
                evidence="show_notes", thesis="Older thesis",
            ),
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
    assert not cite_is_published("Sam Altman: Unpublished", catalog)
    out = filter_home_pundit_cites(pundits, catalog)
    assert out[0]["last_episode_title"] is None


def test_export_show_notes_evidence_counts_as_speaking_guest():
    """Real export tags Casado/Howell/etc. evidence=show_notes with empty speaker_labels."""
    ep = _export_appearance(
        645,
        "Martin Casado on Frontier Model Economics, AI's Slowdown, and the Cursor Deal - [Invest Like the Best, EP.498]",
        date="2026-11-04",
        podcast="Invest Like the Best with Patrick O'Shaughnessy",
        evidence="show_notes",
    )
    assert is_speaking_guest_appearance("Martin Casado", ep) is True


def test_real_export_guest_notes_with_discuss_still_count():
    """Generic 'discuss' in guest intros must not clear real speaking appearances.

    Wording taken from the real sidecar dry-run on head 0ceacf5c.
    """
    kept = [
        (
            "Carson Block",
            716,
            "Why Nvidia’s China Problems May Go Beyond Jensen Huang | Carson Block",
            "Max Wiethe sits down with Muddy Waters Capital founder Carson Block to discuss "
            "alleged China-linked chip smuggling and national-security risk.",
        ),
        (
            "David Sinclair",
            737,
            "Can the GLP-1 Market Outpace the AI Market? Inside the Coming Longevity Boom With David Sinclair | #317",
            "The mates sit down with David Sinclair to discuss whether longevity can outpace AI.",
        ),
        (
            "Dylan Patel",
            702,
            "EMERGENCY POD: Jensen Out, MATCH Act In? With Dylan Patel",
            "Jordan Schneider, Dylan Patel, and Jordan Nanos of SemiAnalysis record an emergency pod "
            "on Jensen and the MATCH Act.",
        ),
        (
            "Benedict Evans",
            779,
            "The Missing Layer Between AI Models and Real Work | Benedict Evans & Steven Sinofsky",
            "Erik Torenberg is in conversation with Benedict Evans & Steven Sinofsky to discuss "
            "the missing layer between AI models and real work.",
        ),
        (
            "Martin Casado",
            645,
            "Martin Casado on Frontier Model Economics, AI's Slowdown, and the Cursor Deal - [Invest Like the Best, EP.498]",
            "Patrick sits down with Martin Casado to discuss frontier model economics and the Cursor deal.",
        ),
        (
            "Michael Every",
            649,
            "MacroVoices #557 Michael Every: The Blue Tsunami Lands on Markets... and Geopolitics",
            "Erik Townsend welcomes Michael Every to discuss the blue tsunami, markets, and geopolitics.",
        ),
        (
            "Michael Howell",
            801,
            "Michael Howell: AI CapEx is Sucking Global Liquidity Out of The Monetary System, Q2 2027 is When I Think Liquidity Will Bottom",
            "Jack Farley interviews Michael Howell about AI CapEx and global liquidity.",
        ),
    ]
    for name, eid, title, notes in kept:
        ep = _export_appearance(
            eid, title, evidence="show_notes", show_notes=notes, date="2026-11-01",
        )
        assert is_speaking_guest_appearance(name, ep) is True, (name, eid)


def test_export_title_evidence_is_not_speaking_guest():
    """Real export tags Moonshots panel billing as evidence=title."""
    for eid, title, date in (
        (431, "Sam Altman: Singularity Slow-Down, Emad Runs 18 Grokbots, Waymo Slashes Hardware 83% | EP #283", "2026-08-27"),
        (249, "Pope Leo vs. AI, GPT 5.5 Beats Claude, and Sam Altman Walks Back Job Apocalypse | EP #259", "2026-05-30"),
        (561, "Why Altman Says \"Accept Some Bad Things Happening\" and What It Means for AI Safety | MOONSHOTS #301", "2026-10-07"),
    ):
        ep = _export_appearance(
            eid, title, date=date, podcast="Moonshots with Peter Diamandis", evidence="title",
        )
        assert is_speaking_guest_appearance("Sam Altman", ep) is False, title


def test_altman_moonshots_topic_and_clip_notes_rejected():
    """Topic framing / clip framing of Altman is not an on-show appearance."""
    rejected = [
        (
            249,
            "Pope Leo vs. AI, GPT 5.5 Beats Claude, and Sam Altman Walks Back Job Apocalypse | EP #259",
            "The panel discusses Sam Altman's views and reacts to his comments this week.",
        ),
        (
            431,
            "Sam Altman: Singularity Slow-Down, Emad Runs 18 Grokbots, Waymo Slashes Hardware 83% | EP #283",
            "Peter and the mates react to Sam Altman's warning and play a clip of Sam Altman.",
        ),
        (
            561,
            "Why Altman Says \"Accept Some Bad Things Happening\" and What It Means for AI Safety | MOONSHOTS #301",
            "A video of Sam Altman is played while the panel talks about AI safety.",
        ),
    ]
    for eid, title, notes in rejected:
        ep = _export_appearance(
            eid, title, podcast="Moonshots with Peter Diamandis",
            evidence="show_notes", show_notes=notes,
        )
        assert is_speaking_guest_appearance("Sam Altman", ep) is False, title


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
    # No sidecar / title-scan must not invent a cite (incl. misspelled duplicate entities).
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
    """Panel discusses the person in show notes; they are not a guest/participant."""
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
            _export_appearance(
                763,
                "Sam Altman: “We’re on the Eve of the Singularity”",
                date="2026-12-06",
                podcast="The a16z Show",
                evidence="show_notes",
                show_notes="My guest today is Sam Altman, CEO of OpenAI.",
            ),
            _export_appearance(
                249,
                "Pope Leo vs. AI, GPT 5.5 Beats Claude, and Sam Altman Walks Back Job Apocalypse | EP #259",
                date="2026-05-30",
                podcast="Moonshots with Peter Diamandis",
                evidence="show_notes",
                thesis="Panel thesis about Altman",
                show_notes="The panel discusses Sam Altman and reacts to his comments this week.",
            ),
        ],
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    # 763 is speaking but unpublished; 249 is discussed-only — clear.
    assert out[0]["last_episode_title"] is None
    assert out[0]["last_main_idea"] is None


def test_clip_only_appearance_is_not_cited():
    """A played clip of the person is not an appearance on the show."""
    summaries = [
        _ep(50, "What will computer chips look like in 2045?", True, date="2026-10-22",
            thesis="Clip episode thesis"),
        _ep(51, "Elon Real Interview", False, date="2026-11-01"),
    ]
    pundits = [_pundit(
        "Elon Musk",
        "Elon Real Interview",
        date="2026-11-01",
        _appearance_episodes=[
            _export_appearance(
                50,
                "What will computer chips look like in 2045?",
                date="2026-10-22",
                evidence="show_notes",
                thesis="Clip episode thesis",
                show_notes="Dwarkesh plays a clip of Elon Musk on Terafab.",
            ),
        ],
    )]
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


def test_prefers_show_notes_guest_over_title_mention():
    summaries = [
        _ep(3, "Dana Guest Spot", True, date="2026-10-01", thesis="From appearances"),
        _ep(4, "Dana Mentioned In Title Somehow", True, date="2026-11-01", thesis="From title scan"),
    ]
    pundits = [_pundit(
        "Dana",
        "Dana: Brand New Unpublished",
        _appearance_episodes=[
            _export_appearance(99, "Dana: Brand New Unpublished", date="2026-12-20", evidence="show_notes"),
            _export_appearance(
                3, "Dana Guest Spot", date="2026-10-01",
                evidence="show_notes", thesis="From appearances",
            ),
            _export_appearance(
                4, "Dana Mentioned In Title Somehow", date="2026-11-01",
                evidence="title", thesis="From title scan",
            ),
        ],
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] == "Dana Guest Spot"
    assert out[0]["last_main_idea"] == "From appearances"
    assert "_appearance_episodes" not in out[0]


def test_altman_moonshots_title_rows_cleared_like_real_export():
    """Altman sidecar from real export: 763 show_notes (unpublished), 249/70 title — cite clears."""
    summaries = [
        _ep(763, "Sam Altman: “We’re on the Eve of the Singularity”", False, date="2026-12-06",
            podcast="The a16z Show"),
        _ep(
            249,
            "Pope Leo vs. AI, GPT 5.5 Beats Claude, and Sam Altman Walks Back Job Apocalypse | EP #259",
            True, date="2026-05-30", podcast="Moonshots with Peter Diamandis",
        ),
        _ep(
            431,
            "Sam Altman: Singularity Slow-Down, Emad Runs 18 Grokbots, Waymo Slashes Hardware 83% | EP #283",
            True, date="2026-08-27", podcast="Moonshots with Peter Diamandis",
        ),
        _ep(
            561,
            "Why Altman Says \"Accept Some Bad Things Happening\" and What It Means for AI Safety | MOONSHOTS #301",
            True, date="2026-10-07", podcast="Moonshots with Peter Diamandis",
        ),
    ]
    pundits = [_pundit(
        "Sam Altman",
        "Sam Altman: “We’re on the Eve of the Singularity”",
        date="2026-12-06",
        podcast="The a16z Show",
        id=73,
        _appearance_episodes=[
            _export_appearance(
                763, "Sam Altman: “We’re on the Eve of the Singularity”",
                date="2026-12-06", podcast="The a16z Show", evidence="show_notes",
            ),
            _export_appearance(
                249,
                "Pope Leo vs. AI, GPT 5.5 Beats Claude, and Sam Altman Walks Back Job Apocalypse | EP #259",
                date="2026-05-30", podcast="Moonshots with Peter Diamandis", evidence="title",
            ),
            _export_appearance(
                70, "Some Older Moonshots Title Mentioning Altman",
                date="2026-03-01", podcast="Moonshots with Peter Diamandis", evidence="title",
            ),
        ],
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] is None
    assert out[0]["last_main_idea"] is None
    assert out[0]["last_proof_cite"] is None


def test_casado_show_notes_export_row_keeps_published_cite():
    title = (
        "Martin Casado on Frontier Model Economics, AI's Slowdown, and the Cursor Deal "
        "- [Invest Like the Best, EP.498]"
    )
    summaries = [
        _ep(900, "Martin Casado: Go Find the Frontier | Dialectic", False, date="2026-12-19"),
        _ep(645, title, True, date="2026-11-04",
            podcast="Invest Like the Best with Patrick O'Shaughnessy", thesis="Casado thesis"),
    ]
    pundits = [_pundit(
        "Martin Casado",
        "Martin Casado: Go Find the Frontier | Dialectic",
        date="2026-12-19",
        id=78,
        _appearance_episodes=[
            _export_appearance(
                900, "Martin Casado: Go Find the Frontier | Dialectic",
                date="2026-12-19", evidence="show_notes",
            ),
            _export_appearance(
                645, title, date="2026-11-04",
                podcast="Invest Like the Best with Patrick O'Shaughnessy",
                evidence="show_notes", thesis="Casado thesis",
            ),
        ],
    )]
    out = apply_home_guest_cite_filter(pundits, summaries=summaries)
    assert out[0]["last_episode_title"] == title
    assert out[0]["last_episode_date"] == "2026-11-04"
    assert out[0]["last_main_idea"] == "Casado thesis"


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
    for i in range(20):
        summaries.append(_ep(100 + i, f"P{i} ep", True))
    appearance_by_id = {
        1: [
            _export_appearance(2, "Eve: Unpublished", date="2026-12-20", evidence="show_notes"),
            _export_appearance(1, "Eve on Published", date="2026-11-01", evidence="show_notes",
                               thesis="Thesis"),
        ],
        2: [
            _export_appearance(8, "Frank Published", date="2026-12-19", evidence="show_notes"),
        ],
    }
    for i in range(20):
        appearance_by_id[100 + i] = [
            _export_appearance(100 + i, f"P{i} ep", date="2026-12-01", evidence="show_notes"),
        ]
    bundle = build_home_bundle(data, summaries=summaries, appearance_by_id=appearance_by_id)
    assert len(bundle["pundits"]) == HOME_PUNDITS
    assert bundle["pundits"][0]["name"] == "Eve"
    assert bundle["pundits"][0]["last_episode_title"] == "Eve on Published"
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
    """When a real export sidecar is present, re-export must match committed home cites.

    pundit_appearances.json is gitignored (written by a full DB export). Without it,
    this parity check cannot run — unit tests cover the filter against export-shaped rows.
    """
    from home_bundle import write_home_bundle

    site = ROOT / "site" / "data"
    sidecar = site / "pundit_appearances.json"
    if not sidecar.is_file():
        pytest.skip("pundit_appearances.json only present after a real full export")
    full = parse_dashboard_js((site / "data.js").read_text(encoding="utf-8"))
    home = parse_dashboard_js((site / "home_data.js").read_text(encoding="utf-8"))
    rebuilt = build_home_bundle(
        full,
        site_data_dir=site,
        appearance_by_id=json.loads(sidecar.read_text(encoding="utf-8")),
    )
    assert [p.get("name") for p in rebuilt["pundits"]] == [p.get("name") for p in home["pundits"]]
    assert [p.get("last_episode_title") for p in rebuilt["pundits"]] == [
        p.get("last_episode_title") for p in home["pundits"]
    ]
    full_top = copy.deepcopy(full["pundits"][:HOME_PUNDITS])
    assert [p.get("name") for p in full_top] == [p.get("name") for p in home["pundits"]]
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "home_data.js"
        write_home_bundle(full, out, site_data_dir=site)
        from_disk = parse_dashboard_js(out.read_text(encoding="utf-8"))
    assert [p.get("last_episode_title") for p in from_disk["pundits"]] == [
        p.get("last_episode_title") for p in home["pundits"]
    ]
