"""Never-block exemption for Moonshots and Lyn Alden (Jared, Dec 17, 2026, 1:10 PM CT).

"and don't block Moonshots or Lyn Alden ever." -> publish=true,
publish_block_reason=null regardless of score, replay flag, 25% weekly show cap,
missing scores entry, or unusable scores file. Every other episode stays
fail-closed.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ditka_publish_gate as g
from test_ditka_publish_gate import (  # noqa: F401  (fixtures)
    A16Z, MM, MOON, insight, isolate_sources, row, run, scores_file, summary,
)


def ids(S):
    return sorted(s["id"] for s in S)


# ------------------------------------------------------------ Moonshots


@pytest.mark.parametrize("score,reason,replay", [
    (39, "score_lt_50", False),
    (80, "replay", True),
    (70, "show_cap", False),
])
def test_moonshots_allowed_whatever_the_block(scores_file, score, reason, replay):
    rows = [row(3, MOON, "Moonshots weekly", score, False, reason, replay=replay),
            row(4, A16Z, "Low", 20, False, "score_lt_50")]
    S = [summary(3, MOON, "Moonshots weekly"), summary(4, A16Z, "Low")]
    stats, arch, main, dd = run(rows, S, prev=set(), scores_file=scores_file)
    assert ids(S) == [3]
    assert S[0]["publish"] is True and S[0]["publish_block_reason"] is None
    assert stats["held_new_episode_ids"] == [4]
    assert stats["never_block_episode_ids"] == [3]
    assert [i["podcast_episode_id"] for i in arch["insights"]] == [3]


def test_moonshots_missing_from_scores_is_allowed(scores_file):
    rows = [row(4, A16Z, "Other", 70, True)]
    S = [summary(3, "moonshots", "Brand new Moonshots episode"), summary(4, A16Z, "Other"),
         summary(5, MM, "Unscored Monetary Matters")]
    stats, arch, main, dd = run(rows, S, prev=set(), scores_file=scores_file)
    assert ids(S) == [3, 4]
    assert S[0]["publish"] is True and S[0]["publish_block_reason"] is None


def test_moonshots_match_is_on_show_name_not_title(scores_file):
    # "Moonshot AI" in another show's title is not the Moonshots show.
    rows = [row(6, A16Z, "Moonshot AI valued at $20B", 30, False, "score_lt_50"),
            row(7, "The Moonshot Podcast", "Google X", 30, False, "score_lt_50")]
    S = [summary(6, A16Z, "Moonshot AI valued at $20B"), summary(7, "The Moonshot Podcast", "Google X")]
    stats, *_ = run(rows, S, prev=set(), scores_file=scores_file)
    assert S == [] and stats["held_new_episode_ids"] == [6, 7]


# ------------------------------------------------------------ Lyn Alden


@pytest.mark.parametrize("score,reason,replay", [
    (39, "score_lt_50", False),
    (80, "replay", True),
    (70, "show_cap", False),
])
def test_lyn_alden_in_title_allowed_whatever_the_block(scores_file, score, reason, replay):
    t = "MacroVoices #563 LYN ALDEN: The AI Arms Race"
    rows = [row(10, "Macro Voices", t, score, False, reason, replay=replay),
            row(11, "Macro Voices", "MacroVoices #562 Jim Bianco", 30, False, "score_lt_50")]
    S = [summary(10, "Macro Voices", t), summary(11, "Macro Voices", "MacroVoices #562 Jim Bianco")]
    stats, arch, main, dd = run(rows, S, prev=set(), scores_file=scores_file)
    assert ids(S) == [10]
    assert S[0]["publish"] is True and S[0]["publish_block_reason"] is None
    assert stats["held_new_episode_ids"] == [11]


def test_lyn_alden_in_guest_or_speakers_allowed(scores_file):
    rows = [row(12, MM, "Macro talk", 30, False, "score_lt_50"),
            row(13, MM, "Panel talk", 30, False, "score_lt_50")]
    a = dict(summary(12, MM, "Macro talk"), guests=["Lyn Alden"])
    b = dict(summary(13, MM, "Panel talk"), speakers="Jack Farley, lyn alden")
    S = [a, b]
    stats, *_ = run(rows, S, prev=set(), scores_file=scores_file)
    assert ids(S) == [12, 13]
    assert all(s["publish"] is True and s["publish_block_reason"] is None for s in S)


def test_lyn_alden_only_in_summary_allowed_and_missing_entry(scores_file):
    rows = [row(20, A16Z, "Other", 70, True)]
    s = summary(14, "Macro Voices", "Macro Voices Episode 525: Multi-Polar World Order")
    s["summary"] = "The show features interviews with Lyn Alden, founder of Lyn Alden Investment Strategy."
    S = [s, summary(20, A16Z, "Other")]
    stats, *_ = run(rows, S, prev=set(), scores_file=scores_file)
    assert ids(S) == [14, 20]
    assert S[0]["publish"] is True and S[0]["publish_block_reason"] is None


def test_lyn_alden_from_archive_insight_summary_when_judged_without_summaries(scores_file):
    arch = {"insights": [dict(insight(1014, 14, "Macro Voices", "Macro Voices Episode 525"),
                              summary="Interviews with Lyn Alden and Michael Every."),
                         insight(1015, 15, A16Z, "Low one")],
            "definitions": [], "overton": []}
    rows = [row(14, "Macro Voices", "Macro Voices Episode 525", 30, False, "score_lt_50"),
            row(15, A16Z, "Low one", 30, False, "score_lt_50")]
    g.apply_publish_gate(archive=arch, previously_published=set(), current_summary_ids={14, 15},
                         scores_path=scores_file(rows), log=lambda m: None)
    assert [i["podcast_episode_id"] for i in arch["insights"]] == [14]


def test_lyn_alden_replay_in_title_is_still_allowed(scores_file):
    t = "Lyn Alden on Macro Consequences of AI (Monitoring The Situation Replay)"
    rows = [row(16, MM, t, 60, False, "replay", replay=True)]
    S = [summary(16, MM, t)]
    run(rows, S, prev=set(), scores_file=scores_file)
    assert ids(S) == [16]


# ------------------------------------------------------------ fail-closed kept for others


def test_non_exempt_low_score_or_missing_still_blocked(scores_file):
    rows = [row(30, A16Z, "Low", 49.9, False, "score_lt_50"), row(31, MM, "Capped", 70, False, "show_cap")]
    S = [summary(30, A16Z, "Low"), summary(31, MM, "Capped"), summary(32, MM, "Not scored yet")]
    stats, arch, *_ = run(rows, S, prev=set(), scores_file=scores_file)
    assert S == []
    assert stats["held_new_episode_ids"] == [30, 31, 32]


def test_scores_missing_holds_others_but_keeps_exempt(tmp_path):
    S = [summary(40, MOON, "Moonshots new"), summary(41, MM, "Lyn Alden on debt"),
         summary(42, A16Z, "Regular new"), summary(43, MM, "Old regular")]
    stats = g.apply_publish_gate(summaries=S, previously_published={43},
                                 scores_path=tmp_path / "missing.json", log=lambda m: None)
    assert stats["fail_closed"] is True
    assert ids(S) == [40, 41, 43]
    assert stats["held_new_episode_ids"] == [42]
    assert stats["never_block_kept_episode_ids"] == [40, 41]


def test_scores_missing_still_holds_non_exempt(tmp_path):
    S = [summary(50, A16Z, "Regular new"), summary(51, "The Moonshot Podcast", "Google X")]
    stats = g.apply_publish_gate(summaries=S, previously_published=set(),
                                 scores_path=tmp_path / "missing.json", log=lambda m: None)
    assert stats["fail_closed"] is True and S == []


# ------------------------------------------------------------ committed snapshot


def test_repo_scores_snapshot_never_blocks_moonshots_or_alden():
    import json
    p = Path(__file__).parent / "state" / "showrunner_scores.json"
    eps = json.loads(p.read_text(encoding="utf-8"))["episodes"]
    moon = [e for e in eps if "moonshots" in e["feed_name"].lower()]
    assert moon and all(e["publish"] is True and e["publish_block_reason"] is None for e in moon)
    alden = [e for e in eps if "alden" in e["title"].lower()]
    assert alden and all(e["publish"] is True and e["publish_block_reason"] is None for e in alden)
