#!/usr/bin/env python3
"""Semantic no-op check for Mac site exports (plumbing, Dec 16 2026).

Half of the Mac export PRs ("Pipeline update ...: 0 podcasts, 0 insights") carry no new
podcast or insight. Before committing site/ and opening a publish PR, compare the exported
site/ files with HEAD and ignore churn that carries no content:

  - timestamp fields: generatedAt, generated_at, chartsVersion, exported_at, last_updated,
    last_pipeline_run, updated_at, *_fetched_at, *_updated_at, as_of, ...
  - cache-buster query strings in HTML (?v=...)
  - podcast guest row ids (podcast_guests.json / data.js podcastGuests), which the DB
    renumbers on every export
  - site/data/pipeline_strip.json generated_at / as-of stamps

Everything else counts as content, including prices, chart PNGs, summaries, insights,
overrides and pundit presence scores. Lists of records are compared by a stable key
(slug / insight id / episode id), so a reordering is not mistaken for edits but a real
reorder of content still... see _strip_volatile: keyed lists are sorted, so pure
reordering of keyed records is ignored only for pundits-style lists whose order follows
the (content) sort key; an order change with identical records is treated as no change.

If nothing but that churn changed, the caller restores site/ to HEAD and skips the commit
and PR. Any error here means "changed" (publish as before), so the check can never drop a
real export.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Optional

TIMESTAMP_KEYS = {
    "generatedAt", "generated_at", "chartsVersion", "exported_at", "last_updated",
    "last_pipeline_run", "updated_at", "fetched_at", "as_of", "as_of_date", "refreshed_at",
    "built_at", "checked_at",
}
TIMESTAMP_SUFFIXES = ("_fetched_at", "_updated_at", "_generated_at", "_exported_at", "_refreshed_at")
CACHE_BUSTER_RE = re.compile(r"(\?v=)[0-9A-Za-z._-]+")
GUEST_ID_LISTS = {"podcastGuests"}  # data.js keys whose list items get renumbered ids
STRIP_FILE = "site/data/pipeline_strip.json"


def _is_timestamp_key(k: str) -> bool:
    return k in TIMESTAMP_KEYS or k.endswith(TIMESTAMP_SUFFIXES)


def _git(repo: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, timeout=120)


def _head_bytes(repo: Path, rel: str) -> Optional[bytes]:
    r = _git(repo, "show", f"HEAD:{rel}")
    return r.stdout if r.returncode == 0 else None


def parse_data_js(text: str) -> dict:
    """Parse `const dashboardData = {...};` (same approach as publish_guard.parse_data_js)."""
    a = text.index("{", text.index("const dashboardData"))
    b = text.rindex("}")
    body = re.sub(r"(?m)^\s*//.*$", "", text[a:b + 1])
    body = re.sub(r"(?m)^(\s*)([A-Za-z_]\w*):", r'\1"\2":', body)
    return json.loads(body)


def _record_key(lst: list) -> Optional[str]:
    if len(lst) < 2 or not all(isinstance(x, dict) for x in lst):
        return None
    for k in ("slug", "insight_id", "guid", "id", "term", "episode_title", "title", "name"):
        vals = [x.get(k) for x in lst]
        if all(v is not None and not isinstance(v, (dict, list)) for v in vals) \
                and len({str(v) for v in vals}) == len(vals):
            return k
    return None


def _strip_volatile(obj, parent_key: str = "", in_guest_list: bool = False):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if _is_timestamp_key(k):
                continue
            if in_guest_list and k == "id":
                continue
            out[k] = _strip_volatile(v, k, False)
        return out
    if isinstance(obj, list):
        guest = parent_key in GUEST_ID_LISTS
        items = [_strip_volatile(x, "", guest) for x in obj]
        key = _record_key(obj)
        if key:
            items = sorted(items, key=lambda x: json.dumps(x.get(key), sort_keys=True) if isinstance(x, dict) else "")
        return items
    return obj


def _normalize(rel: str, raw: Optional[bytes]):
    if raw is None:
        return None
    name = rel.rsplit("/", 1)[-1]
    if name.endswith(".json"):
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            return raw
        if rel.endswith("podcast_guests.json") and isinstance(obj, list):
            obj = [{k: v for k, v in x.items() if k != "id"} if isinstance(x, dict) else x for x in obj]
        return json.dumps(_strip_volatile(obj), sort_keys=True)
    if name in ("data.js", "home_data.js"):
        try:
            return json.dumps(_strip_volatile(parse_data_js(raw.decode("utf-8"))), sort_keys=True)
        except Exception:
            return raw
    if name.endswith((".html", ".js", ".css")):
        try:
            return CACHE_BUSTER_RE.sub(r"\1", raw.decode("utf-8"))
        except Exception:
            return raw
    return raw


def changed_site_paths(repo: Path, pathspecs=("site",)) -> list[str]:
    """Working-tree paths under pathspecs that differ from HEAD (modified, added, deleted)."""
    r = _git(repo, "status", "--porcelain", "--untracked-files=all", "--", *pathspecs)
    out = []
    for line in (r.stdout or b"").decode("utf-8", "replace").splitlines():
        if not line.strip():
            continue
        rel = line[3:].split(" -> ")[-1].strip().strip('"')
        out.append(rel)
    return sorted(set(out))


def semantic_changes(repo: Path, pathspecs=("site",)) -> tuple[bool, list[str]]:
    """Return (changed, paths_with_content_changes). changed=True on any error."""
    repo = Path(repo)
    try:
        real = []
        for rel in changed_site_paths(repo, pathspecs):
            p = repo / rel
            work = p.read_bytes() if p.is_file() else None
            head = _head_bytes(repo, rel)
            if work is None and head is None:
                continue
            if work is None or head is None:
                real.append(rel)
                continue
            if _normalize(rel, work) != _normalize(rel, head):
                real.append(rel)
        return bool(real), real
    except Exception as e:  # fail open: publish as before
        return True, [f"semantic diff error: {e}"]


def discard_site_churn(repo: Path, pathspecs=("site",)) -> None:
    """Restore site/ to HEAD (tracked files) and drop untracked files under site/."""
    repo = Path(repo)
    dirty = changed_site_paths(repo, pathspecs)
    if not dirty:
        return
    _git(repo, "reset", "-q", "HEAD", "--", *pathspecs)
    for rel in dirty:
        if _head_bytes(repo, rel) is not None:
            _git(repo, "checkout", "HEAD", "--", rel)
        else:
            try:
                (repo / rel).unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    changed, paths = semantic_changes(root)
    print(json.dumps({"changed": changed, "paths": paths}, indent=2))
