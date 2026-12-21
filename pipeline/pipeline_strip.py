#!/usr/bin/env python3
"""Build site/data/pipeline_strip.json for the "How this site is built" strip on index.html.

Jared approved "How this is built" concept 1 (pipeline strip) on Dec 16, 2026, 7:16 PM CT.
Every number comes from a real source in (or synced to) the repo; nothing is hardcoded.
If a source is missing, the previous value in pipeline_strip.json is kept together with its
own as-of stamp, so a stale or absent source never turns into a made-up number.

Sources
  feeds       podcast_feeds.txt (active feed URLs, pipeline.podcast_feeds_util)
  scores      Ditka's Show Runner snapshot (showrunner_scores.json): episodes whose
              release date (published_at, UTC date, as in Ditka's ledger) falls in the
              trailing 7 days ending on the as-of date.
  summaries   site/data/podcast_summaries.json (library size; episode_date in the window)
  publishes   git history of main: merged "publish/dashboard-export-*" PRs in the window
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

try:
    from zoneinfo import ZoneInfo
    CT = ZoneInfo("America/Chicago")
except Exception:  # pragma: no cover
    CT = timezone(timedelta(hours=-6))

PIPELINE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PIPELINE_DIR.parent
SITE_DIR = REPO_ROOT / "site"
OUT_PATH = SITE_DIR / "data" / "pipeline_strip.json"
WINDOW_DAYS = 7
BOX_SCORES = Path("/workspace/cos/showrunner/runs/showrunner_scores.json")


def _now_ct() -> datetime:
    return datetime.now(CT)


def _iso(dt: datetime) -> str:
    return dt.astimezone(CT).replace(microsecond=0).isoformat()


def _mtime_ct(p: Path) -> datetime:
    return datetime.fromtimestamp(p.stat().st_mtime, CT)


def _window(as_of: date) -> tuple[date, date]:
    return as_of - timedelta(days=WINDOW_DAYS - 1), as_of


def _in(d: Optional[date], start: date, end: date) -> bool:
    return d is not None and start <= d <= end


def count_feeds(path: Optional[Path] = None) -> Optional[dict]:
    p = Path(path) if path else REPO_ROOT / "podcast_feeds.txt"
    if not p.exists():
        return None
    urls = [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip().startswith("http")]
    if not urls:
        return None
    # as-of = last commit that changed the feed list (falls back to file mtime)
    as_of = None
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cI", "--", p.name], cwd=p.parent,
                             capture_output=True, text=True, timeout=20)
        if out.returncode == 0 and out.stdout.strip():
            as_of = datetime.fromisoformat(out.stdout.strip())
    except Exception:
        pass
    return {"value": len(urls), "as_of": _iso(as_of or _mtime_ct(p)), "source": "podcast_feeds.txt"}


def resolve_scores_path(explicit: Optional[Path] = None) -> Optional[Path]:
    cands = []
    if explicit:
        cands.append(Path(explicit))
    env = os.environ.get("SHOWRUNNER_SCORES_PATH", "").strip()
    if env:
        cands.append(Path(env).expanduser())
    cands += [BOX_SCORES, PIPELINE_DIR / "state" / "showrunner_scores.json",
              PIPELINE_DIR / "data" / "showrunner_scores.json"]
    found = []
    for c in cands:
        try:
            if c.exists():
                d = json.loads(c.read_text(encoding="utf-8"))
                exp = d.get("exported_at")
                ts = datetime.fromisoformat(str(exp).replace("Z", "+00:00")) if exp else _mtime_ct(c)
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=CT)
                found.append((ts, c))
        except Exception:
            continue
    if not found:
        return None
    # newest snapshot wins (the Mac copy can lag the box copy)
    return max(found, key=lambda x: x[0])[1]


def count_scored(as_of: date, scores_path: Optional[Path] = None) -> Optional[dict]:
    p = resolve_scores_path(scores_path)
    if p is None:
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        eps = d.get("episodes") or []
    except Exception:
        return None
    start, end = _window(as_of)
    n = 0
    for e in eps:
        s = str(e.get("published_at") or "")
        try:
            t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            continue
        rd = t.astimezone(timezone.utc).date() if t.tzinfo else t.date()
        if _in(rd, start, end):
            n += 1
    exp = d.get("exported_at")
    try:
        ts = datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=CT)
    except Exception:
        ts = _mtime_ct(p)
    return {"value": n, "as_of": _iso(ts), "source": "showrunner_scores.json (episode scoring ledger)",
            "window": [start.isoformat(), end.isoformat()]}


def count_summaries(as_of: date, path: Optional[Path] = None) -> Optional[dict]:
    p = Path(path) if path else SITE_DIR / "data" / "podcast_summaries.json"
    if not p.exists():
        return None
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if isinstance(items, dict):
        items = next((v for v in items.values() if isinstance(v, list)), [])
    start, end = _window(as_of)
    week = 0
    for it in items:
        try:
            ed = date.fromisoformat(str(it.get("episode_date") or "")[:10])
        except ValueError:
            continue
        if _in(ed, start, end):
            week += 1
    asof = _iso(_mtime_ct(p))
    try:
        st = json.loads((SITE_DIR / "data" / "status.json").read_text(encoding="utf-8"))
        lr = datetime.fromisoformat(st["last_pipeline_run"])
        asof = _iso(lr if lr.tzinfo else lr.replace(tzinfo=CT))
    except Exception:
        pass
    return {"library": {"value": len(items), "as_of": asof, "source": "site/data/podcast_summaries.json"},
            "week": {"value": week, "as_of": asof, "source": "site/data/podcast_summaries.json",
                      "window": [start.isoformat(), end.isoformat()]}}


def count_publishes(as_of: date, repo: Optional[Path] = None) -> Optional[dict]:
    repo = Path(repo) if repo else REPO_ROOT
    start, end = _window(as_of)
    try:
        # origin/main when available, else HEAD
        ref = "origin/main"
        chk = subprocess.run(["git", "rev-parse", "--verify", "-q", ref], cwd=repo, capture_output=True, text=True)
        if chk.returncode != 0:
            ref = "HEAD"
        out = subprocess.run(["git", "log", ref, "--format=%cI%x09%s",
                              f"--since={(start - timedelta(days=1)).isoformat()}"],
                             cwd=repo, capture_output=True, text=True, timeout=30)
        if out.returncode != 0:
            return None
    except Exception:
        return None
    n = 0
    for line in out.stdout.splitlines():
        if "\t" not in line:
            continue
        ts, subj = line.split("\t", 1)
        if "publish/dashboard-export-" not in subj and not subj.startswith("Publish site"):
            continue
        d = datetime.fromisoformat(ts).astimezone(CT).date()
        if _in(d, start, end):
            n += 1
    # as-of = the newest publish counted (stable between refreshes), else the ref's last commit
    newest = None
    for line in out.stdout.splitlines():
        if "\t" not in line:
            continue
        ts, subj = line.split("\t", 1)
        if "publish/dashboard-export-" not in subj and not subj.startswith("Publish site"):
            continue
        d = datetime.fromisoformat(ts).astimezone(CT)
        if _in(d.date(), start, end) and (newest is None or d > newest):
            newest = d
    if newest is None:
        try:
            tip = subprocess.run(["git", "log", "-1", "--format=%cI", ref], cwd=repo,
                                 capture_output=True, text=True, timeout=20).stdout.strip()
            newest = datetime.fromisoformat(tip) if tip else _now_ct()
        except Exception:
            newest = _now_ct()
    return {"value": n, "as_of": _iso(newest), "source": f"git history of {ref}",
            "window": [start.isoformat(), end.isoformat()]}


def _parse_as_of(entry: Optional[dict]) -> Optional[datetime]:
    if not isinstance(entry, dict) or not entry.get("as_of"):
        return None
    try:
        t = datetime.fromisoformat(str(entry["as_of"]).replace("Z", "+00:00"))
        return t.replace(tzinfo=CT) if t.tzinfo is None else t.astimezone(CT)
    except ValueError:
        return None


def _keep_previous(new: Optional[dict], prev: Optional[dict]) -> Optional[dict]:
    """Use the fresh value; otherwise keep the previous one (with its own as-of).

    Also preserves a strictly newer previously synced value (e.g., when GitHub Actions
    runs without /workspace/cos and only sees a stale committed showrunner_scores.json).
    """
    if new is not None:
        if isinstance(prev, dict) and prev.get("value") is not None:
            new_ts, prev_ts = _parse_as_of(new), _parse_as_of(prev)
            if new_ts is not None and prev_ts is not None and prev_ts > new_ts:
                kept = dict(prev)
                kept["carried_forward"] = True
                return kept
        return new
    if isinstance(prev, dict) and prev.get("value") is not None:
        kept = dict(prev)
        kept["carried_forward"] = True
        return kept
    return None


def build(as_of: Optional[date] = None, out_path: Optional[Path] = None,
          scores_path: Optional[Path] = None, write: bool = True) -> dict:
    now = _now_ct()
    as_of = as_of or now.date()
    out_path = Path(out_path) if out_path else OUT_PATH
    prev = {}
    if out_path.exists():
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8")).get("counts", {})
        except Exception:
            prev = {}
    start, end = _window(as_of)
    summ = count_summaries(as_of)
    counts = {
        "feeds": _keep_previous(count_feeds(), prev.get("feeds")),
        "scored_week": _keep_previous(count_scored(as_of, scores_path), prev.get("scored_week")),
        "summaries_week": _keep_previous(summ and summ["week"], prev.get("summaries_week")),
        "summaries_library": _keep_previous(summ and summ["library"], prev.get("summaries_library")),
        "publishes_week": _keep_previous(count_publishes(as_of), prev.get("publishes_week")),
    }
    data = {
        "schema": "pipeline_strip.v1",
        "generated_at": _iso(now),
        "as_of_date": as_of.isoformat(),
        "window": {"start": start.isoformat(), "end": end.isoformat(), "days": WINDOW_DAYS},
        "counts": counts,
    }
    try:
        import team_now
        prev_bots = {}
        if out_path.exists():
            try:
                prev_bots = json.loads(out_path.read_text(encoding="utf-8")).get("bots", {})
            except Exception:
                prev_bots = {}
        feeds_n = (counts.get("feeds") or {}).get("value")
        data["bots"] = team_now.build_bots(now=now, prev_bots=prev_bots, feeds=feeds_n, as_of=as_of)
        data["bots_note"] = ("Each bot's Now line is computed by pipeline/team_now.py from real activity data; "
                             "now_as_of is when that activity happened. Fallback lines (show_now false) mean no "
                             "fresh event in the last 7 days.")
    except Exception as exc:  # never break the counts refresh
        data["bots_error"] = str(exc)[:200]
    if write:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--as-of", help="YYYY-MM-DD (default: today, CT)")
    ap.add_argument("--scores", help="showrunner_scores.json path")
    a = ap.parse_args()
    res = build(as_of=date.fromisoformat(a.as_of) if a.as_of else None,
                scores_path=Path(a.scores) if a.scores else None)
    print(json.dumps(res, indent=2))
