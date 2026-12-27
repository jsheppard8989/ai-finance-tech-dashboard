"""Privacy, >7d quiet rule, semantic diff, and CI preservation tests for Site Flow cards.

Jared approved (Dec 21, 2026, 3:29 PM CT): automate refreshes for all 7 Site Flow bot cards
in site/data/pipeline_strip.json while keeping them strictly public-safe, grounded in real data,
formatted as 'Last: {item} · {date}' when >7 days quiet, and free of empty/timestamp-only churn.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = ROOT / "pipeline"
STRIP = ROOT / "site" / "data" / "pipeline_strip.json"
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import pipeline_strip as ps  # noqa: E402
import refresh_pipeline_strip as rps  # noqa: E402
import team_now as tn  # noqa: E402


# ---------------------------------------------------------------- 1. Strict public-only privacy filter
def test_decisions_excludes_private_trade_desk_headings_and_bodies(tmp_path):
    """Private trade desk / JG / dragonfly-private / options / IRA / ticker-pick entries never leak."""
    dec = tmp_path / "decisions.md"
    dec.write_text(
        "# Jared's decisions log\n"
        "## 2026-12-20 10:00 AM CT — Standardize $1B+ figures to billions on stranded-chips.html\n"
        "- Jared (Wendy chat): public research formatting rule for Scout and G.\n\n"
        "## 2026-12-21 8:00 AM CT — Desk rulebook v2 (JG chat)\n"
        "- Credit spreads, $5k max loss, 4_megacap_framework_v2.md.\n\n"
        "## 2026-12-21 9:00 AM CT — Traditional IRA ANT and MSTR options sizing\n"
        "- Sell 46 ANT shares above $150 in IRA, credit spread on MSTR.\n\n"
        "## 2026-12-21 10:00 AM CT — Dragonfly-private watchlist and price targets\n"
        "- Private repo jsheppard8989/dragonfly-private ticker picks.\n\n"
        "## 2026-12-21 11:00 AM CT — Scout weekly update\n"
        "- Jared (JG chat): move MSTR call spread to Robinhood Traditional IRA with $5k max loss.\n\n"
        "## 2026-12-21 12:00 PM CT — Personal tax and brokerage review\n"
        "- Unrecognized non-public-team item should be fail-closed excluded.\n",
        encoding="utf-8",
    )
    now = datetime(2026, 12, 21, 15, 30, tzinfo=ps.CT)
    e = tn.now_wendy(now, dec)
    assert e is not None
    assert e["show_now"] is True
    assert "stranded-chips.html" in e["now"]
    assert e["now_as_of"].startswith("2026-12-20T10:00:00")
    assert tn.validate_bots_public_safe({"wendy": e}) == []


def test_decisions_fail_closed_when_only_private_or_unallowlisted_items(tmp_path):
    """If decisions.md only has private or unrecognized items, Wendy falls back cleanly."""
    dec = tmp_path / "decisions.md"
    dec.write_text(
        "## 2026-12-21 9:00 AM CT — Sizing update\n"
        "- Generic unrecognized heading.\n\n"
        "## 2026-12-21 10:00 AM CT — Options desk max loss\n"
        "- JG chat, dragonfly-private, IRA.\n",
        encoding="utf-8",
    )
    now = datetime(2026, 12, 21, 15, 30, tzinfo=ps.CT)
    e = tn.now_wendy(now, dec)
    assert e["template"] == "fallback"
    assert e["show_now"] is False
    assert e["now"] == tn.FALLBACK["wendy"]


def test_private_re_blocks_all_forbidden_patterns():
    forbidden = [
        "JG trade desk",
        "dragonfly-private",
        "options desk rulebook",
        "Traditional IRA holdings",
        "personal portfolio rebalance",
        "MSTR credit spread",
        "ANT shares at $150",
        "GOOGL call spread",
        "price target $900",
        "ticker pick",
        "max loss $5k",
        "Robinhood margin",
        "a bet on compute",
        "/workspace/cos/decisions.md",
        "/cursor/stores/store-123",
    ]
    for sample in forbidden:
        assert not tn.safe_text(sample), f"should block: {sample}"
        assert tn.validate_bots_public_safe({"wendy": {"now": sample}}) != [], sample


# ---------------------------------------------------------------- 2. >7 days quiet rule: Last: {item} · {date}
def test_quiet_over_7_days_formats_as_last_item_and_date(tmp_path):
    now = datetime(2026, 12, 21, 15, 30, tzinfo=ps.CT)

    # Wendy >7d
    dec = tmp_path / "decisions.md"
    dec.write_text("## 2026-12-10 2:15 PM CT — Keep Site Flow bot cards fresh\n- Public site.\n", encoding="utf-8")
    w = tn.now_wendy(now, dec)
    assert w["template"] == "fallback" and w["show_now"] is False and w["show_stamp"] is True
    assert w["now"] == "Last: logged Jared's call on Keep Site Flow bot cards fresh"
    assert w["when"] == "Dec 10"

    # Ric >7d
    cdir = tmp_path / "commentary"
    cdir.mkdir()
    (cdir / "2026-12-10.md").write_text("**Published Thu Dec 10, 2026, 6:00 PM CT.**\n", encoding="utf-8")
    r = tn.now_ric(now, cdir)
    assert r["template"] == "fallback" and r["show_now"] is False and r["show_stamp"] is True
    assert r["now"] == "Last: recap for week of Dec 10"
    assert r["when"] == "Dec 10"

    # Red Team >7d
    sp = tmp_path / "scores.json"
    sp.write_text(json.dumps({
        "exported_at": "2026-12-10T12:00:00-06:00",
        "episodes": [
            {
                "published_at": "2026-12-10T12:00:00+00:00",
                "ditka_score": 72,
                "redteam_score": 68,
                "redteam_scored_at": "2026-12-10T13:00:00-06:00",
                "publish": True,
                "feed_name": "Macro Voices",
            }
        ],
    }), encoding="utf-8")
    rt = tn.now_redteam(now, scores_path=sp)
    assert rt["template"] == "fallback" and rt["show_now"] is False and rt["show_stamp"] is True
    assert rt["now"].startswith("Last: scored ")
    assert rt["when"] == "Dec 10"

    # Carried-forward prev aging past 7 days also converts cleanly to Last: {item} · {date}
    aged_prev = {
        "now": "logged Jared's call on Keep Site Flow bot cards fresh.",
        "now_as_of": "2026-12-10T14:15:00-06:00",
        "now_source": "decisions log: latest public-safe decision heading",
        "template": "second",
        "show_now": True,
        "show_stamp": True,
        "inline_when": False,
        "when": "Dec 10",
    }
    carried = tn._carry(aged_prev, now, "wendy")
    assert carried is not None
    assert carried["show_now"] is False and carried["show_stamp"] is True
    assert carried["now"] == "Last: logged Jared's call on Keep Site Flow bot cards fresh"
    assert carried["when"] == "Dec 10"


# ---------------------------------------------------------------- 3. Semantic diff ignores timestamp-only churn
def test_semantic_payload_ignores_timestamps_and_detects_real_changes():
    base = {
        "schema": "pipeline_strip.v1",
        "generated_at": "2026-12-21T15:00:00-06:00",
        "as_of_date": "2026-12-21",
        "window": {"start": "2026-12-15", "end": "2026-12-21", "days": 7},
        "counts": {
            "feeds": {"value": 11, "as_of": "2026-12-17T13:28:33-06:00"},
            "scored_week": {"value": 24, "as_of": "2026-12-21T13:01:51-06:00"},
        },
        "bots": {
            "wendy": {
                "now": "logged Jared's call on Keep all 7 Site Flow bot cards updated automatically.",
                "now_as_of": "2026-12-21T15:29:00-06:00",
                "now_source": "decisions log",
                "template": "second",
                "show_now": True,
                "show_stamp": True,
                "inline_when": False,
                "when": "10m ago",
            }
        },
    }
    # Only run stamps, window, relative 'when', and carried_forward changed -> MUST compare equal
    stamp_only = copy.deepcopy(base)
    stamp_only["generated_at"] = "2026-12-22T09:00:00-06:00"
    stamp_only["as_of_date"] = "2026-12-22"
    stamp_only["window"] = {"start": "2026-12-16", "end": "2026-12-22", "days": 7}
    stamp_only["counts"]["feeds"]["as_of"] = "2026-12-22T09:00:00-06:00"
    stamp_only["bots"]["wendy"]["when"] = "Dec 21"
    stamp_only["bots"]["wendy"]["carried_forward"] = True
    assert rps.semantic_payload(base) == rps.semantic_payload(stamp_only)

    # Real card text change -> MUST detect difference
    card_changed = copy.deepcopy(base)
    card_changed["bots"]["wendy"]["now"] = "logged Jared's call on Standardize $1B+ figures to billions."
    assert rps.semantic_payload(base) != rps.semantic_payload(card_changed)

    # Real count value change -> MUST detect difference
    count_changed = copy.deepcopy(base)
    count_changed["counts"]["scored_week"]["value"] = 25
    assert rps.semantic_payload(base) != rps.semantic_payload(count_changed)


# ---------------------------------------------------------------- 4. CI fallback preserves newer box-backed cards
def test_ci_without_box_files_preserves_newer_box_backed_cards(tmp_path, monkeypatch):
    """Simulate GitHub Actions: /workspace/cos missing AND repo showrunner_scores.json is stale (Dec 17)."""
    stale_scores = tmp_path / "stale_showrunner_scores.json"
    stale_scores.write_text(json.dumps({
        "exported_at": "2026-12-17T21:30:20-06:00",
        "episodes": [
            {
                "published_at": "2026-12-17T15:00:00+00:00",
                "ditka_score": 70,
                "redteam_score": 68,
                "redteam_scored_at": "2026-12-17T21:32:00-06:00",
                "publish": True,
                "feed_name": "Macro Voices",
            }
        ],
    }), encoding="utf-8")

    monkeypatch.setattr(tn, "BOX_DECISIONS", tmp_path / "missing_decisions.md")
    monkeypatch.setattr(tn, "BOX_G_LOG", tmp_path / "missing_g_log.md")
    monkeypatch.delenv("DECISIONS_PATH", raising=False)
    monkeypatch.setattr(ps, "resolve_scores_path", lambda explicit=None: stale_scores)
    monkeypatch.setattr(ps, "SITE_DIR", tmp_path / "missing_site")

    now = datetime(2026, 12, 21, 16, 0, tzinfo=ps.CT)
    prev_bots = {
        "wendy": {
            "now": "logged Jared's call on Keep all 7 Site Flow bot cards updated automatically.",
            "now_as_of": "2026-12-21T15:29:00-06:00",
            "now_source": "decisions log: latest public-safe decision heading",
            "template": "second",
            "show_now": True,
            "show_stamp": True,
            "inline_when": False,
            "when": "31m ago",
        },
        "ditka": {
            "now": "picked 17 episodes this week. The a16z Show leads.",
            "now_as_of": "2026-12-21T13:01:51-06:00",
            "now_source": "showrunner_scores.json",
            "template": "second",
            "show_now": True,
            "show_stamp": True,
            "inline_when": False,
            "when": "3h ago",
        },
        "redteam": {
            "now": "scored 24 episodes. 23 matched Ditka.",
            "now_as_of": "2026-12-21T13:01:17-06:00",
            "now_source": "showrunner_scores.json",
            "template": "primary",
            "show_now": True,
            "show_stamp": True,
            "inline_when": False,
            "when": "3h ago",
        },
    }

    bots = tn.build_bots(now=now, prev_bots=prev_bots, feeds=11, as_of=now.date())
    # Wendy (missing decisions.md) is preserved
    assert bots["wendy"]["now"] == prev_bots["wendy"]["now"]
    assert bots["wendy"]["carried_forward"] is True
    # Red Team (stale Dec 17 repo scores vs Dec 21 box-synced prev) is preserved, NOT regressed!
    assert bots["redteam"]["now"] == prev_bots["redteam"]["now"]
    assert bots["redteam"]["now_as_of"] == "2026-12-21T13:01:17-06:00"
    assert bots["redteam"]["carried_forward"] is True
    # Ditka (stale Dec 17 repo scores vs Dec 21 box-synced prev) is preserved, NOT regressed!
    assert bots["ditka"]["now"] == prev_bots["ditka"]["now"]
    assert bots["ditka"]["now_as_of"] == "2026-12-21T13:01:51-06:00"

    # pipeline_strip._keep_previous also refuses to regress scored_week to a stale as_of
    kept = ps._keep_previous(
        {"value": 20, "as_of": "2026-12-17T21:30:20-06:00"},
        {"value": 24, "as_of": "2026-12-21T13:01:51-06:00"},
    )
    assert kept["value"] == 24 and kept["carried_forward"] is True


# ---------------------------------------------------------------- 5. Live committed pipeline_strip.json sanity
def test_live_pipeline_strip_json_is_strictly_public_safe():
    raw = STRIP.read_text(encoding="utf-8")
    data = json.loads(raw)
    bots = data.get("bots") or {}
    assert set(bots.keys()) == set(tn.BOT_IDS)
    violations = tn.validate_bots_public_safe(bots)
    assert violations == [], violations
    assert "/workspace" not in raw
    assert "10236979" not in raw
    assert not re.search(r"\bbets?\b", raw, re.I)

def test_clean_decision_topic_strips_short_hex_hashes():
    """Short sha256 prefixes (e.g. 19a292d3) are stripped from Wendy's decision topic."""
    assert tn._clean_decision_topic("Publish reviewed Dec 24 recap 19a292d3") == "Publish reviewed Dec 24 recap"
    assert tn._clean_decision_topic("Ship PR #1172 (homepage guest-card filter)") == "Ship PR #1172 (homepage guest-card filter)"
    assert tn._clean_decision_topic("20261224 recap and deadbeef note") == "20261224 recap and deadbeef note"


def test_wendy_ship_call_uses_to_ship_grammar(tmp_path):
    decisions = tmp_path / "decisions.md"
    decisions.write_text(
        "## 2026-12-25 2:40 PM CT — Ship PR #1172 (homepage guest-card filter)\n"
        "- Scope: refresh PR #1172 and merge it live.\n",
        encoding="utf-8",
    )
    now = datetime(2026, 12, 25, 15, 0, tzinfo=tn.ps.CT)
    entry = tn.now_wendy(now, decisions=decisions)
    assert entry is not None
    assert entry["now"] == "logged Jared's call to ship PR #1172 (homepage guest-card filter)."
