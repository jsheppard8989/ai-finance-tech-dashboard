"""Tests for the Ditka89 publish gate (Jared, Dec 16, 2026, 6:59 PM CT).

The gate reads Ditka's per-episode fields (publish, publish_block_reason,
top_pick, score) from runs/showrunner_scores.json or the ledger; see
/workspace/cos/showrunner/TONY_GATE_FIELDS.md.
"""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ditka_publish_gate as g


def row(eid, show, title, score, publish, reason=None, top=False, replay=False, date="2026-12-18", guid=None):
    return {
        "guid": guid or f"guid-{eid}",
        "url": f"https://example.com/{eid}.mp3",
        "feed_name": show,
        "title": title,
        "published_at": f"{date}T12:00:00+00:00",
        "total_score": score,
        "score": score,
        "decision": "LIGHT_SCREEN",
        "published_summary_id": eid,
        "publish": publish,
        "publish_block_reason": reason,
        "top_pick": top,
        "is_replay": replay,
        "week_ct": "2026-12-14",
    }


def summary(eid, show, title, date="2026-12-18"):
    return {"id": eid, "podcast_name": show, "episode_title": title, "episode_date": date,
            "summary": "s", "key_takeaways": [], "investment_thesis": "t", "key_tickers": None}


def insight(iid, eid, show, title, date="2026-12-18", main=0):
    return {"id": iid, "title": title, "source_type": "podcast", "source_name": show,
            "source_date": date, "podcast_episode_id": eid, "display_on_main": main,
            "archived_date": None}


@pytest.fixture
def scores_file(tmp_path):
    def make(rows, name="showrunner_scores.json"):
        p = tmp_path / name
        p.write_text(json.dumps({"schema": "showrunner.scores.v1", "episodes": rows}), encoding="utf-8")
        return p
    return make


@pytest.fixture(autouse=True)
def isolate_sources(monkeypatch, tmp_path):
    """Never read the real box files or Mac snapshot from tests."""
    monkeypatch.setattr(g, "BOX_SCORES", tmp_path / "nope" / "scores.json")
    monkeypatch.setattr(g, "BOX_LEDGER", tmp_path / "nope" / "ledger.db")
    monkeypatch.setattr(g, "PIPELINE_DIR", tmp_path)
    for env in ("DITKA_SCORES_PATH", "DITKA_LEDGER_PATH", "SHOWRUNNER_SCORES_PATH",
                "SHOWRUNNER_LEDGER_PATH", "DITKA_PUBLISH_GATE"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(g, "_EXPORT_PREV_IDS", None, raising=False)


A16Z = "The a16z Show"
MOON = "Moonshots with Peter Diamandis"
MM = "Monetary Matters with Jack Farley"


def run(rows, summaries, prev, scores_file, **kw):
    arch = {"insights": [insight(1000 + s["id"], s["id"], s["podcast_name"], s["episode_title"], s["episode_date"])
                         for s in summaries], "definitions": [], "overton": []}
    main = {"insights": [dict(insight(1000 + s["id"], s["id"], s["podcast_name"], s["episode_title"], s["episode_date"], 1))
                         for s in summaries[:12]]}
    dd = {str(1000 + s["id"]): {"id": 1000 + s["id"], "insight_id": 1000 + s["id"], "podcast_episode_id": s["id"]}
          for s in summaries}
    stats = g.apply_publish_gate(summaries=summaries, archive=arch, main_content=main, deepdives=dd,
                                 previously_published=set(prev), scores_path=scores_file(rows),
                                 skips=set(), **kw)
    return stats, arch, main, dd


# ------------------------------------------------------------ score < 50


def test_new_episode_score_below_50_is_held_everywhere(scores_file):
    rows = [row(1, A16Z, "Low", 42, False, "score_lt_50"), row(2, MM, "Good", 60, True)]
    S = [summary(1, A16Z, "Low"), summary(2, MM, "Good")]
    stats, arch, main, dd = run(rows, S, prev=set(), scores_file=scores_file)
    assert stats["held_new_episode_ids"] == [1]
    assert [s["id"] for s in S] == [2]
    assert [i["podcast_episode_id"] for i in arch["insights"]] == [2]
    assert "1001" not in dd
    assert 1001 not in [i["id"] for i in main["insights"]]


def test_moonshots_below_50_is_never_blocked(scores_file):
    # Jared, Dec 17, 2026, 1:10 PM CT: "and don't block Moonshots or Lyn Alden ever."
    # (supersedes the Dec 16 removal of the Moonshots exemption)
    rows = [row(3, MOON, "Moonshots weekly roundup", 39, False, "score_lt_50")]
    S = [summary(3, MOON, "Moonshots weekly roundup")]
    stats, arch, main, dd = run(rows, S, prev=set(), scores_file=scores_file)
    assert stats["held_new_episode_ids"] == []
    assert [s["id"] for s in S] == [3]
    assert S[0]["publish"] is True and S[0]["publish_block_reason"] is None
    assert [i["podcast_episode_id"] for i in arch["insights"]] == [3]


def test_score_exactly_50_publishes(scores_file):
    rows = [row(4, A16Z, "Edge", 50, True)]
    S = [summary(4, A16Z, "Edge")]
    run(rows, S, prev=set(), scores_file=scores_file)
    assert [s["id"] for s in S] == [4]
    assert S[0]["publish"] is True and S[0]["score"] == 50


# ------------------------------------------------------------ replay


def test_new_replay_is_held_even_if_score_at_least_50(scores_file):
    rows = [row(5, A16Z, "Replay: Old classic", 72, False, "replay", replay=True)]
    S = [summary(5, A16Z, "Replay: Old classic")]
    stats, arch, main, dd = run(rows, S, prev=set(), scores_file=scores_file)
    assert stats["held_new_episode_ids"] == [5]
    assert S == [] and arch["insights"] == []


# ------------------------------------------------------------ top picks


def test_top_pick_flag_is_exposed(scores_file):
    rows = [row(6, MM, "Top", 75, True, top=True),
            row(7, MM, "High score but not top pick", 70, True, top=False)]
    S = [summary(6, MM, "Top"), summary(7, MM, "High score but not top pick")]
    stats, arch, main, dd = run(rows, S, prev=set(), scores_file=scores_file)
    by_id = {s["id"]: s for s in S}
    assert by_id[6]["top_pick"] is True and by_id[6]["is_top_pick"] is True
    # Ditka's top_pick also needs >= 2 insight marks; a 70 without them is not a top pick.
    assert by_id[7]["top_pick"] is False
    assert by_id[6]["score"] == 75 and by_id[6]["ditka_score"] == 75
    ins = {i["podcast_episode_id"]: i for i in arch["insights"]}
    assert ins[6]["top_pick"] is True and ins[7]["top_pick"] is False


# ------------------------------------------------------------ show cap


def test_show_cap_block_from_ditka_is_honoured(scores_file):
    rows = [row(8, A16Z, "Capped", 58, False, "show_cap"), row(9, A16Z, "Kept", 62, True)]
    S = [summary(8, A16Z, "Capped"), summary(9, A16Z, "Kept")]
    stats, arch, main, dd = run(rows, S, prev=set(), scores_file=scores_file)
    assert stats["held_new_episode_ids"] == [8]
    assert [s["id"] for s in S] == [9]


# ------------------------------------------------------------ older episodes


def test_older_failing_episode_stays_in_archive_but_not_home(scores_file):
    rows = [row(10, A16Z, "Old weak", 35, False, "score_lt_50"),
            row(11, A16Z, "Old replay", 60, False, "replay", replay=True),
            row(12, MM, "Old good", 71, True, top=True)]
    S = [summary(10, A16Z, "Old weak"), summary(11, A16Z, "Old replay"), summary(12, MM, "Old good")]
    stats, arch, main, dd = run(rows, S, prev={10, 11, 12}, scores_file=scores_file)
    assert stats["held_new_episode_ids"] == []
    assert sorted(s["id"] for s in S) == [10, 11, 12]
    assert sorted(i["podcast_episode_id"] for i in arch["insights"]) == [10, 11, 12]
    assert {"1010", "1011", "1012"} <= set(dd)
    assert [i["podcast_episode_id"] for i in main["insights"]] == [12]
    old = {s["id"]: s for s in S}
    assert old[10]["publish"] is False and old[10]["publish_block_reason"] == "score_lt_50"


def test_older_episode_missing_from_ditka_file_stays_archived_not_home(scores_file):
    rows = [row(12, MM, "Old good", 71, True, top=True)]
    S = [summary(20, A16Z, "Ancient unscored"), summary(12, MM, "Old good")]
    stats, arch, main, dd = run(rows, S, prev={20, 12}, scores_file=scores_file)
    assert sorted(s["id"] for s in S) == [12, 20]
    assert [i["podcast_episode_id"] for i in main["insights"]] == [12]
    assert {s["id"]: s for s in S}[20]["publish"] is None


def test_new_episode_missing_from_ditka_file_is_held_as_not_cleared(scores_file):
    rows = [row(12, MM, "Old good", 71, True)]
    S = [summary(30, A16Z, "Brand new, not scored yet"), summary(12, MM, "Old good")]
    stats, arch, main, dd = run(rows, S, prev={12}, scores_file=scores_file)
    assert stats["held_new_episode_ids"] == [30]
    assert [s["id"] for s in S] == [12]


# ------------------------------------------------------------ home order


def test_home_sorted_top_pick_then_score(scores_file):
    rows = [
        row(40, A16Z, "A", 55, True, date="2026-12-20"),
        row(41, MM, "B", 75, True, top=True, date="2026-12-18"),
        row(42, MM, "C", 80, True, top=False, date="2026-12-19"),
        row(43, MM, "D", 70, True, top=True, date="2026-12-21"),
        row(44, A16Z, "E", 30, False, "score_lt_50", date="2026-12-22"),
    ]
    S = [summary(r["published_summary_id"], r["feed_name"], r["title"], r["published_at"][:10]) for r in rows]
    stats, arch, main, dd = run(rows, S, prev={40, 41, 42, 43, 44}, scores_file=scores_file)
    order = [i["podcast_episode_id"] for i in main["insights"]]
    assert order == [41, 43, 42, 40]
    assert main["homeSort"] == "top_pick desc, score desc"
    assert all(i["display_on_main"] == 1 for i in main["insights"])


def test_home_refills_with_newest_cleared_not_all_time_best(scores_file):
    rows = [row(50, MM, "Old top", 90, True, top=True, date="2026-10-20")]
    S = [summary(50, MM, "Old top", "2026-10-20")]
    for n in range(51, 65):
        rows.append(row(n, MM, f"Recent {n}", 50 + (n % 10), True, date="2026-12-18"))
        S.append(summary(n, MM, f"Recent {n}", "2026-12-18"))
    stats, arch, main, dd = run(rows, S, prev=set(range(50, 65)), scores_file=scores_file)
    ids = [i["podcast_episode_id"] for i in main["insights"]]
    assert len(ids) == 12
    assert 50 not in ids  # older, even though best score


# ------------------------------------------------------------ matching


def test_match_by_show_and_title_when_summary_id_missing(scores_file):
    r = row(None, A16Z, "Retitled? No, same title", 61, True)
    r["published_summary_id"] = None
    S = [summary(70, A16Z, "Retitled? No, same title")]
    run([r], S, prev=set(), scores_file=scores_file)
    assert S[0]["score"] == 61


def test_match_retitled_episode_by_show_date_tokens(scores_file):
    r = row(None, "Latent Space: The AI Engineer Podcast",
            "NeurIPS 2026 Preview: alphaXiv's Top 100 Papers of 2026", 33, False, "score_lt_50")
    r["published_summary_id"] = None
    S = [summary(71, "Latent Space: The AI Engineer Podcast",
                 "Top 100 Papers of 2026 - NeurIPS 2026 Preview with alphaXiv")]
    stats, *_ = run([r], S, prev=set(), scores_file=scores_file)
    assert stats["held_new_episode_ids"] == [71]


# ------------------------------------------------------------ fallbacks


def _no_sources(monkeypatch):
    pass


def _write_prev_home(site, insights, name="data.js"):
    site.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"insights": insights, "homeSort": "top_pick desc, score desc"}, indent=2)
    (site / name).write_text("// Auto-generated data file\n\nconst dashboardData = {\n  schemaVersion: 2,\n"
                             f"  mainContent: {body},\n  deepDives: {{}}\n}};\n\n"
                             "if (typeof module !== 'undefined' && module.exports) {\n"
                             "  module.exports = dashboardData;\n}\n", encoding="utf-8")


def _home(iid, eid, score=60.0):
    rec = insight(iid, eid, MM, f"Last good {iid}", "2026-12-10", main=1)
    rec.update({"publish": True, "score": score, "top_pick": False})
    return rec


def test_missing_scores_file_fails_closed_and_holds_new(tmp_path):
    S = [summary(80, A16Z, "New unscored"), summary(79, MM, "Old one")]
    arch = {"insights": [insight(1080, 80, A16Z, "New unscored"), insight(1079, 79, MM, "Old one")]}
    main = {"insights": [insight(1080, 80, A16Z, "New unscored", main=1)]}
    dd = {"1080": {"insight_id": 1080, "podcast_episode_id": 80}}
    logs = []
    stats = g.apply_publish_gate(summaries=S, archive=arch, main_content=main, deepdives=dd,
                                 previously_published={79}, scores_path=tmp_path / "missing.json",
                                 site_dir=tmp_path / "nosite", log=logs.append)
    assert stats["fail_closed"] is True
    assert stats["held_new_episode_ids"] == [80]
    assert [s["id"] for s in S] == [79]
    assert [i["id"] for i in arch["insights"]] == [1079]
    assert "1080" not in dd
    assert any("FAIL-CLOSED" in m for m in logs)


def test_corrupt_scores_file_fails_closed(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{not json", encoding="utf-8")
    S = [summary(81, A16Z, "New"), summary(70, MM, "Old")]
    stats = g.apply_publish_gate(summaries=S, previously_published={70}, scores_path=p,
                                 site_dir=tmp_path / "nosite", log=lambda m: None)
    assert stats["fail_closed"] is True
    assert [s["id"] for s in S] == [70]


def test_empty_scores_file_fails_closed(tmp_path):
    p = tmp_path / "empty.json"
    p.write_text(json.dumps({"episodes": []}), encoding="utf-8")
    S = [summary(82, A16Z, "New"), summary(70, MM, "Old")]
    stats = g.apply_publish_gate(summaries=S, previously_published={70}, scores_path=p,
                                 site_dir=tmp_path / "nosite", log=lambda m: None)
    assert stats["fail_closed"] is True and [s["id"] for s in S] == [70]


def _stamp(hours_ago):
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


def test_stale_scores_fail_closed(tmp_path, monkeypatch):
    p = tmp_path / "stale.json"
    p.write_text(json.dumps({"exported_at": _stamp(100),
                             "episodes": [row(83, A16Z, "New good", 80, True)]}), encoding="utf-8")
    S = [summary(83, A16Z, "New good"), summary(70, MM, "Old")]
    logs = []
    stats = g.apply_publish_gate(summaries=S, previously_published={70}, scores_path=p,
                                 site_dir=tmp_path / "nosite", log=logs.append)
    assert stats["fail_closed"] is True and "stale" in stats["reason"]
    assert [s["id"] for s in S] == [70]  # new episode held even though its stale score passes
    # fresh file is used normally
    p.write_text(json.dumps({"exported_at": _stamp(2),
                             "episodes": [row(83, A16Z, "New good", 80, True)]}), encoding="utf-8")
    S = [summary(83, A16Z, "New good"), summary(70, MM, "Old")]
    stats = g.apply_publish_gate(summaries=S, previously_published={70}, scores_path=p,
                                 site_dir=tmp_path / "nosite", log=lambda m: None)
    assert not stats.get("fail_closed") and [s["id"] for s in S] == [83, 70]


def test_stale_limit_configurable_and_generated_at(tmp_path, monkeypatch):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"generated_at": _stamp(30),
                             "episodes": [row(84, A16Z, "Ep", 80, True)]}), encoding="utf-8")
    assert g.stale_reason(p, "scores") is None  # default 72h
    monkeypatch.setenv("DITKA_SCORES_MAX_AGE_HOURS", "24")
    assert "stale" not in (g.stale_reason(p, "scores") or "") and g.stale_reason(p, "scores")
    monkeypatch.setenv("DITKA_SCORES_MAX_AGE_HOURS", "0")
    assert g.stale_reason(p, "scores") is None  # 0 disables the staleness check


def test_scores_without_timestamp_use_mtime(tmp_path, scores_file):
    import os
    p = scores_file([row(85, A16Z, "Ep", 80, True)])
    assert g.stale_reason(p, "scores") is None  # freshly written fixture
    old = __import__("time").time() - 200 * 3600
    os.utime(p, (old, old))
    assert "mtime" in g.stale_reason(p, "scores")


def test_stale_first_source_falls_through_to_fresh_one(tmp_path, monkeypatch):
    stale = tmp_path / "state_copy.json"
    stale.write_text(json.dumps({"exported_at": _stamp(90),
                                 "episodes": [row(86, A16Z, "Ep", 20, False, "score_lt_50")]}),
                     encoding="utf-8")
    fresh = tmp_path / "fresh.json"
    fresh.write_text(json.dumps({"exported_at": _stamp(1),
                                 "episodes": [row(86, A16Z, "Ep", 80, True)]}), encoding="utf-8")
    monkeypatch.setenv("DITKA_SCORES_PATH", str(stale))
    monkeypatch.setenv("SHOWRUNNER_SCORES_PATH", str(fresh))
    src, notes = g.load_gate_source()
    assert src is not None and src.source == str(fresh)
    assert any("stale" in n for n in notes)


def test_fail_closed_preserves_last_good_homepage(tmp_path):
    site = tmp_path / "site"
    last_good = [_home(1799, 789, 73.0), _home(1793, 783, 72.0)]
    _write_prev_home(site, last_good)
    S = [summary(90, A16Z, "New low")]
    main = {"insights": [insight(1090, 90, A16Z, "New low", main=1),
                         insight(1500, 50, MM, "Unfiltered export card", main=1)]}
    stats = g.apply_publish_gate(summaries=S, main_content=main, previously_published=set(),
                                 scores_path=tmp_path / "missing.json", site_dir=site,
                                 log=lambda m: None)
    assert stats["fail_closed"] is True
    assert [i["id"] for i in main["insights"]] == [1799, 1793]
    assert main["homeSort"] == "top_pick desc, score desc"
    assert S == []


def test_fail_closed_reads_home_data_js_when_no_data_js(tmp_path):
    site = tmp_path / "site"
    _write_prev_home(site, [_home(1799, 789)], name="home_data.js")
    main = {"insights": [insight(1500, 50, MM, "Unfiltered", main=1)]}
    g.apply_publish_gate(main_content=main, previously_published=set(), current_summary_ids=set(),
                         scores_path=tmp_path / "missing.json", site_dir=site, log=lambda m: None)
    assert [i["id"] for i in main["insights"]] == [1799]


def test_fail_closed_on_gate_error(tmp_path, scores_file, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(g, "build_verdicts", boom)
    site = tmp_path / "site"
    _write_prev_home(site, [_home(1799, 789)])
    S = [summary(91, A16Z, "New"), summary(70, MM, "Old")]
    main = {"insights": [insight(1091, 91, A16Z, "New", main=1)]}
    stats = g.apply_publish_gate(summaries=S, main_content=main, previously_published={70},
                                 scores_path=scores_file([row(91, A16Z, "New", 90, True)]),
                                 site_dir=site, log=lambda m: None)
    assert stats["fail_closed"] is True
    assert [s["id"] for s in S] == [70]
    assert [i["id"] for i in main["insights"]] == [1799]


def test_fail_closed_unknown_history_keeps_archive(tmp_path):
    S = [summary(92, A16Z, "Unknown")]
    stats = g.apply_publish_gate(summaries=S, previously_published=None,
                                 scores_path=tmp_path / "missing.json",
                                 site_dir=tmp_path / "nosite", log=lambda m: None)
    assert stats["fail_closed"] is True and stats["history_known"] is False
    assert [s["id"] for s in S] == [92]


def test_files_hook_fail_closed_holds_new_and_keeps_old(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    S = [summary(95, A16Z, "Old weak"), summary(96, MM, "New unscored")]
    (site / "podcast_summaries.json").write_text(json.dumps(S), encoding="utf-8")
    (site / "archive.json").write_text(json.dumps({"insights": [
        insight(1095, 95, A16Z, "Old weak"), insight(1096, 96, MM, "New unscored")]}), encoding="utf-8")
    stats = g.apply_publish_gate_to_files(site, previously_published={95}, log=lambda m: None)
    assert stats["fail_closed"] is True
    out = json.loads((site / "podcast_summaries.json").read_text())
    assert [s["id"] for s in out] == [95]
    arch = json.loads((site / "archive.json").read_text())
    assert [i["id"] for i in arch["insights"]] == [1095]


def test_disabled_gate_still_off_when_scores_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("DITKA_PUBLISH_GATE", "0")
    S = [summary(98, A16Z, "New")]
    assert g.apply_publish_gate(summaries=S, previously_published=set(),
                                scores_path=tmp_path / "missing.json", log=lambda m: None) is None
    assert len(S) == 1


def test_sync_script_validates(tmp_path):
    import sync_showrunner_scores as sync
    src = tmp_path / "src.json"
    dst = tmp_path / "out" / "showrunner_scores.json"
    good = {"exported_at": _stamp(1), "episodes": [row(1, MM, "A", 60, True)]}
    src.write_text(json.dumps(good), encoding="utf-8")
    assert sync.main(["--source", str(src), "--dest", str(dst)]) == 0
    assert json.loads(dst.read_text()) == good
    for bad in ("{nope", json.dumps({"episodes": []}),
                json.dumps({"episodes": [{"publish": True}]}),
                json.dumps({"episodes": [{"score": 55}]})):
        src.write_text(bad, encoding="utf-8")
        assert sync.main(["--source", str(src), "--dest", str(dst)]) != 0
        assert json.loads(dst.read_text()) == good  # repo copy untouched
    assert sync.main(["--source", str(tmp_path / "nope.json"), "--dest", str(dst)]) != 0


def test_ledger_sqlite_with_gate_columns(tmp_path):
    db = tmp_path / "ledger.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE episodes (guid TEXT, url TEXT, feed_name TEXT, title TEXT, published_at TEXT,"
                " total_score REAL, decision TEXT, published_summary_id INTEGER, publish INTEGER,"
                " publish_block_reason TEXT, top_pick INTEGER, score REAL, is_replay INTEGER, week_ct TEXT)")
    con.execute("INSERT INTO episodes VALUES ('g1','u1',?, 'Ledger low', '2026-12-18', 20, 'SKIP', 90, 0,"
                " 'score_lt_50', 0, 20, 0, '2026-12-14')", (A16Z,))
    con.commit()
    con.close()
    S = [summary(90, A16Z, "Ledger low")]
    stats = g.apply_publish_gate(summaries=S, previously_published=set(), ledger_path=db, log=lambda m: None)
    assert stats["held_new_episode_ids"] == [90]
    assert S == []


def test_env_var_points_to_scores(monkeypatch, scores_file):
    p = scores_file([row(91, A16Z, "Env low", 10, False, "score_lt_50")])
    monkeypatch.setenv("DITKA_SCORES_PATH", str(p))
    S = [summary(91, A16Z, "Env low")]
    stats = g.apply_publish_gate(summaries=S, previously_published=set(), log=lambda m: None)
    assert stats["held_new_episode_ids"] == [91]


def test_old_snapshot_without_publish_field_derives_from_score(scores_file):
    rows = [{"guid": "x", "feed_name": MOON, "title": "Old format moon", "published_at": "2026-12-18",
             "total_score": 39, "published_summary_id": 92},
            {"guid": "y", "feed_name": MM, "title": "Old format good", "published_at": "2026-12-18",
             "total_score": 66, "published_summary_id": 93}]
    S = [summary(92, MOON, "Old format moon"), summary(93, MM, "Old format good")]
    logs = []
    g.apply_publish_gate(summaries=S, previously_published=set(), scores_path=scores_file(rows), log=logs.append)
    # 92 is Moonshots: never blocked (Dec 17, 2026, 1:10 PM CT), even in an old snapshot.
    assert [s["id"] for s in S] == [92, 93]
    assert S[1]["top_pick"] is True
    assert any("no publish field" in m for m in logs)


def test_gate_can_be_disabled(monkeypatch, scores_file):
    monkeypatch.setenv("DITKA_PUBLISH_GATE", "0")
    S = [summary(94, A16Z, "Low", )]
    p = scores_file([row(94, A16Z, "Low", 10, False, "score_lt_50")])
    assert g.apply_publish_gate(summaries=S, previously_published=set(), scores_path=p, log=lambda m: None) is None
    assert len(S) == 1


def test_files_hook_keeps_history_and_tags(tmp_path, scores_file, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    S = [summary(95, A16Z, "Old weak"), summary(96, MM, "New weak"), summary(97, MM, "New good")]
    (site / "podcast_summaries.json").write_text(json.dumps(S), encoding="utf-8")
    (site / "archive.json").write_text(json.dumps({"insights": [
        insight(1095, 95, A16Z, "Old weak"), insight(1096, 96, MM, "New weak"), insight(1097, 97, MM, "New good")]}),
        encoding="utf-8")
    p = scores_file([row(95, A16Z, "Old weak", 30, False, "score_lt_50"),
                     row(96, MM, "New weak", 30, False, "score_lt_50"),
                     row(97, MM, "New good", 70, True, top=True)])
    monkeypatch.setenv("DITKA_SCORES_PATH", str(p))
    g.apply_publish_gate_to_files(site, previously_published={95}, log=lambda m: None)
    out = json.loads((site / "podcast_summaries.json").read_text())
    assert sorted(s["id"] for s in out) == [95, 97]
    arch = json.loads((site / "archive.json").read_text())
    assert sorted(i["podcast_episode_id"] for i in arch["insights"]) == [95, 97]


def test_archive_only_insights_never_held_when_judged_from_archive(scores_file):
    """Archive insights include episodes that were never site summaries."""
    rows = [row(12, MM, "Old good", 71, True, top=True)]
    arch = {"insights": [insight(1012, 12, MM, "Old good"),
                         insight(1016, 16, A16Z, "Never a site summary", "2026-05-01")]}
    main = {"insights": [insight(1012, 12, MM, "Old good", main=1)]}
    dd = {"1012": {"insight_id": 1012, "podcast_episode_id": 12}}
    g.apply_publish_gate(archive=arch, main_content=main, deepdives=dd, previously_published={12},
                         current_summary_ids={12}, scores_path=scores_file(rows), skips=set(), log=lambda m: None)
    assert sorted(i["id"] for i in arch["insights"]) == [1012, 1016]


def test_new_held_episode_removed_from_archive_and_deepdives(scores_file):
    rows = [row(12, MM, "Old good", 71, True), row(13, A16Z, "New weak", 20, False, "score_lt_50")]
    arch = {"insights": [insight(1012, 12, MM, "Old good"), insight(1013, 13, A16Z, "New weak"),
                         insight(1016, 16, A16Z, "Never a site summary", "2026-05-01")]}
    dd = {"1013": {"insight_id": 1013, "podcast_episode_id": 13}}
    st = g.apply_publish_gate(archive=arch, main_content={"insights": []}, deepdives=dd,
                              previously_published={12}, current_summary_ids={12, 13},
                              scores_path=scores_file(rows), skips=set(), log=lambda m: None)
    assert st["held_new_episode_ids"] == [13]
    assert sorted(i["id"] for i in arch["insights"]) == [1012, 1016]
    assert "1013" not in dd


def test_scores_file_is_reread_each_export(scores_file):
    p = scores_file([row(12, MM, "Ep", 71, True)])
    S = [summary(12, MM, "Ep")]
    g.apply_publish_gate(summaries=S, previously_published=set(), scores_path=p, log=lambda m: None)
    assert [s["id"] for s in S] == [12]
    scores_file([row(12, MM, "Ep", 71, False, "show_cap")])
    S = [summary(12, MM, "Ep")]
    g.apply_publish_gate(summaries=S, previously_published=set(), scores_path=p, log=lambda m: None)
    assert S == []


def test_redteam_scored_row_keeps_score_fields_distinct(scores_file):
    r = row(98, A16Z, "Red Team rescored", 34.0, True)
    r.update({"ditka_score": 49.0, "total_score": 49.0, "redteam_score": 34.0, "gate_score_source": "redteam"})
    S = [summary(98, A16Z, "Red Team rescored")]
    stats, arch, main, dd = run([r], S, prev={98}, scores_file=scores_file)
    rec = S[0]
    assert rec["score"] == 34.0
    assert rec["ditka_score"] == 49.0
    assert rec["redteam_score"] == 34.0
    assert rec["gate_score_source"] == "redteam"
    ins = arch["insights"][0]
    assert (ins["score"], ins["ditka_score"], ins["redteam_score"], ins["gate_score_source"]) == (34.0, 49.0, 34.0, "redteam")
    home = [i for i in main["insights"] if i["podcast_episode_id"] == 98]
    assert home and home[0]["ditka_score"] == 49.0 and home[0]["score"] == 34.0


def test_ditka_only_row_has_null_redteam_score(scores_file):
    r = row(99, MM, "Ditka only", 71.0, True, top=True)
    r.update({"ditka_score": 71.0, "redteam_score": None, "gate_score_source": "ditka"})
    S = [summary(99, MM, "Ditka only")]
    run([r], S, prev={99}, scores_file=scores_file)
    assert S[0]["score"] == 71.0 and S[0]["ditka_score"] == 71.0
    assert S[0]["redteam_score"] is None and S[0]["gate_score_source"] == "ditka"


def test_old_row_without_ditka_score_field_uses_total_score(scores_file):
    r = row(100, MM, "Old snapshot row", 58.0, True)
    S = [summary(100, MM, "Old snapshot row")]
    run([r], S, prev={100}, scores_file=scores_file)
    assert S[0]["ditka_score"] == 58.0
    assert "redteam_score" not in S[0] and "gate_score_source" not in S[0]


def test_ledger_with_gate_score_column_reads_publish(tmp_path):
    db = tmp_path / "ledger_gate.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE episodes (guid TEXT, url TEXT, feed_name TEXT, title TEXT, published_at TEXT,"
                " total_score REAL, decision TEXT, published_summary_id INTEGER, publish INTEGER,"
                " publish_block_reason TEXT, top_pick INTEGER, gate_score REAL, is_replay INTEGER, week_ct TEXT,"
                " ditka_score REAL, redteam_score REAL, gate_score_source TEXT)")
    con.execute("INSERT INTO episodes VALUES ('g2','u2',?, 'Ledger RT', '2026-12-18', 49, 'DEFER', 101, 0,"
                " 'score_lt_50', 0, 34, 0, '2026-12-14', 49, 34, 'redteam')", (A16Z,))
    con.commit()
    con.close()
    S = [summary(101, A16Z, "Ledger RT")]
    stats = g.apply_publish_gate(summaries=S, previously_published=set(), ledger_path=db, log=lambda m: None)
    assert stats["held_new_episode_ids"] == [101]
    src, _ = g.load_gate_source(ledger_path=db)
    assert src.has_publish_field is True
    assert (src.rows[0].score, src.rows[0].ditka_score, src.rows[0].redteam_score) == (34.0, 49.0, 34.0)
