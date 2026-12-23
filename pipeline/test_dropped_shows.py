"""Dropped-show list (Jared, Dec 23, 2026, 9:47 AM CT): ChinaTalk 766, 772 and 786
stay publish false on re-export; older ChinaTalk 695, 702 and 705 stay published."""

import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ditka_publish_gate as g
import dropped_shows as ds

PIPELINE = Path(__file__).parent
REPO = PIPELINE.parent
CHINA = "ChinaTalk"

# (episode id, insight id, title, date)
DROPPED = [
    (766, 777, "Cyber Pearl Harbor + Industrial Espionage with Ex-CIA Deputy Director David Cohen", "2026-12-07"),
    (772, 782, "Robots: China-West Competition and Taiwan's Role in the Supply Chain", "2026-12-10"),
    (786, 797, "WarTalk: Colin Kahl on AI", "2026-12-14"),
]
OLDER = [
    (695, 707, "Emergency Pod: BIS Finally Closes Loopholes!? What Will Xi Do Next?", "2026-11-16"),
    (702, 713, "EMERGENCY POD: Jensen Out, MATCH Act In? With Dylan Patel", "2026-11-13"),
    (705, 716, "EMERGENCY POD: Jensen and His Spy", "2026-11-09"),
]
ALL_EPS = [e for e, _, _, _ in DROPPED + OLDER]


def row(eid, title, score, date, top=False):
    return {
        "guid": f"guid-{eid}", "url": f"https://example.com/{eid}.mp3", "feed_name": CHINA,
        "title": title, "published_at": f"{date}T12:00:00+00:00", "total_score": score,
        "score": score, "published_summary_id": eid, "publish": score >= 50,
        "publish_block_reason": None if score >= 50 else "score_lt_50", "top_pick": top,
        "is_replay": False, "week_ct": "2026-12-07",
    }


def summary(eid, title, date):
    return {"id": eid, "podcast_name": CHINA, "episode_title": title, "episode_date": date,
            "summary": "s", "key_takeaways": [], "investment_thesis": "t", "key_tickers": None}


def insight(iid, eid, title, date, main=0):
    return {"id": iid, "title": title, "source_type": "podcast", "source_name": CHINA,
            "source_date": date, "podcast_episode_id": eid, "display_on_main": main,
            "archived_date": None}


@pytest.fixture(autouse=True)
def isolate_sources(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "BOX_SCORES", tmp_path / "nope" / "scores.json")
    monkeypatch.setattr(g, "BOX_LEDGER", tmp_path / "nope" / "ledger.db")
    for env in ("DITKA_SCORES_PATH", "DITKA_LEDGER_PATH", "SHOWRUNNER_SCORES_PATH",
                "SHOWRUNNER_LEDGER_PATH", "DITKA_PUBLISH_GATE"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(g, "_EXPORT_PREV_IDS", None, raising=False)


def scores_clearing_dropped(tmp_path):
    """Scores file like the Dec 22 snapshot: the gate clears 766, 772 and 786."""
    rows = [row(e, t, 60.0, d) for e, _, t, d in DROPPED]
    rows += [row(e, t, 75.0, d, top=True) for e, _, t, d in OLDER]
    p = tmp_path / "showrunner_scores.json"
    p.write_text(json.dumps({"schema": "showrunner.scores.v1", "episodes": rows}), encoding="utf-8")
    return p


def build():
    summaries = [summary(e, t, d) for e, _, t, d in DROPPED + OLDER]
    archive = {"insights": [insight(i, e, t, d) for e, i, t, d in DROPPED + OLDER],
               "definitions": [], "overton": []}
    main = {"insights": []}
    dd = {str(i): {"id": i, "insight_id": i, "podcast_episode_id": e} for e, i, _, _ in DROPPED + OLDER}
    return summaries, archive, main, dd


def by_ep_summary(summaries):
    return {s["id"]: s for s in summaries}


def by_ep_insight(archive):
    return {i["podcast_episode_id"]: i for i in archive["insights"]}


def test_list_names_only_chinatalk_766_772_786():
    data = json.loads((PIPELINE / "dropped_shows.json").read_text(encoding="utf-8"))
    assert sorted(r["podcast_episode_id"] for r in data["dropped"]) == [766, 772, 786]
    assert sorted(r["insight_id"] for r in data["dropped"]) == [777, 782, 797]
    assert data["reason"] == "show_dropped"
    eps, ins = ds.load_dropped_shows()
    assert eps == {766, 772, 786} and ins == {777, 782, 797}


def test_reexport_keeps_dropped_unpublished_and_older_chinatalk_published(tmp_path):
    summaries, archive, main, dd = build()
    stats = g.apply_publish_gate(summaries=summaries, archive=archive, main_content=main, deepdives=dd,
                                 previously_published=set(ALL_EPS),
                                 scores_path=scores_clearing_dropped(tmp_path), skips=set(),
                                 log=lambda m: None)
    assert stats and not stats.get("fail_closed")
    S, A = by_ep_summary(summaries), by_ep_insight(archive)
    for e, i, _, _ in DROPPED:
        assert e in S and i in [x["id"] for x in archive["insights"]], "records are kept, not deleted"
        assert S[e]["publish"] is False and S[e]["publish_block_reason"] == "show_dropped"
        assert A[e]["publish"] is False and A[e]["publish_block_reason"] == "show_dropped"
        assert not S[e].get("top_pick")
    for e, _, _, _ in OLDER:
        assert S[e]["publish"] is True and S[e]["publish_block_reason"] is None
        assert A[e]["publish"] is True and A[e]["publish_block_reason"] is None
    home_ids = {c["id"] for c in main["insights"]}
    assert not home_ids & {777, 782, 797}
    assert {707, 713, 716} <= home_ids
    # Gate scoring unchanged: the gate score stamped on a dropped record is kept.
    assert S[766]["score"] == 60.0


def test_gate_alone_would_publish_them_without_the_list(tmp_path, monkeypatch):
    """Control: with an empty list the same scores publish 766, 772 and 786."""
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"dropped": []}), encoding="utf-8")
    monkeypatch.setattr(ds, "DROPPED_SHOWS_PATH", empty)
    summaries, archive, main, dd = build()
    g.apply_publish_gate(summaries=summaries, archive=archive, main_content=main, deepdives=dd,
                         previously_published=set(ALL_EPS),
                         scores_path=scores_clearing_dropped(tmp_path), skips=set(), log=lambda m: None)
    S = by_ep_summary(summaries)
    assert all(S[e]["publish"] is True for e in (766, 772, 786))


def test_files_hook_reexport(tmp_path):
    summaries, archive, _, _ = build()
    site = tmp_path / "site_data"
    site.mkdir(exist_ok=True)
    (site / "podcast_summaries.json").write_text(json.dumps(summaries), encoding="utf-8")
    (site / "archive.json").write_text(json.dumps(archive), encoding="utf-8")
    scores = scores_clearing_dropped(tmp_path)
    monkeypatch_env = pytest.MonkeyPatch()
    monkeypatch_env.setenv("DITKA_SCORES_PATH", str(scores))
    try:
        g.apply_publish_gate_to_files(site, previously_published=set(ALL_EPS), log=lambda m: None)
    finally:
        monkeypatch_env.undo()
    ds.apply_dropped_shows_to_files(site, log=lambda m: None)
    S = by_ep_summary(json.loads((site / "podcast_summaries.json").read_text(encoding="utf-8")))
    A = by_ep_insight(json.loads((site / "archive.json").read_text(encoding="utf-8")))
    for e in (766, 772, 786):
        assert S[e]["publish"] is False and S[e]["publish_block_reason"] == "show_dropped"
        assert A[e]["publish"] is False and A[e]["publish_block_reason"] == "show_dropped"
    for e in (695, 702, 705):
        assert S[e]["publish"] is True and A[e]["publish"] is True


def test_fail_closed_still_holds_dropped(tmp_path):
    summaries, archive, main, dd = build()
    for s in summaries:
        s["publish"] = True
    g.fail_closed(summaries=summaries, archive=archive, main_content=main, deepdives=dd,
                  previously_published=set(ALL_EPS), site_dir=tmp_path, reason="test", log=lambda m: None)
    S = by_ep_summary(summaries)
    for e in (766, 772, 786):
        assert S[e]["publish"] is False and S[e]["publish_block_reason"] == "show_dropped"
    for e in (695, 702, 705):
        assert S[e]["publish"] is True


def test_match_is_by_id_not_show_name_and_records_stay():
    pundits = [{"id": 777, "name": "Someone", "last_episode_title": "x", "publish": True}]
    summaries = [summary(777, "episode whose id equals listed insight 777", "2026-12-20")]
    ds.apply_dropped_shows(summaries=summaries, archive={"pundits": pundits}, log=lambda m: None)
    assert "publish" not in summaries[0] or summaries[0].get("publish") is not False
    assert pundits[0]["publish"] is True
    archive = {"insights": [insight(i, e, t, d) for e, i, t, d in DROPPED + OLDER]}
    ds.apply_dropped_shows(archive=archive, log=lambda m: None)
    assert len(archive["insights"]) == 6


def test_real_scores_snapshot_reexport_on_committed_data(tmp_path):
    """Re-export simulation on the committed site data with the PR scores snapshot."""
    src = REPO / "site" / "data"
    if not (src / "podcast_summaries.json").is_file():
        pytest.skip("site data not present")
    summaries = json.loads((src / "podcast_summaries.json").read_text(encoding="utf-8"))
    archive = json.loads((src / "archive.json").read_text(encoding="utf-8"))
    scores = PIPELINE / "state" / "showrunner_scores.json"
    prev = {s["id"] for s in summaries}
    g.apply_publish_gate(summaries=summaries, archive=archive, previously_published=prev,
                         scores_path=scores, log=lambda m: None)
    S, A = by_ep_summary(summaries), by_ep_insight(archive)
    for e in (766, 772, 786):
        assert S[e]["publish"] is False and S[e]["publish_block_reason"] == "show_dropped"
        assert A[e]["publish"] is False and A[e]["publish_block_reason"] == "show_dropped"
    for i in (777, 782, 797):
        assert [x for x in archive["insights"] if x["id"] == i]
    for e in (695, 702, 705):
        assert S[e]["publish"] is True and A[e]["publish"] is True
