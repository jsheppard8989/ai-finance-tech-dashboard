#!/usr/bin/env python3
"""Homepage guest-card cite filter (publish=true speaking appearances only).

Who's worth hearing cards (home_data.js pundits) must cite that guest's latest
episode with publish=true where the person actually appeared on the show
(speaking as a guest or participant). Title mentions, discussed-only panels, and
played clips do not count — including when a misspelled duplicate entity was
linked to the episode. Unpublished or non-speaking cites are replaced with the
guest's next-most-recent published speaking appearance when one exists;
otherwise the card stays and the cite is dropped.

Archive / data.js / pundits.json listing is intentionally untouched — only the
homepage bundle slice is rewritten. Does not change Ditka gate scores or publish
flags on any episode record.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from guest_check import _tokens, episode_evidence, name_in_text
from pundit_exclusions import is_confirmed_guest_appearance, is_excluded_guest_appearance
from site_text_sanitize import strip_reader_advice

# Homepage cites require a real on-show speaking appearance. These kinds are NOT that.
_NON_SPEAKING_KINDS = frozenset({
    "title_mention",
    "title",
    "discussed",
    "discussed_only",
    "clip",
    "clip_only",
    "mention",
})
_SPEAKING_KINDS = frozenset({
    "guest",
    "guest_primary",
    "participant",
    "speaking",
    "co_host",
    "cohost",
    "host",
})
_SPEAKING_EVIDENCE = frozenset({
    "speakers",
    "speaker",
    "confirmed",
    "participant",
    "guest",
    # Real export: name found in show notes / meta (speaker_labels usually empty).
    "show_notes",
})
_NON_SPEAKING_EVIDENCE = frozenset({
    "title",
    "title_mention",
    "discussed",
    "clip",
    "mention",
})

def name_listed_in_episode_title(name: str, title: str) -> bool:
    """Stricter than guest_check.name_in_text for optional diagnostics.

    ASR-fuzzy matching alone can pair "Christian Keil" with "Paul Christiano …".
    Require the last name token to appear exactly in the title tokens, then a
    high-ratio contiguous name match. Single-token names must appear exactly.
    Title listing alone is NOT a homepage appearance (see is_speaking_guest_appearance).
    """
    nt = _tokens(name)
    tt = _tokens(title)
    if not nt or not tt:
        return False
    if nt[-1] not in tt:
        return False
    if len(nt) == 1:
        return nt[0] in tt
    return name_in_text(name, title, ratio=0.92)


def _name_regex(name: str) -> str:
    """Regex fragment for a person name with flexible whitespace between tokens."""
    parts = _tokens(name)
    if not parts:
        return ""
    return r"\s+".join(re.escape(p) for p in parts)


def _notes_present_as_guest(name: str, notes: str) -> bool:
    """True when show notes frame this person as on the show (guest/participant).

    Looks for guest/participant framing near the name: sits/sit/sitting down with,
    joined by / joins, guest, welcome, in conversation with, interview, with <name>,
    or a co-recorded panel list ("A, B, and C … record"). A bare "discuss" later in
    the sentence does not cancel guest framing.
    """
    if not (notes or "").strip() or not name_in_text(name, notes):
        return False
    np = _name_regex(name)
    if not np:
        return False
    patterns = (
        rf"sits?\s+down\s+with\b(?:(?!\.).){{0,80}}{np}",
        rf"sitting\s+down\s+with\b(?:(?!\.).){{0,80}}{np}",
        rf"joined\s+by\b(?:(?!\.).){{0,60}}{np}",
        rf"\bjoins?\b(?:(?!\.).){{0,40}}{np}",
        rf"{np}\s+joins\b",
        rf"in\s+conversation\s+with\b(?:(?!\.).){{0,60}}{np}",
        rf"interview(?:s|ed|ing)?\s+(?:with\s+)?{np}",
        rf"welcomes?\b(?:(?!\.).){{0,40}}{np}",
        rf"(?:my|our|today'?s)\s+guests?\b(?:(?!\.).){{0,80}}{np}",
        rf"\bguests?\b(?:(?!\.).){{0,40}}{np}",
        rf"\bwith\s+{np}\b",
        # Co-hosts / emergency panels: "Jordan Schneider, Dylan Patel, and … record"
        rf"{np}\s*,\s*.{{0,120}}\brecords?\b",
        rf"{np}\s+and\s+.{{0,100}}\brecords?\b",
        rf".{{0,80}}{np}.{{0,80}}\brecords?\b",
    )
    return any(re.search(p, notes, re.I | re.S) for p in patterns)


def _notes_topic_or_clip_only(name: str, notes: str) -> bool:
    """True when notes frame this person as a topic / clip, not as a participant.

    Generic 'discuss' anywhere is NOT enough — guest intros often say
    'sits down with X to discuss Y'. Require topic/clip framing of the name.
    """
    if not (notes or "").strip() or not name_in_text(name, notes):
        return False
    if _notes_present_as_guest(name, notes):
        return False
    np = _name_regex(name)
    if not np:
        return False
    patterns = (
        rf"discuss(?:es|ed|ing)?\s+{np}(?:'s|\u2019s)?\b",
        rf"talks?\s+about\s+{np}(?:'s|\u2019s)?\b",
        rf"mentions?\s+{np}\b",
        rf"reacts?\s+to\s+{np}(?:'s|\u2019s)?\b",
        rf"{np}(?:'s|\u2019s)\s+(?:views?|warning|comments?|remarks?)\b",
        rf"plays?\s+(?:a\s+)?clip\s+of\s+{np}\b",
        rf"clip\s+of\s+{np}\b",
        rf"(?:a\s+)?video\s+of\s+{np}\b",
    )
    return any(re.search(p, notes, re.I) for p in patterns)


def is_speaking_guest_appearance(name: str, episode: dict) -> bool:
    """True only if the person was actually on the show (speaking guest/participant).

    Matches what a real export produces: evidence=show_notes (name in notes/meta,
    speaker_labels usually empty) counts; evidence=title (title billing only) does
    not. When show_notes text is attached, accept guest/participant framing near
    the name and reject topic/clip framing of the name. A bare "discuss" in a
    guest intro does not clear the appearance. Confirmed guests and speaker-label
    matches also count.
    """
    if not isinstance(episode, dict):
        return False
    nm = (name or "").strip()
    title = (episode.get("episode_title") or episode.get("title") or "").strip()
    if not nm or not title:
        return False
    if is_excluded_guest_appearance(nm, title):
        return False

    kind = str(episode.get("appearance_kind") or episode.get("kind") or "").strip().lower()
    if kind in _NON_SPEAKING_KINDS:
        return False
    if kind in _SPEAKING_KINDS:
        return True

    labels = episode.get("speaker_labels")
    notes = episode.get("show_notes") or ""
    tp = episode.get("transcript_path")
    if labels is None and tp:
        notes2, labels = episode_evidence(tp)
        notes = notes or notes2
    labels = set(labels or ())

    # Speaking participant: name matches a transcript speaker label.
    n = len(_tokens(nm))
    if any(len(_tokens(l)) == n and name_in_text(nm, l) for l in labels):
        return True

    if is_confirmed_guest_appearance(nm, title):
        return True
    if episode.get("is_speaking_guest") is True or episode.get("spoke_on_episode") is True:
        return True

    # Guest/participant framing wins even when the sentence later says "to discuss …".
    if _notes_present_as_guest(nm, notes):
        return True
    # Topic / clip framing of this person (not a bare "discuss" elsewhere).
    if _notes_topic_or_clip_only(nm, notes):
        return False

    evidence = str(episode.get("evidence") or "").strip().lower()
    if evidence in _NON_SPEAKING_EVIDENCE:
        return False
    if evidence in _SPEAKING_EVIDENCE:
        # Real export shape: evidence=show_notes, empty speaker_labels, often no
        # notes text on the sidecar row. Trust the export classification unless
        # notes text (above) proved topic/clip-only.
        return True

    return False

# Episode-grounded fields shown as the card's cite / "latest episode" thesis.
_CITE_FIELDS = (
    "last_episode_title",
    "last_podcast_name",
    "last_episode_date",
    "last_proof_cite",
    "last_proof_snippet",
    "last_main_idea",
    "supporting_takeaway",
)


def _norm_title(title: str) -> str:
    t = (title or "").strip().lower()
    t = t.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    t = re.sub(r"\s+", " ", t)
    return t


def _title_key_variants(title: str) -> list[str]:
    """Exact + truncated keys so archive suffixes still match summary titles."""
    n = _norm_title(title)
    if not n:
        return []
    out = [n]
    # Invest Like the Best often appends " - [Invest Like the Best, EP.N]"
    cut = re.split(r"\s+[—\-]\s+\[", n, maxsplit=1)[0].strip()
    if cut and cut not in out:
        out.append(cut)
    if len(n) > 60:
        out.append(n[:60])
    return out


def _as_date(value: Any) -> str:
    return str(value or "")[:10]


def _iter_episode_records(*blobs: Any) -> Iterable[dict]:
    """Yield episode-like dicts from summaries lists and archive / mainContent trees."""
    for blob in blobs:
        if blob is None:
            continue
        if isinstance(blob, list):
            for item in blob:
                if isinstance(item, dict):
                    yield item
            continue
        if not isinstance(blob, dict):
            continue
        # podcast_summaries.json is a bare list; archive is {insights, ...}
        for key in ("insights", "definitions", "overton"):
            for item in blob.get(key) or []:
                if isinstance(item, dict):
                    yield item
        # nested dashboardData.archive
        if isinstance(blob.get("archive"), dict):
            yield from _iter_episode_records(blob["archive"])
        if isinstance(blob.get("mainContent"), dict):
            yield from _iter_episode_records(blob["mainContent"])


def _record_title(rec: dict) -> str:
    return (rec.get("episode_title") or rec.get("title") or "").strip()


def _record_podcast(rec: dict) -> str:
    return (rec.get("podcast_name") or rec.get("source_name") or "").strip()


def _record_date(rec: dict) -> str:
    for k in ("episode_date", "source_date", "episode_release_date", "added_date"):
        if rec.get(k):
            return _as_date(rec.get(k))
    return ""


def _record_episode_id(rec: dict) -> Optional[int]:
    pe = rec.get("podcast_episode_id")
    if isinstance(pe, int):
        return pe
    if isinstance(pe, str) and pe.isdigit():
        return int(pe)
    # podcast_summaries.json rows use id == podcast episode id.
    if "episode_title" in rec and "podcast_name" in rec:
        v = rec.get("id")
        if isinstance(v, int):
            return v
        if isinstance(v, str) and v.isdigit():
            return int(v)
    # archive insight `id` is not an episode id — leave unset.
    return None


def _idea_from_record(rec: dict) -> Optional[str]:
    thesis = (rec.get("investment_thesis") or "").strip()
    if thesis:
        return strip_reader_advice(thesis)[:500] or None
    take = rec.get("key_takeaways")
    if isinstance(take, str) and take:
        try:
            take = json.loads(take)
        except Exception:
            take = [take]
    if isinstance(take, list):
        for item in take:
            if isinstance(item, str) and item.strip():
                cleaned = strip_reader_advice(item.strip())
                if cleaned:
                    return cleaned[:500]
    kt = (rec.get("key_takeaway") or "").strip()
    if kt:
        return strip_reader_advice(kt)[:500] or None
    return None


def build_publish_catalog(*blobs: Any) -> dict:
    """Map normalized titles + episode ids to the richest publish-stamped record.

    publish must be the boolean True to count as published. False / None / missing
    are not published. Records with no title are skipped.
    """
    by_title: dict[str, dict] = {}
    by_id: dict[int, dict] = {}

    def _keep(existing: Optional[dict], new: dict) -> dict:
        if existing is None:
            return new
        # Prefer a record that carries investment_thesis / key_takeaways.
        score = lambda r: (
            1 if r.get("investment_thesis") else 0,
            1 if r.get("key_takeaways") else 0,
            1 if r.get("episode_title") else 0,
            len(_record_title(r)),
        )
        return new if score(new) >= score(existing) else existing

    for rec in _iter_episode_records(*blobs):
        title = _record_title(rec)
        if not title:
            continue
        entry = {
            "publish": rec.get("publish"),
            "title": title,
            "podcast_name": _record_podcast(rec),
            "episode_date": _record_date(rec),
            "episode_id": _record_episode_id(rec),
            "investment_thesis": rec.get("investment_thesis"),
            "key_takeaways": rec.get("key_takeaways"),
            "key_takeaway": rec.get("key_takeaway"),
            "summary": rec.get("summary"),
        }
        for key in _title_key_variants(title):
            by_title[key] = _keep(by_title.get(key), entry)
        eid = entry["episode_id"]
        if isinstance(eid, int):
            by_id[eid] = _keep(by_id.get(eid), entry)
    return {"by_title": by_title, "by_id": by_id}


def load_summaries(site_data_dir: Optional[Path] = None) -> list:
    if site_data_dir is None:
        return []
    path = Path(site_data_dir) / "podcast_summaries.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    return data if isinstance(data, list) else []


def lookup_publish(title: str, catalog: dict) -> Optional[bool]:
    """Return publish flag for a cite title, or None if the episode is unknown."""
    by_title = catalog.get("by_title") or {}
    for key in _title_key_variants(title):
        hit = by_title.get(key)
        if hit is not None:
            return hit.get("publish")
    # Prefix match for truncated titles stored on pundit rows
    needle = _norm_title(title)
    if len(needle) >= 24:
        for key, hit in by_title.items():
            if key.startswith(needle) or needle.startswith(key):
                return hit.get("publish")
    return None


def cite_is_published(title: str, catalog: dict) -> bool:
    return lookup_publish(title, catalog) is True


def _clear_cite(pundit: dict) -> dict:
    for field in _CITE_FIELDS:
        if field in pundit:
            pundit[field] = None
    return pundit


def _apply_episode(pundit: dict, ep: dict) -> dict:
    title = (ep.get("title") or ep.get("episode_title") or "").strip()
    podcast = (ep.get("podcast_name") or "").strip()
    day = _as_date(ep.get("episode_date") or ep.get("date"))
    pundit["last_episode_title"] = title or None
    pundit["last_podcast_name"] = podcast or None
    pundit["last_episode_date"] = day or None
    pundit["last_main_idea"] = _idea_from_record(ep)
    pundit["supporting_takeaway"] = None
    pundit["last_proof_snippet"] = None
    cite_parts = [p for p in (podcast, day, title) if p]
    pundit["last_proof_cite"] = " • ".join(cite_parts)[:500] if cite_parts else None
    return pundit


def _appearance_candidates(pundit: dict, name: str = "") -> list[dict]:
    """Speaking guest/participant appearances attached at export time (newest first).

    Title-mention / discussed / clip rows are dropped here so they never become cites.
    """
    raw = pundit.get("_appearance_episodes") or pundit.get("_guest_appearance_episodes") or []
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        title = (item.get("episode_title") or item.get("title") or "").strip()
        if not title:
            continue
        ep = {
            "title": title,
            "episode_title": title,
            "podcast_name": item.get("podcast_name") or item.get("last_podcast_name") or "",
            "episode_date": _as_date(item.get("episode_date") or item.get("last_episode_date")),
            "episode_id": item.get("episode_id") or item.get("id") or item.get("source_id"),
            "investment_thesis": item.get("investment_thesis"),
            "key_takeaways": item.get("key_takeaways"),
            "publish": item.get("publish"),
            "appearance_kind": item.get("appearance_kind") or item.get("kind"),
            "evidence": item.get("evidence"),
            "speaker_labels": item.get("speaker_labels"),
            "show_notes": item.get("show_notes"),
            "transcript_path": item.get("transcript_path"),
            "is_speaking_guest": item.get("is_speaking_guest"),
            "spoke_on_episode": item.get("spoke_on_episode"),
        }
        if not is_speaking_guest_appearance(name or (pundit.get("name") or ""), ep):
            continue
        out.append(ep)
    out.sort(key=lambda e: e.get("episode_date") or "", reverse=True)
    return out


def _cite_matches_appearance(title: str, appearances: list[dict], catalog: dict) -> bool:
    """True if the card's current cite title matches a speaking appearance episode."""
    if not title or not appearances:
        return False
    needle = _norm_title(title)
    needles = set(_title_key_variants(title))
    for ep in appearances:
        ep_title = ep.get("title") or ep.get("episode_title") or ""
        if _norm_title(ep_title) == needle or needles.intersection(_title_key_variants(ep_title)):
            return True
        eid = ep.get("episode_id")
        if isinstance(eid, int):
            rich = (catalog.get("by_id") or {}).get(eid)
            if rich and _norm_title(rich.get("title") or "") == needle:
                return True
    return False


def _published_from_appearances(appearances: list[dict], catalog: dict) -> Optional[dict]:
    for ep in appearances:
        title = ep.get("title") or ""
        eid = ep.get("episode_id")
        pub = ep.get("publish")
        if pub is not True:
            if isinstance(eid, int) and eid in (catalog.get("by_id") or {}):
                pub = (catalog["by_id"][eid]).get("publish")
            elif title:
                pub = lookup_publish(title, catalog)
        if pub is True:
            # Merge catalog metadata when the appearance row is thin.
            rich = None
            if isinstance(eid, int):
                rich = (catalog.get("by_id") or {}).get(eid)
            if rich is None and title:
                for key in _title_key_variants(title):
                    rich = (catalog.get("by_title") or {}).get(key)
                    if rich:
                        break
            if rich:
                merged = dict(rich)
                merged.setdefault("title", title)
                return merged
            return ep
    return None


def filter_home_pundit_cites(
    pundits: list,
    catalog: dict,
    *,
    strip_private: bool = True,
) -> list:
    """Return a deep-copied pundit list with homepage cites constrained to publish=true.

    Cites must also be real speaking appearances (guest/participant). Title mentions,
    discussed-only panels, and clip-only rows never become homepage cites — even when
    publish=true or a misspelled duplicate entity was linked in the DB. There is no
    title-scan fallback against the publish catalog.
    """
    if not isinstance(pundits, list):
        return []
    out = []
    for raw in pundits:
        if not isinstance(raw, dict):
            continue
        p = copy.deepcopy(raw)
        name = (p.get("name") or "").strip()
        title = (p.get("last_episode_title") or "").strip()
        speaking = _appearance_candidates(p, name)

        if (
            title
            and cite_is_published(title, catalog)
            and _cite_matches_appearance(title, speaking, catalog)
        ):
            if strip_private:
                p.pop("_appearance_episodes", None)
                p.pop("_guest_appearance_episodes", None)
            out.append(p)
            continue

        replacement = _published_from_appearances(speaking, catalog)

        if replacement is not None:
            _apply_episode(p, replacement)
        else:
            _clear_cite(p)

        if strip_private:
            p.pop("_appearance_episodes", None)
            p.pop("_guest_appearance_episodes", None)
        out.append(p)
    return out


def apply_home_guest_cite_filter(
    home_pundits: list,
    *,
    archive: Any = None,
    main_content: Any = None,
    summaries: Any = None,
    dashboard_data: Any = None,
    site_data_dir: Optional[Path] = None,
) -> list:
    """Filter a homepage pundit slice using publish stamps from export artifacts."""
    summary_rows = summaries
    if summary_rows is None and site_data_dir is not None:
        summary_rows = load_summaries(site_data_dir)
    catalog = build_publish_catalog(summary_rows, archive, main_content, dashboard_data)
    return filter_home_pundit_cites(home_pundits, catalog)
