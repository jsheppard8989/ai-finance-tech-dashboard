#!/usr/bin/env python3
"""Ditka89 publish gate for the podcast export.

Rule approved by Jared, Dec 16, 2026, 6:59 PM CT (decisions.md item 4: "4 is good
full stop"): score < 50 or replay = don't publish; top picks >= 65 (Ditka also
requires >= 2 insight marks); max 25% per show per CT week. Ditka89 computes the
gate and writes the result per episode (see
/workspace/cos/showrunner/TONY_GATE_FIELDS.md). This module does NOT recompute
scores, replays or the cap; it reads Ditka's fields:

  publish               false -> blocked (reasons: score_lt_50, replay, show_cap)
  publish_block_reason  why
  top_pick              published, score >= 65, >= 2 insight marks
  score                 the gate score: Red Team 2.0's score when it has scored
                        the episode, otherwise Ditka's (see gate_score_source)
  ditka_score           Ditka's own score (same as total_score)
  redteam_score         Red Team 2.0's score, null until Red Team scores it
  gate_score_source     'redteam' or 'ditka': whose score the gate used
  is_replay, week_ct, insight_marks, replay_status

Where the gate applies at export:
  * Home page (data.js mainContent.insights): only episodes with publish true.
    Older failing episodes never appear there. The 12 slots are refilled from
    archive-ready insights (non-archived, with a Deep Dive, not in
    main_insight_skips.json), newest first as before, then those cards are
    ordered top_pick desc, score desc, then newest.
    If fewer than 12 pass, the home page shows fewer cards.
  * New episodes (not yet in the previously exported podcast_summaries.json):
    publish false, or missing from Ditka's file / no publish field ("not
    cleared"), -> held out of every exported file (podcast_summaries.json,
    archive.json, data.js archive/mainContent/deepDives).
  * Older episodes already exported: they STAY in the archive and in
    podcast_summaries.json even if they now fail the gate. Nothing is deleted.
  * Every matched record gets publish, publish_block_reason, top_pick, score,
    is_top_pick and ditka_replay, plus ditka_score, redteam_score and
    gate_score_source when Ditka's file carries them (never aliased from score).

Score sources (re-read on every export; first readable wins):
  --ledger/--scores args, then env DITKA_SCORES_PATH, DITKA_LEDGER_PATH,
  SHOWRUNNER_SCORES_PATH, SHOWRUNNER_LEDGER_PATH, then
  pipeline/state/showrunner_scores.json (Mac copy),
  pipeline/data/showrunner_scores.json,
  /workspace/cos/showrunner/runs/showrunner_scores.json (box),
  /workspace/cos/showrunner/ledger.db (box, read-only).
If a source has no publish field at all (old snapshot), publish is derived from
score / is_replay with the approved thresholds and the show cap is not applied
(logged).

Fail closed (Dec 16, 2026 plumbing task; was fail open): if no source can be
read, every source is stale/invalid, or the gate itself errors, the gate holds
every NEW episode (not in the previously exported podcast_summaries.json) out
of podcast_summaries.json, archive.json, data.js and home_data.js, and keeps
the last good homepage list (mainContent.insights from the existing data.js,
else home_data.js) instead of the unfiltered export. Older, already-published
episodes stay in the archive. It logs an error saying why, and never crashes
the export.

Stale: a scores JSON whose exported_at / generated_at (or, if it has neither,
its file mtime) is older than DITKA_SCORES_MAX_AGE_HOURS (default 72). A stale
source is skipped and the next candidate is tried. Set
DITKA_SCORES_MAX_AGE_HOURS=0 to turn the staleness check off.
Disable with DITKA_PUBLISH_GATE=0 (explicit emergency off-switch).

Never-block exemption (Jared, Dec 17, 2026, 1:10 PM CT, decisions.md: "and don't
block Moonshots or Lyn Alden ever."): Moonshots episodes (show/feed name contains
"moonshots") and any episode featuring Lyn Alden ("lyn alden", case-insensitive,
in the title, guest/speaker fields, summary or key takeaways) are always
publish=true with publish_block_reason=null, whatever the score, replay flag,
show cap, or whether the episode is in the scores file. This also holds when the
scores file is missing, stale or invalid (fail closed): exempt new episodes are
not held, while every other new episode still is. Supersedes the Dec 16 removal
of the Moonshots exemption.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

PIPELINE_DIR = Path(__file__).resolve().parent

MIN_PUBLISH_SCORE = 50.0
TOP_PICK_SCORE = 65.0
HOME_SLOTS = 12
DEFAULT_MAX_AGE_HOURS = 72.0

BOX_SCORES = Path("/workspace/cos/showrunner/runs/showrunner_scores.json")
BOX_LEDGER = Path("/workspace/cos/showrunner/ledger.db")

# The ledger stores the gate score as gate_score (the JSON snapshot calls it score).
GATE_COLUMNS = (
    "guid, url, feed_name, title, published_at, total_score, decision, published_summary_id, "
    "publish, publish_block_reason, top_pick, gate_score AS score, is_replay, week_ct, "
    "ditka_score, redteam_score, gate_score_source"
)
GATE_COLUMNS_SCORE = GATE_COLUMNS.replace("gate_score AS score", "score")
BASE_COLUMNS = (
    "guid, url, feed_name, title, published_at, total_score, decision, published_summary_id"
)


def gate_enabled() -> bool:
    return os.environ.get("DITKA_PUBLISH_GATE", "1").strip().lower() not in {"0", "false", "off", "no"}


# ---------------------------------------------------------------- helpers


def _as_float(v: Any) -> Optional[float]:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _as_int(v: Any) -> Optional[int]:
    try:
        return int(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def _as_bool(v: Any) -> Optional[bool]:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in {"true", "1", "yes"}:
        return True
    if s in {"false", "0", "no"}:
        return False
    return None


def _norm_url(u: Any) -> str:
    s = str(u or "").strip()
    return s[:-1] if len(s) > 1 and s.endswith("/") else s


def _norm_title(t: Any) -> str:
    return re.sub(r"\W+", " ", str(t or "").lower()).strip()


def _tokens(t: Any) -> set:
    return {w for w in _norm_title(t).split() if len(w) > 2}


def _norm_show(s: Any) -> str:
    return re.sub(r"\W+", " ", str(s or "").lower()).strip()


# ---------------------------------------------------------------- never-block exemption

# Jared, Dec 17, 2026, 1:10 PM CT (decisions.md): "and don't block Moonshots or
# Lyn Alden ever."
NEVER_BLOCK_SHOW_RE = re.compile(r"\bmoonshots\b")
NEVER_BLOCK_PERSON_RE = re.compile(r"\blyn+e?\s+alden\b")
_EXEMPT_SHOW_KEYS = ("podcast_name", "feed_name", "source_name", "show")
_EXEMPT_TEXT_KEYS = ("episode_title", "title", "summary", "key_takeaway", "key_takeaways",
                    "guests", "guest", "speakers", "speaker", "hosts")


def _flat_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, dict):
        return " ".join(_flat_text(x) for x in v.values())
    if isinstance(v, (list, tuple, set)):
        return " ".join(_flat_text(x) for x in v)
    return str(v)


def never_block_reason(*recs: Any) -> Optional[str]:
    """'moonshots' or 'lyn_alden' if any record is exempt, else None."""
    for rec in recs:
        if rec is None:
            continue
        if isinstance(rec, GateRow):
            shows, texts = [rec.feed_name], [rec.title]
        elif isinstance(rec, dict):
            shows = [_flat_text(rec.get(k)) for k in _EXEMPT_SHOW_KEYS]
            texts = [_flat_text(rec.get(k)) for k in _EXEMPT_TEXT_KEYS]
        else:
            continue
        if any(NEVER_BLOCK_SHOW_RE.search(_norm_show(x)) for x in shows if x):
            return "moonshots"
        blob = re.sub(r"\s+", " ", " ".join(texts).lower())
        if NEVER_BLOCK_PERSON_RE.search(blob):
            return "lyn_alden"
    return None


def _exempt_index(*parts: Any) -> dict:
    """episode id -> exemption, from every summary/insight record (incl. summary text)."""
    out: dict = {}
    for part in parts:
        recs = part if isinstance(part, list) else ((part.get("insights") if isinstance(part, dict) else None) or [])
        for r in recs:
            if not isinstance(r, dict):
                continue
            eid = _as_int(r.get("id")) if _is_summary(r) else _as_int(r.get("podcast_episode_id"))
            if eid is None or eid in out:
                continue
            why = never_block_reason(r)
            if why:
                out[eid] = why
    return out


# ---------------------------------------------------------------- sources


@dataclass
class GateRow:
    guid: str = ""
    url: str = ""
    feed_name: str = ""
    title: str = ""
    published_at: str = ""
    score: Optional[float] = None
    published_summary_id: Optional[int] = None
    publish: Optional[bool] = None
    publish_block_reason: Optional[str] = None
    top_pick: Optional[bool] = None
    is_replay: Optional[bool] = None
    week_ct: str = ""
    derived: bool = False
    ditka_score: Optional[float] = None
    redteam_score: Optional[float] = None
    gate_score_source: Optional[str] = None
    has_ditka_score: bool = False
    has_redteam_score: bool = False


@dataclass
class GateSource:
    rows: list
    source: str
    has_publish_field: bool = True
    by_summary_id: dict = field(default_factory=dict)
    by_guid: dict = field(default_factory=dict)
    by_url: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        for r in self.rows:
            if r.published_summary_id is not None:
                self.by_summary_id.setdefault(r.published_summary_id, r)
            if r.guid:
                self.by_guid.setdefault(r.guid, r)
            if r.url:
                self.by_url.setdefault(_norm_url(r.url), r)


def _row_from_mapping(d: Any) -> Optional[GateRow]:
    if not isinstance(d, dict):
        return None
    score = _as_float(d.get("score"))
    if score is None:
        score = _as_float(d.get("total_score"))
    reason = d.get("publish_block_reason")
    return GateRow(
        guid=str(d.get("guid") or "").strip(),
        url=str(d.get("url") or "").strip(),
        feed_name=str(d.get("feed_name") or d.get("podcast_name") or ""),
        title=str(d.get("title") or d.get("episode_title") or ""),
        published_at=str(d.get("published_at") or d.get("episode_date") or ""),
        score=score,
        published_summary_id=_as_int(d.get("published_summary_id")),
        publish=_as_bool(d.get("publish")) if "publish" in d else None,
        publish_block_reason=str(reason) if reason else None,
        top_pick=_as_bool(d.get("top_pick")) if "top_pick" in d else None,
        is_replay=_as_bool(d.get("is_replay")) if "is_replay" in d else None,
        week_ct=str(d.get("week_ct") or ""),
        ditka_score=_as_float(d.get("ditka_score")) if "ditka_score" in d else _as_float(d.get("total_score")),
        redteam_score=_as_float(d.get("redteam_score")),
        gate_score_source=(str(d.get("gate_score_source")).strip() or None) if d.get("gate_score_source") else None,
        has_ditka_score="ditka_score" in d or d.get("total_score") is not None,
        has_redteam_score="redteam_score" in d,
    )


def _derive_missing_publish(rows: list) -> bool:
    """Old snapshot without Ditka's gate fields: derive publish from score/replay.

    Returns True if rows were derived. The show cap cannot be derived here.
    """
    if any(r.publish is not None for r in rows):
        return False
    for r in rows:
        r.derived = True
        if r.is_replay:
            r.publish, r.publish_block_reason = False, "replay"
        elif r.score is None:
            r.publish = None
        elif r.score < MIN_PUBLISH_SCORE:
            r.publish, r.publish_block_reason = False, "score_lt_50"
        else:
            r.publish, r.publish_block_reason = True, None
        if r.top_pick is None:
            r.top_pick = bool(r.publish) and r.score is not None and r.score >= TOP_PICK_SCORE
    return True


def _read_ledger(path: Path) -> list:
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        con.row_factory = sqlite3.Row
        raw = None
        for q in (GATE_COLUMNS, GATE_COLUMNS_SCORE):
            try:
                raw = con.execute(f"SELECT {q} FROM episodes").fetchall()
                break
            except sqlite3.OperationalError:
                continue
        if raw is None:
            raw = con.execute(f"SELECT {BASE_COLUMNS} FROM episodes").fetchall()
        return [r for r in (_row_from_mapping(dict(x)) for x in raw) if r]
    finally:
        con.close()


def _read_scores_json(path: Path) -> list:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        eps = data.get("episodes")
        if isinstance(eps, dict):
            eps = [dict(v, guid=v.get("guid") or k) for k, v in eps.items() if isinstance(v, dict)]
    else:
        eps = data
    if not isinstance(eps, list):
        raise ValueError("scores JSON has no episodes list")
    return [r for r in (_row_from_mapping(x) for x in eps) if r]


def candidate_sources(ledger_path: Optional[Path] = None, scores_path: Optional[Path] = None) -> list:
    if scores_path is not None:
        return [("scores", Path(scores_path))]
    if ledger_path is not None:
        return [("ledger", Path(ledger_path))]
    out = []
    for env, kind in (
        ("DITKA_SCORES_PATH", "scores"),
        ("DITKA_LEDGER_PATH", "ledger"),
        ("SHOWRUNNER_SCORES_PATH", "scores"),
        ("SHOWRUNNER_LEDGER_PATH", "ledger"),
    ):
        v = os.environ.get(env, "").strip()
        if v:
            out.append((kind, Path(v).expanduser()))
    out += [
        ("scores", PIPELINE_DIR / "state" / "showrunner_scores.json"),
        ("scores", PIPELINE_DIR / "data" / "showrunner_scores.json"),
        ("scores", BOX_SCORES),
        ("ledger", BOX_LEDGER),
    ]
    return out


def max_age_hours() -> float:
    raw = os.environ.get("DITKA_SCORES_MAX_AGE_HOURS", "").strip()
    if not raw:
        return DEFAULT_MAX_AGE_HOURS
    try:
        v = float(raw)
    except ValueError:
        return DEFAULT_MAX_AGE_HOURS
    return v if math.isfinite(v) else DEFAULT_MAX_AGE_HOURS


def _parse_ts(v: Any) -> Optional[datetime]:
    s = str(v or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def source_age(path: Path, kind: str, now: Optional[datetime] = None) -> tuple:
    """Return (age_hours or None, basis). JSON exported_at/generated_at first, else mtime."""
    now = now or datetime.now(timezone.utc)
    basis = "mtime"
    ts = None
    if kind == "scores":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = None
        if isinstance(data, dict):
            for key in ("exported_at", "generated_at"):
                if data.get(key):
                    ts = _parse_ts(data.get(key))
                    basis = key
                    if ts is None:
                        return None, f"{key} unparseable"
                    break
    if ts is None:
        ts = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        basis = "mtime"
    return (now - ts).total_seconds() / 3600.0, basis


def stale_reason(path: Path, kind: str) -> Optional[str]:
    """Reason string if the source is stale, else None."""
    limit = max_age_hours()
    if limit <= 0:
        return None
    try:
        age, basis = source_age(path, kind)
    except Exception as e:
        return f"age unknown ({type(e).__name__}: {e})"
    if age is None:
        return basis
    if age > limit:
        return f"{basis} is {age:.1f}h old (> {limit:g}h)"
    return None


def load_gate_source(ledger_path: Optional[Path] = None, scores_path: Optional[Path] = None) -> tuple:
    """Return (GateSource or None, notes). Re-reads the file on every call.

    Stale sources are skipped (see stale_reason).
    """
    notes: list = []
    for kind, path in candidate_sources(ledger_path, scores_path):
        try:
            if not path.is_file():
                notes.append(f"{kind} not found: {path}")
                continue
            rows = _read_ledger(path) if kind == "ledger" else _read_scores_json(path)
            if not rows:
                notes.append(f"{kind} has no episodes: {path}")
                continue
            why = stale_reason(path, kind)
            if why:
                notes.append(f"{kind} stale: {path} ({why})")
                continue
            src = GateSource(rows=rows, source=str(path))
            if _derive_missing_publish(rows):
                src.has_publish_field = False
                notes.append(f"{path} has no publish field; derived publish from score/replay (no show cap)")
            return src, notes
        except Exception as e:
            notes.append(f"{kind} unreadable: {path} ({type(e).__name__}: {e})")
    return None, notes


# ---------------------------------------------------------------- matching


def _episode_date(rec: dict) -> Optional[date]:
    raw = str(rec.get("episode_date") or rec.get("episode_release_date") or rec.get("source_date") or "")[:10]
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def match_episodes(episodes: list, src: GateSource) -> dict:
    """Map episode id -> (GateRow, how).

    episodes: dicts with id (episode id), podcast_name, episode_title, episode_date.
    Order: published_summary_id, guid, url, show + exact title, then
    show + date (+-1 day) + token overlap >= 0.6 (retitled episodes).
    """
    out: dict = {}
    claimed: set = set()
    pending: list = []
    for s in episodes:
        eid = _as_int(s.get("id"))
        if eid is None or eid in out or any(p.get("id") == eid for p in pending):
            continue
        row, how = src.by_summary_id.get(eid), "summary_id"
        if row is None:
            g = str(s.get("rss_guid") or s.get("guid") or "").strip()
            if g and g in src.by_guid:
                row, how = src.by_guid[g], "guid"
        if row is None:
            u = _norm_url(s.get("audio_url") or s.get("url"))
            if u and u in src.by_url:
                row, how = src.by_url[u], "url"
        if row is not None:
            claimed.add(id(row))
            out[eid] = (row, how)
        else:
            pending.append(s)

    by_show_title: dict = defaultdict(list)
    for r in src.rows:
        by_show_title[(_norm_show(r.feed_name), _norm_title(r.title))].append(r)
    still: list = []
    for s in pending:
        eid = _as_int(s.get("id"))
        cands = [
            r
            for r in by_show_title.get((_norm_show(s.get("podcast_name")), _norm_title(s.get("episode_title"))), [])
            if id(r) not in claimed
        ]
        if len(cands) == 1:
            claimed.add(id(cands[0]))
            out[eid] = (cands[0], "show+title")
        else:
            still.append(s)

    for s in still:
        eid = _as_int(s.get("id"))
        sd = _episode_date(s)
        st = _tokens(s.get("episode_title"))
        best: list = []
        for r in src.rows:
            if id(r) in claimed or _norm_show(r.feed_name) != _norm_show(s.get("podcast_name")):
                continue
            try:
                rd = date.fromisoformat((r.published_at or "")[:10])
            except ValueError:
                continue
            if sd is None or abs((rd - sd).days) > 1:
                continue
            rt = _tokens(r.title)
            j = len(st & rt) / max(1, len(st | rt))
            if j >= 0.6:
                best.append((j, r))
        if best:
            best.sort(key=lambda x: -x[0])
            if len(best) == 1 or best[0][0] > best[1][0]:
                claimed.add(id(best[0][1]))
                out[eid] = (best[0][1], "show+date+tokens")
    return out


# ---------------------------------------------------------------- verdicts


@dataclass
class Verdict:
    episode_id: int
    show: str
    title: str
    episode_date: str
    score: Optional[float]
    publish: Optional[bool]  # None = not cleared (missing / no publish field)
    reason: Optional[str]
    top_pick: bool
    is_replay: Optional[bool]
    previously_published: bool
    match: str = ""
    ditka_score: Optional[float] = None
    redteam_score: Optional[float] = None
    gate_score_source: Optional[str] = None
    has_ditka_score: bool = False
    has_redteam_score: bool = False
    never_block: Optional[str] = None  # 'moonshots' / 'lyn_alden' (Dec 17 exemption)

    @property
    def cleared(self) -> bool:
        return self.publish is True

    @property
    def hold_new(self) -> bool:
        """New episode that must not go out (publish false or not cleared)."""
        return (not self.previously_published) and not self.cleared

    @property
    def status(self) -> str:
        if self.cleared:
            return "publish"
        why = self.reason or "not_cleared"
        if self.previously_published:
            return f"archive_only:{why}"
        return f"held_new:{why}"


def build_verdicts(episodes: list, src: GateSource, previously_published: set,
                   exempt: Optional[dict] = None) -> dict:
    matches = match_episodes(episodes, src)
    exempt = exempt or {}
    out: dict = {}
    for s in episodes:
        eid = _as_int(s.get("id"))
        if eid is None or eid in out:
            continue
        row, how = matches.get(eid, (None, ""))
        d = _episode_date(s)
        ds = d.isoformat() if d else ""
        prev = eid in previously_published
        if row is None:
            v = Verdict(eid, str(s.get("podcast_name") or ""), str(s.get("episode_title") or ""),
                        ds, None, None, "not_cleared", False, None, prev, "none")
        else:
            pub = row.publish
            reason = row.publish_block_reason if pub is False else (None if pub else "not_cleared")
            top = bool(row.top_pick) and pub is True
            v = Verdict(eid, str(s.get("podcast_name") or ""), str(s.get("episode_title") or ""),
                        ds, row.score, pub, reason, top, row.is_replay, prev, how,
                        ditka_score=row.ditka_score, redteam_score=row.redteam_score,
                        gate_score_source=row.gate_score_source,
                        has_ditka_score=row.has_ditka_score, has_redteam_score=row.has_redteam_score)
        why = exempt.get(eid) or never_block_reason(s, row)
        if why:
            # Dec 17, 2026 never-block exemption: always publish, no block reason.
            v.publish, v.reason, v.never_block = True, None, why
        out[eid] = v
    return out


def summarize(verdicts) -> dict:
    vs = list(verdicts)
    c = Counter(v.status for v in vs)
    return {
        "episodes": len(vs),
        "publish": sum(1 for v in vs if v.cleared),
        "top_picks": sum(1 for v in vs if v.top_pick),
        "by_status": dict(sorted(c.items())),
        "unmatched": sum(1 for v in vs if v.match == "none"),
    }


# ---------------------------------------------------------------- export hook


def _annotate(rec: dict, v: Optional[Verdict]) -> None:
    if v is None:
        return
    rec["publish"] = v.publish
    rec["publish_block_reason"] = v.reason
    rec["top_pick"] = bool(v.top_pick)
    rec["score"] = v.score
    # score is the gate score (Red Team when present, else Ditka). ditka_score,
    # redteam_score and gate_score_source come from their own fields only.
    if v.has_ditka_score:
        rec["ditka_score"] = v.ditka_score
    if v.has_redteam_score:
        rec["redteam_score"] = v.redteam_score
    if v.gate_score_source:
        rec["gate_score_source"] = v.gate_score_source
    rec["is_top_pick"] = bool(v.top_pick)
    if v.is_replay is not None:
        rec["ditka_replay"] = bool(v.is_replay)


def _is_summary(rec: dict) -> bool:
    return "episode_title" in rec and "podcast_name" in rec


def _is_insight(rec: dict) -> bool:
    return "podcast_episode_id" in rec and "source_type" in rec


def _insight_episode_map(*parts: Any) -> dict:
    i2e: dict = {}
    for part in parts:
        ins = part.get("insights") if isinstance(part, dict) else None
        for i in ins or []:
            if isinstance(i, dict):
                iid, peid = _as_int(i.get("id")), _as_int(i.get("podcast_episode_id"))
                if iid is not None and peid is not None:
                    i2e[iid] = peid
    return i2e


def _held_record(rec: dict, held: set, held_insights: set) -> bool:
    if _is_summary(rec):
        return _as_int(rec.get("id")) in held
    peid = _as_int(rec.get("podcast_episode_id"))
    if peid is not None and peid in held:
        return True
    if _is_insight(rec) and _as_int(rec.get("id")) in held_insights:
        return True
    iid = _as_int(rec.get("insight_id"))
    if iid is not None and iid in held_insights:
        return True
    return False


def _drop_held(obj: Any, held: set, held_insights: set) -> None:
    if isinstance(obj, list):
        kept = []
        for item in obj:
            _drop_held(item, held, held_insights)
            if isinstance(item, dict) and _held_record(item, held, held_insights):
                continue
            kept.append(item)
        obj[:] = kept
    elif isinstance(obj, dict):
        for key in list(obj.keys()):
            val = obj[key]
            if isinstance(val, (dict, list)):
                _drop_held(val, held, held_insights)
            if isinstance(val, dict) and (
                _held_record(val, held, held_insights)
                or ("insight_id" in val and str(key).isdigit() and int(key) in held_insights)
            ):
                del obj[key]


def _load_main_skips() -> set:
    try:
        data = json.loads((PIPELINE_DIR / "main_insight_skips.json").read_text(encoding="utf-8"))
        return {int(x) for x in data.get("skipped_insight_ids") or []}
    except Exception:
        return set()


def _date_sort_key(i: dict) -> str:
    return str(i.get("episode_release_date") or i.get("source_date") or "")[:10]


def rebuild_home(main_content: dict, archive: Any, deepdives: Any, verdicts: dict,
                 skips: Optional[set] = None, slots: int = HOME_SLOTS) -> dict:
    """Home = up to 'slots' cleared insights, top_pick desc, score desc, newest."""
    skips = _load_main_skips() if skips is None else skips
    existing = {_as_int(i.get("id")): i for i in main_content.get("insights") or [] if isinstance(i, dict)}
    dd_ids = set()
    if isinstance(deepdives, dict):
        dd_ids = {int(k) for k in deepdives.keys() if str(k).isdigit()}
    pool: dict = {}
    arch_ins = archive.get("insights") if isinstance(archive, dict) else None
    for i in arch_ins or []:
        if not isinstance(i, dict) or i.get("source_type") != "podcast":
            continue
        iid = _as_int(i.get("id"))
        if iid is None or iid in skips or i.get("archived_date"):
            continue
        if dd_ids and iid not in dd_ids:
            continue
        pool[iid] = i
    for iid, i in existing.items():
        if iid is not None and iid not in pool and iid not in skips:
            pool[iid] = i
    cands = []
    for iid, i in pool.items():
        v = verdicts.get(_as_int(i.get("podcast_episode_id")))
        if v is None or not v.cleared:
            continue
        cands.append((iid, i, v))
    rank = lambda t: (t[2].top_pick, t[2].score if t[2].score is not None else -1.0,
                      _date_sort_key(t[1]), t[0])
    # Pick the slots the way the home page always has (newest first), but only
    # from episodes Ditka cleared; then order those cards top_pick, score.
    cands.sort(key=lambda t: (_date_sort_key(t[1]), t[0]), reverse=True)
    chosen = cands[:slots]
    chosen.sort(key=rank, reverse=True)
    new_home = []
    for iid, i, v in chosen:
        if iid in existing:
            rec = existing[iid]
        else:
            rec = copy.deepcopy(i)
            rec.setdefault("episode_release_date", rec.get("source_date"))
            if "key_tickers" not in rec and isinstance(deepdives, dict):
                dd = deepdives.get(str(iid))
                kt = dd.get("key_tickers") if isinstance(dd, dict) else None
                if isinstance(kt, str):
                    try:
                        kt = json.loads(kt)
                    except ValueError:
                        kt = None
                rec["key_tickers"] = kt if isinstance(kt, list) else []
        rec["display_on_main"] = 1
        _annotate(rec, v)
        new_home.append(rec)
    before = [_as_int(i.get("id")) for i in main_content.get("insights") or [] if isinstance(i, dict)]
    main_content["insights"] = new_home
    main_content["homeSort"] = "top_pick desc, score desc"
    return {"home_before": before, "home_after": [r.get("id") for r in new_home]}


# ---------------------------------------------------------------- fail closed


def _default_site_dir() -> Path:
    return PIPELINE_DIR.parent / "site" / "data"


def _parse_dashboard_js(text: str) -> Any:
    try:
        from home_bundle import parse_dashboard_js
    except ImportError:  # pragma: no cover
        from pipeline.home_bundle import parse_dashboard_js  # type: ignore
    return parse_dashboard_js(text)


def last_good_home(site_dir: Optional[Path] = None) -> tuple:
    """(insights list, file name) of the homepage list already on disk, or (None, None)."""
    site_dir = Path(site_dir) if site_dir is not None else _default_site_dir()
    for name in ("data.js", "home_data.js"):
        p = site_dir / name
        try:
            if not p.is_file():
                continue
            d = _parse_dashboard_js(p.read_text(encoding="utf-8"))
            ins = (d.get("mainContent") or {}).get("insights")
            if isinstance(ins, list):
                hs = (d.get("mainContent") or {}).get("homeSort")
                return copy.deepcopy(ins), name, hs
        except Exception:
            continue
    return None, None, None


def _base_episodes(summaries, archive, main_content) -> list:
    if isinstance(summaries, list) and summaries:
        return [s for s in summaries if isinstance(s, dict) and _is_summary(s)]
    base, seen = [], set()
    for part in (archive, main_content):
        for i in (part.get("insights") if isinstance(part, dict) else None) or []:
            if isinstance(i, dict) and i.get("podcast_episode_id") is not None:
                eid = _as_int(i.get("podcast_episode_id"))
                if eid in seen:
                    continue
                seen.add(eid)
                base.append({"id": eid, "podcast_name": i.get("source_name"),
                             "episode_title": i.get("title"), "episode_date": i.get("source_date"),
                             "summary": i.get("summary"), "key_takeaway": i.get("key_takeaway")})
    return base


def fail_closed(summaries=None, archive=None, main_content=None, deepdives=None, *,
                previously_published=None, current_summary_ids=None,
                site_dir: Optional[Path] = None, reason: str = "", log=print,
                archive_surface: Optional[str] = None) -> dict:
    """Scores unusable: hold every new episode and keep the last good homepage."""
    base = _base_episodes(summaries, archive, main_content)
    ids = {_as_int(s.get("id")) for s in base} - {None}
    held: set = set()
    history_known = previously_published is not None
    if history_known:
        prev = {_as_int(x) for x in previously_published} - {None}
        held = ids - prev
        if current_summary_ids is not None:
            held &= {_as_int(x) for x in current_summary_ids}
        elif not (isinstance(summaries, list) and summaries):
            # Judged from archive insights alone: cannot tell new from old.
            held = set()
    exempt_kept: set = set()
    if held:
        # Dec 17, 2026 never-block exemption: Moonshots / Lyn Alden episodes are
        # not held even when the scores are unusable. Everything else stays held.
        exempt = _exempt_index(summaries, archive, main_content)
        by_id = {_as_int(s.get("id")): s for s in base}
        exempt_kept = {eid for eid in held
                       if eid in exempt or never_block_reason(by_id.get(eid))}
        held -= exempt_kept
    i2e = _insight_episode_map(archive, main_content)
    held_insights = {iid for iid, eid in i2e.items() if eid in held}

    if isinstance(summaries, list):
        summaries[:] = [s for s in summaries
                        if not (isinstance(s, dict) and _is_summary(s) and _as_int(s.get("id")) in held)]
    for part in (archive, main_content):
        if part is not None:
            _drop_held(part, held, held_insights)
    if deepdives is not None:
        _drop_held(deepdives, held, held_insights)

    home_kept = None
    if isinstance(main_content, dict) and isinstance(main_content.get("insights"), list):
        ins, name, hs = last_good_home(site_dir)
        if ins is not None:
            ins = [i for i in ins if not (isinstance(i, dict) and _held_record(i, held, held_insights))]
            main_content["insights"] = ins
            if hs:
                main_content["homeSort"] = hs
            home_kept = f"{len(ins)} cards from existing {name}"
        else:
            home_kept = f"no previous homepage on disk; export list kept minus held ({len(main_content['insights'])} cards)"

    # Dropped-show list (Jared, Dec 23, 2026): listed episodes stay publish false
    # even when the gate fails closed and does not stamp verdicts.
    import dropped_shows
    dropped_shows.apply_dropped_shows(summaries=summaries, archive=archive,
                                      main_content=main_content, deepdives=deepdives, log=log)
    import publish_pins
    publish_pins.apply_publish_pins(summaries=summaries, archive=archive,
                                    main_content=main_content, deepdives=deepdives, log=log,
                                    archive_surface=archive_surface)

    stats = {
        "fail_closed": True,
        "reason": reason,
        "history_known": history_known,
        "held_new_episode_ids": sorted(held),
        "never_block_kept_episode_ids": sorted(exempt_kept),
        "home_kept": home_kept,
    }
    log(f"  ✖ Ditka publish gate FAIL-CLOSED: {reason}. Held {len(held)} new episode(s) "
        f"{sorted(held)} out of all exports"
        + (f"; kept never-block (Moonshots / Lyn Alden) episode(s) {sorted(exempt_kept)}" if exempt_kept else "")
        + ("" if history_known else " (previous export history unknown: nothing held)")
        + (f"; kept last good homepage: {home_kept}" if home_kept else "")
        + ". Older published episodes stay in the archive.")
    return stats


def apply_publish_gate(
    summaries: Optional[list] = None,
    archive: Any = None,
    main_content: Any = None,
    deepdives: Any = None,
    *,
    previously_published: Optional[set] = None,
    current_summary_ids: Optional[set] = None,
    ledger_path: Optional[Path] = None,
    scores_path: Optional[Path] = None,
    skips: Optional[set] = None,
    log=print,
    site_dir: Optional[Path] = None,
    archive_surface: Optional[str] = None,
) -> Optional[dict]:
    """Apply Ditka's gate to exported podcast data in place. Never raises.

    Fails closed (see module docstring) when scores are missing, stale or invalid.
    archive_surface selects publish_pins archive_json vs data_js_archive.
    """
    try:
        if not gate_enabled():
            log("  Ditka publish gate: disabled (DITKA_PUBLISH_GATE=0)")
            return None
        src, notes = load_gate_source(ledger_path, scores_path)
        if src is None:
            why = "no usable Ditka scores file (missing, unreadable, empty or stale)"
            return fail_closed(summaries, archive, main_content, deepdives,
                               previously_published=previously_published,
                               current_summary_ids=current_summary_ids, site_dir=site_dir,
                               reason=why + ": " + "; ".join(notes[-4:]), log=log,
                               archive_surface=archive_surface)
        for n in notes:
            if "derived" in n:
                log(f"  ⚠ Ditka publish gate: {n}")

        base: list = []
        if isinstance(summaries, list) and summaries:
            base = [s for s in summaries if isinstance(s, dict) and _is_summary(s)]
        else:
            seen = set()
            for part in (archive, main_content):
                for i in (part.get("insights") if isinstance(part, dict) else None) or []:
                    if isinstance(i, dict) and i.get("podcast_episode_id") is not None:
                        eid = _as_int(i.get("podcast_episode_id"))
                        if eid in seen:
                            continue
                        seen.add(eid)
                        base.append({"id": eid, "podcast_name": i.get("source_name"),
                                     "episode_title": i.get("title"), "episode_date": i.get("source_date"),
                                     "summary": i.get("summary"), "key_takeaway": i.get("key_takeaway")})
        if previously_published is None:
            previously_published = {_as_int(s.get("id")) for s in base}
        previously_published = {x for x in previously_published if x is not None}

        exempt = _exempt_index(summaries, archive, main_content)
        verdicts = build_verdicts(base, src, previously_published, exempt=exempt)
        if current_summary_ids is None and not (isinstance(summaries, list) and summaries):
            # Judging from archive insights alone with no summary list: cannot tell
            # new episodes from old ones, so hold nothing (archive stays intact).
            current_summary_ids = set()
        if current_summary_ids is not None:
            # Archive insights also cover episodes that were never site summaries
            # (added_to_site = 0). Those are not "new" episodes: never hold them.
            current_summary_ids = {_as_int(x) for x in current_summary_ids}
            for eid, v in verdicts.items():
                if eid not in current_summary_ids:
                    v.previously_published = True
        held = {eid for eid, v in verdicts.items() if v.hold_new}
        i2e = _insight_episode_map(archive, main_content)
        held_insights = {iid for iid, eid in i2e.items() if eid in held}

        if isinstance(summaries, list):
            summaries[:] = [s for s in summaries
                            if not (isinstance(s, dict) and _is_summary(s) and _as_int(s.get("id")) in held)]
            for s in summaries:
                if isinstance(s, dict) and _is_summary(s):
                    _annotate(s, verdicts.get(_as_int(s.get("id"))))
        for part in (archive, main_content):
            if part is None:
                continue
            _drop_held(part, held, held_insights)
            for i in (part.get("insights") if isinstance(part, dict) else None) or []:
                if isinstance(i, dict):
                    _annotate(i, verdicts.get(_as_int(i.get("podcast_episode_id"))))
        if deepdives is not None:
            _drop_held(deepdives, held, held_insights)

        # Dropped-show list (Jared, Dec 23, 2026, 9:47 AM CT): after the gate has
        # stamped its verdicts, force the listed episodes (matched by
        # podcast_episode_id / insight_id, never by show name) to publish false
        # with reason "show_dropped". Records stay; gate scoring is unchanged.
        # Verdicts are marked before rebuild_home so a listed episode cannot be
        # refilled onto the homepage.
        import dropped_shows
        dropped_marked = dropped_shows.mark_verdicts(verdicts)
        dropped_shows.apply_dropped_shows(summaries=summaries, archive=archive,
                                          main_content=main_content, deepdives=deepdives, log=log)
        # Publish pins (Dec 31 2026): restore exact recorded publish fields after
        # scores + dropped-shows. Used for older ChinaTalk 720/731 so a scores
        # refresh cannot newly clear it (without forcing show_dropped).
        import publish_pins
        pinned_marked = publish_pins.mark_verdicts(verdicts)
        publish_pins.apply_publish_pins(summaries=summaries, archive=archive,
                                        main_content=main_content, deepdives=deepdives, log=log,
                                        archive_surface=archive_surface)

        home = None
        if isinstance(main_content, dict) and isinstance(main_content.get("insights"), list):
            home = rebuild_home(main_content, archive, deepdives, verdicts, skips=skips)

        stats = summarize(verdicts.values())
        stats["source"] = src.source
        stats["held_new_episode_ids"] = sorted(held)
        stats["never_block_episode_ids"] = sorted(eid for eid, v in verdicts.items() if v.never_block)
        stats["dropped_show_episode_ids"] = sorted(dropped_marked)
        stats["publish_pin_episode_ids"] = sorted(pinned_marked)
        stats["archive_only_episode_ids"] = sorted(
            eid for eid, v in verdicts.items() if v.previously_published and not v.cleared)
        if home:
            stats.update(home)
        log(
            f"  ✓ Ditka publish gate (scores: {src.source}): {stats['episodes']} episodes, "
            f"publish {stats['publish']}, top picks {stats['top_picks']}, "
            f"held new {len(held)}, older failing kept in archive {len(stats['archive_only_episode_ids'])}"
            + (f", home {len(home['home_after'])} cards" if home else "")
        )
        if stats["unmatched"]:
            log(f"  ⚠ Ditka publish gate: {stats['unmatched']} episode(s) not in Ditka's file "
                "(not cleared: kept in archive only if already published, never on home)")
        return stats
    except Exception as e:  # never break the export
        try:
            return fail_closed(summaries, archive, main_content, deepdives,
                               previously_published=previously_published,
                               current_summary_ids=current_summary_ids, site_dir=site_dir,
                               reason=f"gate error {type(e).__name__}: {e}", log=log)
        except Exception as e2:  # pragma: no cover
            log(f"  ✖ Ditka publish gate FAIL-CLOSED cleanup also failed ({type(e2).__name__}: {e2})")
            return {"fail_closed": True, "reason": str(e)}


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def summary_ids_in_file(site_dir: Path) -> Optional[set]:
    data = _read_json(Path(site_dir) / "podcast_summaries.json")
    if not isinstance(data, list):
        return None
    ids = {_as_int(s.get("id")) for s in data if isinstance(s, dict)}
    ids.discard(None)
    return ids


def previously_published_ids(site_dir: Path) -> Optional[set]:
    """Episode ids already exported before this export overwrites them."""
    data = _read_json(Path(site_dir) / "podcast_summaries.json")
    if not isinstance(data, list):
        return None  # unknown history: treat every episode as already published
    ids = {_as_int(s.get("id")) for s in data if isinstance(s, dict)}
    ids.discard(None)
    return ids


def _write_if_changed(p: Path, data: Any, before: str) -> None:
    if json.dumps(data, sort_keys=True, default=str) != before:
        p.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def apply_publish_gate_to_files(site_dir: Path, previously_published: Optional[set] = None,
                               current_summary_ids: Optional[set] = None, log=print) -> Optional[dict]:
    """Gate site/data/podcast_summaries.json and archive.json after export."""
    site_dir = Path(site_dir)
    try:
        loaded = {}
        for name in ("podcast_summaries.json", "archive.json"):
            p = site_dir / name
            if p.is_file():
                d = _read_json(p)
                if d is not None:
                    loaded[name] = d
        if not loaded:
            return None
        before = {k: json.dumps(v, sort_keys=True, default=str) for k, v in loaded.items()}
        stats = apply_publish_gate(summaries=loaded.get("podcast_summaries.json"),
                                   archive=loaded.get("archive.json"),
                                   previously_published=previously_published,
                                   current_summary_ids=current_summary_ids, log=log,
                                   site_dir=site_dir, archive_surface="archive_json")
        if stats is None:
            return None
        for name, data in loaded.items():
            _write_if_changed(site_dir / name, data, before[name])
        return stats
    except Exception as e:
        log(f"  ✖ Ditka publish gate (files) error ({type(e).__name__}: {e}); holding new episodes")
        try:
            loaded = {}
            for name in ("podcast_summaries.json", "archive.json"):
                p = site_dir / name
                if p.is_file():
                    d = _read_json(p)
                    if d is not None:
                        loaded[name] = d
            before = {k: json.dumps(v, sort_keys=True, default=str) for k, v in loaded.items()}
            stats = fail_closed(summaries=loaded.get("podcast_summaries.json"),
                                archive=loaded.get("archive.json"),
                                previously_published=previously_published,
                                current_summary_ids=current_summary_ids, site_dir=site_dir,
                                reason=f"files hook error {type(e).__name__}: {e}", log=log)
            for name, data in loaded.items():
                _write_if_changed(site_dir / name, data, before[name])
            return stats
        except Exception as e2:  # pragma: no cover
            log(f"  ✖ Ditka publish gate (files) FAIL-CLOSED cleanup failed ({type(e2).__name__}: {e2})")
            return {"fail_closed": True, "reason": str(e)}


# ---------------------------------------------------------------- dry run CLI


def main(argv: Optional[list] = None) -> int:
    p = argparse.ArgumentParser(description="Ditka publish gate dry run (read-only)")
    p.add_argument("--summaries", required=True, help="podcast_summaries.json")
    p.add_argument("--ledger")
    p.add_argument("--scores")
    p.add_argument("--from", dest="start")
    p.add_argument("--to", dest="end")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    S = json.loads(Path(a.summaries).read_text(encoding="utf-8"))
    src, notes = load_gate_source(Path(a.ledger) if a.ledger else None, Path(a.scores) if a.scores else None)
    if src is None:
        print("no score source:", notes)
        return 1
    lo = a.start or "0000"
    hi = a.end or "9999"
    S = [s for s in S if lo <= str(s.get("episode_date") or "")[:10] <= hi]
    verdicts = build_verdicts(S, src, {s["id"] for s in S})
    stats = summarize(verdicts.values())
    stats["source"] = src.source
    stats["notes"] = notes
    stats["match"] = dict(Counter(v.match for v in verdicts.values()))
    rows = sorted(verdicts.values(), key=lambda v: (v.episode_date, v.episode_id))
    if a.json:
        print(json.dumps({"stats": stats, "episodes": [dict(v.__dict__, status=v.status) for v in rows]}, indent=2))
        return 0
    print(json.dumps(stats, indent=2))
    for v in rows:
        sc = "-" if v.score is None else f"{v.score:g}"
        print(f"{v.episode_date} {v.episode_id:>4} {sc:>5} {v.status:<26} {'TOP' if v.top_pick else '   '} "
              f"{v.match:<16} {v.show[:22]:<22} {v.title[:60]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
