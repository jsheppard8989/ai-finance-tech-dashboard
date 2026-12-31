#!/usr/bin/env python3
"""Publish pins: restore per-surface publish fields after the Ditka gate.

Unlike dropped_shows.json (which forces publish=false / show_dropped), a pin
locks a scoped episode at recorded field sets that can differ by surface:

  * archive_json     — committed site/data/archive.json (may have no gate fields)
  * data_js_archive  — in-memory archive that becomes data.js archive
  * summaries        — podcast_summaries.json (often: keep episode absent)
  * mainContent / deepDives / homepage — keep off home

Matching is by podcast_episode_id and insight_id (never by show name alone),
plus optional episode_title / source_name anchors. Podcast summaries match only
by podcast_episode_id (== summary id), never by insight_id.

Applied after the Ditka publish gate (and after dropped_shows):
  * mark_verdicts runs before rebuild_home so a pinned episode cannot refill
    the homepage even when data.js archive keeps publish=true.
  * apply_publish_pins restores/removes fields per surface.
  * Logs a clear warning when an expected anchor is not found.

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

SURFACE_ARCHIVE_JSON = "archive_json"
SURFACE_DATA_JS_ARCHIVE = "data_js_archive"
SURFACE_SUMMARIES = "summaries"
SURFACE_MAIN = "mainContent"
SURFACE_DEEPDIVES = "deepDives"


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


def _title_of(rec: dict) -> str:
    return " ".join(str(rec.get(f) or "") for f in ("episode_title", "title", "insight_title"))


def _source_of(rec: dict) -> str:
    return str(rec.get("source_name") or rec.get("podcast_name") or "")


def _title_ok(rec: dict, rule: dict) -> bool:
    want = rule.get("episode_title")
    if not want:
        return True
    return want in _title_of(rec)


def _source_ok(rec: dict, rule: dict) -> bool:
    want = rule.get("source_name")
    if not want:
        return True
    # Deep-dive stubs often omit source_name/podcast_name; rely on id+title then.
    if "source_name" not in rec and "podcast_name" not in rec:
        return True
    return _source_of(rec) == want


def _anchor_label(rule: dict) -> str:
    parts = []
    if rule.get("podcast_episode_id") is not None:
        parts.append(f"podcast_episode_id={rule.get('podcast_episode_id')}")
    if rule.get("insight_id") is not None:
        parts.append(f"insight_id={rule.get('insight_id')}")
    if rule.get("episode_title"):
        parts.append(f"title={rule.get('episode_title')!r}")
    if rule.get("source_name"):
        parts.append(f"source={rule.get('source_name')!r}")
    return ", ".join(parts) or "<unanchored>"


def _id_candidates(rec: dict, rule: dict, *, key: Any = None, deepdives: bool = False) -> bool:
    """True if record id fields match the rule (ignoring title/source anchors)."""
    pe = _as_int(rule.get("podcast_episode_id"))
    iid = _as_int(rule.get("insight_id"))
    if pe is None and iid is None:
        return False
    if _is_summary(rec):
        return pe is not None and _as_int(rec.get("id")) == pe
    if pe is not None and _as_int(rec.get("podcast_episode_id")) == pe:
        return True
    if iid is not None and _is_insight(rec) and _as_int(rec.get("id")) == iid:
        return True
    if iid is not None and _as_int(rec.get("insight_id")) == iid:
        return True
    if deepdives and key is not None and str(key).isdigit() and iid is not None and int(key) == iid:
        return True
    return False


def _rule_matches(rec: dict, rule: dict, *, key: Any = None, deepdives: bool = False) -> bool:
    """Full anchor match: ids + optional title/source."""
    if not _id_candidates(rec, rule, key=key, deepdives=deepdives):
        return False
    if _is_summary(rec):
        # Summaries: never match via insight_id; still honor title/source if set.
        return _title_ok(rec, rule) and _source_ok(rec, rule)
    return _title_ok(rec, rule) and _source_ok(rec, rule)


def _surface_action(rule: dict, surface: str) -> Optional[dict]:
    """Return the per-surface action dict, or None if this surface is not configured."""
    surfaces = rule.get("surfaces")
    if isinstance(surfaces, dict) and surface in surfaces:
        action = surfaces[surface]
        return action if isinstance(action, dict) else {}
    # Legacy single-action rules (pre per-surface): apply only to archive_json.
    if surface == SURFACE_ARCHIVE_JSON and (
        rule.get("set") is not None or rule.get("remove_keys") is not None
    ) and not isinstance(surfaces, dict):
        return {"set": rule.get("set"), "remove_keys": rule.get("remove_keys")}
    return None


def _apply_action_to_record(rec: dict, action: dict) -> None:
    """Restore pinned field state in place from a surface action."""
    if action.get("absent"):
        # Caller handles list removal; nothing to stamp on the record itself.
        return
    remove = list(action.get("remove_keys") or [])
    for field, value in (action.get("set") or {}).items():
        if value is None and field in remove:
            continue
        rec[field] = value
    for field in remove:
        rec.pop(field, None)
    if not action.get("set") and not remove and not action.get("absent"):
        for field in PUBLISH_FIELDS:
            rec.pop(field, None)


def _find_matches(obj: Any, rule: dict, *, deepdives: bool = False,
                  key: Any = None) -> list:
    """Return (record, key) pairs that fully match the rule under obj."""
    found = []
    if isinstance(obj, list):
        for item in obj:
            found.extend(_find_matches(item, rule, deepdives=deepdives))
        return found
    if not isinstance(obj, dict):
        return found
    if _rule_matches(obj, rule, key=key, deepdives=deepdives):
        found.append((obj, key))
    for k, v in obj.items():
        if isinstance(v, (dict, list)):
            found.extend(_find_matches(v, rule, deepdives=deepdives, key=k))
    return found


def _find_id_only_mismatches(obj: Any, rule: dict, *, deepdives: bool = False,
                             key: Any = None) -> list:
    """Records whose ids match but title/source anchors do not."""
    found = []
    if isinstance(obj, list):
        for item in obj:
            found.extend(_find_id_only_mismatches(item, rule, deepdives=deepdives))
        return found
    if not isinstance(obj, dict):
        return found
    if _id_candidates(obj, rule, key=key, deepdives=deepdives) and not _rule_matches(
        obj, rule, key=key, deepdives=deepdives
    ):
        found.append(obj)
    for k, v in obj.items():
        if isinstance(v, (dict, list)):
            found.extend(_find_id_only_mismatches(v, rule, deepdives=deepdives, key=k))
    return found


def _apply_to_container(obj: Any, rule: dict, action: dict, hits: set,
                        *, deepdives: bool = False) -> int:
    """Apply action to matching records in obj. Returns match count."""
    matches = _find_matches(obj, rule, deepdives=deepdives)
    if action.get("absent") and isinstance(obj, dict):
        # Drop matching insights/cards from list fields.
        for list_key in ("insights",):
            items = obj.get(list_key)
            if isinstance(items, list):
                obj[list_key] = [
                    i for i in items
                    if not (isinstance(i, dict) and _rule_matches(i, rule))
                ]
        if deepdives and isinstance(obj, dict):
            for k in list(obj.keys()):
                if str(k).isdigit() and _rule_matches(obj[k] if isinstance(obj[k], dict) else {},
                                                      rule, key=k, deepdives=True):
                    del obj[k]
        for rec, _key in matches:
            pe = _as_int(rule.get("podcast_episode_id"))
            hits.add(pe if pe is not None else -(_as_int(rule.get("insight_id")) or 0))
        return len(matches)
    for rec, _key in matches:
        _apply_action_to_record(rec, action)
        pe = _as_int(rule.get("podcast_episode_id"))
        hits.add(pe if pe is not None else -(_as_int(rule.get("insight_id")) or 0))
    return len(matches)


def _drop_matching_summaries(summaries: list, rule: dict, hits: set) -> int:
    """Remove summary rows for a pinned episode (keep_out_of_summaries)."""
    pe = _as_int(rule.get("podcast_episode_id"))
    if pe is None:
        return 0
    kept, n = [], 0
    for s in summaries:
        if isinstance(s, dict) and _is_summary(s) and _as_int(s.get("id")) == pe and _title_ok(s, rule) and _source_ok(s, rule):
            n += 1
            hits.add(pe)
            continue
        kept.append(s)
    summaries[:] = kept
    return n


def _pinned_episode_ids(rules: list) -> set:
    return {_as_int(r.get("podcast_episode_id")) for r in rules
            if _as_int(r.get("podcast_episode_id")) is not None}


def _is_pinned_home_card(rec: Any, rules: list) -> bool:
    if not isinstance(rec, dict):
        return False
    for rule in rules:
        if rule.get("keep_off_homepage") is False:
            continue
        if _rule_matches(rec, rule):
            return True
    return False


def _warn_missing_anchor(rule: dict, surface: str, container: Any, log,
                         *, deepdives: bool = False) -> None:
    """Warn when a configured surface's anchor is missing or title/source mismatch."""
    action = _surface_action(rule, surface)
    if action is None and not (
        surface == SURFACE_SUMMARIES and rule.get("keep_out_of_summaries")
    ) and not (
        surface in (SURFACE_MAIN, SURFACE_DEEPDIVES) and rule.get("keep_off_homepage", True)
    ):
        return
    # Surfaces that only require absence (summaries/home) still warn if we cannot
    # confirm the archive/data.js target when that surface was requested.
    if container is None:
        return
    matches = _find_matches(container, rule, deepdives=deepdives)
    if matches:
        return
    mismatches = _find_id_only_mismatches(container, rule, deepdives=deepdives)
    if mismatches:
        bad = mismatches[0]
        log(
            f"  ⚠ Publish pins: anchor mismatch on {surface} for {_anchor_label(rule)} "
            f"— found id candidate title={_title_of(bad)!r} source={_source_of(bad)!r}; "
            f"refusing to pin the wrong item"
        )
        return
    # keep_out_of_summaries / keep_off_homepage with empty container is OK (already absent).
    if surface == SURFACE_SUMMARIES and rule.get("keep_out_of_summaries"):
        return
    if surface in (SURFACE_MAIN, SURFACE_DEEPDIVES) and action is None:
        return
    if action is None:
        return
    log(
        f"  ⚠ Publish pins: anchor not found on {surface} for {_anchor_label(rule)} "
        f"— pin did nothing on this surface"
    )


def resolve_archive_surface(archive_surface: Optional[str] = None,
                            main_content: Any = None,
                            deepdives: Any = None) -> str:
    """Pick archive_json vs data_js_archive. Explicit wins; else infer from JS parts."""
    if archive_surface in (SURFACE_ARCHIVE_JSON, SURFACE_DATA_JS_ARCHIVE):
        return archive_surface
    if main_content is not None or deepdives is not None:
        return SURFACE_DATA_JS_ARCHIVE
    return SURFACE_ARCHIVE_JSON


def mark_verdicts(verdicts: Optional[dict], path: Optional[Path] = None) -> set:
    """Force pinned episodes not cleared so rebuild_home cannot refill them.

    Record-level publish on data.js archive can still be restored to true by
    apply_publish_pins; homepage selection uses these verdicts.
    """
    rules = load_publish_pins(path)
    eps = _pinned_episode_ids(rules)
    marked = set()
    for eid, v in (verdicts or {}).items():
        if _as_int(eid) in eps:
            v.publish, v.reason, v.top_pick = None, "publish_pin", False
            marked.add(_as_int(eid))
    return marked


def apply_publish_pins(summaries: Optional[list] = None, archive: Any = None,
                       main_content: Any = None, deepdives: Any = None,
                       log=print, path: Optional[Path] = None,
                       archive_surface: Optional[str] = None) -> dict:
    """Restore per-surface pinned publish fields. Keeps every non-absent record."""
    rules = load_publish_pins(path)
    hits: set = set()
    if not rules:
        return {"pinned_episode_ids": [], "matched": [], "archive_surface": None}

    arch_surface = resolve_archive_surface(archive_surface, main_content, deepdives)

    for rule in rules:
        # --- summaries ---
        if isinstance(summaries, list):
            if rule.get("keep_out_of_summaries"):
                _drop_matching_summaries(summaries, rule, hits)
            action = _surface_action(rule, SURFACE_SUMMARIES)
            if action is not None:
                _apply_to_container(summaries, rule, action, hits)
            _warn_missing_anchor(rule, SURFACE_SUMMARIES, summaries, log)

        # --- archive (json or data.js) ---
        if archive is not None:
            action = _surface_action(rule, arch_surface)
            if action is not None:
                n = _apply_to_container(archive, rule, action, hits)
                if n == 0:
                    _warn_missing_anchor(rule, arch_surface, archive, log)
            else:
                _warn_missing_anchor(rule, arch_surface, archive, log)

        # --- mainContent ---
        if main_content is not None:
            action = _surface_action(rule, SURFACE_MAIN)
            if action is not None:
                _apply_to_container(main_content, rule, action, hits)
            if rule.get("keep_off_homepage", True) and isinstance(main_content, dict):
                if isinstance(main_content.get("insights"), list):
                    main_content["insights"] = [
                        i for i in main_content["insights"]
                        if not (isinstance(i, dict) and _rule_matches(i, rule))
                    ]

        # --- deepDives ---
        if deepdives is not None:
            action = _surface_action(rule, SURFACE_DEEPDIVES)
            if action is not None:
                _apply_to_container(deepdives, rule, action, hits, deepdives=True)
            elif rule.get("keep_off_homepage", True):
                # Default: drop pinned deep-dive entries if present.
                _apply_to_container(deepdives, rule, {"absent": True}, hits, deepdives=True)

    if hits:
        log(f"  ✓ Publish pins: restored pinned publish state for episode(s) "
            f"{sorted(e for e in hits if e is not None and e >= 0)} "
            f"(archive_surface={arch_surface})")
    return {
        "pinned_episode_ids": sorted(_pinned_episode_ids(rules)),
        "matched": sorted(hits),
        "archive_surface": arch_surface,
    }


def apply_publish_pins_to_files(site_dir: Path, log=print) -> Optional[dict]:
    """Apply archive_json + summaries pins to site/data JSON files."""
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
    stats = apply_publish_pins(
        summaries=loaded.get("podcast_summaries.json"),
        archive=loaded.get("archive.json"),
        log=log,
        archive_surface=SURFACE_ARCHIVE_JSON,
    )
    for name, data in loaded.items():
        if json.dumps(data, sort_keys=True, default=str) != before[name]:
            (site_dir / name).write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return stats
