#!/usr/bin/env python3
"""Publish pins: restore exact publish-related fields after the Ditka gate.

Unlike dropped_shows.json (which forces publish=false / show_dropped), a pin
locks a scoped episode at a recorded field set — including "no publish fields"
— so a scores refresh cannot newly clear it. Matching is by podcast_episode_id
and insight_id (never by show name). Podcast summaries are matched only by
podcast_episode_id (== summary id), never by insight_id, so an unrelated
summary that shares a numeric id with an archive insight is left alone.

Applied after the Ditka publish gate (and after dropped_shows) has stamped
verdicts:
  * mark_verdicts runs before rebuild_home so a pinned episode cannot refill
    the homepage even when scores say publish=true.
  * apply_publish_pins restores/removes fields on summaries, archive,
    mainContent and deepDives.
  * export_data re-applies on the files path and again before data.js is written.

Config: pipeline/summary_overrides.json key "publish_pins" (list of rules).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

PIPELINE_DIR = Path(__file__).resolve().parent
OVERRIDES_PATH = PIPELINE_DIR / "summary_overrides.json"

PUBLISH_FIELDS = (
    "publish",
    "publish_block_reason",
    "top_pick",
    "score",
    "ditka_score",
    "redteam_score",
    "gate_score_source",
    "is_top_pick",
    "ditka_replay",
)


def _as_int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def load_publish_pins(path: Optional[Path] = None) -> list:
    """Return the publish_pins rule list. Missing key -> []."""
    p = Path(path) if path is not None else OVERRIDES_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    rules = data.get("publish_pins") if isinstance(data, dict) else None
    if not isinstance(rules, list):
        return []
    return [r for r in rules if isinstance(r, dict)]


def _is_summary(rec: dict) -> bool:
    return "episode_title" in rec and "podcast_name" in rec and "last_episode_title" not in rec


def _is_insight(rec: dict) -> bool:
    return "source_type" in rec and "id" in rec


def _title_ok(rec: dict, rule: dict) -> bool:
    want = rule.get("episode_title")
    if not want:
        return True
    title = " ".join(
        str(rec.get(f) or "")
        for f in ("episode_title", "title", "insight_title")
    )
    return want in title


def _source_ok(rec: dict, rule: dict) -> bool:
    want = rule.get("source_name")
    if not want:
        return True
    got = rec.get("source_name") or rec.get("podcast_name") or ""
    return got == want


def _rule_matches(rec: dict, rule: dict, *, key: Any = None, deepdives: bool = False) -> bool:
    """Match a pin rule to a record. Summaries: podcast_episode_id only."""
    pe = _as_int(rule.get("podcast_episode_id"))
    iid = _as_int(rule.get("insight_id"))
    if pe is None and iid is None:
        return False
    if _is_summary(rec):
        # Summary id is podcast_episodes.id. Never match via insight_id.
        return pe is not None and _as_int(rec.get("id")) == pe and _title_ok(rec, rule) and _source_ok(rec, rule)
    if pe is not None and _as_int(rec.get("podcast_episode_id")) == pe:
        return _title_ok(rec, rule) and _source_ok(rec, rule)
    if iid is not None and _is_insight(rec) and _as_int(rec.get("id")) == iid:
        return _title_ok(rec, rule) and _source_ok(rec, rule)
    if iid is not None and _as_int(rec.get("insight_id")) == iid:
        return _title_ok(rec, rule) and _source_ok(rec, rule)
    if deepdives and key is not None and str(key).isdigit() and iid is not None and int(key) == iid:
        return _title_ok(rec, rule) and _source_ok(rec, rule)
    return False


def _apply_rule_to_record(rec: dict, rule: dict) -> None:
    """Restore pinned field state in place."""
    for field, value in (rule.get("set") or {}).items():
        if value is None and field in (rule.get("remove_keys") or []):
            continue
        rec[field] = value
    for field in rule.get("remove_keys") or []:
        rec.pop(field, None)
    # Default: if neither set nor remove_keys, strip gate publish stamps.
    if not rule.get("set") and not rule.get("remove_keys"):
        for field in PUBLISH_FIELDS:
            rec.pop(field, None)


def _walk(obj: Any, rules: list, hits: set, key: Any = None, deepdives: bool = False) -> None:
    if isinstance(obj, list):
        for item in obj:
            _walk(item, rules, hits, None, deepdives)
        return
    if not isinstance(obj, dict):
        return
    for rule in rules:
        if _rule_matches(obj, rule, key=key, deepdives=deepdives):
            _apply_rule_to_record(obj, rule)
            pe = _as_int(rule.get("podcast_episode_id"))
            hits.add(pe if pe is not None else -(_as_int(rule.get("insight_id")) or 0))
            break
    for k, v in obj.items():
        if isinstance(v, (dict, list)):
            _walk(v, rules, hits, k, deepdives)


def _pinned_episode_ids(rules: list) -> set:
    return {_as_int(r.get("podcast_episode_id")) for r in rules
            if _as_int(r.get("podcast_episode_id")) is not None}


def _is_pinned_home_card(rec: Any, rules: list) -> bool:
    if not isinstance(rec, dict):
        return False
    return any(_rule_matches(rec, rule) for rule in rules)


def mark_verdicts(verdicts: Optional[dict], path: Optional[Path] = None) -> set:
    """Force pinned episodes not cleared so rebuild_home cannot refill them."""
    rules = load_publish_pins(path)
    eps = _pinned_episode_ids(rules)
    marked = set()
    for eid, v in (verdicts or {}).items():
        if _as_int(eid) in eps:
            # Not cleared: publish None keeps homepage / hold logic from treating
            # this as a scores-cleared publish, without stamping show_dropped.
            v.publish, v.reason, v.top_pick = None, "publish_pin", False
            marked.add(_as_int(eid))
    return marked


def apply_publish_pins(summaries: Optional[list] = None, archive: Any = None,
                       main_content: Any = None, deepdives: Any = None,
                       log=print, path: Optional[Path] = None) -> dict:
    """Restore pinned publish fields everywhere given. Keeps every record."""
    rules = load_publish_pins(path)
    hits: set = set()
    if not rules:
        return {"pinned_episode_ids": [], "matched": []}
    if isinstance(summaries, list):
        _walk(summaries, rules, hits)
    if archive is not None:
        _walk(archive, rules, hits)
    if main_content is not None:
        _walk(main_content, rules, hits)
        if isinstance(main_content, dict) and isinstance(main_content.get("insights"), list):
            main_content["insights"] = [
                i for i in main_content["insights"] if not _is_pinned_home_card(i, rules)
            ]
    if deepdives is not None:
        _walk(deepdives, rules, hits, None, True)
    if hits:
        log(f"  ✓ Publish pins: restored pinned publish state for episode(s) "
            f"{sorted(e for e in hits if e is not None and e >= 0)}")
    return {
        "pinned_episode_ids": sorted(_pinned_episode_ids(rules)),
        "matched": sorted(hits),
    }


def apply_publish_pins_to_files(site_dir: Path, log=print) -> Optional[dict]:
    """Apply pins to site/data/podcast_summaries.json and archive.json."""
    site_dir = Path(site_dir)
    loaded = {}
    for name in ("podcast_summaries.json", "archive.json"):
        p = site_dir / name
        if p.is_file():
            try:
                loaded[name] = json.loads(p.read_text(encoding="utf-8"))
            except Exception as e:
                log(f"  ✖ Publish pins skipped for {name}: {e}")
    if not loaded:
        return None
    before = {k: json.dumps(v, sort_keys=True, default=str) for k, v in loaded.items()}
    stats = apply_publish_pins(summaries=loaded.get("podcast_summaries.json"),
                               archive=loaded.get("archive.json"), log=log)
    for name, data in loaded.items():
        if json.dumps(data, sort_keys=True, default=str) != before[name]:
            (site_dir / name).write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return stats
