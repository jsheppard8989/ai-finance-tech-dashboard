"""ChinaTalk 720 / insight 731 publish pin (Dec 31 2026).

Jared dropped ChinaTalk on Dec 17; on Dec 23 he said to leave older ChinaTalk
episodes as they are. New Showrunner scores clear 720 ("Emergency Pod: Jensen
Back") to publish=true. This pin must keep archive insight 731 at today's
committed shape (no publish fields) without using dropped_shows.json (which
would force publish=false / show_dropped).
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ditka_publish_gate as g
import publish_pins as pp

PIPELINE = Path(__file__).parent
REPO = PIPELINE.parent
TITLE = "Emergency Pod: Jensen Back"
CHINA = "ChinaTalk"
EPISODE_ID = 720
INSIGHT_ID = 731
# Unrelated summary that shares insight id 731 numerically — must stay untouched.
A16Z_731_TITLE = "Replay: On Food as Medicine (2020)"


PUBLISH_FIELDS = (
    "publish",
    "publish_block_reason",
    "top_pick",
    "score",
    "ditka_score",
    "redteam_score",
    "gate_score_source",
    "is_top_pick",
    "ditka_replay",
)


@pytest.fixture(autouse=True)
def isolate_sources(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "BOX_SCORES", tmp_path / "nope" / "scores.json")
    monkeypatch.setattr(g, "BOX_LEDGER", tmp_path / "nope" / "ledger.db")
    for env in ("DITKA_SCORES_PATH", "DITKA_LEDGER_PATH", "SHOWRUNNER_SCORES_PATH",
                "SHOWRUNNER_LEDGER_PATH", "DITKA_PUBLISH_GATE"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(g, "_EXPORT_PREV_IDS", None, raising=False)


def scores_clearing_720(tmp_path):
    """Scores like the 2026-12-30 snapshot: ChinaTalk Jensen Back clears at 56."""
    rows = [{
        "guid": "guid-720",
        "url": "https://example.com/720.mp3",
        "feed_name": CHINA,
        "title": TITLE,
        "published_at": "2026-11-23T21:55:00+00:00",
        "score": 56.0,
        "published_summary_id": None,
        "publish": True,
        "publish_block_reason": None,
        "top_pick": False,
        "is_replay": False,
        "week_ct": "2026-11-23",
        "ditka_score": 56.0,
    }, {
        "guid": "guid-731-a16z",
        "url": "https://example.com/731.mp3",
        "feed_name": "The a16z Show",
        "title": A16Z_731_TITLE,
        "published_at": "2026-11-26T12:00:00+00:00",
        "score": 27.0,
        "published_summary_id": 731,
        "publish": False,
        "publish_block_reason": "replay",
        "top_pick": False,
        "is_replay": True,
        "week_ct": "2026-11-23",
        "ditka_score": 27.0,
    }, {
        "guid": "guid-832",
        "url": "https://example.com/832.mp3",
        "feed_name": "Latent Space: The AI Engineer Podcast",
        "title": "The Future of Computing Is a Conversation — Kwindla Hultman Kramer, Deepgram",
        "published_at": "2026-12-29T21:57:06+00:00",
        "score": 52.0,
        "published_summary_id": 832,
        "publish": False,
        "publish_block_reason": "show_cap",
        "top_pick": False,
        "is_replay": False,
        "week_ct": "2026-12-28",
        "ditka_score": 52.0,
    }]
    p = tmp_path / "showrunner_scores.json"
    p.write_text(json.dumps({"schema": "showrunner.scores.v1", "episodes": rows}), encoding="utf-8")
    return p


def archive_insight_today():
    """Committed archive.json shape: no publish-related keys."""
    return {
        "id": INSIGHT_ID,
        "title": TITLE,
        "source_type": "podcast",
        "source_name": CHINA,
        "source_date": "2026-11-23",
        "podcast_episode_id": EPISODE_ID,
        "summary": "s",
        "key_takeaway": "k",
        "display_on_main": 0,
    }


def test_pin_rule_names_chinatalk_720_731():
    rules = pp.load_publish_pins()
    assert any(
        r.get("podcast_episode_id") == EPISODE_ID and r.get("insight_id") == INSIGHT_ID
        for r in rules
    )
    assert not (PIPELINE / "dropped_shows.json").read_text(encoding="utf-8").count(
        '"podcast_episode_id": 720'
    )


def test_reexport_keeps_720_without_publish_fields_and_does_not_touch_summary_731(tmp_path):
    insight = archive_insight_today()
    before = copy.deepcopy(insight)
    archive = {"insights": [insight], "definitions": [], "overton": []}
    # Unrelated podcast_summaries row whose id equals the ChinaTalk insight id.
    summaries = [{
        "id": INSIGHT_ID,
        "podcast_name": "The a16z Show",
        "episode_title": A16Z_731_TITLE,
        "episode_date": "2026-11-26",
        "summary": "s",
        "publish": False,
        "publish_block_reason": "replay",
        "score": 27.0,
    }, {
        "id": 832,
        "podcast_name": "Latent Space: The AI Engineer Podcast",
        "episode_title": "The Future of Computing Is a Conversation — Kwindla Hultman Kramer, Deepgram",
        "episode_date": "2026-12-29",
        "summary": "s",
        "publish": True,
        "publish_block_reason": None,
        "score": 52.0,
    }]
    main = {"insights": []}
    scores = scores_clearing_720(tmp_path)

    # JS export path: gate judges from archive insights (no summaries list). Without a
    # pin, scores would annotate insight 731 with publish=true and refill homepage.
    g.apply_publish_gate(
        archive=archive,
        main_content=main,
        previously_published={EPISODE_ID, 832},
        current_summary_ids={832},
        scores_path=scores,
        log=lambda *_a, **_k: None,
    )

    pinned = next(i for i in archive["insights"] if i["id"] == INSIGHT_ID)
    for field in PUBLISH_FIELDS:
        assert field not in pinned, f"{field} should stay absent on insight 731, got {pinned.get(field)!r}"
    assert pinned["title"] == before["title"]
    assert pinned["podcast_episode_id"] == EPISODE_ID

    # Homepage must not refill ChinaTalk 720/731.
    assert all(
        not (isinstance(i, dict) and (
            i.get("podcast_episode_id") == EPISODE_ID or i.get("id") == INSIGHT_ID
        ))
        for i in main.get("insights") or []
    )

    # Summaries path: pin must not rewrite unrelated a16z summary 731; 832 still flips.
    g.apply_publish_gate(
        summaries=summaries,
        previously_published={INSIGHT_ID, 832},
        current_summary_ids={INSIGHT_ID, 832},
        scores_path=scores,
        log=lambda *_a, **_k: None,
    )
    a16z = next(s for s in summaries if s["id"] == INSIGHT_ID)
    assert a16z["publish"] is False
    assert a16z["publish_block_reason"] == "replay"
    ls = next(s for s in summaries if s["id"] == 832)
    assert ls["publish"] is False
    assert ls["publish_block_reason"] == "show_cap"
