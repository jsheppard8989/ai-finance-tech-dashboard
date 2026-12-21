#!/usr/bin/env python3
"""Automated box-side refresh for all 7 Site Flow cards in site/data/pipeline_strip.json.

Jared approved (Dec 21, 2026, 3:29 PM CT, /workspace/cos/decisions.md):
"Let's not wait for manual PRs to keep them up to date."

Safe to run from any automated routine (e.g. Tony's nightly 10 PM CT batch or a weekday
afternoon sync). It NEVER dirties the main checkout (/workspace/ai-finance-tech-dashboard):
  1. Fetches origin/main and creates a temporary detached worktree under /tmp.
  2. Runs pipeline/refresh_pipeline_strip.py against live box state (/workspace/cos/...).
  3. Compares semantic_payload(old) vs semantic_payload(new) against origin/main.
  4. If unchanged -> prints NO_CHANGE and exits 0 (zero empty or timestamp-only commits).
  5. If changed -> validates strict public-only privacy guardrails + runs safety pytest suite:
       - pipeline/test_site_signup.py
       - pipeline/test_site_no_box_paths.py
       - pipeline/test_no_trade_content_on_public_site.py
       - pipeline/test_team_now_privacy.py
  6. Only if all checks pass AND --push is passed: commits site/data/pipeline_strip.json
     and pushes to origin main (with clean rebase/retry on fast-forward conflict).
  7. Always cleans up its temporary worktree in try/finally.

Usage:
  python3 pipeline/sync_pipeline_strip_box.py              # dry-run (default)
  python3 pipeline/sync_pipeline_strip_box.py --dry-run    # explicit dry-run
  python3 pipeline/sync_pipeline_strip_box.py --push       # commit & push to origin main if changed
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Optional

DEFAULT_REPO = Path("/workspace/ai-finance-tech-dashboard")
STRIP_REL = Path("site/data/pipeline_strip.json")
SAFETY_TESTS = (
    "pipeline/test_site_signup.py",
    "pipeline/test_site_no_box_paths.py",
    "pipeline/test_no_trade_content_on_public_site.py",
    "pipeline/test_team_now_privacy.py",
)


def _run(cmd: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=180)
    if check and res.returncode != 0:
        raise RuntimeError(
            f"Command failed ({res.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    return res


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _semantic_diff_summary(old_sem: dict, new_sem: dict) -> list[str]:
    changes: list[str] = []
    old_counts = old_sem.get("counts") or {}
    new_counts = new_sem.get("counts") or {}
    for k in sorted(set(old_counts) | set(new_counts)):
        if old_counts.get(k) != new_counts.get(k):
            changes.append(f"count.{k}: {old_counts.get(k)} -> {new_counts.get(k)}")
    old_bots = old_sem.get("bots") or {}
    new_bots = new_sem.get("bots") or {}
    for b in sorted(set(old_bots) | set(new_bots)):
        if old_bots.get(b) != new_bots.get(b):
            old_line = (old_bots.get(b) or {}).get("now")
            new_line = (new_bots.get(b) or {}).get("now")
            old_ts = (old_bots.get(b) or {}).get("now_as_of")
            new_ts = (new_bots.get(b) or {}).get("now_as_of")
            changes.append(f"bot.{b}: {old_line!r} ({old_ts}) -> {new_line!r} ({new_ts})")
    return changes


def sync_box(
    repo: Path = DEFAULT_REPO,
    push: bool = False,
    as_of: Optional[str] = None,
    no_fetch: bool = False,
    base_ref: str = "origin/main",
    keep_worktree: bool = False,
) -> int:
    repo = Path(repo).resolve()
    if not (repo / ".git").exists():
        print(f"ERROR: not a git repository: {repo}", file=sys.stderr)
        return 2

    if not no_fetch:
        _run(["git", "fetch", "origin", "main"], cwd=repo)

    tmp_dir = Path(tempfile.mkdtemp(prefix="tony-pipeline-strip-sync-"))
    wt_dir = tmp_dir / "wt"
    try:
        _run(["git", "worktree", "add", "--detach", str(wt_dir), base_ref], cwd=repo)

        strip_path = wt_dir / STRIP_REL
        old_data = _load_json(strip_path)

        # Run refresh_pipeline_strip.py inside the temp worktree against live box sources.
        cmd = [sys.executable, str(wt_dir / "pipeline" / "refresh_pipeline_strip.py")]
        if as_of:
            cmd += ["--as-of", as_of]
        _run(cmd, cwd=wt_dir)

        new_data = _load_json(strip_path)

        # Import semantic_payload and validate_bots_public_safe from the worktree's own code.
        sys.path.insert(0, str(wt_dir / "pipeline"))
        try:
            import refresh_pipeline_strip as rps
            import team_now as tn
            old_sem = rps.semantic_payload(old_data)
            new_sem = rps.semantic_payload(new_data)
            violations = tn.validate_bots_public_safe(new_data.get("bots") or {})
        finally:
            if sys.path and sys.path[0] == str(wt_dir / "pipeline"):
                sys.path.pop(0)

        if old_sem == new_sem:
            print("NO_CHANGE: site/data/pipeline_strip.json semantic payload is already up to date.")
            return 0

        if violations:
            print("PRIVACY_BLOCK: refusing to sync pipeline_strip.json:", file=sys.stderr)
            for v in violations:
                print(f"  - {v}", file=sys.stderr)
            return 3

        changes = _semantic_diff_summary(old_sem, new_sem)
        print(f"CHANGED ({len(changes)} semantic updates):")
        for c in changes:
            print(f"  - {c}")

        # Run privacy/safety test suite before any commit or push (fail-closed).
        existing_tests = [t for t in SAFETY_TESTS if (wt_dir / t).exists()]
        if not existing_tests:
            print("ERROR: no safety tests found in worktree; refusing to proceed.", file=sys.stderr)
            return 4
        test_res = _run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *existing_tests],
            cwd=wt_dir,
            check=False,
        )
        if test_res.returncode != 0:
            print("TEST_FAILED: safety/privacy tests failed; aborting sync.", file=sys.stderr)
            print(test_res.stdout, file=sys.stderr)
            print(test_res.stderr, file=sys.stderr)
            return 5
        print(f"TESTS_PASS: {', '.join(existing_tests)}")

        if not push:
            print("DRY_RUN: all checks passed; pass --push to commit and push to origin main.")
            return 0

        # Commit and push to origin main with rebase/retry on non-fast-forward conflict.
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M CT")
        _run(["git", "add", "-f", "--", str(STRIP_REL)], cwd=wt_dir)
        # Double-check git actually sees a staged diff
        diff_chk = _run(["git", "diff", "--cached", "--quiet", "--", str(STRIP_REL)], cwd=wt_dir, check=False)
        if diff_chk.returncode == 0:
            print("NO_CHANGE: git staged diff is empty.")
            return 0

        _run(
            [
                "git",
                "commit",
                "-m",
                f"Site Flow strip box sync ({stamp})",
            ],
            cwd=wt_dir,
        )

        last_err = ""
        for attempt in range(1, 4):
            push_res = _run(["git", "push", "origin", "HEAD:main"], cwd=wt_dir, check=False)
            if push_res.returncode == 0:
                sha = _run(["git", "rev-parse", "--short", "HEAD"], cwd=wt_dir).stdout.strip()
                print(f"PUSHED: {sha} -> origin/main (attempt {attempt})")
                return 0
            last_err = push_res.stderr.strip() or push_res.stdout.strip()
            # Re-fetch and rebase cleanly before retrying
            _run(["git", "fetch", "origin", "main"], cwd=wt_dir)
            rb = _run(["git", "rebase", "origin/main"], cwd=wt_dir, check=False)
            if rb.returncode != 0:
                _run(["git", "rebase", "--abort"], cwd=wt_dir, check=False)
                print(f"PUSH_CONFLICT: rebase failed on attempt {attempt}: {rb.stderr}", file=sys.stderr)
                return 6
        print(f"PUSH_FAILED after 3 attempts: {last_err}", file=sys.stderr)
        return 7
    finally:
        if keep_worktree:
            print(f"KEEP_WORKTREE: {wt_dir}")
        else:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(wt_dir)],
                cwd=repo,
                capture_output=True,
                text=True,
                timeout=60,
            )
            shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=str(DEFAULT_REPO), help="Path to main git checkout")
    ap.add_argument("--push", action="store_true", help="Commit and push to origin main if changed (default: dry-run)")
    ap.add_argument("--dry-run", action="store_true", help="Run checks and show diff without pushing (default)")
    ap.add_argument("--as-of", help="Override YYYY-MM-DD as-of date")
    ap.add_argument("--no-fetch", action="store_true", help="Skip git fetch origin main")
    ap.add_argument("--base-ref", default="origin/main", help="Git ref to branch temporary worktree from (default: origin/main)")
    ap.add_argument("--keep-worktree", action="store_true", help="Keep temp worktree for inspection")
    a = ap.parse_args()
    if a.as_of:
        date.fromisoformat(a.as_of)  # validate format early
    do_push = bool(a.push) and not bool(a.dry_run)
    return sync_box(
        repo=Path(a.repo),
        push=do_push,
        as_of=a.as_of,
        no_fetch=a.no_fetch,
        base_ref=a.base_ref,
        keep_worktree=a.keep_worktree,
    )


if __name__ == "__main__":
    sys.exit(main())
