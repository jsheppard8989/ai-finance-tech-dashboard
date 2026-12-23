#!/usr/bin/env python3
"""Dropped-show list (Jared, Dec 23, 2026, 9:47 AM CT, decisions.md).

Jared: "Add a dropped-show list that keeps ChinaTalk 766, 772 and 786 unpublished
on re-export, and leave older ChinaTalk episodes as they are".

pipeline/dropped_shows.json names individual episodes by podcast_episode_id and
their archive insight_id. It never matches by show name, so other episodes of
the same show keep whatever the publish gate decided.

Applied after the Ditka publish gate has stamped its verdicts:
  * ditka_publish_gate.apply_publish_gate marks listed episodes' verdicts not
    cleared and stamps their records after annotating them and BEFORE
    rebuild_home, so the homepage refill cannot pick them.
  * ditka_publish_gate.fail_closed applies it too, so the hold also survives a
    missing, stale or broken scores file.
  * export_data calls apply_dropped_shows_to_files after the gate's files hook
    (podcast_summaries.json, archive.json), and apply_dropped_shows again just
    before data.js / home_data.js are written.

Listed records stay in every file; only publish is forced to false,
publish_block_reason to "show_dropped", and top_pick / is_top_pick to false.
Nothing is deleted. Gate scoring is unchanged.

Fail closed: if dropped_shows.json exists but cannot be read, the last good
list is reused; if there is none, DroppedShowsError is raised so the export
stops instead of publishing a listed episode.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

DROPPED_SHOWS_PATH = Path(__file__).resolve().parent / "dropped_shows.json"
REASON = "show_dropped"


class DroppedShowsError(RuntimeError):
    pass


_LAST_GOOD: Optional[tuple] = None


def _as_int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def load_dropped_shows(path: Optional[Path] = None) -> tuple:
    """Return (episode_ids, insight_ids). Missing file -> empty sets (no hold)."""
    global _LAST_GOOD
    p = Path(path) if path is not None else DROPPED_SHOWS_PATH
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set(), set()
    except Exception as e:
        return _fallback(f"{p} unreadable: {e}")
    try:
        data = json.loads(text)
        rows = data.get("dropped") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError("no 'dropped' list")
        eps, ins = set(), set()
        for r in rows:
            if not isinstance(r, dict):
                raise ValueError(f"bad entry {r!r}")
            e, i = _as_int(r.get("podcast_episode_id")), _as_int(r.get("insight_id"))
            if e is None and i is None:
                raise ValueError(f"entry without podcast_episode_id or insight_id: {r!r}")
            if e is not None:
                eps.add(e)
            if i is not None:
                ins.add(i)
    except Exception as e:
        return _fallback(f"{p} invalid: {e}")
    if path is None:
        _LAST_GOOD = (frozenset(eps), frozenset(ins))
    return eps, ins


def _fallback(why: str) -> tuple:
    if _LAST_GOOD is not None:
        print(f"  ✖ Dropped-show list: {why}; using the last good list {sorted(_LAST_GOOD[0])}")
        return set(_LAST_GOOD[0]), set(_LAST_GOOD[1])
    raise DroppedShowsError(f"dropped-show list unusable ({why}) and no last good list; refusing to export")


def _is_summary(rec: dict) -> bool:
    return "episode_title" in rec and "podcast_name" in rec and "last_episode_title" not in rec


def _is_insight(rec: dict) -> bool:
    return "source_type" in rec and "id" in rec


def _stamp(rec: dict) -> None:
    rec["publish"] = False
    rec["publish_block_reason"] = REASON
    for k in ("top_pick", "is_top_pick"):
        if k in rec:
            rec[k] = False


def _walk(obj: Any, eps: set, ins: set, hits: set, key: Any = None, deepdives: bool = False) -> None:
    """Stamp listed records in place. Never removes anything."""
    if isinstance(obj, list):
        for item in obj:
            _walk(item, eps, ins, hits)
        return
    if not isinstance(obj, dict):
        return
    hit = None
    if _is_summary(obj):
        # podcast_summaries.json: id is podcast_episodes.id. Never read as an insight id.
        rid = _as_int(obj.get("id"))
        if rid is not None and rid in eps:
            hit = rid
    else:
        peid = _as_int(obj.get("podcast_episode_id"))
        iid = _as_int(obj.get("insight_id"))
        if peid is not None and peid in eps:
            hit = peid
        elif iid is not None and iid in ins:
            hit = peid if peid is not None else -iid
        elif _is_insight(obj) and _as_int(obj.get("id")) in ins:
            hit = peid if peid is not None else -_as_int(obj.get("id"))
        elif deepdives and key is not None and str(key).isdigit() and int(key) in ins:
            hit = peid if peid is not None else -int(key)
    if hit is not None:
        _stamp(obj)
        hits.add(hit)
    for k, v in obj.items():
        if isinstance(v, (dict, list)):
            _walk(v, eps, ins, hits, k, deepdives)


def _is_listed_home_card(rec: Any, eps: set, ins: set) -> bool:
    return isinstance(rec, dict) and (
        _as_int(rec.get("podcast_episode_id")) in eps or _as_int(rec.get("id")) in ins)


def mark_verdicts(verdicts: Optional[dict], path: Optional[Path] = None) -> set:
    """Mark listed episodes not cleared in the gate verdicts (call before rebuild_home)."""
    eps, _ = load_dropped_shows(path)
    marked = set()
    for eid, v in (verdicts or {}).items():
        if _as_int(eid) in eps:
            v.publish, v.reason, v.top_pick = False, REASON, False
            marked.add(_as_int(eid))
    return marked


def apply_dropped_shows(summaries: Optional[list] = None, archive: Any = None,
                        main_content: Any = None, deepdives: Any = None,
                        log=print, path: Optional[Path] = None) -> dict:
    """Force listed episodes to publish=false everywhere given. Keeps every record."""
    eps, ins = load_dropped_shows(path)
    hits: set = set()
    if not eps and not ins:
        return {"dropped_episode_ids": [], "dropped_insight_ids": [], "matched": []}
    if isinstance(summaries, list):
        _walk(summaries, eps, ins, hits)
    if archive is not None:
        _walk(archive, eps, ins, hits)
    if main_content is not None:
        _walk(main_content, eps, ins, hits)
        # A listed episode never sits on the homepage.
        if isinstance(main_content, dict) and isinstance(main_content.get("insights"), list):
            main_content["insights"] = [i for i in main_content["insights"]
                                        if not _is_listed_home_card(i, eps, ins)]
    if deepdives is not None:
        _walk(deepdives, eps, ins, hits, None, True)
    if hits:
        log(f"  ✓ Dropped-show list: listed episode(s) kept at publish false ({REASON})")
    return {"dropped_episode_ids": sorted(eps), "dropped_insight_ids": sorted(ins),
            "matched": sorted(hits)}


def apply_dropped_shows_to_files(site_dir: Path, log=print) -> Optional[dict]:
    """Apply the list to site/data/podcast_summaries.json and archive.json."""
    site_dir = Path(site_dir)
    loaded = {}
    for name in ("podcast_summaries.json", "archive.json"):
        p = site_dir / name
        if p.is_file():
            try:
                loaded[name] = json.loads(p.read_text(encoding="utf-8"))
            except Exception as e:
                log(f"  ✖ Dropped-show list skipped for {name}: {e}")
    if not loaded:
        return None
    before = {k: json.dumps(v, sort_keys=True, default=str) for k, v in loaded.items()}
    stats = apply_dropped_shows(summaries=loaded.get("podcast_summaries.json"),
                                archive=loaded.get("archive.json"), log=log)
    for name, data in loaded.items():
        if json.dumps(data, sort_keys=True, default=str) != before[name]:
            (site_dir / name).write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return stats
