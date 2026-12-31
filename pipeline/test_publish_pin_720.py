"""ChinaTalk 720 / insight 731 per-surface publish pin (Dec 31 2026).

Jared dropped ChinaTalk on Dec 17; on Dec 23 he said to leave older ChinaTalk
episodes as they are. New Showrunner scores clear 720 ("Emergency Pod: Jensen
Back"). Pin each surface to its committed state without using dropped_shows.json:

  * archive.json insight 731 — no gate fields
  * data.js archive 731 — publish=true, score 56, all 9 gate fields from main
  * stay out of podcast_summaries and off the homepage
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
TITLE = "Emergency Pod: Jensen Back"
CHINA = "ChinaTalk"
EPISODE_ID = 720
INSIGHT_ID = 731
A16Z_731_TITLE = "Replay: On Food as Medicine (2020)"

# Exact data.js archive 731 gate fields on main (f26e301e site data).
DATA_JS_ARCHIVE_731_GATE = {
    "publish": True,
    "publish_block_reason": None,
    "top_pick": False,
    "score": 56.0,
    "ditka_score": 56.0,
    "redteam_score": None,
    "gate_score_source": "ditka",
    "is_top_pick": False,
    "ditka_replay": False,
}

PUBLISH_FIELDS = tuple(DATA_JS_ARCHIVE_731_GATE.keys())


@pytest.fixture(autouse=True)
def isolate_sources(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "BOX_SCORES", tmp_path / "nope" / "scores.json")
    monkeypatch.setattr(g, "BOX_LEDGER", tmp_path / "nope" / "ledger.db")
    for env in ("DITKA_SCORES_PATH", "DITKA_LEDGER_PATH", "SHOWRUNNER_SCORES_PATH",
                "SHOWRUNNER_LEDGER_PATH", "DITKA_PUBLISH_GATE"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(g, "_EXPORT_PREV_IDS", None, raising=False)


def scores_clearing_720(tmp_path):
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


def archive_json_insight():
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


def data_js_archive_insight():
    """Committed data.js archive shape: all 9 gate fields from main."""
    rec = archive_json_insight()
    rec.update(DATA_JS_ARCHIVE_731_GATE)
    return rec


def test_pin_rule_is_per_surface():
    rules = pp.load_publish_pins()
    rule = next(
        r for r in rules
        if r.get("podcast_episode_id") == EPISODE_ID and r.get("insight_id") == INSIGHT_ID
    )
    assert rule["keep_out_of_summaries"] is True
    assert rule["keep_off_homepage"] is True
    assert "remove_keys" in rule["surfaces"]["archive_json"]
    assert rule["surfaces"]["data_js_archive"]["set"] == DATA_JS_ARCHIVE_731_GATE
    assert '"podcast_episode_id": 720' not in (PIPELINE / "dropped_shows.json").read_text(encoding="utf-8")


def test_archive_json_surface_keeps_no_gate_fields(tmp_path):
    insight = archive_json_insight()
    archive = {"insights": [insight], "definitions": [], "overton": []}
    scores = scores_clearing_720(tmp_path)
    g.apply_publish_gate(
        archive=archive,
        previously_published={EPISODE_ID},
        current_summary_ids=set(),
        scores_path=scores,
        archive_surface="archive_json",
        log=lambda *_a, **_k: None,
    )
    pinned = next(i for i in archive["insights"] if i["id"] == INSIGHT_ID)
    for field in PUBLISH_FIELDS:
        assert field not in pinned, f"{field} should be absent on archive.json, got {pinned.get(field)!r}"


def test_data_js_archive_surface_keeps_all_nine_gate_fields(tmp_path):
    insight = data_js_archive_insight()
    # Pretend scores would re-stamp (already true); also cover a corrupted mid-state.
    insight["publish"] = False
    insight["publish_block_reason"] = "score_lt_50"
    insight["score"] = 1.0
    archive = {"insights": [insight], "definitions": [], "overton": []}
    main = {"insights": [copy.deepcopy(insight)]}
    scores = scores_clearing_720(tmp_path)
    g.apply_publish_gate(
        archive=archive,
        main_content=main,
        deepdives={},
        previously_published={EPISODE_ID},
        current_summary_ids=set(),
        scores_path=scores,
        archive_surface="data_js_archive",
        log=lambda *_a, **_k: None,
    )
    pinned = next(i for i in archive["insights"] if i["id"] == INSIGHT_ID)
    for field, want in DATA_JS_ARCHIVE_731_GATE.items():
        assert pinned.get(field) == want, f"{field}: got {pinned.get(field)!r}, want {want!r}"
    # Off homepage even though data.js archive publish stays true.
    assert all(
        not (isinstance(i, dict) and i.get("podcast_episode_id") == EPISODE_ID)
        for i in main.get("insights") or []
    )


def test_720_stays_out_of_summaries_and_homepage(tmp_path):
    scores = scores_clearing_720(tmp_path)
    # If a ChinaTalk 720 summary appeared, the pin drops it.
    summaries = [{
        "id": EPISODE_ID,
        "podcast_name": CHINA,
        "episode_title": TITLE,
        "episode_date": "2026-11-23",
        "summary": "s",
        "publish": True,
    }, {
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
        "score": 52.0,
    }]
    archive = {"insights": [archive_json_insight()]}
    main = {"insights": [data_js_archive_insight()]}
    deepdives = {str(INSIGHT_ID): {"id": INSIGHT_ID, "insight_id": INSIGHT_ID,
                                   "podcast_episode_id": EPISODE_ID, "insight_title": TITLE}}
    g.apply_publish_gate(
        summaries=summaries,
        archive=archive,
        main_content=main,
        deepdives=deepdives,
        previously_published={EPISODE_ID, INSIGHT_ID, 832},
        current_summary_ids={EPISODE_ID, INSIGHT_ID, 832},
        scores_path=scores,
        archive_surface="data_js_archive",
        log=lambda *_a, **_k: None,
    )
    assert all(s.get("id") != EPISODE_ID for s in summaries)
    a16z = next(s for s in summaries if s["id"] == INSIGHT_ID)
    assert a16z["publish"] is False and a16z["publish_block_reason"] == "replay"
    assert all(
        not (isinstance(i, dict) and (
            i.get("podcast_episode_id") == EPISODE_ID or i.get("id") == INSIGHT_ID
        ))
        for i in main.get("insights") or []
    )
    assert str(INSIGHT_ID) not in deepdives
    ls = next(s for s in summaries if s["id"] == 832)
    assert ls["publish"] is False and ls["publish_block_reason"] == "show_cap"


def test_missing_anchor_warns(tmp_path, capsys):
    # Wrong title on the id candidate → mismatch warning, no pin applied.
    bad = archive_json_insight()
    bad["title"] = "Some other ChinaTalk episode"
    archive = {"insights": [bad]}
    logs = []
    pp.apply_publish_pins(
        archive=archive,
        archive_surface="archive_json",
        log=logs.append,
    )
    assert any("anchor mismatch" in m for m in logs)
    assert bad["title"] == "Some other ChinaTalk episode"
    # Missing entirely → not-found warning.
    logs2 = []
    pp.apply_publish_pins(
        archive={"insights": []},
        archive_surface="data_js_archive",
        log=logs2.append,
    )
    assert any("anchor not found" in m and "data_js_archive" in m for m in logs2)
