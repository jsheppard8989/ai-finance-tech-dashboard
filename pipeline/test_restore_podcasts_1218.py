"""Regression tests for Dec 18, 2026 podcast export unblock (style gate + showrunner sync)."""
import json
from pathlib import Path

import export_data
import publish_guard


PIPELINE_DIR = Path(__file__).resolve().parent


def test_dec18_bet_wording_overrides_pass_style_gate():
    obj = {
        "archive": {
            "insights": [
                {
                    "id": 805,
                    "title": "Andy Jassy: Amazon's AI Buildout",
                    "summary": "he describes Amazon’s big-bet process as a four-question framework.",
                }
            ]
        },
        "deepDives": {
            "811": {
                "ticker_analysis": {
                    "STRIP": {
                        "rationale": "some large private holdings behave more like scaled platform companies than classic venture bets.",
                        "positioning": "Watch",
                    }
                }
            }
        },
    }
    export_data._apply_summary_overrides(obj)
    assert "Amazon’s major-initiative process" in obj["archive"]["insights"][0]["summary"]
    assert "classic venture investments." in obj["deepDives"]["811"]["ticker_analysis"]["STRIP"]["rationale"]
    assert publish_guard.find_style_gate_hits(obj, "data.js") == []


def test_showrunner_scores_includes_credit_edge_shah():
    sr = json.loads((PIPELINE_DIR / "state" / "showrunner_scores.json").read_text())
    assert sr["episode_count"] >= 215
    hits = [
        e for e in sr["episodes"]
        if "morgan stanley" in (e.get("title") or "").lower()
        and "shah" in (e.get("title") or "").lower()
    ]
    assert len(hits) == 1
    assert hits[0]["publish"] is True
    # Red Team scored Shah 63.0 on Dec 17 9:32 PM CT; the gate uses Red Team's score
    # when present, so the gate score is 63 and it is not a top pick (needs >= 65).
    assert hits[0]["redteam_score"] == 63.0
    assert hits[0]["gate_score_source"] == "redteam"
    assert hits[0]["score"] == 63.0
    assert hits[0]["top_pick"] is False
