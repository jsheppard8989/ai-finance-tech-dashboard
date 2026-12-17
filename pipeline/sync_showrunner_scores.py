#!/usr/bin/env python3
"""Sync the Show Runner scores snapshot into the repo for the Mac export.

Copies the box snapshot (default /workspace/cos/showrunner/runs/showrunner_scores.json,
or $SHOWRUNNER_SCORES_SOURCE, or --source) to pipeline/state/showrunner_scores.json,
which is committed so Jared's Mac picks it up on git pull before each export.

Validates before writing: valid JSON, a non-empty episodes list, and every
episode has the gate fields `publish` (bool) and `score` (number). On any
problem it exits non-zero and leaves the existing repo copy untouched.

    python3 pipeline/sync_showrunner_scores.py [--source PATH] [--dest PATH] [--check]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent
DEFAULT_SOURCE = Path("/workspace/cos/showrunner/runs/showrunner_scores.json")
DEFAULT_DEST = PIPELINE_DIR / "state" / "showrunner_scores.json"


def _episodes(data):
    if isinstance(data, dict):
        eps = data.get("episodes")
        if isinstance(eps, dict):
            eps = list(eps.values())
    else:
        eps = data
    return eps


def validate(data) -> list:
    errs = []
    eps = _episodes(data)
    if not isinstance(eps, list):
        return ["no episodes list"]
    if not eps:
        return ["episodes list is empty"]
    for n, e in enumerate(eps):
        if not isinstance(e, dict):
            errs.append(f"episode #{n} is not an object")
            continue
        if not isinstance(e.get("publish"), bool):
            errs.append(f"episode #{n} ({e.get('published_summary_id')}): missing/invalid 'publish'")
        sc = e.get("score")
        if isinstance(sc, bool) or not isinstance(sc, (int, float)) or not math.isfinite(sc):
            errs.append(f"episode #{n} ({e.get('published_summary_id')}): missing/invalid 'score'")
    return errs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source")
    ap.add_argument("--dest")
    ap.add_argument("--check", action="store_true", help="validate only, do not write")
    a = ap.parse_args(argv)
    src = Path(a.source or os.environ.get("SHOWRUNNER_SCORES_SOURCE", "").strip() or DEFAULT_SOURCE).expanduser()
    dst = Path(a.dest).expanduser() if a.dest else DEFAULT_DEST
    if not src.is_file():
        print(f"sync_showrunner_scores: source not found: {src}", file=sys.stderr)
        return 2
    try:
        text = src.read_text(encoding="utf-8")
        data = json.loads(text)
    except Exception as e:
        print(f"sync_showrunner_scores: source unreadable/invalid JSON: {src} ({e})", file=sys.stderr)
        return 3
    errs = validate(data)
    if errs:
        print(f"sync_showrunner_scores: invalid scores file {src}: " + "; ".join(errs[:5])
              + (f" (+{len(errs) - 5} more)" if len(errs) > 5 else ""), file=sys.stderr)
        return 4
    n = len(_episodes(data))
    stamp = data.get("exported_at") if isinstance(data, dict) else None
    if a.check:
        print(f"sync_showrunner_scores: OK {src} ({n} episodes, exported_at {stamp})")
        return 0
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file() and dst.read_text(encoding="utf-8") == text:
        print(f"sync_showrunner_scores: unchanged {dst} ({n} episodes, exported_at {stamp})")
        return 0
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, dst)
    print(f"sync_showrunner_scores: wrote {dst} from {src} ({n} episodes, exported_at {stamp})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
