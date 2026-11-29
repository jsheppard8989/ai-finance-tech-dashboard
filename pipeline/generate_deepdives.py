#!/usr/bin/env python3
"""
Generate Deep Dive content for insights that don't have it.

This script:
1. Finds all insights without deep_dive_content
2. Retrieves source content (transcript for podcasts, content for newsletters)
3. Uses AI to generate v2 Deep Dives: source_quotes, whats_new, falsification_tracks, investment_implication
4. Validates quote-first evidence, anti-template phrases, and overlap vs the insight card (retries up to 4)
5. Stores in deep_dive_content (legacy column names preserved for export compatibility)

To run manually:
    python3 generate_deepdives.py

To run for specific insights only:
    python3 generate_deepdives.py --insight-ids 19,21,22
"""

import sys
import os
import json
import re
import sqlite3
import argparse
from difflib import SequenceMatcher
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

# Add pipeline to path
sys.path.insert(0, str(Path(__file__).parent))

from workspace_paths import DB_PATH, INBOX_DIR, TRANSCRIPT_DIR
from deepdive_skips import filter_skipped_ids, load_permanent_skips

# Optional Stage A digest (same markdown file used for Insight + Deep Dive)
def _load_podcast_source_text(transcript_path: Path) -> str:
    """Raw transcript. Stage A digests are too short to support named quotes."""
    try:
        return transcript_path.read_text(encoding="utf-8", errors="ignore")
    except Exception as exc:
        print(f"  Could not read transcript {transcript_path}: {exc}", flush=True)
        return ""

try:
    from openai import OpenAI

    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False

try:
    import google.generativeai as genai

    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False


def _load_dotenv_for_deepdives() -> None:
    """Load repo-root .env so MOONSHOT_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY exist (same idea as auto_pipeline)."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if not k or not v:
                continue
            prev = str(os.environ.get(k, "")).strip()
            if k.endswith("_API_KEY") or k in ("GITHUB_PUSH_TOKEN", "MOONSHOT_API_KEY"):
                if not prev:
                    os.environ[k] = v
            elif k not in os.environ:
                os.environ[k] = v
    except Exception:
        pass


# Reject Deep Dives that mostly paraphrase the insight card (cheap overlap check).
INSIGHT_OVERLAP_REJECT = 0.62
WHATS_NEW_CARD_OVERLAP_REJECT = 0.55
EVIDENCE_CARD_OVERLAP_REJECT = 0.40
IMPL_VS_WHATS_NEW_OVERLAP_REJECT = 0.35
MAX_CANNED_PHRASES = 1
MAX_GENERATION_ATTEMPTS = 4
MIN_COMPLIANT_FALSIFIERS = 2
MAX_DEEP_DIVE_RETRIES = 3
SOURCE_SNIPPET_CHARS = 100_000  # same window as analyze_transcript / transcript_window.py
DEEP_DIVE_SCHEMA_VERSION = 2

CANNED_PHRASES = (
    "unresolved tension",
    "competitive dynamic",
    "allocator-relevant",
    "core logic is that",
    "the core logic",
    "vindicated if",
    "invalidated if",
    "investors should monitor",
    "key differentiator",
    "observable development",
    "policy tradeoff",
)

RECAP_OPENING_RE = re.compile(
    r"^(?:the podcast episode|in this episode|this episode|the guest|the hosts?|"
    r"joon sung park, the guest|in the podcast)\b",
    re.I,
)


def _is_content_filter_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "content_filter" in msg or "high risk" in msg or "content filter" in msg


def ensure_deep_dive_failures_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS deep_dive_generation_failures (
            insight_id INTEGER PRIMARY KEY,
            insight_title TEXT,
            source_type TEXT,
            podcast_episode_id INTEGER,
            failure_reason TEXT,
            failure_detail TEXT,
            last_attempt_at TIMESTAMP,
            retry_count INTEGER DEFAULT 0,
            next_retry_after TIMESTAMP,
            status TEXT DEFAULT 'pending_retry'
        )
        """
    )
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='deep_dive_generation_failures'"
    ).fetchone()
    ddl = (row[0] or "") if row else ""
    if ddl and "'blocked'" not in ddl:
        conn.executescript(
            """
            CREATE TABLE deep_dive_generation_failures_migrated (
                insight_id INTEGER PRIMARY KEY,
                insight_title TEXT,
                source_type TEXT,
                podcast_episode_id INTEGER,
                failure_reason TEXT,
                failure_detail TEXT,
                last_attempt_at TIMESTAMP,
                retry_count INTEGER DEFAULT 0,
                next_retry_after TIMESTAMP,
                status TEXT DEFAULT 'pending_retry'
                    CHECK(status IN ('pending_retry', 'blocked', 'resolved')),
                FOREIGN KEY (insight_id) REFERENCES latest_insights(id) ON DELETE CASCADE
            );
            INSERT INTO deep_dive_generation_failures_migrated
                SELECT * FROM deep_dive_generation_failures;
            DROP TABLE deep_dive_generation_failures;
            ALTER TABLE deep_dive_generation_failures_migrated
                RENAME TO deep_dive_generation_failures;
            """
        )
        conn.commit()


def record_deep_dive_failure(
    conn: sqlite3.Connection,
    insight_id: int,
    title: str,
    source_type: str,
    episode_id: Optional[int],
    reason: str,
    detail: str,
    *,
    block_now: bool = False,
    count_retry: bool = True,
) -> str:
    """Record a failed Deep Dive attempt. Returns final status ('blocked' or 'pending_retry').
    count_retry=False (billing/quota/auth/rate errors): logged, but does not move the insight toward 'blocked'."""
    ensure_deep_dive_failures_table(conn)
    row = conn.execute(
        "SELECT retry_count, status FROM deep_dive_generation_failures WHERE insight_id = ?",
        (insight_id,),
    ).fetchone()
    retry_count = int((row["retry_count"] if row else 0) or 0) + (1 if count_retry else 0)
    status = "blocked" if block_now or retry_count >= MAX_DEEP_DIVE_RETRIES else "pending_retry"
    now = datetime.now().isoformat()
    conn.execute(
        """
        INSERT INTO deep_dive_generation_failures (
            insight_id, insight_title, source_type, podcast_episode_id,
            failure_reason, failure_detail, last_attempt_at, retry_count, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(insight_id) DO UPDATE SET
            insight_title = excluded.insight_title,
            source_type = excluded.source_type,
            podcast_episode_id = excluded.podcast_episode_id,
            failure_reason = excluded.failure_reason,
            failure_detail = excluded.failure_detail,
            last_attempt_at = excluded.last_attempt_at,
            retry_count = excluded.retry_count,
            status = excluded.status
        """,
        (insight_id, title, source_type, episode_id, reason, detail[:2000], now, retry_count, status),
    )
    conn.commit()
    return status


# ---- gpt-5.5 fallback policy (cost fix 2026-10-16) ----
_BILLING_RE = re.compile(
    r"(?i)\b(429|401|403)\b|insufficient_quota|credit_balance|no credits|quota|billing|rate.?limit|"
    r"invalid_api_key|incorrect api key|authentication|unauthori[sz]ed|permission")


def is_billing_or_rate_error(err) -> bool:
    """Credit, quota, auth or rate errors: retrying (or switching to gpt-5.5) cannot help."""
    return bool(err) and bool(_BILLING_RE.search(str(err)))


def _ensure_legacy_fallback_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS deep_dive_legacy_fallbacks (
               episode_id INTEGER NOT NULL, day TEXT NOT NULL, insight_id INTEGER, reason TEXT,
               created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (episode_id, day))"""
    )


def legacy_fallback_decision(
    conn: sqlite3.Connection,
    episode_id: Optional[int],
    err: Optional[str],
    high_profile_reason: Optional[str],
    today: Optional[str] = None,
) -> Tuple[bool, str]:
    """After extraction-mode (gpt-5.4-mini) fails, may we try gpt-5.5? Returns (allowed, why).
    - credit/quota/auth/rate error: never (fail fast).
    - validation failure: only for a high-profile episode, at most once per episode per day.
    - anything else: no; the next run retries on mini."""
    if is_billing_or_rate_error(err):
        return False, "billing_or_rate_error"
    if not high_profile_reason:
        return False, "not_high_profile"
    if not episode_id:
        return False, "no_episode_id"
    today = today or datetime.now().date().isoformat()
    _ensure_legacy_fallback_table(conn)
    if conn.execute("SELECT 1 FROM deep_dive_legacy_fallbacks WHERE episode_id = ? AND day = ?",
                    (episode_id, today)).fetchone():
        return False, "already_used_today"
    return True, f"high_profile:{high_profile_reason}"


def record_legacy_fallback(conn: sqlite3.Connection, episode_id: int, insight_id: int, reason: str,
                           today: Optional[str] = None) -> None:
    _ensure_legacy_fallback_table(conn)
    conn.execute("INSERT OR IGNORE INTO deep_dive_legacy_fallbacks (episode_id, day, insight_id, reason) VALUES (?, ?, ?, ?)",
                 (episode_id, today or datetime.now().date().isoformat(), insight_id, reason))
    conn.commit()


def mark_deep_dive_failure_resolved(conn: sqlite3.Connection, insight_id: int) -> None:
    ensure_deep_dive_failures_table(conn)
    conn.execute(
        """
        UPDATE deep_dive_generation_failures
        SET status = 'resolved',
            failure_detail = 'Deep Dive generated successfully.',
            last_attempt_at = ?
        WHERE insight_id = ?
        """,
        (datetime.now().isoformat(), insight_id),
    )
    conn.commit()


def ensure_deep_dive_schema(conn: sqlite3.Connection) -> None:
    """Add optional deep_dive_content columns if missing (SQLite)."""
    cur = conn.execute("PRAGMA table_info(deep_dive_content)")
    existing = {row[1] for row in cur.fetchall()}
    if "episode_evidence" not in existing:
        conn.execute("ALTER TABLE deep_dive_content ADD COLUMN episode_evidence TEXT")
    if "falsification_tracks" not in existing:
        conn.execute("ALTER TABLE deep_dive_content ADD COLUMN falsification_tracks TEXT")
    if "schema_version" not in existing:
        conn.execute(
            "ALTER TABLE deep_dive_content ADD COLUMN schema_version INTEGER DEFAULT 1"
        )
    if "model_used" not in existing:
        conn.execute("ALTER TABLE deep_dive_content ADD COLUMN model_used TEXT")
    if "input_tokens" not in existing:
        conn.execute("ALTER TABLE deep_dive_content ADD COLUMN input_tokens INTEGER")
    if "output_tokens" not in existing:
        conn.execute("ALTER TABLE deep_dive_content ADD COLUMN output_tokens INTEGER")
    if "cost_usd" not in existing:
        conn.execute("ALTER TABLE deep_dive_content ADD COLUMN cost_usd REAL")
    if "attempt_count" not in existing:
        conn.execute("ALTER TABLE deep_dive_content ADD COLUMN attempt_count INTEGER")
    if "generation_mode" not in existing:
        conn.execute("ALTER TABLE deep_dive_content ADD COLUMN generation_mode TEXT")
    conn.commit()


HIGH_PROFILE_CONFIG_PATH = Path(__file__).parent.parent / "config" / "deepdive_high_profile.json"
DEEPDIVE_SPEAKER_OVERRIDES_PATH = (
    Path(__file__).parent / "config" / "deepdive_speaker_overrides.json"
)


def load_deepdive_speaker_overrides(
    path: Path = DEEPDIVE_SPEAKER_OVERRIDES_PATH,
) -> Dict[str, Dict[str, Any]]:
    """Load curated speaker identities backed by official episode sources."""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("top level must be an object")
        for insight_id, entry in raw.items():
            if not isinstance(entry, dict):
                raise ValueError(f"{insight_id}: entry must be an object")
            if not isinstance(entry.get("host"), str) or not entry["host"].strip():
                raise ValueError(f"{insight_id}: host must be a non-empty string")
            if not isinstance(entry.get("guests"), list) or not all(
                isinstance(name, str) and name.strip() for name in entry["guests"]
            ):
                raise ValueError(f"{insight_id}: guests must be a list of names")
            if not isinstance(entry.get("source_urls"), list) or not entry["source_urls"]:
                raise ValueError(f"{insight_id}: source_urls is required")
            for mapping in entry.get("quote_speakers", []):
                if not isinstance(mapping, dict) or not str(mapping.get("speaker") or "").strip():
                    raise ValueError(f"{insight_id}: quote_speakers items need speaker")
                selectors = [key for key in ("quote", "quote_prefix") if mapping.get(key)]
                if len(selectors) != 1:
                    raise ValueError(
                        f"{insight_id}: quote_speakers items need exactly one of quote or quote_prefix"
                    )
        return raw
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"  ⚠ Deep Dive speaker overrides malformed ({exc}); ignoring file", flush=True)
        return {}


def _quote_speaker_override(quote: str, mappings: List[Dict[str, str]]) -> Optional[str]:
    for mapping in mappings:
        if mapping.get("quote") == quote:
            return str(mapping["speaker"]).strip()
        prefix = mapping.get("quote_prefix")
        if prefix and quote.startswith(str(prefix)):
            return str(mapping["speaker"]).strip()
    return None


def apply_deepdive_speaker_override(
    insight_id: int,
    extraction_json: str,
    host_name: Optional[str],
    guest_names: Optional[List[str]],
    *,
    overrides: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[str, Optional[str], Optional[List[str]]]:
    """Apply only explicitly sourced quote mappings; never infer a generic speaker."""
    overrides = overrides if overrides is not None else load_deepdive_speaker_overrides()
    entry = overrides.get(str(insight_id))
    if not entry:
        return extraction_json, host_name, guest_names

    host_name = str(entry["host"]).strip()
    guest_names = [str(name).strip() for name in entry["guests"]]
    mappings = entry.get("quote_speakers") or []
    if not mappings:
        return extraction_json, host_name, guest_names

    try:
        extraction = json.loads(extraction_json)
    except (TypeError, json.JSONDecodeError):
        return extraction_json, host_name, guest_names
    if not isinstance(extraction, dict):
        return extraction_json, host_name, guest_names

    quote_groups = [extraction.get("high_value_quotes") or []]
    quote_groups.extend(
        asset.get("key_quotes") or []
        for asset in (extraction.get("companies_and_assets") or [])
        if isinstance(asset, dict)
    )
    for quotes in quote_groups:
        for quote_obj in quotes:
            if not isinstance(quote_obj, dict):
                continue
            quote = str(quote_obj.get("quote") or "")
            speaker = _quote_speaker_override(quote, mappings)
            if speaker:
                quote_obj["speaker"] = speaker
    return json.dumps(extraction, ensure_ascii=False), host_name, guest_names


def load_high_profile_config() -> Dict[str, Any]:
    """Load high-profile episode config. Returns empty config on missing/malformed file."""
    default = {"episode_ids": [], "insight_ids": [], "shows": [], "title_keywords": []}
    if not HIGH_PROFILE_CONFIG_PATH.exists():
        print(f"  ⚠ High-profile config not found: {HIGH_PROFILE_CONFIG_PATH}", flush=True)
        return default
    try:
        data = json.loads(HIGH_PROFILE_CONFIG_PATH.read_text(encoding="utf-8"))
        return {
            "episode_ids": [int(x) for x in (data.get("episode_ids") or [])],
            "insight_ids": [int(x) for x in (data.get("insight_ids") or [])],
            "shows": [str(x).lower() for x in (data.get("shows") or [])],
            "title_keywords": [str(x).lower() for x in (data.get("title_keywords") or [])],
        }
    except Exception as e:
        print(f"  ⚠ High-profile config malformed ({e}), using empty config", flush=True)
        return default


def check_high_profile_match(
    episode_id: int,
    insight_id: int,
    podcast_name: str,
    episode_title: str,
    config: Dict[str, Any],
) -> Optional[str]:
    """Check if an episode matches high-profile criteria.
    
    Returns match reason string if matched, None otherwise.
    """
    if episode_id in config.get("episode_ids", []):
        return f"episode_id={episode_id}"
    
    if insight_id in config.get("insight_ids", []):
        return f"insight_id={insight_id}"
    
    podcast_lower = (podcast_name or "").lower()
    for show in config.get("shows", []):
        if show and show in podcast_lower:
            return f"show='{show}'"
    
    title_lower = (episode_title or "").lower()
    for keyword in config.get("title_keywords", []):
        if keyword and keyword in title_lower:
            return f"title_keyword='{keyword}'"
    
    return None


def extraction_failed_generation_mode(err_detail: Optional[str]) -> str:
    """Build generation_mode when extraction fails and we fall back to legacy."""
    reason = str(err_detail or "unknown").replace("\n", " ").strip()[:60]
    return f"legacy:extraction_failed:{reason}"


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _pack_repeat_prone(content: Dict[str, Any]) -> str:
    parts: List[str] = [
        str(content.get("overview") or ""),
        str(content.get("investment_thesis") or ""),
    ]
    if int(content.get("schema_version") or 1) < DEEP_DIVE_SCHEMA_VERSION:
        kt = content.get("key_takeaways_detailed") or []
        if isinstance(kt, list):
            parts.extend(str(x) for x in kt[:4])
    return "\n".join(parts)


def count_canned_phrases(text: str) -> int:
    tl = _norm_text(text)
    return sum(1 for phrase in CANNED_PHRASES if phrase in tl)


def strip_recap_opening(text: str) -> str:
    """Drop leading episode-summary sentences; keep quote-first evidence."""
    lines = (text or "").splitlines()
    kept: List[str] = []
    skipped_opening = False
    for line in lines:
        s = line.strip()
        if not s:
            if kept:
                kept.append("")
            continue
        if (
            not skipped_opening
            and RECAP_OPENING_RE.match(s)
            and not s.startswith(("-", "•", '"', "'", "“"))
            and "Host:" not in s
            and "Guest:" not in s
        ):
            skipped_opening = True
            continue
        kept.append(line.rstrip())
    cleaned = "\n".join(kept).strip()
    return cleaned or (text or "").strip()


def evidence_vs_card_overlap(summary: str, key_takeaway: str, evidence: str) -> float:
    baseline = _norm_text(f"{summary or ''}\n{key_takeaway or ''}")
    ev = _norm_text(evidence or "")
    if len(baseline) < 40 or len(ev) < 40:
        return 0.0
    return SequenceMatcher(None, baseline, ev).ratio()


def section_overlap(a: str, b: str) -> float:
    na, nb = _norm_text(a), _norm_text(b)
    if len(na) < 40 or len(nb) < 40:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def normalize_from_ai_response(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Map v2 LLM JSON to internal storage fields (legacy keys kept for export/UI)."""
    if not any(k in raw for k in ("source_quotes", "whats_new", "investment_implication")):
        return {**raw, "schema_version": int(raw.get("schema_version") or 1)}

    impl = raw.get("investment_implication") or {}
    if isinstance(impl, str):
        impl = {"prose": impl, "tickers": {}, "watch_items": []}

    tickers_raw = impl.get("tickers") or {}
    ticker_analysis: Dict[str, Any] = {}
    if isinstance(tickers_raw, dict):
        for sym, val in tickers_raw.items():
            if isinstance(val, str):
                ticker_analysis[str(sym)] = {"rationale": val.strip(), "positioning": "", "risk": ""}
            elif isinstance(val, dict):
                ticker_analysis[str(sym)] = {
                    "rationale": (val.get("rationale") or val.get("why") or "").strip(),
                    "positioning": (val.get("positioning") or "").strip(),
                    "risk": (val.get("risk") or "").strip(),
                }

    watch = impl.get("watch_items") or []
    if not isinstance(watch, list):
        watch = []

    source_quotes = strip_recap_opening(_episode_evidence_text(raw.get("source_quotes")))

    return {
        "schema_version": DEEP_DIVE_SCHEMA_VERSION,
        "episode_evidence": source_quotes,
        "overview": str(raw.get("whats_new") or "").strip(),
        "investment_thesis": str(impl.get("prose") or "").strip(),
        "ticker_analysis": ticker_analysis,
        "falsification_tracks": raw.get("falsification_tracks") or [],
        "key_takeaways_detailed": [],
        "contrarian_signals": [],
        "catalysts": [str(x).strip() for x in watch if str(x).strip()],
    }


def insight_body_overlap_ratio(summary: str, key_takeaway: str, content: Dict[str, Any]) -> float:
    """How similar the 'main' Deep Dive prose is to the insight card (higher = more repetitive)."""
    baseline = _norm_text(f"{summary or ''}\n{key_takeaway or ''}")
    packed = _norm_text(_pack_repeat_prone(content))
    if len(baseline) < 40 or len(packed) < 80:
        return 0.0
    return SequenceMatcher(None, baseline, packed).ratio()


def overview_vs_card_overlap(summary: str, key_takeaway: str, overview: str) -> float:
    """Similarity between overview only and Insight card baseline (cheap anti-parrot check)."""
    baseline = _norm_text(f"{summary or ''}\n{key_takeaway or ''}")
    ov = _norm_text(overview or "")
    if len(baseline) < 40 or len(ov) < 80:
        return 0.0
    return SequenceMatcher(None, baseline, ov).ratio()


def _episode_evidence_text(ev_raw: Any) -> str:
    """Normalize episode_evidence payloads (string/list/dict) to storable text."""
    if isinstance(ev_raw, list):
        return "\n".join(str(x).strip() for x in ev_raw if str(x).strip())
    if isinstance(ev_raw, dict):
        return "\n".join(
            f"{k}: {str(v).strip()}" for k, v in ev_raw.items() if str(v).strip()
        )
    return str(ev_raw or "").strip()


QUARTER_TO_MONTH = {"Q1": 3, "Q2": 6, "Q3": 9, "Q4": 12}
CATALYST_QUARTER_YEAR_RE = re.compile(r"\b(Q[1-4])\s*(20\d{2})\b", re.IGNORECASE)
CATALYST_H_YEAR_RE = re.compile(r"\b(H[12])\s*(20\d{2})\b", re.IGNORECASE)
CATALYST_YEAR_PREFIX_RE = re.compile(r"^\s*(\d{4}):")
CATALYST_LATE_YEAR_RE = re.compile(r"\b(Late|End of|end-of-year)\s+(20\d{2})\b", re.IGNORECASE)
CATALYST_MID_YEAR_RE = re.compile(r"\bmid[- ]?(20\d{2})\b", re.IGNORECASE)
CATALYST_EARLY_YEAR_RE = re.compile(r"\b(early|beginning of)\s+(20\d{2})\b", re.IGNORECASE)


def _extract_catalyst_target_date(catalyst: str) -> Optional[Tuple[int, int]]:
    """Extract (year, month) from a catalyst string. Returns None if no date found."""
    qy = CATALYST_QUARTER_YEAR_RE.search(catalyst)
    if qy:
        quarter = qy.group(1).upper()
        year = int(qy.group(2))
        return (year, QUARTER_TO_MONTH[quarter])

    hy = CATALYST_H_YEAR_RE.search(catalyst)
    if hy:
        half = hy.group(1).upper()
        year = int(hy.group(2))
        return (year, 6 if half == "H1" else 12)

    standalone_year = CATALYST_YEAR_PREFIX_RE.match(catalyst)
    if standalone_year:
        return (int(standalone_year.group(1)), 12)

    late_year = CATALYST_LATE_YEAR_RE.search(catalyst)
    if late_year:
        return (int(late_year.group(2)), 12)

    mid_year = CATALYST_MID_YEAR_RE.search(catalyst)
    if mid_year:
        return (int(mid_year.group(1)), 6)

    early_year = CATALYST_EARLY_YEAR_RE.search(catalyst)
    if early_year:
        return (int(early_year.group(2)), 3)

    return None


def filter_stale_catalysts(catalysts: List[str], episode_date: Optional[str]) -> List[str]:
    """Remove catalyst items whose target date is clearly before the episode date."""
    if not episode_date or not catalysts:
        return catalysts

    try:
        ep_year = int(episode_date[:4])
        ep_month = int(episode_date[5:7])
    except (ValueError, IndexError):
        return catalysts

    def is_stale(catalyst: str) -> bool:
        target = _extract_catalyst_target_date(catalyst)
        if not target:
            return False
        target_year, target_month = target
        if target_year < ep_year:
            return True
        if target_year == ep_year and target_month < ep_month:
            return True
        return False

    clean = [c for c in catalysts if not is_stale(c)]
    removed = len(catalysts) - len(clean)
    if removed > 0:
        print(f"    ⚠ Filtered {removed} stale catalyst(s) with dates before episode date", flush=True)
    return clean


def overview_vs_card_overlap(summary: str, key_takeaway: str, overview: str) -> float:
    """Similarity between whats_new/overview and the insight card."""
    return evidence_vs_card_overlap(summary, key_takeaway, overview)


# Speaker label: one or more capitalized name tokens plus an optional "(...)" qualifier, e.g.
# "Jack Farley:", "Pam:", "Dylan:", "Ant (Supabase):", "David Vélez:". Single names were rejected before 2026-10-28,
# which blocked insights 616/625/628 (diarized transcripts that only carry first names).
# Accented Latin letters allowed Nov 9 2026 so names like Vélez pass; Host/Guest still filtered via _GENERIC_SPEAKER_LABELS.
SPEAKER_NAME_PATTERN = (
    "[À-ɏḀ-ỿA-Z]"
    "[À-ɏḀ-ỿa-zA-Z.'-]*"
    r"(?:\s+[À-ɏḀ-ỿA-Z][À-ɏḀ-ỿa-zA-Z.\'-]*)*"
    r"(?:\s*\([^)\n]*\))?"
)
SPEAKER_LINE_RE = re.compile(r"^" + SPEAKER_NAME_PATTERN + r"\s*:\s*\S")

_GENERIC_SPEAKER_LABELS = {"host", "guest", "author", "speaker"}
# "a clip" is the caption-turn label for clip words with no named clip voice (Nov 15 2026): honest, like "one host".
ONE_HOST_LINE_RE = re.compile(r"(?im)^\s*[-•]?\s*(one (?:co-)?host|a clip)\s*:\s*\S")


def _speaker_base_name(label: str) -> str:
    """Name part of a speaker label without any "(...)" qualifier, lower-cased."""
    return re.sub(r"\s*\([^)]*\)\s*$", "", label or "").strip().lower()


def deep_dive_structural_ok(content: Dict[str, Any]) -> Tuple[bool, str]:
    """Require quote-first evidence, whats_new, falsifiers, and investment implication."""
    ev = _episode_evidence_text(content.get("episode_evidence"))
    if len(ev) < 80:
        return False, "source_quotes too short or missing"
    quote_like = sum(ev.count(q) for q in ('"', "'", "“", "”", "‘", "’"))
    lines = [ln.strip() for ln in ev.splitlines() if ln.strip()]
    quote_first_lines = sum(
        1
        for ln in lines
        if ln.startswith(("-", "•", '"', "'", "“", "Host:", "Guest:", "Author:"))
        # The extraction prompt asks for "Speaker Name: verbatim quote" lines (no bullet or quote marks);
        # those are quote-first too (ep 587 / insight 598 was blocked on this mismatch, 2026-10-18).
        or SPEAKER_LINE_RE.match(ln)
        or ONE_HOST_LINE_RE.match(ln)
    )
    if quote_like < 2 and quote_first_lines < 2:
        return False, "source_quotes must be quote-first (bullets or quoted lines)"
    # Match speaker names like "J Mintzmyer:", "Jack Farley:", "Pam:", "Ant (Supabase):"
    named = re.findall(
        r"(?:^|\n)\s*[-•]?\s*(" + SPEAKER_NAME_PATTERN + r")\s*:",
        ev,
    )
    named = [n for n in named if _speaker_base_name(n) not in _GENERIC_SPEAKER_LABELS]
    # Change 1 (Jared, Nov 15): with no transcript cue the label is "one host" (or "a clip" for clip
    # words); that is an honest speaker label, not a missing one, so it counts toward the two attributed lines.
    named += ONE_HOST_LINE_RE.findall(ev)
    if len(named) < 2:
        return False, "source_quotes need at least two lines that name the speaker (Full Name: \"quote\")"
    if lines and RECAP_OPENING_RE.match(lines[0]) and quote_like < 1:
        return False, "source_quotes must not open with episode summary prose"

    whats_new = str(content.get("overview") or "").strip()
    if len(whats_new) < 60:
        return False, "whats_new too short or missing"

    thesis = str(content.get("investment_thesis") or "").strip()
    if len(thesis) < 40:
        return False, "investment_implication prose too short or missing"
    if "investors should" in (ev + " " + whats_new + " " + thesis).lower():
        return False, "contains Investors should"

    ft = content.get("falsification_tracks")
    if not isinstance(ft, list) or len(ft) < 2:
        return False, "falsification_tracks must be a list with at least 2 items"
    good = [str(x).strip() for x in ft if len(str(x).strip()) >= 25]
    if len(good) < 2:
        return False, "falsification_tracks items too short"
    # Red Team Fix 1 (2026-10-16, softened same day): at least 2 falsifier lines must carry a date / 'by <date>',
    # a number and a named source. The prompt still asks for all of them; the publish-guard lint is unchanged.
    try:
        from process_checks import lint_line
        compliant = [x for x in good if not lint_line(x)]
    except Exception:
        compliant = good
    if len(compliant) < MIN_COMPLIANT_FALSIFIERS:
        bad = [x for x in good if x not in compliant]
        return False, (f"falsification_tracks need at least {MIN_COMPLIANT_FALSIFIERS} lines with a date or 'by <date>', "
                       f"a number and a named source ({len(compliant)} found), e.g. fix: {(bad or good)[0][:80]!r}")
    return True, ""


GENERIC_EXTRACTION_SPEAKERS = {"one host", "a panelist", "guest", "host"}


def apply_evidence_quote_check(
    content: Dict[str, Any],
    transcript: str,
    episode_ref: str = "",
    podcast_name: str = "",
    turns=None,
    log_path=None,
    preserve_generic_labels: bool = False,
) -> List[Dict[str, Any]]:
    """Change 4 (Jared, Nov 15): drop Deep Dive episode_evidence lines whose quote is not
    verbatim in the transcript (fuzzy 0.85). Edits content in place; drops are logged to
    pipeline/state/quote_check_drops.jsonl. Never rewords a line."""
    if not content or not transcript:
        return []
    from speaker_attribution import split_evidence_line, verify_evidence_lines
    evidence = content.get("episode_evidence")
    generic_by_quote: Dict[str, str] = {}
    if preserve_generic_labels:
        lines = evidence if isinstance(evidence, list) else str(evidence or "").splitlines()
        for line in lines:
            speaker, quote = split_evidence_line(str(line))
            if speaker.lower() in GENERIC_EXTRACTION_SPEAKERS and quote:
                generic_by_quote[_norm_text(quote)] = speaker
    kept, drops = verify_evidence_lines(
        evidence,
        transcript,
        episode_ref=episode_ref,
        podcast_name=podcast_name,
        turns=turns,
        log_path=log_path,
        turn_log_path=log_path,
    )
    if generic_by_quote:
        as_list = isinstance(kept, list)
        kept_lines = kept if as_list else str(kept or "").splitlines()
        restored = []
        for line in kept_lines:
            _, quote = split_evidence_line(str(line))
            generic = generic_by_quote.get(_norm_text(quote))
            restored.append(f"{generic}: {quote}" if generic else line)
        kept = restored if as_list else "\n".join(restored)
    content["episode_evidence"] = kept
    return drops


def _safe_source_content(insight_id: int, source_type: str, episode_id: Optional[int]) -> str:
    """Transcript for the quote check; '' (check skipped) if it cannot be read."""
    if source_type != "podcast" or not episode_id:
        return ""
    try:
        return get_source_content(insight_id, source_type, episode_id) or ""
    except Exception as exc:
        print(f"    ⚠ Quote check skipped (no transcript): {exc}", flush=True)
        return ""


def _caption_turns_for_episode(episode_id: Optional[int], transcript: str, podcast_name: str):
    """Caption speaker turns (<stem>.yt.vtt next to the transcript) for a panel-show episode, else None."""
    if not episode_id or not transcript or not podcast_name:
        return None
    try:
        from speaker_attribution import is_host_panel_show
        if not is_host_panel_show(podcast_name):
            return None
        conn = get_db_connection()
        row = conn.execute("SELECT transcript_path FROM podcast_episodes WHERE id=?", (episode_id,)).fetchone()
        if not row or not row["transcript_path"]:
            return None
        tp = Path(row["transcript_path"])
        if not tp.is_absolute():
            tp = Path(__file__).parent / tp
        from caption_turns import load_turn_map_for_transcript
        return load_turn_map_for_transcript(tp, transcript, podcast_name, fetch=False)
    except Exception as exc:
        print(f"    ⚠ Caption speaker turns skipped: {exc}", flush=True)
        return None


def _quote_check_hint(drops: List[Dict[str, Any]]) -> str:
    if not drops:
        return ""
    sample = "; ".join(d["quote"][:70] for d in drops[:2])
    return (f"QUOTE CHECK: {len(drops)} evidence line(s) were not found verbatim in the transcript and were "
            f"removed ({sample}). Copy quotes exactly; keep clip voices as 'Name (clip)' or 'Name (quoted by Host)'.")


def sanitize_ticker_analysis(ticker_analysis: dict) -> dict:
    """Remove placeholder keys (TICKER1, Ticker2, etc.) so only real symbols are stored."""
    if not ticker_analysis or not isinstance(ticker_analysis, dict):
        return ticker_analysis or {}
    placeholder_pattern = re.compile(r"^TICKER\d+$", re.IGNORECASE)
    # Real tickers are typically 1-5 uppercase letters (e.g. AAPL, NVDA, SPY, BRK.A)
    valid_pattern = re.compile(r"^[A-Z]{1,5}(\.[A-Z])?$")
    return {
        k: v for k, v in ticker_analysis.items()
        if not placeholder_pattern.match(k) and valid_pattern.match(k.strip())
    }


def get_db_connection():
    """Get database connection."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def get_ai_clients() -> List[Tuple[str, Any]]:
    """Configured clients for Deep Dives. OpenAI first. Moonshot/Kimi is never called."""
    _load_dotenv_for_deepdives()
    clients: List[Tuple[str, Any]] = []
    seen: set[str] = set()

    def _add(client_type: str, client: Any) -> None:
        if client_type not in seen:
            clients.append((client_type, client))
            seen.add(client_type)

    if not OPENAI_AVAILABLE:
        print("  openai package not installed (pip install openai)", flush=True)
        return clients

    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if openai_key:
        try:
            client = OpenAI(api_key=openai_key)
            print("  Using OpenAI API", flush=True)
            _add("openai", client)
        except Exception as e:
            print(f"  OpenAI init failed: {e}", flush=True)

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gemini_key and GEMINI_AVAILABLE:
        try:
            from analyze_transcript import resolve_llm_model
            gemini_model = resolve_llm_model("gemini")
            if "flash" in gemini_model.lower():
                print(f"  Skipping Gemini {gemini_model} (Flash is not used for deep dives).", flush=True)
            else:
                genai.configure(api_key=gemini_key)
                print("  Using Gemini API", flush=True)
                _add("gemini", None)
        except Exception as e:
            print(f"  Gemini init failed: {e}", flush=True)

    print("  Moonshot/Kimi skipped (suspended; not called).", flush=True)
    if not clients:
        print("  No AI client: set OPENAI_API_KEY.", flush=True)
    return clients


def get_ai_client():
    """Single client for backward compatibility."""
    clients = get_ai_clients()
    return clients[0] if clients else None


def get_source_content(insight_id: int, source_type: str, episode_id: int = None) -> str:
    """Get the source content for an insight."""
    conn = get_db_connection()
    
    if source_type == 'podcast' and episode_id:
        # Get transcript content
        c = conn.execute(
            "SELECT transcript_path FROM podcast_episodes WHERE id=?",
            (episode_id,)
        )
        row = c.fetchone()
        if row and row['transcript_path']:
            transcript_path = Path(row['transcript_path'])
            # Resolve relative paths against pipeline dir (e.g. "transcripts/foo.txt")
            if not transcript_path.is_absolute():
                transcript_path = Path(__file__).parent / transcript_path
            if transcript_path.exists():
                return _load_podcast_source_text(transcript_path)
    
    elif source_type == 'newsletter':
        # Get from inbox JSON - match by title (which corresponds to email subject)
        c = conn.execute(
            "SELECT title FROM latest_insights WHERE id=?",
            (insight_id,)
        )
        row = c.fetchone()
        if row:
            # Find matching inbox file
            title = row['title']
            for json_file in INBOX_DIR.glob("*.json"):
                try:
                    with open(json_file) as f:
                        data = json.load(f)
                    # Match by subject field in the JSON
                    json_subject = data.get('subject', '')
                    if json_subject == title or title in json_subject or json_subject in title:
                        return data.get('content', data.get('content_preview', ''))
                except Exception:
                    pass
    
    # Fallback: use summary from insight
    c = conn.execute(
        "SELECT summary, key_takeaway FROM latest_insights WHERE id=?",
        (insight_id,)
    )
    row = c.fetchone()
    conn.close()
    
    if row:
        return f"{row['summary']}\n\nKey Takeaway: {row['key_takeaway']}"
    
    return ""


def _call_json_model(clients: List[Tuple[str, Any]], prompt: str) -> Tuple[Optional[dict], Optional[str], Optional[dict]]:
    """Try each configured provider; return (parsed_json, last_error_detail, usage_info).
    
    usage_info dict has keys: model, input_tokens, output_tokens, cost_usd
    """
    from analyze_transcript import resolve_llm_model
    last_error = ""
    content_filter_hit = False
    from transcript_window import openai_chat_kwargs
    for client_type, client in clients:
        try:
            if client_type == "moonshot":
                print("    Skipping Moonshot/Kimi (not called).", flush=True)
                continue

            if client_type == "openai":
                model = resolve_llm_model("openai")
                print(f"    OpenAI model: {model}", flush=True)
                resp = client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                    **openai_chat_kwargs(model, 6000),
                )
                raw = resp.choices[0].message.content
                if not raw or not str(raw).strip():
                    raise ValueError(f"OpenAI returned empty content (model={model})")
                
                # Extract usage info
                usage = resp.usage
                input_tokens = usage.prompt_tokens if usage else 0
                output_tokens = usage.completion_tokens if usage else 0
                # gpt-5.5 standard tier (legacy path stays on standard); table in openai_flex.PRICES
                from openai_flex import price as _price
                cost_usd = _price("gpt-5.5", input_tokens, output_tokens)
                usage_info = {
                    "model": model,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cost_usd": cost_usd,
                }
                print(f"    Deep dive tokens: {input_tokens:,} in / {output_tokens:,} out, cost=${cost_usd:.4f}", flush=True)
                return json.loads(raw), None, usage_info

            if client_type == "gemini":
                import google.generativeai as genai

                model = genai.GenerativeModel(resolve_llm_model("gemini"))
                resp = model.generate_content(prompt)
                # Gemini doesn't provide detailed usage in the same way
                return json.loads(resp.text), None, {"model": str(model), "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
        except Exception as e:
            last_error = str(e)
            if _is_content_filter_error(e):
                content_filter_hit = True
                print(f"    ⚠ {client_type} content filter — trying next provider", flush=True)
            else:
                print(f"    ✗ {client_type} failed: {e}", flush=True)
            continue
    if content_filter_hit:
        return None, "content_filter: blocked by provider safety filter", None
    return None, last_error or "all providers failed", None


def _extract_host_from_source_name(source_name: str) -> Optional[str]:
    """Extract host name from source_name like 'Monetary Matters with Jack Farley'."""
    if not source_name:
        return None
    # Match "with FirstName LastName" patterns, allowing apostrophes in names
    m = re.search(r"\bwith\s+([A-Z][a-zA-Z']+(?:\s+[A-Z][a-zA-Z']+)+)", source_name)
    if m:
        return m.group(1)
    return None


def _extract_speakers_from_notable_quotes(notable_quotes_json: str) -> List[str]:
    """Extract unique speaker names from notable_quotes JSON array."""
    if not notable_quotes_json:
        return []
    try:
        quotes = json.loads(notable_quotes_json)
        if isinstance(quotes, list):
            speakers = set()
            for q in quotes:
                if isinstance(q, dict) and q.get("speaker"):
                    speakers.add(q["speaker"])
            return sorted(speakers)
    except (json.JSONDecodeError, TypeError):
        pass
    return []


from speaker_attribution import OUR_VOICE_WORDING_RULES

LEGACY_DEEPDIVE_HARD_RULES = (
    "Hard rules:\n"
    "- Do NOT use these phrases anywhere: unresolved tension, competitive dynamic, allocator-relevant, "
    "core logic is that, vindicated, invalidated, investors should monitor, key differentiator, "
    "observable development, policy tradeoff.\n"
    "- source_quotes MUST cite the SOURCE MATERIAL; do not invent quotes.\n"
    "- whats_new + investment_implication.prose must NOT read like a light edit of the Insight card.\n"
    "- ticker keys: REAL symbols only (never TICKER1, placeholders).\n"
    "- English only.\n"
    f"{OUR_VOICE_WORDING_RULES}"
)

EXTRACTION_DEEPDIVE_PROMPT = """
You are producing a Deep Dive analysis from structured extraction data.

You have:
1. The extraction JSON from the podcast (companies, claims, quotes, falsification tracks)
2. The insight card summary and key takeaway

Your job is to produce a rich Deep Dive with:
- episode_evidence: 3-5 verbatim quotes from the extraction, each starting with "Speaker Name: "
- overview: What's new and non-obvious? NOT a summary of the insight card.
- investment_thesis: Distinct from overview - practical implications for investors
- ticker_analysis: For each mentioned ticker, provide rationale, positioning, risk
- falsification_tracks: 3-5 specific conditions that would prove the thesis wrong; each with a date or "by <date>", a number, and a named source

CRITICAL RULES:
1. Quotes in episode_evidence MUST be VERBATIM from the extraction's high_value_quotes or companies_and_assets[].key_quotes. Do NOT invent quotes.
2. Each quote line MUST start with "Speaker Name: " and use the speaker label EXACTLY as it appears on that quote in the extraction (keep "(clip)" / "(quoted by ...)"). KNOWN SPEAKERS is identity context only: it does not authorize you to replace a generic extraction label with a person's name. Labels such as "one host", "a panelist", "guest", and "host" must remain generic unless the extraction quote itself has already been relabeled. Never move a quote to a different speaker, and never credit a clip or read-aloud quote to the host who played or read it. Skip blank speaker labels.
3. overview MUST NOT paraphrase the insight card summary - add new substance.
4. Investment thesis MUST be actionable - what should investors watch or do?
5. falsification_tracks MUST be testable - EVERY line needs (i) a date or "by <date>", (ii) a numeric threshold, and (iii) the named source that grades it (e.g. "10-Q", "8-K", "EIA", "FERC docket"). Example: "Revenue under $318M in the Q3 2026 10-Q, due by Nov 9, 2026."
6. NEVER use the phrase "Investors should" anywhere in the output. Say what is worth watching, not what investors "should" do.
7. __OUR_VOICE_WORDING_RULES__

Return ONLY this JSON:
{
  "episode_evidence": ["Speaker Name: Verbatim quote 1", "Speaker Name: Verbatim quote 2", ...],
  "overview": "What's non-obvious about this episode...",
  "investment_thesis": "What investors should do or watch...",
  "ticker_analysis": {
    "TICK": {
      "rationale": "Why this ticker matters based on extraction",
      "positioning": "Buy/Sell/Watch guidance",
      "risk": "Key risk to the thesis"
    }
  },
  "falsification_tracks": ["Track 1 with date/condition", "Track 2", ...],
  "contrarian_signals": ["Contrarian signal 1", ...],
  "catalysts": ["Catalyst 1 with timing", ...]
}
"""


EXTRACTION_DEEPDIVE_PROMPT = EXTRACTION_DEEPDIVE_PROMPT.replace("__OUR_VOICE_WORDING_RULES__", OUR_VOICE_WORDING_RULES)


def _sidecar_title_and_notes(episode_id: Optional[int], fallback_title: str = "") -> tuple:
    """Load episode title and show notes from the DB row and transcript sidecar."""
    title = (fallback_title or "").strip()
    notes = ""
    if not episode_id:
        return title, notes
    try:
        conn = get_db_connection()
        row = conn.execute(
            "SELECT episode_title, transcript_path FROM podcast_episodes WHERE id=?",
            (episode_id,),
        ).fetchone()
        conn.close()
    except Exception:
        return title, notes
    if not row:
        return title, notes
    if not title:
        title = (row["episode_title"] or "").strip()
    raw_path = row["transcript_path"] if "transcript_path" in row.keys() else None
    if not raw_path:
        return title, notes
    try:
        tp = Path(raw_path)
        if not tp.is_absolute():
            tp = Path(__file__).parent / tp
        meta = tp.parent / f"{tp.stem}.meta.json"
        if meta.is_file():
            data = json.loads(meta.read_text(encoding="utf-8"))
            notes = (data.get("show_notes") or data.get("description") or "").strip()
            if not title:
                title = (data.get("episode_title") or "").strip()
    except Exception:
        pass
    return title, notes


def _build_extraction_deepdive_prompt(
    extraction_json: str,
    insight_summary: str,
    key_takeaway: str,
    *,
    host_name: Optional[str] = None,
    guest_names: Optional[List[str]] = None,
    retry_hint: str = "",
    episode_title: str = "",
    show_notes: str = "",
) -> str:
    from speaker_attribution import name_context_block

    speaker_block = ""
    if host_name or guest_names:
        speakers = []
        if host_name:
            speakers.append(f"Host: {host_name}")
        if guest_names:
            speakers.append(f"Guests: {', '.join(guest_names)}")
        speaker_block = f"\n\nKNOWN SPEAKERS:\n{chr(10).join(speakers)}\n"

    name_block = "\n" + name_context_block(episode_title, show_notes, for_deepdive=True)

    retry_block = ""
    if retry_hint.strip():
        retry_block = f"\n\nVALIDATION RETRY — fix the following:\n{retry_hint}\n"

    return f"""{EXTRACTION_DEEPDIVE_PROMPT}
{speaker_block}{name_block}
Insight Summary (do NOT just paraphrase this):
{insight_summary}

Key Takeaway:
{key_takeaway}

Extraction JSON:
{extraction_json}
{retry_block}"""


def _validate_quotes_from_extraction(episode_evidence: List[str], extraction: Dict) -> Tuple[bool, str]:
    """Validate quote text and its exact extraction speaker label."""
    quote_speakers: List[Tuple[str, str]] = []
    
    for q in extraction.get("high_value_quotes", []):
        if isinstance(q, dict) and q.get("quote"):
            quote_speakers.append(
                (q["quote"].strip().lower(), str(q.get("speaker") or "").strip())
            )
    
    for ca in extraction.get("companies_and_assets", []):
        if isinstance(ca, dict):
            for kq in ca.get("key_quotes", []):
                if isinstance(kq, dict) and kq.get("quote"):
                    quote_speakers.append(
                        (kq["quote"].strip().lower(), str(kq.get("speaker") or "").strip())
                    )
    
    for ev in episode_evidence:
        speaker_part, quote_part = ev.split(":", 1) if ":" in ev else ("", ev)
        speaker_part = speaker_part.strip()
        quote_part = quote_part.strip().strip('"“”')
        quote_lower = quote_part.lower()
        
        matched_speakers = []
        for stored_quote, stored_speaker in quote_speakers:
            if quote_lower in stored_quote or stored_quote in quote_lower:
                matched_speakers.append(stored_speaker)
            elif SequenceMatcher(None, quote_lower, stored_quote).ratio() > 0.85:
                matched_speakers.append(stored_speaker)
        
        if not matched_speakers:
            return False, f"Quote not found in extraction: {quote_part[:60]}..."
        if speaker_part not in matched_speakers:
            return False, (
                "Quote speaker label must match extraction exactly: "
                f"{speaker_part or '(blank)'} != {matched_speakers[0] or '(blank)'}"
            )
    
    return True, ""


def generate_deep_dive_from_extraction(
    client,
    extraction_json: str,
    insight_summary: str,
    key_takeaway: str,
    host_name: Optional[str] = None,
    guest_names: Optional[List[str]] = None,
    retry_hint: str = "",
    episode_title: str = "",
    show_notes: str = "",
) -> Tuple[Optional[dict], Optional[str], Optional[dict]]:
    """Generate deep dive from extraction JSON using gpt-5.4-mini.
    
    This is the extraction-mode deep dive generator that never sees the transcript.
    
    Returns: (content_dict, error_string, usage_info)
    """
    from transcript_window import openai_chat_kwargs
    
    try:
        extraction = json.loads(extraction_json)
    except (json.JSONDecodeError, TypeError) as e:
        return None, f"Invalid extraction JSON: {e}", None
    
    prompt = _build_extraction_deepdive_prompt(
        extraction_json,
        insight_summary,
        key_takeaway,
        host_name=host_name,
        guest_names=guest_names,
        retry_hint=retry_hint,
        episode_title=episode_title,
        show_notes=show_notes,
    )

    model = "gpt-5.4-mini"
    try:
        print(f"    Extraction-mode deep dive: {model}", flush=True)
        from openai_flex import create_chat, price as _price
        resp, tier = create_chat(
            client,
            model=model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            **openai_chat_kwargs(model, 6000),
        )
        raw = resp.choices[0].message.content
        if not raw or not str(raw).strip():
            return None, "Empty response from model", None
        
        usage = resp.usage
        input_tokens = usage.prompt_tokens if usage else 0
        output_tokens = usage.completion_tokens if usage else 0
        cost_usd = _price(model, input_tokens, output_tokens, tier)  # flex = half price
        usage_info = {
            "service_tier": tier,
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
        }
        print(f"    Extraction deep dive tokens: {input_tokens:,} in / {output_tokens:,} out, cost=${cost_usd:.4f}", flush=True)
        
        parsed = json.loads(raw)
        
        episode_evidence = parsed.get("episode_evidence", [])
        quotes_ok, quote_err = _validate_quotes_from_extraction(episode_evidence, extraction)
        if not quotes_ok:
            return None, f"quote_validation: {quote_err}", usage_info
        
        return normalize_from_ai_response(parsed), None, usage_info
        
    except Exception as e:
        return None, str(e), None


def generate_deep_dive_with_ai(
    clients: List[Tuple[str, Any]],
    title: str,
    source_content: str,
    source_type: str,
    insight_summary: str,
    key_takeaway: str,
    retry_hint: str = "",
    host_name: Optional[str] = None,
    guest_names: Optional[List[str]] = None,
) -> Tuple[Optional[dict], Optional[str], Optional[dict]]:
    """Generate deep dive content using AI (high-ROI: source evidence + falsifiers + anti-paraphrase).
    
    This is the LEGACY mode using gpt-5.5 over the transcript window.
    
    Returns: (content_dict, error_string, usage_info)
    usage_info dict has keys: model, input_tokens, output_tokens, cost_usd
    """

    from transcript_window import sample_transcript_window
    src = sample_transcript_window(source_content, SOURCE_SNIPPET_CHARS)
    print(
        f"    Deep dive transcript window: {len(src)} chars (limit {SOURCE_SNIPPET_CHARS}, raw {len(source_content or '')})",
        flush=True,
    )
    label = "Podcast / transcript" if source_type == "podcast" else "Newsletter / source body"

    retry_block = ""
    if retry_hint.strip():
        retry_block = f"\n\nVALIDATION RETRY — fix the following and keep valid JSON only:\n{retry_hint}\n"

    speaker_block = ""
    if source_type == "podcast" and (host_name or guest_names):
        speakers = []
        if host_name:
            speakers.append(f"Host: {host_name}")
        if guest_names:
            speakers.append(f"Guest(s): {', '.join(guest_names)}")
        speaker_block = f"\nSPEAKERS (use these exact names for source_quotes attribution):\n" + "\n".join(speakers) + "\n"

    prompt = f"""You are an elite investment analyst writing a "Deep Dive" that MUST add depth beyond the insight card — not a longer restatement of it.

ALREADY-PUBLISHED INSIGHT CARD (treat this as ALREADY SHOWN TO THE USER; do not paraphrase it or replay its thematic bullets):
Summary: {insight_summary or "(none)"}
Key takeaway: {key_takeaway or "(none)"}
{speaker_block}
{label.upper()}:
{src}

INSIGHT TITLE: {title}

Return ONLY valid JSON with these keys:

{{
  "source_quotes": "Exactly 2 or 3 lines. Each line MUST be: - Full Name: \"verbatim quote from the source\". Use the SPEAKERS names above when attributing quotes (e.g., 'J Mintzmyer: \"quote\"' not 'Guest: \"quote\"'). Never write Host or Guest when the name is known. Never invent a phonetic misspelling. NO opening sentence summarizing the episode.",
  "whats_new": "ONE paragraph (80–180 words): mechanisms, numbers, disagreements, or second-order effects that are NOT already on the Insight card. Plain language. If a sentence could appear on 50 unrelated podcast Deep Dives, delete it.",
  "falsification_tracks": [
    "3–5 bullets: specific, observable data, events, or market outcomes that would materially REDUCE conviction in the thesis (or flip it). EVERY bullet must carry all three: (1) a date or 'by <date>' (e.g. 'by Dec 31, 2026', 'in the Q3 2026 10-Q'), (2) a number/threshold (e.g. 'below $135', 'under 20% growth'), and (3) the named source that will grade it (e.g. 'company 10-Q', 'FERC docket', 'EIA STEO'). Example: 'Q4 2026 data-center revenue under $40B in Nvidia's 10-K, filed by Feb 28, 2027.'"
  ],
  "investment_implication": {{
    "prose": "2–4 sentences: if the thesis is directionally true, what follows for allocators — include timeframe and what would prove/disprove it. No bullet list.",
    "tickers": {{
      "NVDA": "One sentence: why this ticker is the cleanest expression of the idea (only REAL tickers explicitly relevant in the source; 0–4 tickers)."
    }},
    "watch_items": ["0–3 optional dated milestones — only if NOT already covered in falsification_tracks"]
  }}
}}

{LEGACY_DEEPDIVE_HARD_RULES}
{retry_block}"""

    raw, err, usage_info = _call_json_model(clients, prompt)
    if raw:
        return normalize_from_ai_response(raw), err, usage_info
    return None, err, usage_info


def store_deep_dive(insight_id: int, episode_id: int, content: dict, usage_info: Optional[dict] = None) -> bool:
    """Store deep dive content in database.
    
    Args:
        insight_id: ID in latest_insights
        episode_id: ID in podcast_episodes
        content: Deep dive content dict
        usage_info: Optional dict with model, input_tokens, output_tokens, cost_usd, attempt_count, generation_mode
    """
    conn = get_db_connection()

    try:
        ensure_deep_dive_schema(conn)
        raw_tickers = content.get('ticker_analysis') or {}
        ticker_analysis = sanitize_ticker_analysis(raw_tickers)
        if len(ticker_analysis) < len(raw_tickers):
            content = {**content, 'ticker_analysis': ticker_analysis}

        model_used = usage_info.get("model") if usage_info else None
        input_tokens = usage_info.get("input_tokens") if usage_info else None
        output_tokens = usage_info.get("output_tokens") if usage_info else None
        cost_usd = usage_info.get("cost_usd") if usage_info else None
        attempt_count = usage_info.get("attempt_count") if usage_info else None
        generation_mode = usage_info.get("generation_mode") if usage_info else None

        conn.execute(
            """
            INSERT INTO deep_dive_content (
                insight_id, podcast_episode_id, overview, key_takeaways_detailed,
                investment_thesis, ticker_analysis, positioning_guidance,
                risk_factors, contrarian_signals, catalysts,
                episode_evidence, falsification_tracks, schema_version, created_at,
                model_used, input_tokens, output_tokens, cost_usd, attempt_count, generation_mode
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                insight_id,
                episode_id,
                content.get("overview", ""),
                json.dumps(content.get("key_takeaways_detailed", [])),
                content.get("investment_thesis", ""),
                json.dumps(content.get("ticker_analysis", {})),
                "",
                json.dumps([]),
                json.dumps(content.get("contrarian_signals", [])),
                json.dumps(content.get("catalysts", [])),
                _episode_evidence_text(content.get("episode_evidence")),
                json.dumps(content.get("falsification_tracks", [])),
                int(content.get("schema_version") or DEEP_DIVE_SCHEMA_VERSION),
                datetime.now().isoformat(),
                model_used,
                input_tokens,
                output_tokens,
                cost_usd,
                attempt_count,
                generation_mode,
            ),
        )
        # If latest_insights.tickers_mentioned is empty, backfill it from ticker_analysis keys
        try:
            tickers = list((content.get('ticker_analysis') or {}).keys())
            if tickers:
                cur = conn.execute(
                    "SELECT tickers_mentioned FROM latest_insights WHERE id = ?",
                    (insight_id,)
                )
                row = cur.fetchone()
                current = row[0] if row else None
                if not current or current in ("", "[]"):
                    conn.execute(
                        "UPDATE latest_insights SET tickers_mentioned = ? WHERE id = ?",
                        (json.dumps(tickers), insight_id)
                    )
        except Exception as e:
            print(f"    ⚠ Could not backfill tickers_mentioned from deep dive: {e}")

        conn.commit()
        return True
    except Exception as e:
        print(f"    ✗ Database insert failed: {e}")
        return False
    finally:
        conn.close()


def clean_placeholder_tickers_in_db():
    """One-time fix: remove TICKER1/Ticker2-style keys from deep_dive_content and latest_insights."""
    conn = get_db_connection()
    updated_ddc = 0
    updated_li = 0
    try:
        cursor = conn.execute(
            "SELECT id, insight_id, ticker_analysis FROM deep_dive_content WHERE ticker_analysis != '' AND ticker_analysis IS NOT NULL"
        )
        for row in cursor:
            try:
                data = json.loads(row['ticker_analysis'])
            except (json.JSONDecodeError, TypeError):
                continue
            cleaned = sanitize_ticker_analysis(data)
            if len(cleaned) != len(data):
                conn.execute(
                    "UPDATE deep_dive_content SET ticker_analysis = ? WHERE id = ?",
                    (json.dumps(cleaned), row['id'])
                )
                updated_ddc += 1
                # Update latest_insights.tickers_mentioned for this insight if it had placeholders
                cur = conn.execute(
                    "SELECT tickers_mentioned FROM latest_insights WHERE id = ?",
                    (row['insight_id'],)
                )
                li_row = cur.fetchone()
                if li_row and li_row['tickers_mentioned']:
                    try:
                        mentioned = json.loads(li_row['tickers_mentioned'])
                        if mentioned and any(re.match(r"^TICKER\d+$", str(t), re.IGNORECASE) for t in mentioned):
                            new_mentioned = [t for t in mentioned if not re.match(r"^TICKER\d+$", str(t), re.IGNORECASE)]
                            conn.execute(
                                "UPDATE latest_insights SET tickers_mentioned = ? WHERE id = ?",
                                (json.dumps(new_mentioned), row['insight_id'])
                            )
                            updated_li += 1
                    except (json.JSONDecodeError, TypeError):
                        pass
        conn.commit()
        print(f"Cleaned placeholder tickers: {updated_ddc} deep_dive_content rows, {updated_li} latest_insights rows.", flush=True)
    finally:
        conn.close()
    return updated_ddc + updated_li


def run_extraction_deep_dive_attempts(
    client,
    extraction_json: str,
    insight_summary: str,
    key_takeaway: str,
    host_name: Optional[str] = None,
    guest_names: Optional[List[str]] = None,
    transcript: str = "",
    episode_ref: str = "",
    podcast_name: str = "",
    turns=None,
    check_log_path=None,
    preserve_generic_labels: bool = False,
    episode_title: str = "",
    show_notes: str = "",
) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[dict]]:
    """Generate deep dive from extraction with retries for structural checks.
    
    Uses gpt-5.4-mini over extraction JSON only (never sees transcript).
    
    Returns: (content_dict, error_string, usage_info)
    """
    retry_hint = ""
    last_error = ""
    total_input_tokens = 0
    total_output_tokens = 0
    total_cost = 0.0
    model_used = None
    
    for attempt in range(1, MAX_GENERATION_ATTEMPTS + 1):
        content, err, usage_info = generate_deep_dive_from_extraction(
            client,
            extraction_json,
            insight_summary,
            key_takeaway,
            host_name=host_name,
            guest_names=guest_names,
            retry_hint=retry_hint,
            episode_title=episode_title,
            show_notes=show_notes,
        )
        
        if usage_info:
            total_input_tokens += usage_info.get("input_tokens", 0)
            total_output_tokens += usage_info.get("output_tokens", 0)
            total_cost += usage_info.get("cost_usd", 0.0)
            model_used = usage_info.get("model")
        
        if err:
            last_error = err
        if not content:
            if err and "quote_validation" in err:
                retry_hint = f"QUOTE VALIDATION FAILED: {err}. Use ONLY verbatim quotes from the extraction."
                print(f"    ⚠ Attempt {attempt}: {err[:100]}", flush=True)
                if attempt >= MAX_GENERATION_ATTEMPTS:
                    final_usage = {"model": model_used, "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "cost_usd": total_cost, "attempt_count": attempt}
                    return None, err, final_usage
                continue
            final_usage = {"model": model_used, "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "cost_usd": total_cost, "attempt_count": attempt}
            return None, err, final_usage
        
        qc_drops = apply_evidence_quote_check(
            content,
            transcript,
            episode_ref,
            podcast_name,
            turns=turns,
            log_path=check_log_path,
            preserve_generic_labels=preserve_generic_labels,
        )
        from summary_number_check import apply_number_check
        apply_number_check(
            content,
            transcript,
            episode_ref=episode_ref,
            kind="deep_dive",
            log_path=check_log_path,
        )
        evidence = _episode_evidence_text(content.get("episode_evidence"))
        whats_new = str(content.get("overview") or "")
        thesis = str(content.get("investment_thesis") or "")
        
        ok_struct, struct_reason = deep_dive_structural_ok(content)
        
        validation_errors: List[str] = []
        if not ok_struct:
            validation_errors.append(f"Structural check failed: {struct_reason}.")
            if qc_drops:
                validation_errors.append(_quote_check_hint(qc_drops))
        
        overlap = insight_body_overlap_ratio(insight_summary, key_takeaway, content)
        if overlap > INSIGHT_OVERLAP_REJECT:
            validation_errors.append(f"Overlap with card too high ({overlap:.2f}).")
        
        if validation_errors:
            retry_hint = " ".join(validation_errors)
            print(f"    ⚠ Attempt {attempt}: {'; '.join(validation_errors[:2])}", flush=True)
            if attempt >= MAX_GENERATION_ATTEMPTS:
                final_usage = {"model": model_used, "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "cost_usd": total_cost, "attempt_count": attempt}
                return None, validation_errors[0], final_usage
            continue
        
        if attempt > 1:
            print(f"    ✓ Passed validation on attempt {attempt}", flush=True)
        
        final_usage = {"model": model_used, "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "cost_usd": total_cost, "attempt_count": attempt}
        return content, None, final_usage
    
    final_usage = {"model": model_used, "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "cost_usd": total_cost, "attempt_count": MAX_GENERATION_ATTEMPTS}
    return None, last_error or "generation failed after retries", final_usage


def run_deep_dive_generation_attempts(
    clients: List[Tuple[str, Any]],
    insight_id: int,
    title: str,
    source_type: str,
    episode_id: int,
    insight_summary: str,
    key_takeaway: str,
    host_name: Optional[str] = None,
    guest_names: Optional[List[str]] = None,
    max_attempts: int = MAX_GENERATION_ATTEMPTS,
    podcast_name: str = "",
    check_log_path=None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[dict]]:
    """Generate with retries when overlap or structural checks fail (LEGACY mode).
    
    Returns: (content_dict, error_string, usage_info)
    usage_info includes total tokens/cost across all attempts and attempt_count.
    """
    source_content = get_source_content(insight_id, source_type, episode_id)
    if not source_content:
        return None, "missing source content", None

    retry_hint = ""
    last_error = ""
    total_input_tokens = 0
    total_output_tokens = 0
    total_cost = 0.0
    model_used = None
    
    for attempt in range(1, max_attempts + 1):
        content, err, usage_info = generate_deep_dive_with_ai(
            clients,
            title,
            source_content,
            source_type,
            insight_summary,
            key_takeaway,
            retry_hint=retry_hint,
            host_name=host_name,
            guest_names=guest_names,
        )
        if not content and is_billing_or_rate_error(err):
            print(f"    ✗ Billing/quota/auth/rate error; not retrying: {str(err)[:100]}", flush=True)
            return None, err, usage_info
        
        # Accumulate usage across attempts
        if usage_info:
            total_input_tokens += usage_info.get("input_tokens", 0)
            total_output_tokens += usage_info.get("output_tokens", 0)
            total_cost += usage_info.get("cost_usd", 0.0)
            model_used = usage_info.get("model")
        
        if err:
            last_error = err
        if not content:
            if err and _is_content_filter_error(Exception(err)):
                return None, err, {"model": model_used, "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "cost_usd": total_cost, "attempt_count": attempt}
            continue

        qc_drops = apply_evidence_quote_check(
            content, source_content if source_type == "podcast" else "", f"insight {insight_id}",
            podcast_name if source_type == "podcast" else "",
            log_path=check_log_path,
        )
        from summary_number_check import apply_number_check
        apply_number_check(
            content,
            source_content if source_type == "podcast" else "",
            episode_ref=f"insight {insight_id}",
            kind="deep_dive",
            log_path=check_log_path,
        )
        evidence = _episode_evidence_text(content.get("episode_evidence"))
        whats_new = str(content.get("overview") or "")
        thesis = str(content.get("investment_thesis") or "")

        overlap = insight_body_overlap_ratio(insight_summary, key_takeaway, content)
        wn_sim = overview_vs_card_overlap(insight_summary, key_takeaway, whats_new)
        ev_sim = evidence_vs_card_overlap(insight_summary, key_takeaway, evidence)
        impl_sim = section_overlap(whats_new, thesis)
        canned = count_canned_phrases("\n".join([whats_new, thesis, evidence]))
        ok_struct, struct_reason = deep_dive_structural_ok(content)

        validation_errors: List[str] = []
        if overlap > INSIGHT_OVERLAP_REJECT:
            validation_errors.append(
                f"Aggregate Deep Dive prose is too similar to the insight card (overlap {overlap:.2f})."
            )
        if wn_sim > WHATS_NEW_CARD_OVERLAP_REJECT:
            validation_errors.append(
                f"whats_new is too similar to the insight card (overlap {wn_sim:.2f})."
            )
        if ev_sim > EVIDENCE_CARD_OVERLAP_REJECT:
            validation_errors.append(
                f"source_quotes recap the insight card (overlap {ev_sim:.2f}). Start with quotes, not summary."
            )
        if impl_sim > IMPL_VS_WHATS_NEW_OVERLAP_REJECT:
            validation_errors.append(
                f"investment_implication repeats whats_new (overlap {impl_sim:.2f})."
            )
        if canned > MAX_CANNED_PHRASES:
            validation_errors.append(
                f"Too many template phrases ({canned}); rewrite in plain language."
            )
        if not ok_struct:
            validation_errors.append(f"Structural check failed: {struct_reason}.")
            if qc_drops:
                validation_errors.append(_quote_check_hint(qc_drops))

        if validation_errors:
            retry_hint = " ".join(validation_errors) + (
                " Rewrite whats_new with fresh mechanisms/numbers not on the Insight card. "
                "Rewrite source_quotes as quote-first bullets with no episode intro. "
                "Keep investment_implication distinct and concise."
            )
            print(
                f"    ⚠ Attempt {attempt}: "
                + "; ".join(validation_errors[:3]),
                flush=True,
            )
            if attempt >= max_attempts:
                print(
                    f"    ✗ Giving up after {max_attempts} attempts (validation failed)",
                    flush=True,
                )
                final_usage = {"model": model_used, "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "cost_usd": total_cost, "attempt_count": attempt}
                return None, validation_errors[0], final_usage
            continue

        if attempt > 1:
            print(
                f"    ✓ Passed validation on attempt {attempt} "
                f"(card overlap {overlap:.2f}, evidence {ev_sim:.2f}, canned {canned})",
                flush=True,
            )
        final_usage = {"model": model_used, "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "cost_usd": total_cost, "attempt_count": attempt}
        return content, None, final_usage

    final_usage = {"model": model_used, "input_tokens": total_input_tokens, "output_tokens": total_output_tokens, "cost_usd": total_cost, "attempt_count": max_attempts}
    return None, last_error or "generation failed after retries", final_usage


def _deep_dive_check_results(
    content: Dict[str, Any], insight_summary: str, key_takeaway: str
) -> Dict[str, Any]:
    structural_ok, structural_reason = deep_dive_structural_ok(content)
    evidence = _episode_evidence_text(content.get("episode_evidence"))
    overview = str(content.get("overview") or "")
    thesis = str(content.get("investment_thesis") or "")
    return {
        "structural": {"ok": structural_ok, "reason": structural_reason},
        "overlap": {
            "aggregate_vs_card": insight_body_overlap_ratio(insight_summary, key_takeaway, content),
            "overview_vs_card": overview_vs_card_overlap(insight_summary, key_takeaway, overview),
            "evidence_vs_card": evidence_vs_card_overlap(insight_summary, key_takeaway, evidence),
            "implication_vs_overview": section_overlap(overview, thesis),
        },
        "canned_phrase_count": count_canned_phrases("\n".join([evidence, overview, thesis])),
    }


def _render_deep_dive_markdown(title: str, content: Dict[str, Any]) -> str:
    tickers = content.get("ticker_analysis") or {}
    ticker_lines = "\n".join(
        f"- `{symbol}`: {details if isinstance(details, str) else details.get('rationale', '')}"
        for symbol, details in tickers.items()
    ) or "- None"
    falsifiers = "\n".join(
        f"- {item}" for item in (content.get("falsification_tracks") or [])
    ) or "- None"
    return (
        f"# {title}\n\n"
        f"## Source quotes\n\n{_episode_evidence_text(content.get('episode_evidence'))}\n\n"
        f"## What's new\n\n{content.get('overview', '')}\n\n"
        f"## Investment implication\n\n{content.get('investment_thesis', '')}\n\n"
        f"## Tickers\n\n{ticker_lines}\n\n"
        f"## Falsification tracks\n\n{falsifiers}\n"
    )


def write_deep_dive_draft(
    draft_out: Path,
    *,
    insight_id: int,
    episode_id: Optional[int],
    title: str,
    content: Dict[str, Any],
    usage_info: Optional[Dict[str, Any]],
    insight_summary: str,
    key_takeaway: str,
) -> None:
    draft_out.mkdir(parents=True, exist_ok=True)
    checks = _deep_dive_check_results(content, insight_summary, key_takeaway)
    payload = {
        "insight_id": insight_id,
        "podcast_episode_id": episode_id,
        "title": title,
        "content": content,
        "usage": usage_info or {},
        "checks": checks,
    }
    (draft_out / f"{insight_id}.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (draft_out / f"{insight_id}.checks.json").write_text(
        json.dumps(checks, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (draft_out / f"{insight_id}.md").write_text(
        _render_deep_dive_markdown(title, content), encoding="utf-8"
    )


def generate_missing_deepdives(
    insight_ids: list = None,
    force_skipped: bool = False,
    draft_out: Optional[Path] = None,
) -> Tuple[int, int, int]:
    """Generate deep dives for insights that don't have them.

    Returns (generated_count, attempted_count, quarantined_count).
    attempted_count excludes insights already blocked from retry and permanent skips
    (deepdive_permanent_skips.json) unless force_skipped=True.
    """

    # Force unbuffered output for real-time logging
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    conn = get_db_connection()
    draft_out = Path(draft_out) if draft_out else None
    if draft_out is None:
        ensure_deep_dive_failures_table(conn)

    blocked_clause = "" if draft_out else """
        AND NOT EXISTS (
            SELECT 1 FROM deep_dive_generation_failures dgf
            WHERE dgf.insight_id = li.id AND dgf.status = 'blocked'
        )
    """

    if insight_ids:
        # Specific insights requested (manual retry — include blocked)
        placeholders = ",".join("?" * len(insight_ids))
        missing_clause = "" if draft_out else "AND ddc.id IS NULL"
        cursor = conn.execute(
            f"""
            SELECT li.id, li.title, li.source_type, li.podcast_episode_id,
                   li.summary, li.key_takeaway, li.source_date,
                   li.notable_quotes, li.source_name
            FROM latest_insights li
            LEFT JOIN deep_dive_content ddc ON li.id = ddc.insight_id
            WHERE li.id IN ({placeholders}) {missing_clause}
        """,
            insight_ids,
        )
    else:
        cursor = conn.execute(
            f"""
            SELECT li.id, li.title, li.source_type, li.podcast_episode_id,
                   li.summary, li.key_takeaway, li.source_date,
                   li.notable_quotes, li.source_name
            FROM latest_insights li
            LEFT JOIN deep_dive_content ddc ON li.id = ddc.insight_id
            WHERE ddc.id IS NULL
            {blocked_clause}
        """
        )

    insights = cursor.fetchall()
    if not force_skipped:
        try:
            perm_skips = load_permanent_skips()
        except Exception as exc:  # a bad config must not break the nightly run; blocked rows stay excluded
            print(f"  ⚠ Could not read deepdive_permanent_skips.json ({exc}); no permanent skips applied", flush=True)
            perm_skips = {}
        skipped_rows = [r for r in insights if r["id"] in perm_skips]
        for r in skipped_rows:
            print(f"  ⏭ Permanent skip: insight {r['id']} ({perm_skips[r['id']].get('reason', 'no reason')}); "
                  "use --force to retry anyway", flush=True)
        insights = [r for r in insights if r["id"] not in perm_skips]

    if not insights:
        conn.close()
        print("No insights need Deep Dives!", flush=True)
        return 0, 0, 0

    need = len(insights)
    print(f"Generating Deep Dives for {need} insights...\n", flush=True)

    clients = get_ai_clients()
    if not clients:
        conn.close()
        return 0, need, 0

    generated = 0
    quarantined = 0
    speaker_overrides = load_deepdive_speaker_overrides()
    check_log_path = os.devnull if draft_out else None

    for row in insights:
        insight_id = row['id']
        title = row['title']
        source_type = row['source_type']
        episode_id = row['podcast_episode_id']
        insight_summary = row["summary"] or ""
        key_takeaway = row["key_takeaway"] or ""
        source_date = row["source_date"] or ""
        notable_quotes = row["notable_quotes"] or ""
        source_name = row["source_name"] or ""

        # Extract speaker names for podcasts
        host_name = _extract_host_from_source_name(source_name) if source_type == "podcast" else None
        guest_names = _extract_speakers_from_notable_quotes(notable_quotes) if source_type == "podcast" else None
        has_speaker_override = False
        if source_type == "podcast":
            from speaker_attribution import show_roster
            _roster = show_roster(source_name)
            if _roster:  # panel show: fixed host roster; quote speakers are not guests
                host_name = ", ".join(_roster)
                guest_names = None
            override = speaker_overrides.get(str(insight_id))
            if override:
                has_speaker_override = True
                host_name = override["host"]
                guest_names = list(override["guests"])

        print(f"[{insight_id}] {title[:60]}", flush=True)
        if host_name or guest_names:
            speakers_info = []
            if host_name:
                speakers_info.append(f"Host: {host_name}")
            if guest_names:
                speakers_info.append(f"Guest(s): {', '.join(guest_names)}")
            print(f"    Speakers: {'; '.join(speakers_info)}", flush=True)

        from two_pass_analyzer import get_deepdive_mode
        deepdive_mode = get_deepdive_mode()
        generation_mode = deepdive_mode
        high_profile_reason = None
        
        if deepdive_mode == "extraction" and source_type == "podcast" and episode_id:
            high_profile_config = load_high_profile_config()
            high_profile_reason = check_high_profile_match(
                episode_id, insight_id, source_name, title, high_profile_config
            )
            if high_profile_reason:
                print(f"    ⚡ High-profile override: {high_profile_reason} → using legacy", flush=True)
                deepdive_mode = "legacy"
                generation_mode = f"legacy:high_profile:{high_profile_reason}"
        
        content = None
        err_detail = None
        usage_info = None
        
        if deepdive_mode == "extraction" and source_type == "podcast" and episode_id:
            extraction_json = None
            try:
                ep_conn = get_db_connection()
                ep_row = ep_conn.execute(
                    "SELECT extraction_json FROM podcast_episodes WHERE id = ?",
                    (episode_id,)
                ).fetchone()
                ep_conn.close()
                if ep_row and ep_row["extraction_json"]:
                    extraction_json = ep_row["extraction_json"]
            except Exception as e:
                print(f"    ⚠ Could not load extraction_json: {e}", flush=True)
            
            if extraction_json:
                extraction_json, host_name, guest_names = apply_deepdive_speaker_override(
                    insight_id,
                    extraction_json,
                    host_name,
                    guest_names,
                    overrides=speaker_overrides,
                )
                print(f"    Mode: extraction (gpt-5.4-mini)", flush=True)
                generation_mode = "extraction"
                openai_client = None
                for client_type, client in clients:
                    if client_type == "openai":
                        openai_client = client
                        break
                
                if openai_client:
                    _tx = _safe_source_content(insight_id, source_type, episode_id)
                    _ep_title, _ep_notes = _sidecar_title_and_notes(
                        episode_id, fallback_title=title
                    )
                    content, err_detail, usage_info = run_extraction_deep_dive_attempts(
                        openai_client,
                        extraction_json,
                        insight_summary,
                        key_takeaway,
                        host_name=host_name,
                        guest_names=guest_names,
                        transcript=_tx,
                        episode_ref=f"insight {insight_id}",
                        podcast_name=source_name or "",
                        turns=_caption_turns_for_episode(episode_id, _tx, source_name or ""),
                        check_log_path=check_log_path,
                        preserve_generic_labels=has_speaker_override,
                        episode_title=_ep_title,
                        show_notes=_ep_notes,
                    )
                else:
                    err_detail = "No OpenAI client available for extraction mode"
            else:
                print(f"    ⚠ No extraction_json, falling back to legacy mode", flush=True)
                deepdive_mode = "legacy"
                generation_mode = "legacy:no_extraction"
        
        if deepdive_mode == "legacy" or (content is None and not err_detail):
            if not generation_mode.startswith("legacy"):
                generation_mode = "legacy"
            print(f"    Mode: legacy (gpt-5.5)", flush=True)
            content, err_detail, usage_info = run_deep_dive_generation_attempts(
                clients,
                insight_id,
                title,
                source_type,
                episode_id,
                insight_summary,
                key_takeaway,
                host_name=host_name,
                guest_names=guest_names,
                podcast_name=source_name or "",
                check_log_path=check_log_path,
            )
        elif content is None and err_detail and generation_mode == "extraction":
            # Cost fix 2026-10-16: no blind gpt-5.5 fallback. Billing/quota/auth/rate errors fail fast; a
            # validation failure may use ONE gpt-5.5 attempt per episode per day, high-profile episodes only.
            hp = high_profile_reason
            if hp is None and source_type == "podcast" and episode_id:
                try:
                    hp = check_high_profile_match(episode_id, insight_id, source_name, title, load_high_profile_config())
                except Exception:
                    hp = None
            if draft_out:
                print("    ⏭ no gpt-5.5 fallback (draft mode)", flush=True)
            else:
                allowed, why = legacy_fallback_decision(conn, episode_id, err_detail, hp)
                if allowed:
                    generation_mode = extraction_failed_generation_mode(err_detail)
                    print(f"    ⚠ Extraction failed ({err_detail[:60]}); one gpt-5.5 attempt ({why})", flush=True)
                    record_legacy_fallback(conn, episode_id, insight_id, why)
                    content, err_detail, usage_info = run_deep_dive_generation_attempts(
                        clients,
                        insight_id,
                        title,
                        source_type,
                        episode_id,
                        insight_summary,
                        key_takeaway,
                        host_name=host_name,
                        guest_names=guest_names,
                        max_attempts=1,
                        podcast_name=source_name or "",
                        check_log_path=check_log_path,
                    )
                else:
                    print(f"    ⏭ Extraction failed ({err_detail[:60]}); no gpt-5.5 fallback ({why}). "
                          f"Next run retries on mini.", flush=True)

        if not content:
            reason = "content_filter" if err_detail and _is_content_filter_error(Exception(err_detail)) else "generation_failed"
            billing = is_billing_or_rate_error(err_detail)
            if billing:
                reason = "billing_or_rate_error"
            status = "draft_failed"
            if not draft_out:
                status = record_deep_dive_failure(
                    conn,
                    insight_id,
                    title,
                    source_type,
                    episode_id,
                    reason,
                    err_detail or "unknown error",
                    block_now=(reason == "content_filter"),
                    count_retry=not billing,
                )
            print(f"  ✗ Generation failed or rejected ({status})", flush=True)
            if status == "blocked":
                quarantined += 1
            continue

        if "catalysts" in content and content["catalysts"]:
            content["catalysts"] = filter_stale_catalysts(content["catalysts"], source_date)

        if usage_info is None:
            usage_info = {}
        usage_info["generation_mode"] = generation_mode

        if draft_out:
            write_deep_dive_draft(
                draft_out,
                insight_id=insight_id,
                episode_id=episode_id,
                title=title,
                content=content,
                usage_info=usage_info,
                insight_summary=insight_summary,
                key_takeaway=key_takeaway,
            )
            print(f"  ✓ Deep Dive draft written to {draft_out}", flush=True)
            generated += 1
        elif store_deep_dive(insight_id, episode_id, content, usage_info=usage_info):
            mark_deep_dive_failure_resolved(conn, insight_id)
            print(f"  ✓ Deep Dive stored", flush=True)
            generated += 1
        else:
            record_deep_dive_failure(
                conn,
                insight_id,
                title,
                source_type,
                episode_id,
                "storage_failed",
                "store_deep_dive returned false",
            )
            print(f"  ✗ Storage failed", flush=True)

    conn.close()
    print(f"\n✓ Generated {generated}/{need} Deep Dives", flush=True)
    if quarantined:
        print(f"  ⏭ Quarantined {quarantined} insight(s) — site publish will continue without them on main", flush=True)
    return generated, need, quarantined


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Generate Deep Dive content for insights')
    parser.add_argument('--insight-ids', type=str, help='Comma-separated insight IDs (only those missing Deep Dives)')
    parser.add_argument(
        '--force-ids',
        type=str,
        help='Comma-separated insight IDs: delete existing Deep Dive row(s) then regenerate',
    )
    parser.add_argument('--episode-id', type=int, help='Generate deep dive for a specific episode ID')
    parser.add_argument('--force-legacy', action='store_true', help='Force legacy gpt-5.5 mode for this run (ignores DEEPDIVE_MODE)')
    parser.add_argument('--force', action='store_true',
                        help='Also run insights listed in deepdive_permanent_skips.json (skipped by default)')
    parser.add_argument(
        '--draft-out',
        type=Path,
        help='Write validated JSON, Markdown, and check results here without changing pipeline state',
    )
    parser.add_argument('--fix-placeholder-tickers', action='store_true', help='One-time: remove TICKER1/Ticker2 etc. from existing DB rows')
    args = parser.parse_args()
    
    if args.fix_placeholder_tickers:
        clean_placeholder_tickers_in_db()
        sys.exit(0)

    if args.force_legacy:
        os.environ["DEEPDIVE_MODE"] = "legacy"
        print("Forcing legacy mode (gpt-5.5)", flush=True)

    insight_ids = None
    perm_skips = {} if args.force else load_permanent_skips()

    def _drop_permanent_skips(ids):
        kept, skipped = filter_skipped_ids(ids, perm_skips, force=args.force)
        for i in skipped:
            print(f"⚠ Insight {i} is a permanent skip ({perm_skips[i].get('reason', 'no reason')}); "
                  "not retrying. Pass --force to override.", flush=True)
        if ids and not kept:
            print("Nothing to do: every requested insight is a permanent skip.", flush=True)
            sys.exit(0)
        return kept

    if args.episode_id:
        conn = get_db_connection()
        row = conn.execute(
            "SELECT li.id FROM latest_insights li WHERE li.podcast_episode_id = ?",
            (args.episode_id,)
        ).fetchone()
        conn.close()
        if not row:
            print(f"No insight found for episode_id={args.episode_id}", flush=True)
            sys.exit(1)
        insight_ids = [row["id"]]
        print(f"Episode {args.episode_id} → insight {insight_ids[0]}", flush=True)
        insight_ids = _drop_permanent_skips(insight_ids)
        if not args.draft_out:
            conn = get_db_connection()
            conn.execute("DELETE FROM deep_dive_content WHERE insight_id = ?", (insight_ids[0],))
            conn.commit()
            conn.close()
            print(f"Removed existing Deep Dive for insight {insight_ids[0]}", flush=True)
    elif args.force_ids:
        raw = [int(x.strip()) for x in args.force_ids.split(',') if x.strip()]
        if not raw:
            print('No IDs in --force-ids', flush=True)
            sys.exit(1)
        raw = _drop_permanent_skips(raw)
        if not args.draft_out:
            conn = get_db_connection()
            ensure_deep_dive_schema(conn)
            ph = ','.join('?' * len(raw))
            conn.execute(f'DELETE FROM deep_dive_content WHERE insight_id IN ({ph})', raw)
            conn.commit()
            conn.close()
            print(f'Removed Deep Dive row(s) for insight_id(s): {raw}', flush=True)
        insight_ids = raw
    elif args.insight_ids:
        insight_ids = _drop_permanent_skips([int(x.strip()) for x in args.insight_ids.split(',')])

    gen, need, quarantined = generate_missing_deepdives(
        insight_ids,
        force_skipped=args.force,
        draft_out=args.draft_out,
    )
    if need > 0 and gen == 0 and quarantined == 0:
        clients = get_ai_clients()
        if not clients:
            print("✗ Deep Dive step failed: no AI client configured.", flush=True)
            sys.exit(1)
        print(
            (
                "⚠ Deep Dive draft: no files generated; no pipeline state was changed."
                if args.draft_out
                else "⚠ Deep Dive step: no new dives generated; failures recorded for retry. "
                "Site export may continue."
            ),
            flush=True,
        )
    sys.exit(0)
