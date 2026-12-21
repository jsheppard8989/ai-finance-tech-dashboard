#!/usr/bin/env python3
"""Refresh site/data/pipeline_strip.json (the "Site Flow" strip counts on index.html).

Plumbing, Dec 16 2026 (hardened Dec 21 2026). Wraps pipeline_strip.build() and adds a
`sources` block that says, for each live count, exactly where it comes from, how it is
computed, and its as-of stamp, so every number on the homepage can be checked by a visitor
or reviewer.

Counts (all computed from repo/box data, none hardcoded):
  feeds             podcast_feeds.txt: active feed URLs
  summaries_week    site/data/podcast_summaries.json: summaries whose episode_date is in the
                    trailing 7-day window ending on the as-of date
  summaries_library site/data/podcast_summaries.json: number of summaries
  scored_week       showrunner_scores.json (episode scoring ledger): episodes whose
                    published_at (UTC date) is in the window. Looked up in
                    $SHOWRUNNER_SCORES_PATH, /workspace/cos/showrunner/runs/showrunner_scores.json,
                    pipeline/state/showrunner_scores.json, then pipeline/data/showrunner_scores.json.
  publishes_week    git history of origin/main (full, not shallow): merged
                    publish/dashboard-export-* PRs in the window

A count that cannot be computed and has no previously sourced value is written as
{"value": null, "unavailable": true}; index.html then hides that count instead of showing a
stale hardcoded number. Output is only rewritten when the semantic card or count payload
changes (ignoring generated_at, as_of_date, window, as_of, when, and carried_forward),
so scheduled refreshes never create empty or timestamp-only commits.

Usage: python3 pipeline/refresh_pipeline_strip.py [--as-of YYYY-MM-DD] [--scores PATH] [--check]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline_strip as ps  # noqa: E402

OUT_PATH = ps.OUT_PATH

SOURCE_DOCS = {
    "feeds": {
        "source": "podcast_feeds.txt",
        "method": "number of active feed URLs (lines starting with http)",
        "label": "podcast feeds checked",
    },
    "summaries_week": {
        "source": "site/data/podcast_summaries.json",
        "method": "summaries whose episode_date falls in the trailing 7-day window",
        "label": "summaries live (window episodes)",
    },
    "summaries_library": {
        "source": "site/data/podcast_summaries.json",
        "method": "total number of summaries in the library",
        "label": "summaries in the library",
    },
    "scored_week": {
        "source": "showrunner_scores.json (episode scoring ledger)",
        "method": "scored episodes whose published_at (UTC date) falls in the trailing 7-day window",
        "label": "episodes scored (window)",
    },
    "publishes_week": {
        "source": "git history of origin/main",
        "method": "merged publish/dashboard-export-* pull requests in the trailing 7-day window (CT dates)",
        "label": "site publishes (window)",
    },
}

STAMP_KEYS = {"generated_at", "as_of", "when", "carried_forward", "as_of_date", "window"}


def _is_shallow(repo: Path) -> bool:
    try:
        r = subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=repo,
                           capture_output=True, text=True, timeout=20)
        return r.stdout.strip() == "true"
    except Exception:
        return False


def _without_stamps(obj):
    if isinstance(obj, dict):
        return {k: _without_stamps(v) for k, v in obj.items() if k not in STAMP_KEYS}
    if isinstance(obj, list):
        return [_without_stamps(x) for x in obj]
    return obj


def semantic_payload(data: dict) -> dict:
    """Return only semantic counts and bot card fields (ignoring run timestamps and relative stamps).

    Used to guarantee automated syncs never produce empty or timestamp-only commits.
    """
    if not isinstance(data, dict):
        return {}
    counts_out = {}
    for k, v in (data.get("counts") or {}).items():
        if isinstance(v, dict):
            counts_out[k] = {
                "value": v.get("value"),
                "unavailable": bool(v.get("unavailable", False)),
            }
    bots_out = {}
    for bot, b in (data.get("bots") or {}).items():
        if isinstance(b, dict):
            bots_out[bot] = {
                "now": b.get("now"),
                "now_as_of": b.get("now_as_of"),
                "template": b.get("template"),
                "show_now": bool(b.get("show_now", False)),
                "show_stamp": bool(b.get("show_stamp", False)),
                "inline_when": bool(b.get("inline_when", False)),
            }
    return {"counts": counts_out, "bots": bots_out}


def refresh(as_of: date | None = None, out_path: Path | None = None,
            scores_path: Path | None = None, write: bool = True) -> dict:
    out_path = Path(out_path) if out_path else OUT_PATH
    prev = {}
    if out_path.exists():
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            prev = {}

    # A shallow clone can't count publish PRs; don't let it overwrite a real count with a low one.
    shallow = _is_shallow(ps.REPO_ROOT)
    orig_publishes = ps.count_publishes
    if shallow:
        ps.count_publishes = lambda *a, **k: None
    try:
        data = ps.build(as_of=as_of, out_path=out_path, scores_path=scores_path, write=False)
    finally:
        ps.count_publishes = orig_publishes

    counts = data["counts"]
    sources = {}
    for key, doc in SOURCE_DOCS.items():
        c = counts.get(key)
        if not isinstance(c, dict) or c.get("value") is None:
            counts[key] = {"value": None, "unavailable": True,
                           "reason": f"{doc['source']} not available and no earlier sourced value"}
            sources[key] = dict(doc, value=None, status="unavailable")
            continue
        status = "carried_forward" if c.get("carried_forward") else "fresh"
        if key == "publishes_week" and shallow and c.get("carried_forward"):
            status = "carried_forward (shallow git clone)"
        sources[key] = dict(doc, value=c["value"], as_of=c.get("as_of"), status=status)
        if c.get("window"):
            sources[key]["window"] = c["window"]
    data["sources"] = sources
    data["sources_note"] = ("Each count is computed by pipeline/refresh_pipeline_strip.py from the listed "
                            "source; as_of is when that source was last updated.")

    if write:
        if prev and semantic_payload(prev) == semantic_payload(data):
            return prev  # only timestamps/stamps would change: keep the committed file as is
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--as-of", help="YYYY-MM-DD (default: today, CT)")
    ap.add_argument("--scores", help="showrunner_scores.json path")
    ap.add_argument("--check", action="store_true", help="print result, do not write")
    a = ap.parse_args()
    res = refresh(as_of=date.fromisoformat(a.as_of) if a.as_of else None,
                  scores_path=Path(a.scores) if a.scores else None, write=not a.check)
    print(json.dumps({k: (v or {}).get("value") for k, v in res["counts"].items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
