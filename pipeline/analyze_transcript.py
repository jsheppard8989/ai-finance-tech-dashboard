#!/usr/bin/env python3
"""
Transcript Analyzer - Uses AI to extract structured data from podcast transcripts.
Adds PodcastEpisode and TickerMention records to the database.
"""

import os
import sys
import json
import re
from pathlib import Path
from datetime import datetime, date
from typing import List, Dict, Optional, Tuple

sys.path.insert(0, str(Path(__file__).parent))
from workspace_paths import DB_PATH, PROCESSING_MARKER_DIR as PROCESSED_MARKER_DIR, STATE_DIR, TRANSCRIPT_DIR
from db_manager import get_db, PodcastEpisode, TickerMention
from person_name_safety import is_placeholder_person_name
from pundit_exclusions import is_excluded_pundit_name

# Try to import OpenAI
try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False
    print("  ⚠ OpenAI library not installed. Run: pip install openai")

# Try to import Gemini
try:
    import google.generativeai as genai
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False
    print("  ⚠ Google Generative AI library not installed. Run: pip install google-generativeai")

PROCESSED_MARKER_DIR.mkdir(parents=True, exist_ok=True)



def llm_temperature(client_kind: str, desired: float) -> float:
    """Return a temperature accepted by the active provider/model.

    Moonshot kimi-k2.x / kimi-k3 currently reject any temperature other than 1
    (API: "invalid temperature: only 1 is allowed for this model"). Clamping
    here keeps analyze/debate/pundit calls from failing before DB insert.
    """
    if (client_kind or "").strip().lower() == "moonshot":
        return 1.0
    return desired


def resolve_llm_model(client_kind: str) -> str:
    """Resolve the LLM model name for a given client kind.
    
    Moonshot retired moonshot-v1-8k on 2026-08-31; default is now kimi-k2.6.
    
    Args:
        client_kind: "moonshot", "openai", or "gemini"
    
    Returns:
        Model string to use for API calls.
    """
    if client_kind == "moonshot":
        return os.environ.get("DEBATE_LLM_MODEL") or os.environ.get("MOONSHOT_MODEL") or "kimi-k2.6"
    elif client_kind == "openai":
        from transcript_window import OPENAI_ANALYSIS_MODEL
        return (
            os.environ.get("OPENAI_DEBATE_MODEL")
            or os.environ.get("OPENAI_MODEL")
            or OPENAI_ANALYSIS_MODEL
        )
    elif client_kind == "gemini":
        return os.environ.get("GEMINI_DEBATE_MODEL") or os.environ.get("GEMINI_MODEL") or "gemini-1.5-flash"
    else:
        raise ValueError(f"Unknown client kind: {client_kind}")


def _emerging_term_attributed_speaker(analysis: Dict) -> Optional[str]:
    """Label for 'who' surfaced an emerging term: primary guests, else hosts."""
    guests = analysis.get("guests") or []
    names = [(g.get("name") or "").strip() for g in guests if (g.get("name") or "").strip()]
    if names:
        return ", ".join(names[:3])
    hosts = analysis.get("hosts") or []
    hnames = [(h.get("name") or "").strip() for h in hosts if (h.get("name") or "").strip()]
    if hnames:
        return ", ".join(hnames[:2]) + (" (hosts)" if len(hnames[:2]) > 1 else " (host)")
    return None


# Podcast name mappings from filename patterns
PODCAST_PATTERNS = {
    'EWWMN': ('Monetary Matters with Jack Farley', r'EWWMN(\d+)'),
    'IMP': ('The Moonshot Podcast', r'IMP(\d+)'),
    'jack_mallers': ('The Jack Mallers Show', r'jack_mallers'),
    'dario_amodei': ('a16z Live', r'dario_amodei'),
    'elon_musk': ('The Moonshot Podcast', r'elon_musk'),
    'peter_diamandis': ('Moonshots with Peter Diamandis', r'peter_diamandis_(\d+)'),
    'dwarkesh_podcast': ('Dwarkesh Podcast', r'dwarkesh_podcast'),
    'default': ('a16z Live', r'default'),
}

# Content-based podcast detection: scan transcript text for show identity clues
CONTENT_PODCAST_HINTS = [
    (r'welcome to moonshots|moonshot mates|ladies and gentlemen.*moonshots|this is moonshots', 'Moonshots with Peter Diamandis'),
    (r'monetary matters|jack farley', 'Monetary Matters with Jack Farley'),
    (r'network state podcast|balaji srinivasan', 'Network State Podcast'),
    (r'jack mallers show|strike.*bitcoin', 'The Jack Mallers Show'),
    (r'dwarkesh.*patel|patel.*dwarkesh', 'Dwarkesh Podcast'),
    (r'all-in podcast|all in with chamath|bestie', 'All-In Podcast'),
    (r'lex fridman podcast|lex fridman', 'Lex Fridman Podcast'),
    (r'acquired\.fm|acquired podcast|ben gilbert.*david rosenthal', 'Acquired'),
    (r'invest like the best|patrick o\'shaughnessy', 'Invest Like the Best'),
    (r'we study billionaires|the investor\'s podcast', 'We Study Billionaires'),
    (r'bg2pod|bg2 pod|bill gurley|brad gerstner', 'BG2 Pod'),
    (r'latent space|latent\.space|ai engineer podcast', 'Latent Space: The AI Engineer Podcast'),
    (r'macro voices|macrovoices', 'Macro Voices'),
]


class ProviderKeyMissingError(Exception):
    """Raised when an explicitly selected provider's API key is missing."""
    pass


def get_ai_client() -> Optional[any]:
    """Get AI client.
    
    Default priority (when ANALYZE_BACKEND is not set):
      1. OpenAI (gpt-5.5 unless OPENAI_MODEL overrides it; never mini)
      2. Gemini, only when the configured model is not a Flash model
    Moonshot/Kimi is suspended and is NOT called on the default path.
    ANALYZE_BACKEND=moonshot still selects it explicitly (and fails if the key is missing).
    
    Explicit provider selection via ANALYZE_BACKEND env var:
      ANALYZE_BACKEND=openai   -> force OpenAI (requires OPENAI_API_KEY)
      ANALYZE_BACKEND=gemini   -> force Gemini (requires GEMINI_API_KEY)
      ANALYZE_BACKEND=moonshot -> force Moonshot/Kimi (requires MOONSHOT_API_KEY)
    
    When ANALYZE_BACKEND is set explicitly, the selected provider's key MUST exist.
    If missing, raises ProviderKeyMissingError (does NOT fall back to other providers).
    This prevents silent fallback to a suspended/exhausted provider.
    """

    backend_override = os.environ.get("ANALYZE_BACKEND", "").strip().lower()

    def _init_moonshot():
        from workspace_paths import agent_auth_profiles_path

        auth_profiles_path = agent_auth_profiles_path()
        if not (auth_profiles_path and auth_profiles_path.exists() and OPENAI_AVAILABLE):
            return None
        try:
            with open(auth_profiles_path) as f:
                auth_data = json.load(f)
            profiles = auth_data.get("profiles", {})
            if "moonshot:default" in profiles:
                profile = profiles["moonshot:default"]
                if profile.get("type") == "api_key":
                    kimi_key = profile.get("key", "")
                    if kimi_key:
                        client = OpenAI(api_key=kimi_key, base_url="https://api.moonshot.ai/v1")
                        print("  Using Moonshot/Kimi API")
                        return ("moonshot", client)
        except Exception as e:
            print(f"  ⚠ Moonshot init failed: {e}")
        return None

    def _init_moonshot_env():
        """Moonshot from MOONSHOT_API_KEY in environment (.env)."""
        kimi_key = os.environ.get("MOONSHOT_API_KEY", "").strip()
        if not (kimi_key and OPENAI_AVAILABLE):
            return None
        try:
            client = OpenAI(api_key=kimi_key, base_url="https://api.moonshot.ai/v1")
            print("  Using Moonshot/Kimi API (MOONSHOT_API_KEY)")
            return ("moonshot", client)
        except Exception as e:
            print(f"  ⚠ Moonshot env init failed: {e}")
        return None

    def _init_gemini():
        gemini_key = os.environ.get("GEMINI_API_KEY")
        if not (gemini_key and GEMINI_AVAILABLE):
            return None
        try:
            genai.configure(api_key=gemini_key)
            print("  Using Gemini API")
            return ("gemini", gemini_key)
        except Exception as e:
            print(f"  ⚠ Gemini init failed: {e}")
        return None

    def _init_openai():
        openai_key = os.environ.get("OPENAI_API_KEY")
        if not (openai_key and OPENAI_AVAILABLE):
            return None
        try:
            client = OpenAI(api_key=openai_key)
            print("  Using OpenAI API")
            return ("openai", client)
        except Exception as e:
            print(f"  ⚠ OpenAI init failed: {e}")
        return None

    # Explicit provider selection: fail clearly if key is missing (no silent fallback)
    if backend_override == "moonshot":
        client = _init_moonshot() or _init_moonshot_env()
        if client:
            return client
        raise ProviderKeyMissingError(
            "ANALYZE_BACKEND=moonshot but no MOONSHOT_API_KEY or Cursor auth profile found. "
            "Set the key or switch to a funded provider (ANALYZE_BACKEND=gemini or openai)."
        )
    elif backend_override == "gemini":
        client = _init_gemini()
        if client:
            return client
        raise ProviderKeyMissingError(
            "ANALYZE_BACKEND=gemini but GEMINI_API_KEY is not set. "
            "Add the key to .env or switch ANALYZE_BACKEND to a configured provider."
        )
    elif backend_override == "openai":
        client = _init_openai()
        if client:
            return client
        raise ProviderKeyMissingError(
            "ANALYZE_BACKEND=openai but OPENAI_API_KEY is not set. "
            "Add the key to .env or switch ANALYZE_BACKEND to a configured provider."
        )
    elif backend_override:
        raise ProviderKeyMissingError(
            f"ANALYZE_BACKEND={backend_override!r} is not a valid provider. "
            "Use 'openai', 'gemini', or 'moonshot'."
        )

    # Default path: paid OpenAI, then a non-Flash Gemini. Never call Moonshot/Kimi
    # (suspended, 429 insufficient balance). Explicit ANALYZE_BACKEND=moonshot still works.
    client = _init_openai()
    if client:
        return client

    gemini_model = resolve_llm_model("gemini")
    if "flash" in gemini_model.lower():
        print(f"  Skipping Gemini model {gemini_model} (Flash is not used for insight recaps).")
    else:
        client = _init_gemini()
        if client:
            return client

    print("  No AI client: set OPENAI_API_KEY. Moonshot/Kimi is not called.")
    return None


def parse_podcast_info(filename: str, content: str = '') -> Tuple[str, str]:
    """Extract podcast name and episode info from filename.
    
    Priority:
    1. Sidecar .meta.json file written by fetch_latest.py (RSS feed title — most accurate)
    2. Filename pattern matching
    3. Transcript content scanning
    4. 'Unknown Podcast' fallback
    """
    path = Path(filename)
    stem = path.stem
    
    # 1. Check for sidecar metadata (RSS-sourced, most reliable)
    transcript_dir = path.parent if path.is_absolute() else Path(__file__).parent / 'transcripts'
    meta_file = transcript_dir / f"{stem}.meta.json"
    if not meta_file.exists():
        # Also check relative to the transcript file itself
        meta_file = path.parent / f"{stem}.meta.json"
    if meta_file.exists():
        try:
            import json as _json
            with open(meta_file) as mf:
                meta = _json.load(mf)
            podcast_name = meta.get('podcast_name', '').strip()
            if podcast_name and podcast_name not in ('Unknown', 'Unknown Podcast', ''):
                return podcast_name, stem
        except Exception:
            pass
    
    # 2. Filename pattern matching
    for pattern_key, (podcast_name, regex) in PODCAST_PATTERNS.items():
        if pattern_key in stem or re.match(regex, stem):
            return podcast_name, stem
    
    # 3. Fallback: scan transcript content for show identity clues
    if content:
        content_lower = content[:3000].lower()
        for pattern, podcast_name in CONTENT_PODCAST_HINTS:
            if re.search(pattern, content_lower):
                return podcast_name, stem
    
    # 4. Final fallback
    return 'Unknown Podcast', stem


def is_hostile_transcript_stem(stem: str) -> bool:
    """True when the transcript basename is a raw URL or URL-encoding, not a stable human slug.

    Anchor/Simplecast sometimes write audio under encoded CDN paths; those stems must never
    become insight titles or 'episode_title' without proper RSS sidecar metadata.
    """
    s = (stem or "").strip()
    if not s:
        return True
    low = s.lower()
    if low.startswith("http"):
        return True
    if "%2f" in low or "%3a" in low or s.count("%") >= 3:
        return True
    if "cloudfront.net" in low or "d3ctxlq" in low:
        return True
    return False


def sidecar_identity_trustworthy(sidecar: dict) -> bool:
    """Enough sidecar metadata to publish (podcast + title, or rss_guid)."""
    if not sidecar:
        return False
    if (sidecar.get("rss_guid") or "").strip():
        return True
    pn = (sidecar.get("podcast_name") or "").strip()
    et = (sidecar.get("episode_title") or "").strip()
    if not et:
        return False
    if pn and pn not in ("Unknown", "Unknown Podcast"):
        return True
    return False


def extract_date_from_content(content: str) -> Optional[date]:
    """Try to extract episode date from transcript content."""
    # Look for common date patterns
    date_patterns = [
        r'(\w+),?\s+(\d{1,2})[,\s]+(\d{4})',  # Monday, February 9, 2026
        r'(\d{1,2})\s+(\w+)\s+(\d{4})',  # 9 February 2026
        r'(\w+)\s+(\d{1,2}),?\s+(\d{4})',  # February 9, 2026
    ]
    
    months = {
        'january': 1, 'february': 2, 'march': 3, 'april': 4,
        'may': 5, 'june': 6, 'july': 7, 'august': 8,
        'september': 9, 'october': 10, 'november': 11, 'december': 12
    }
    
    content_lower = content[:5000].lower()  # Check first 5000 chars
    
    for pattern in date_patterns:
        match = re.search(pattern, content_lower)
        if match:
            try:
                groups = match.groups()
                if len(groups) == 3:
                    # Try to parse
                    for i, g in enumerate(groups):
                        if g.lower() in months:
                            month = months[g.lower()]
                            day = int(groups[1] if i == 0 else groups[0] if i == 2 else groups[1])
                            year = int(groups[2] if i == 0 else groups[2] if i == 2 else groups[2])
                            return date(year, month, day)
            except (ValueError, IndexError):
                continue
    
    return None


def is_transcript_processed(transcript_path: Path) -> bool:
    """Check if transcript has already been processed.
    
    A transcript is considered processed ONLY if:
    - A .processed marker exists AND
    - The referenced podcast_episodes row still exists in the DB (episode_id > 0).
    
    This reconciles marker files with the database so we don't skip episodes
    that never actually made it into podcast_episodes.
    """
    marker_file = PROCESSED_MARKER_DIR / f"{transcript_path.stem}.processed"
    if not marker_file.exists():
        return False

    try:
        with open(marker_file, "r") as f:
            meta = json.load(f)
        episode_id = meta.get("episode_id") or 0
        if not episode_id or episode_id <= 0:
            # A duplicate of a stored episode is done for good (cost fix 2026-10-16: the old -1 marker
            # made the same transcript re-run pass 1 + pass 2 on every pipeline run).
            episode_id = meta.get("duplicate_of") or 0
        if not episode_id or episode_id <= 0:
            return False
        import sqlite3 as _sqlite3
        conn = _sqlite3.connect(str(DB_PATH))
        cur = conn.execute("SELECT 1 FROM podcast_episodes WHERE id = ?", (episode_id,))
        exists = cur.fetchone() is not None
        conn.close()
        return exists
    except Exception:
        # On any issue validating the marker/DB, treat as unprocessed so we retry.
        return False


def mark_transcript_processed(transcript_path: Path, episode_id: int, duplicate_of: int = 0):
    """Mark transcript as processed (file marker + DB flag). duplicate_of = id of the stored episode
    this transcript duplicates (episode_id stays -1); is_transcript_processed honors it."""
    marker_file = PROCESSED_MARKER_DIR / f"{transcript_path.stem}.processed"
    meta = {
        'processed_at': datetime.now().isoformat(),
        'episode_id': episode_id,
        'transcript_path': str(transcript_path)
    }
    if duplicate_of and duplicate_of > 0:
        meta['duplicate_of'] = int(duplicate_of)
    with open(marker_file, 'w') as f:
        f.write(json.dumps(meta))
    # Also set is_processed=1 in the database so the pipeline can query it
    if episode_id and episode_id > 0:
        try:
            import sqlite3 as _sqlite3
            _conn = _sqlite3.connect(str(DB_PATH))
            _conn.execute("UPDATE podcast_episodes SET is_processed = 1 WHERE id = ?", (episode_id,))
            _conn.commit()
            _conn.close()
        except Exception as e:
            print(f"    ⚠ Could not set is_processed in DB for episode {episode_id}: {e}")


def analyze_transcript_with_ai(
    client_info,
    transcript_content: str,
    podcast_name: str,
    *,
    content_from_digest: bool = False,
    tracked_terms_glossary: str = "",
    name_hint: str = "",
    show_notes: str = "",
) -> Dict:
    """Use AI to extract structured data from transcript.

    If ``content_from_digest`` is True, the text is already an evidence-preserving
    Stage A markdown digest — do not apply lossy sampling.
    """
    
    if client_info is None:
        return None
    
    client_type, client = client_info
    
    # Feed enough of the raw transcript to recap the episode. Stage A digests
    # are lossy (often under 8k chars from a mini model); do not use them here.
    from transcript_window import TRANSCRIPT_WINDOW_CHARS, sample_transcript_window
    if not content_from_digest:
        before = len(transcript_content or "")
        transcript_content = sample_transcript_window(transcript_content, TRANSCRIPT_WINDOW_CHARS)
        print(
            f"    Transcript window: {len(transcript_content)} chars "
            f"(limit {TRANSCRIPT_WINDOW_CHARS}, raw {before})",
            flush=True,
        )

    digest_note = ""
    if content_from_digest:
        digest_note = (
            "NOTE: The following is an evidence-preserving markdown DIGEST (ads/filler removed; "
            "quotes, tickers, and facts retained). Extract insights from this digest.\n\n"
        )

    glossary = (tracked_terms_glossary or "").strip()
    if not glossary:
        glossary = "- (none yet — use Title Case for new coined phrases)"

    from speaker_attribution import (
        CLIP_RULES, EMERGING_TERM_SPEAKER_FIELD, HYPOTHETICAL_RULES, OUR_VOICE_WORDING_RULES,
        QUOTE_CHECK_RULES, SPEAKER_ATTRIBUTION_RULES, TITLE_AND_NOTES_NAME_RULES,
        roster_block, truncate_show_notes,
    )

    name_block = ""
    if (name_hint or "").strip():
        name_block = (
            "KNOWN NAMES (spell these exactly when referring to these people or products; "
            "do not substitute a mishearing). This is the episode title: a name in it is NOT "
            "a guest unless the transcript introduces that person live:\n"
            + name_hint.strip()
            + "\n\n"
        )
    notes = truncate_show_notes(show_notes)
    if notes:
        name_block += "Show notes (feed description):\n" + notes + "\n\n"
    name_block += TITLE_AND_NOTES_NAME_RULES + "\n"
    _roster = roster_block(podcast_name, show_notes)
    if _roster:
        name_block += _roster + "\n"

    prompt = (
        "You are an expert financial analyst and podcast curator. "
        f"Analyze this podcast transcript from \"{podcast_name}\" and extract structured investment insights.\n\n"
        f"{digest_note}"
        f"{name_block}"
        "IMPORTANT: Write all of the following in English only (summary, key_takeaways, investment_thesis, notable_quotes, guest bios, emerging_terms). "
        "Do not use other languages even if the transcript or topic is in another language.\n\n"
        "CLAIM RULES (apply to investment_thesis and every key_takeaways bullet):\n"
        "- State what a speaker claimed, predicted, or showed. Do not tell the reader what to do.\n"
        "- Include at least one checkable detail: a number, a date or time window, a named company or ticker, a named person, or the specific mechanism (how X causes Y).\n"
        "- Name the speaker for every claim, using the show-notes guest list. Never write 'one host'. If the speaker is unclear, use neutral wording with no quote label. Credit a solo essay or monologue's author by name.\n"
        "- Never address the reader or 'investors'. Never start with or contain: 'Investors should', 'Investors need to', 'Investors must', "
        "'Investors may want to', 'It is crucial for investors', 'Consider', 'Invest in', 'Focus on', 'Monitor', 'Keep an eye on', 'positioned to capitalize', 'navigate the evolving landscape'.\n"
        "- No generic advice (diversify, manage risk, stay cautious, look for strong fundamentals). If the episode has no specific claim, restate its most concrete factual point instead.\n"
        "- BAD: 'Investors should focus on companies leveraging AI to capitalize on efficiency gains.'\n"
        "- GOOD shape (fill ONLY with facts from this transcript; never invent numbers): '[Speaker] argues [specific claim with a number, date, or named company], because [mechanism].'\n"
        f"{HYPOTHETICAL_RULES}\n"
        f"{OUR_VOICE_WORDING_RULES}\n"
        f"{SPEAKER_ATTRIBUTION_RULES}\n"
        f"{CLIP_RULES}\n"
        "SENTIMENT RULES (apply to ticker_mentions[].sentiment):\n"
        "- Default to neutral.\n"
        "- Use bullish or bearish ONLY when the speaker explicitly says a market, company, or asset should move in a specific direction "
        "(e.g. 'bullish on X', 'shares should rise', 'price target above', 'sell rating', 'expect the stock to fall').\n"
        "- A topic that sounds negative (conquest, censorship, an acquisition, layoffs, regulatory risk) is NOT a direction — mark it neutral.\n"
        "- Never infer sentiment from topic tone alone; require explicit directional language.\n\n"
        "TRANSCRIPT:\n"
        f"{transcript_content}\n\n"
        "Please provide your analysis in this exact JSON format:\n"
        "{\n"
        "  \"episode_title\": \"Full episode title (infer from content or use descriptive title)\",\n"
        "  \"episode_date\": \"YYYY-MM-DD (infer from content, or use today's date if unclear)\",\n"
        "  \"summary\": \"RECAP of 3 to 5 paragraphs separated by a blank line. Cover the actual argument, the numbers and dates, who disagreed, and what was predicted. Not a one-sentence blurb and not advice to the reader.\",\n"
        "  \"key_takeaways\": [\n"
        "    \"5-7 bullets. Each bullet is one sentence stating a specific claim, market call, or argument a speaker made, with who said it when known (see CLAIM RULES)\"\n"
        "  ],\n"
        "  \"key_tickers\": [\"LIST\", \"OF\", \"TICKERS\", \"MENTIONED\"],\n"
        "  \"investment_thesis\": \"ONE sentence, under 40 words, stating the episode's single most important specific claim (see CLAIM RULES). This is the headline only, not the recap.\",\n"
        "  \"notable_quotes\": [\n"
        "    {\"speaker\": \"Full name of the person who said this (use KNOWN NAMES / SHOW ROSTER / show-notes spellings; 'X (clip)' or 'X (quoted by Y)' for clips and read-aloud quotes; leave speaker as '' if unclear — never write 'one host')\", \"quote\": \"Verbatim words from the transcript, under 240 characters\", \"cue\": \"transcript words that identify the speaker\"}\n"
        "  ],\n"
        "  \"guests\": [\n"
        "    {\n"
        "      \"name\": \"Full name of a main guest/interviewee (must be confidently extractable from the intro; at least 2 tokens like First Last). If you are NOT confident, omit this guest entirely (do not use placeholders like 'Guest Expert' or single-token names).\",\n"
        "      \"role\": \"guest\",\n"
        "      \"intro_cue\": \"Transcript words that introduce this guest live (required; no cue = not a guest)\",\n"
        "      \"bio\": \"1-2 sentence bio (optional, only for important guests)\",\n"
        "      \"known_for\": \"Short 'known for' line for investors (optional)\",\n"
        "      \"voice_tone\": \"Short phrase about speaking tone from this transcript only (optional)\",\n"
        "      \"voice_style\": \"One sentence on argument/rhetorical style from this transcript only (optional)\",\n"
        "      \"voice_delivery_notes\": \"One sentence with pacing/emphasis guidance for TTS scripts (optional)\"\n"
        "    }\n"
        "  ],\n"
        "  \"hosts\": [\n"
        "    {\n"
        "      \"name\": \"Full name of a recurring show host\",\n"
        "      \"role\": \"host\"\n"
        "    }\n"
        "  ],\n"
        "  \"ticker_mentions\": [\n"
        "    {\n"
        "      \"ticker\": \"TICKER\",\n"
        "      \"context\": \"Specific context from transcript about this ticker (1-2 sentences)\",\n"
        "      \"sentiment\": \"bullish|bearish|neutral\",\n"
        "      \"conviction_score\": 75,\n"
        "      \"timeframe\": \"short_term|medium_term|long_term\",\n"
        "      \"is_contrarian\": false,\n"
        "      \"is_disruption_focused\": false\n"
        "    }\n"
        "  ],\n"
        "  \"emerging_terms\": [\n"
        "    {\n"
        "      \"term\": \"Canonical phrase exactly as spoken or glossary spelling (see rules below)\",\n"
        "      \"definition\": \"1-2 sentence definition in plain English\",\n"
        "      \"investment_angle\": \"One line: why this matters for capital allocation, risk, or sector positioning\",\n"
        "      \"speaker_quote\": \"Short verbatim line from the transcript (max 200 chars, ASCII only)\",\n"
        f"      \"speaker\": \"{EMERGING_TERM_SPEAKER_FIELD}\"\n"
        "    }\n"
        "  ]\n"
        "}\n\n"
        "EMERGING TERMS — investment concepts for the Overton Window (read carefully):\n\n"
        "Purpose: Capture named frameworks, theses, or coined phrases that change how an investor thinks — NOT every topic mentioned.\n\n"
        "INCLUDE (priority order):\n"
        "- Coined or repeated phrases treated as a unit (e.g. SaaS Apocalypse, Compute Arbitrage, K-shaped recovery)\n"
        "- Established frameworks discussed with a clear argument or trade implication (e.g. Jevons Paradox applied to AI power, AGI timeline/deployment debate)\n"
        "- Terms where a speaker defines, contrasts, or stakes an investment view on the concept\n\n"
        "EXCLUDE (do not put in emerging_terms):\n"
        "- Bare generic labels with no specific framing: AI, inflation, the Fed, tech stocks, Bitcoin (unless part of a named thesis)\n"
        "- Person names, company names, product names, tickers, podcast names\n"
        "- Restating the episode title or a guest's job title\n"
        "- Vague abstractions with no investable angle (the future, disruption, innovation)\n\n"
        "NORMALIZE (critical — one row per concept):\n"
        "- Use the CANONICAL term spelling below when the concept matches (even if the transcript uses a variant)\n"
        "- Prefer the short form speakers actually use: AGI not artificial general intelligence as a new separate term\n"
        "- Do not emit multiple JSON entries for the same concept under different wordings\n"
        "- Title Case for multi-word concepts; keep standard acronyms uppercase (AGI, ASI, ETF)\n\n"
        "CANONICAL GLOSSARY (reuse exact \"term\" string when the concept matches):\n"
        f"{glossary}\n\n"
        "If nothing qualifies after these rules, return \"emerging_terms\": [].\n\n"
        "Per episode: at most ONE emerging_terms entry per distinct concept. Do not list synonyms or repeats of the same idea.\n"
        "Return at most 5 emerging_terms entries total (prefer 2-4 strong ones over a long list).\n\n"
        "NOTABLE QUOTES: Return exactly 2 or 3 notable_quotes. Each quote must be verbatim from the transcript, not a paraphrase. "
        "Name the speaker with their real full name. If KNOWN NAMES lists a spelling, use that spelling and do not invent a phonetic variant "
        "(bad: Eddie Lazaran when the title says Eddy Lazzarin; bad: Cloud Code when the title says Claude Code).\n"
        f"{QUOTE_CHECK_RULES}\n"
        "speaker_quote: the best single VERBATIM line that shows WHY this term matters in this episode "
        "(never a paraphrase; ASCII). It is machine-checked like notable quotes. "
        "speaker: who said that line, by the same cue rules; '' if unsure.\n\n"
        "Scoring guidelines:\n"
        "- conviction_score: 0-100 per ticker based on strength of argument (90+ for \"deep dive/thesis\", 70-89 for strong preference, 50-69 for positive mention, <50 for tracking/watching)\n"
        "- sentiment: Default neutral. Use bullish/bearish ONLY for explicit directional statements (see SENTIMENT RULES above).\n"
        "- is_contrarian: true if speaker explicitly mentions going against consensus, \"unloved\", \"underowned\"\n"
        "- is_disruption_focused: true if discussing paradigm shifts, game changers, industry transformation\n\n"
        "FINAL CHECK (STRICT): Output must be English AND ASCII-only.\n"
        "- Do not output any non-ASCII characters anywhere (no emojis, no smart quotes, no em dashes, no accented letters).\n"
        "- If you would normally write characters like “ ” ’ — … or any non-English symbols, replace them with plain ASCII equivalents.\n\n"
        "Return ONLY valid JSON. No markdown, no explanations."
    )

    try:
        if client_type == 'openai':
            from transcript_window import openai_chat_kwargs
            model = resolve_llm_model('openai')
            print(f"    OpenAI model: {model}", flush=True)
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": "You are a precise financial analyst. Return only valid JSON."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"},
                **openai_chat_kwargs(model, 16000, llm_temperature('openai', 0.3)),
            )
            raw_content = response.choices[0].message.content
            if not raw_content or not str(raw_content).strip():
                finish = getattr(response.choices[0], "finish_reason", None)
                raise ValueError(f"OpenAI returned empty content (model={model}, finish_reason={finish})")
            content = str(raw_content).strip()
        elif client_type == 'moonshot':
            # Moonshot/Kimi API (OpenAI-compatible).
            # kimi-k2.6 is a reasoning model: reasoning_tokens count against max_tokens.
            # 4000 was often exhausted mid-JSON (finish_reason=length) → empty/truncated parse.
            response = client.chat.completions.create(
                model=resolve_llm_model('moonshot'),
                messages=[
                    {"role": "system", "content": "You are a precise financial analyst. Return only valid JSON."},
                    {"role": "user", "content": prompt}
                ],
                temperature=llm_temperature('moonshot', 0.3),
                max_tokens=16000
            )
            raw = response.choices[0].message.content
            if not raw or not str(raw).strip():
                finish = getattr(response.choices[0], "finish_reason", None)
                usage = getattr(response, "usage", None)
                raise ValueError(
                    f"Moonshot returned empty content (finish_reason={finish}, usage={usage})"
                )
            content = str(raw).strip()
        elif client_type == 'gemini':
            # Gemini API
            model = genai.GenerativeModel(resolve_llm_model('gemini'))
            response = model.generate_content(
                prompt,
                generation_config=genai.types.GenerationConfig(
                    temperature=llm_temperature('gemini', 0.3),
                    max_output_tokens=4000
                )
            )
            content = response.text.strip()
        else:
            raise ValueError(f"Unknown client type: {client_type}")
        
        # Clean up any markdown code blocks
        if content.startswith('```json'):
            content = content[7:]
        if content.startswith('```'):
            content = content[3:]
        if content.endswith('```'):
            content = content[:-3]
        content = content.strip()

        parsed = json.loads(content)

        def _has_non_ascii(obj) -> bool:
            if obj is None:
                return False
            if isinstance(obj, str):
                return any(ord(ch) > 127 for ch in obj)
            if isinstance(obj, list):
                return any(_has_non_ascii(x) for x in obj)
            if isinstance(obj, dict):
                # Keys should also be ASCII in our contract
                return any(_has_non_ascii(k) or _has_non_ascii(v) for k, v in obj.items())
            return False

        # Fold common typographic punctuation / accents to ASCII before the strict check
        # (models intermittently emit smart quotes or em dashes despite the prompt).
        parsed = _fold_to_ascii(parsed)
        if _has_non_ascii(parsed):
            raise ValueError("AI output contains non-ASCII characters (rejecting).")

        return parsed
        
    except Exception as e:
        print(f"    ⚠ AI analysis failed: {e}")
        return None


_ASCII_FOLD_MAP = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-",
    "\u2026": "...", "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u200b": "",
}


def _fold_to_ascii(obj):
    """Replace smart quotes/dashes/ellipses and strip accents in all strings (recursive)."""
    import unicodedata
    if isinstance(obj, str):
        if all(ord(ch) < 128 for ch in obj):
            return obj
        out = "".join(_ASCII_FOLD_MAP.get(ch, ch) for ch in obj)
        out = unicodedata.normalize("NFKD", out)
        return "".join(ch for ch in out if not unicodedata.combining(ch))
    if isinstance(obj, list):
        return [_fold_to_ascii(x) for x in obj]
    if isinstance(obj, dict):
        return {_fold_to_ascii(k): _fold_to_ascii(v) for k, v in obj.items()}
    return obj


def episode_exists_in_db(
    db,
    podcast_name: str,
    episode_title: str,
    rss_guid: str = None,
    transcript_stem: str = None,
) -> bool:
    """Check if an episode already exists in database.

    Priority:
    1. rss_guid match (canonical, bulletproof)
    2. Exact podcast_name + episode_title match
    3. Fuzzy title match (first 50 chars, case-insensitive)

    When rss_guid is missing, steps 2–3 require the same transcript file (stem match on
    ``transcript_path``) so generic AI-inferred titles cannot collide across different episodes.
    """
    import sqlite3 as _sqlite3
    try:
        conn = _sqlite3.connect(str(DB_PATH))

        # 1. GUID match — most reliable
        if rss_guid:
            row = conn.execute(
                "SELECT id FROM podcast_episodes WHERE rss_guid = ?", (rss_guid,)
            ).fetchone()
            if row:
                conn.close()
                return True

        stem_clause = ""
        stem_param: tuple = ()
        if transcript_stem and not (rss_guid or "").strip():
            stem_clause = " AND transcript_path IS NOT NULL AND transcript_path LIKE ?"
            stem_param = (f"%{transcript_stem}%",)

        # 2. Exact title match
        row = conn.execute(
            "SELECT id FROM podcast_episodes WHERE podcast_name = ? AND episode_title = ?"
            + stem_clause,
            (podcast_name, episode_title) + stem_param,
        ).fetchone()
        if row:
            conn.close()
            return True

        # 3. Fuzzy title match (first 50 chars). A row with a different non-empty rss_guid
        # is a different episode (e.g. "Part 2" sharing a long title prefix with Part 1).
        guid_clause = ""
        guid_param: tuple = ()
        if (rss_guid or "").strip():
            guid_clause = " AND (rss_guid IS NULL OR rss_guid = '' OR rss_guid = ?)"
            guid_param = (rss_guid,)
        row = conn.execute(
            """SELECT id FROM podcast_episodes
               WHERE podcast_name = ?
               AND LOWER(SUBSTR(episode_title, 1, 50)) = LOWER(SUBSTR(?, 1, 50))"""
            + stem_clause + guid_clause,
            (podcast_name, episode_title) + stem_param + guid_param,
        ).fetchone()
        conn.close()
        return row is not None

    except Exception as e:
        print(f"    ⚠ Failed to check database: {e}")
        return False


def transcript_content_sha256(content: str) -> str:
    import hashlib
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


def _ensure_hash_table(conn) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS transcript_hashes (
               sha256 TEXT PRIMARY KEY, episode_id INTEGER NOT NULL, transcript_path TEXT,
               created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"""
    )


def record_transcript_hash(content: str, episode_id: int, transcript_path) -> None:
    """Remember raw-transcript sha256 -> stored episode, so a copy under any path/name is skipped pre-analysis."""
    if not episode_id or episode_id <= 0:
        return
    import sqlite3 as _sqlite3
    try:
        conn = _sqlite3.connect(str(DB_PATH))
        _ensure_hash_table(conn)
        conn.execute("INSERT OR IGNORE INTO transcript_hashes (sha256, episode_id, transcript_path) VALUES (?, ?, ?)",
                     (transcript_content_sha256(content), int(episode_id), str(transcript_path)))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"    ⚠ Could not record transcript hash: {e}")


def find_prior_episode(transcript_path: Path, content: str, rss_guid: str = "", podcast_name: str = "",
                       sidecar_title: str = "") -> tuple:
    """Pre-analysis duplicate check (cost fix 2026-10-16). Runs BEFORE pass 1, so a transcript that is already
    a stored episode never reaches the API. Returns (episode_id, reason) or (0, None).
      1. raw content sha256 in transcript_hashes, or in two_pass_cache (row tied to a live episode)
      2. rss_guid match
      3. same transcript file name (stem) on any stored episode, whatever directory it was stored from
      4. sidecar podcast_name + episode_title exact match
    """
    import sqlite3 as _sqlite3
    try:
        conn = _sqlite3.connect(str(DB_PATH))
    except Exception:
        return 0, None
    try:
        sha = transcript_content_sha256(content)
        live = lambda eid: eid and conn.execute("SELECT 1 FROM podcast_episodes WHERE id = ?", (eid,)).fetchone()  # noqa: E731
        try:
            _ensure_hash_table(conn)
            row = conn.execute("SELECT episode_id FROM transcript_hashes WHERE sha256 = ?", (sha,)).fetchone()
            if row and live(row[0]):
                return int(row[0]), "content_sha256"
        except Exception:
            pass
        try:
            row = conn.execute("SELECT episode_id FROM two_pass_cache WHERE transcript_sha256 = ? AND episode_id > 0",
                               (sha,)).fetchone()
            if row and live(row[0]):
                return int(row[0]), "content_sha256(two_pass_cache)"
        except Exception:
            pass
        if (rss_guid or "").strip():
            row = conn.execute("SELECT id FROM podcast_episodes WHERE rss_guid = ?", (rss_guid,)).fetchone()
            if row:
                return int(row[0]), "rss_guid"
        stem = transcript_path.stem
        for eid, tp in conn.execute("SELECT id, transcript_path FROM podcast_episodes WHERE transcript_path LIKE ?",
                                    (f"%{stem}%",)).fetchall():
            if tp and Path(str(tp)).stem == stem:
                return int(eid), "transcript_stem"
        if podcast_name and (sidecar_title or "").strip():
            row = conn.execute("SELECT id FROM podcast_episodes WHERE podcast_name = ? AND episode_title = ?",
                               (podcast_name, sidecar_title.strip())).fetchone()
            if row:
                return int(row[0]), "sidecar_title"
        return 0, None
    except Exception as e:
        print(f"    ⚠ Pre-analysis duplicate check failed: {e}")
        return 0, None
    finally:
        conn.close()


def find_existing_episode_id(podcast_name: str, episode_title: str) -> int:
    import sqlite3 as _sqlite3
    try:
        conn = _sqlite3.connect(str(DB_PATH))
        row = conn.execute("SELECT id FROM podcast_episodes WHERE podcast_name = ? AND episode_title = ?",
                           (podcast_name, episode_title)).fetchone() or conn.execute(
            "SELECT id FROM podcast_episodes WHERE podcast_name = ? AND LOWER(SUBSTR(episode_title,1,50)) = LOWER(SUBSTR(?,1,50))",
            (podcast_name, episode_title)).fetchone()
        conn.close()
        return int(row[0]) if row else 0
    except Exception:
        return 0


def process_transcript_file(transcript_path: Path, client_info, db) -> Optional[int]:
    """Process a single transcript file and add to database."""
    
    if is_transcript_processed(transcript_path):
        print(f"  ⏭ Skipping {transcript_path.name} (already processed)")
        return None
    
    print(f"  Processing {transcript_path.name}...")

    # Read transcript
    try:
        with open(transcript_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception as e:
        print(f"    ✗ Failed to read: {e}")
        return None
    
    if len(content) < 500:
        print(f"    ⏭ Too short, skipping")
        return None

    # Load sidecar before podcast inference so we can require trustworthy RSS metadata
    # for URL-encoded / CDN transcript filenames (prevents "Unknown Podcast" + URL titles).
    meta_file = transcript_path.parent / f"{transcript_path.stem}.meta.json"
    sidecar = {}
    if meta_file.exists():
        try:
            with open(meta_file) as mf:
                sidecar = json.load(mf)
        except Exception:
            pass

    podcast_name, episode_slug = parse_podcast_info(transcript_path.name, content)
    sc_pod = (sidecar.get("podcast_name") or "").strip()
    if sc_pod and sc_pod not in ("Unknown", "Unknown Podcast"):
        podcast_name = sc_pod

    stem = transcript_path.stem
    if is_hostile_transcript_stem(stem) and not sidecar_identity_trustworthy(sidecar):
        print(
            "    ⏭ Skipping: filename is URL-encoded/CDN; add rss_guid or "
            "(podcast_name + episode_title) to sidecar .meta.json before analysis."
        )
        mark_transcript_processed(transcript_path, -1)
        return None

    if podcast_name in ("Unknown Podcast", "Unknown") and not sidecar_identity_trustworthy(sidecar):
        print(
            "    ⏭ Skipping: podcast unknown and sidecar lacks rss_guid or "
            "podcast_name + episode_title (cannot attribute episode safely)."
        )
        mark_transcript_processed(transcript_path, -1)
        return None

    rss_guid = sidecar.get("rss_guid", "") or ""

    published_raw = sidecar.get("published_date") or sidecar.get("published") or ""
    sidecar_has_date = bool(published_raw)

    # Get a preview of the episode title from the first line
    first_line = content.strip().split('\n')[0][:100] if content else episode_slug
    # If we don't have a stable rss_guid from the sidecar, the first transcript line
    # may be generic (and can trigger false duplicate matches). In that case, prefer
    # the filename-derived slug as the dedupe key so we don't accidentally skip.
    lookup_title_for_dedupe = first_line if rss_guid else episode_slug
    
    transcript_stem = transcript_path.stem
    # Check if this episode already exists in database (guid first, then title)
    if episode_exists_in_db(
        db, podcast_name, lookup_title_for_dedupe, rss_guid, transcript_stem=transcript_stem
    ):
        print(f"    ⏭ Episode already in database (duplicate), skipping")
        dup = find_existing_episode_id(podcast_name, lookup_title_for_dedupe)
        mark_transcript_processed(transcript_path, -1, duplicate_of=dup)  # Mark as processed to avoid re-checking
        return None

    # Pre-analysis duplicate check by content hash / GUID / file stem / sidecar title, before any API call.
    prior_id, prior_why = find_prior_episode(
        transcript_path, content, rss_guid=rss_guid, podcast_name=podcast_name,
        sidecar_title=(sidecar.get("episode_title") or ""),
    )
    if prior_id:
        print(f"    ⏭ Already stored as episode {prior_id} ({prior_why}); skipping before analysis (no API call)")
        mark_transcript_processed(transcript_path, -1, duplicate_of=prior_id)
        record_transcript_hash(content, prior_id, transcript_path)
        return None

    # Pre-analysis Show Runner gate (Jared, 2026-11-23 5:50 PM CT, narrow skip).
    # Score < 30: do not analyze or publish. Moonshots is never skipped.
    # Fail open if the scores snapshot/ledger is missing or the episode has no score yet.
    try:
        from showrunner_skip_gate import should_skip_and_log
        if should_skip_and_log({
            "rss_guid": rss_guid,
            "guid": rss_guid,
            "audio_url": sidecar.get("audio_url") or sidecar.get("url") or "",
            "url": sidecar.get("audio_url") or sidecar.get("url") or sidecar.get("link") or "",
            "podcast_name": podcast_name,
            "feed_name": sidecar.get("feed_name") or podcast_name,
            "title": (sidecar.get("episode_title") or lookup_title_for_dedupe or episode_slug),
            "episode_title": sidecar.get("episode_title") or "",
        }):
            return None
    except Exception as _skip_err:
        print(f"    ⚠ Show Runner skip gate failed open: {_skip_err}")

    # Do not swap in the Stage A mini digest. Those files are a few thousand
    # characters and are why recaps came out thin. The windowed raw transcript
    # is the analysis source (see TRANSCRIPT_WINDOW_CHARS).
    analysis_source = content
    used_digest = False

    # Fix speaker/guest name spellings before analysis (known misspellings + conservative
    # fuzzy match against this episode's RSS title/show notes; near-misses are only logged).
    try:
        from name_normalizer import normalize_for_analysis
        analysis_source, _name_fixes = normalize_for_analysis(
            analysis_source, sidecar, episode_id=transcript_path.stem
        )
        if _name_fixes:
            print("    ✎ Name fixes: " + ", ".join(
                f"{c['original']} → {c['fixed']}" for c in _name_fixes[:8]))
    except Exception as _e:
        print(f"    ⚠ name_normalizer unavailable: {_e}")

    # Check for two-pass mode
    from two_pass_analyzer import (
        is_two_pass_enabled, analyze_transcript_two_pass, TwoPassAnalyzerCache,
        InsufficientQuotaError, get_known_hosts
    )
    sidecar_show_notes = (sidecar.get("show_notes") or sidecar.get("description") or "").strip()

    # Panel shows: speaker turns from YouTube auto-captions ('>>' marks each change of speaker),
    # saved next to the transcript as <stem>.yt.vtt. None when unavailable; then #826's cue check runs.
    caption_turns = None
    try:
        from caption_turns import load_turn_map_for_transcript
        caption_turns = load_turn_map_for_transcript(
            transcript_path, analysis_source, podcast_name,
            show_notes=sidecar_show_notes,
            episode_title=(sidecar.get("episode_title") or "").strip(),
            video_id=(sidecar.get("youtube_video_id") or "").strip(),
        )
    except Exception as _ce:
        print(f"    ⚠ Caption speaker turns skipped: {_ce}")

    if is_two_pass_enabled():
        # Two-pass mode: use cost-efficient nano+mini pipeline
        print(f"    Using two-pass analyzer (nano+mini)...")
        try:
            from openai import OpenAI
            openai_key = os.environ.get("OPENAI_API_KEY")
            if not openai_key:
                print(f"    ✗ OPENAI_API_KEY not set for two-pass mode")
                return None
            two_pass_client = OpenAI(api_key=openai_key)
            cache = TwoPassAnalyzerCache()
            
            sidecar_title = (sidecar.get("episode_title") or "").strip()
            sidecar_date = (sidecar.get("published_date") or "").strip()
            # Change 5: no title-derived guests. build_extraction_prompt shows a title
            # name only as an unconfirmed hint on non-panel shows.
            guest_names = []
            host_names = get_known_hosts(podcast_name, sidecar_show_notes)
            
            analysis = analyze_transcript_two_pass(
                two_pass_client,
                analysis_source,
                podcast_name,
                episode_id=None,
                cache=cache,
                episode_title=sidecar_title,
                episode_date=sidecar_date,
                guest_names=guest_names,
                host_names=host_names,
                show_notes=sidecar_show_notes,
                turns=caption_turns,
            )
        except InsufficientQuotaError:
            raise  # Propagate to batch handler
        except Exception as e:
            print(f"    ✗ Two-pass analysis failed: {e}")
            return None
    else:
        # Legacy mode: single gpt-5.5 call
        from term_alias_util import build_tracked_terms_glossary

        db_for_glossary = get_db()
        db_for_glossary.seed_term_aliases_from_json()
        glossary = build_tracked_terms_glossary(db_for_glossary)
        analysis = analyze_transcript_with_ai(
            client_info,
            analysis_source,
            podcast_name,
            content_from_digest=used_digest,
            tracked_terms_glossary=glossary,
            name_hint=(sidecar.get("episode_title") or "").strip(),
            show_notes=sidecar_show_notes,
        )
    
    if not analysis:
        print(f"    ✗ AI analysis failed")
        return None

    # Attribution rules (Jared, Nov 15): fixed roster on panel shows, no clip voices
    # or title fragments as guests, and drop + log any quote not verbatim in the transcript.
    try:
        from speaker_attribution import apply_attribution_rules
        apply_attribution_rules(
            analysis, analysis_source, podcast_name,
            show_notes=sidecar_show_notes,
            episode_ref=f"{podcast_name} | {(sidecar.get('episode_title') or episode_slug)}"[:200],
            turns=caption_turns,
        )
    except Exception as _ae:
        print(f"    ⚠ Attribution rules skipped: {_ae}")
    
    # Parse date
    ep_date_str = analysis.get('episode_date', '')
    try:
        episode_date = datetime.strptime(ep_date_str, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        episode_date = extract_date_from_content(content) or date.today()
    
    # Extract episode title from AI analysis.
    # If we are missing RSS sidecar meta entirely, the AI sometimes infers a
    # generic title; in that case we derive a title from the transcript
    # filename slug (much closer to the curated title we show in pipeline).
    episode_title_ai = analysis.get('episode_title', episode_slug.replace('_', ' ').title())
    episode_title = episode_title_ai
    if not rss_guid and not sidecar_has_date:
        # Derive from filename stem: strip "podcast name" slug prefix if present.
        podcast_slug = re.sub(r'[^a-z0-9]+', '_', (podcast_name or '').lower()).strip('_')
        derived = episode_slug
        if podcast_slug and derived.lower().startswith(podcast_slug):
            derived = derived[len(podcast_slug):].lstrip('_')

        derived = derived.replace('_', ' ')
        # File stems often include an audio hash like "...___moo_609f0b8d" which we drop.
        derived = re.sub(r'\bmoo[\s_]*[a-z0-9]+\b', '', derived, flags=re.IGNORECASE)
        derived = re.sub(r'\s+', ' ', derived).strip()
        # Common token fix: "gpt 5 4" => "GPT 5.4"
        derived = re.sub(r'\bgpt\s+(\d+)\s+(\d+)\b', r'GPT \\1.\\2', derived, flags=re.IGNORECASE)
        episode_title = derived if derived else episode_title_ai

    # RSS/curation sidecar wins over LLM-inferred titles (single source of truth for display).
    sidecar_episode_title = (sidecar.get("episode_title") or "").strip()
    if sidecar_episode_title:
        episode_title = sidecar_episode_title

    title_s = (episode_title or "").strip()
    if re.search(r"%[0-9a-fA-F]{2}", title_s) or title_s.lower().startswith("http") or "cloudfront.net" in title_s.lower():
        print("    ⏭ Skipping: episode title still looks like a URL/encoding artifact after sidecar/AI merge.")
        mark_transcript_processed(transcript_path, -1)
        return None
    
    # CRITICAL: Check database again with the final title (sidecar or AI/derived)
    if episode_exists_in_db(
        db, podcast_name, episode_title, rss_guid, transcript_stem=transcript_stem
    ):
        print(f"    ⏭ Episode '{episode_title[:60]}...' already in database, skipping")
        dup = find_existing_episode_id(podcast_name, episode_title)
        mark_transcript_processed(transcript_path, -1, duplicate_of=dup)
        record_transcript_hash(content, dup, transcript_path)  # never pay for this transcript again
        return None
    
    # Use published date from sidecar if available (more accurate than AI-extracted date).
    # We support both \"published_date\" (YYYY-MM-DD) and \"published\" (full timestamp) keys.
    if published_raw:
        try:
            # Normalise to YYYY-MM-DD first when possible
            s = str(published_raw).strip()
            if len(s) >= 10:
                s = s[:10]
            episode_date = datetime.strptime(s, '%Y-%m-%d').date()
        except Exception:
            # If parsing fails, keep the previously derived episode_date
            pass

    # Hard stop: do not analyze or add to DB anything before Feb 2026.
    # If we don't have a sidecar published date, the AI-derived date can be wrong
    # (we'd otherwise skip legitimate recent episodes and then pipeline-health
    # will forever show "Not in DB yet" for that RSS item).
    try:
        from cutoff_date import CUTOFF_DATE_ISO
        from datetime import date as _date
        cutoff = _date.fromisoformat(CUTOFF_DATE_ISO)
        if episode_date < cutoff:
            if sidecar_has_date:
                print(
                    f"    ⏭ Skipping (published {episode_date} is before Feb 2026 cutoff; sidecar date present)"
                )
                mark_transcript_processed(transcript_path, -1)
                return None
            # Clamp: trust "recentness" more than AI date when we have no sidecar.
            episode_date = date.today()
            print(
                f"    ⚠ Clamping episode_date to {episode_date} (AI inferred {analysis.get('episode_date','')} < cutoff; no sidecar date)"
            )
    except Exception:
        pass

    # Derive key tickers directly from structured ticker_mentions.
    # If none are present, we intentionally leave key_tickers empty
    # so that no tickers are shown on the Insight card.
    raw_ticker_mentions = analysis.get('ticker_mentions', []) or []
    key_tickers_structured: list[str] = []
    seen_tickers = set()
    for tm in raw_ticker_mentions:
        ticker = (tm.get('ticker') or '').strip().upper()
        if not ticker:
            continue
        if ticker in seen_tickers:
            continue
        seen_tickers.add(ticker)
        key_tickers_structured.append(ticker)
        if len(key_tickers_structured) >= 6:
            break

    # Create PodcastEpisode
    episode = PodcastEpisode(
        podcast_name=podcast_name,
        episode_title=episode_title,
        episode_date=episode_date,
        transcript_path=str(transcript_path),
        summary=analysis.get('summary', '')[:8000],
        key_takeaways=analysis.get('key_takeaways', []),
        key_tickers=key_tickers_structured,
        investment_thesis=analysis.get('investment_thesis', '')[:500],
        relevance_score=80  # Fixed baseline; no AI-calculated relevance
    )
    
    episode_id = db.add_podcast_episode(episode)
    print(f"    ✓ Added episode (ID: {episode_id})")
    
    # Store two-pass artifacts if present
    extraction_json = analysis.get("_extraction_json")
    brief_markdown = analysis.get("_brief_markdown")
    analyzer_mode = "two_pass" if extraction_json else "legacy"
    analysis_cost_usd = analysis.get("_analysis_cost_usd")
    
    try:
        import json as _json
        from transcript_window import normalize_notable_quotes
        quotes = normalize_notable_quotes(analysis.get("notable_quotes"))
        
        import sqlite3 as _sqlite3
        _conn = _sqlite3.connect(str(DB_PATH))
        
        # Update notable_quotes and two-pass artifacts
        updates = ["analyzer_mode = ?"]
        params = [analyzer_mode]
        
        if quotes and episode_id:
            updates.append("notable_quotes = ?")
            params.append(_json.dumps(quotes))
        
        if extraction_json:
            updates.append("extraction_json = ?")
            params.append(extraction_json)
        
        if brief_markdown:
            updates.append("brief_markdown = ?")
            params.append(brief_markdown)
        
        if analysis_cost_usd is not None:
            updates.append("analysis_cost_usd = ?")
            params.append(analysis_cost_usd)
        
        params.append(episode_id)
        _conn.execute(
            f"UPDATE podcast_episodes SET {', '.join(updates)} WHERE id = ?",
            tuple(params),
        )
        _conn.commit()
        _conn.close()
        
        if extraction_json:
            print(f"    ✓ Stored two-pass artifacts (extraction + brief, cost=${analysis_cost_usd:.4f})" if analysis_cost_usd else "    ✓ Stored two-pass artifacts (extraction + brief)")
        
        # Write to two_pass_cache for future re-runs
        if extraction_json and episode_id:
            transcript_sha = analysis.get("_transcript_sha256")
            p1_in = analysis.get("_pass1_input_tokens", 0)
            p1_out = analysis.get("_pass1_output_tokens", 0)
            p2_in = analysis.get("_pass2_input_tokens", 0)
            p2_out = analysis.get("_pass2_output_tokens", 0)
            if transcript_sha:
                try:
                    from two_pass_analyzer import TwoPassAnalyzerCache
                    _cache = TwoPassAnalyzerCache()
                    _cache.put(
                        episode_id, transcript_sha, extraction_json, brief_markdown or "",
                        p1_in, p1_out, p2_in, p2_out
                    )
                    print(f"    ✓ Cached two-pass results (episode_id={episode_id}, sha={transcript_sha[:12]}...)")
                except Exception as _ce:
                    print(f"    Could not write to two_pass_cache: {_ce}")
    except Exception as _qe:
        print(f"    Could not store notable_quotes/artifacts: {_qe}")

    # Ingest guests/hosts into semantic layer (entities + appearances)
    from ingest_ai_analysis import upsert_entity, insert_appearance  # local import to avoid cycles

    guests = analysis.get('guests') or []
    hosts = analysis.get('hosts') or []

    for g in guests:
        name = (g.get('name') or '').strip()
        if not name:
            continue
        # Skip clearly placeholder-ish names (LLM extraction artifacts).
        if is_placeholder_person_name(name):
            continue
        if is_excluded_pundit_name(name):
            continue
        bio = g.get('bio') or None
        known_for = g.get('known_for') or None
        voice_tone = g.get('voice_tone') or None
        voice_style = g.get('voice_style') or None
        voice_delivery_notes = g.get('voice_delivery_notes') or None
        entity_id = upsert_entity(
            name=name,
            type_='person',
            bio=bio,
            known_for=known_for,
            voice_tone=voice_tone,
            voice_style=voice_style,
            voice_delivery_notes=voice_delivery_notes,
        )
        insert_appearance(
            entity_id=entity_id,
            source_type='podcast',
            source_id=episode_id,
            role='guest_primary',
            prominence=3,
        )

    for h in hosts:
        name = (h.get('name') or '').strip()
        if not name:
            continue
        # Skip placeholders for hosts too (prevents bogus pundits).
        if is_placeholder_person_name(name):
            continue
        if is_excluded_pundit_name(name):
            continue
        entity_id = upsert_entity(name=name, type_='person')
        insert_appearance(
            entity_id=entity_id,
            source_type='podcast',
            source_id=episode_id,
            role='host',
            prominence=1,
        )

    # Ingest emerging terms from AI into suggested_terms (Overton candidate pipeline)
    from term_alias_util import dedupe_emerging_terms

    source_context = f"{podcast_name} • {episode_title[:80]}"
    # Change 3: "last detected by" = the person who said the term (et["speaker"]),
    # never the episode guest list. Unknown -> blank (and a stale earlier speaker is cleared).
    from speaker_attribution import emerging_term_speaker, mention_scan_speakers
    for et in dedupe_emerging_terms(analysis.get("emerging_terms") or [], db):
        detected_by = emerging_term_speaker(et, analysis, podcast_name)
        term = (et.get("term") or "").strip()
        if not term:
            continue
        definition = (et.get("definition") or "").strip() or None
        investment_angle = (et.get("investment_angle") or "").strip() or None
        speaker_quote = (et.get("speaker_quote") or "").strip() or None
        if db.upsert_suggested_term_from_ai(
            term,
            definition,
            investment_angle,
            source_context,
            episode_id=episode_id,
            detected_by=detected_by,
            speaker_quote=speaker_quote,
            clear_speaker_if_none=True,
        ):
            print(f"    + Emerging term: {term[:50]}")

    # Recurring vocabulary: scan transcript for known Overton/suggested terms (per episode)
    try:
        from term_mention_scan import record_episode_mentions

        transcript_text = transcript_path.read_text(encoding="utf-8", errors="ignore")
        n_scan, scanned = record_episode_mentions(
            db,
            transcript=transcript_text,
            episode_id=episode_id,
            detected_by=emerging_term_speaker({}, analysis, podcast_name),
            speakers_by_term=mention_scan_speakers(analysis, podcast_name),
            clear_speaker_if_none=True,
        )
        if n_scan:
            print(f"    + Tracked term mentions ({n_scan}): {', '.join(scanned[:5])}" +
                  (f" +{n_scan - 5} more" if n_scan > 5 else ""))
    except Exception as exc:
        print(f"    ⚠ Term mention scan skipped: {exc}")

    # Store rss_guid and published_date from sidecar
    if episode_id and (rss_guid or sidecar.get('published_date')):
        try:
            import sqlite3 as _sqlite3
            _conn = _sqlite3.connect(str(DB_PATH))
            _conn.execute(
                "UPDATE podcast_episodes SET rss_guid=?, published_date=? WHERE id=?",
                (rss_guid or None, sidecar.get('published_date') or None, episode_id)
            )
            _conn.commit()
            _conn.close()
        except Exception as e:
            print(f"    ⚠ Could not store rss_guid: {e}")
    
    # Add ticker mentions
    ticker_mentions = analysis.get('ticker_mentions', [])
    added_count = 0
    
    for tm in ticker_mentions:
        try:
            mention = TickerMention(
                ticker=tm.get('ticker', 'UNKNOWN'),
                source_type='podcast',
                source_name=podcast_name,
                episode_title=episode.episode_title,
                context=tm.get('context', '')[:300],
                conviction_score=tm.get('conviction_score', 50),
                sentiment=tm.get('sentiment', 'neutral'),
                timeframe=tm.get('timeframe', 'medium_term'),
                is_contrarian=tm.get('is_contrarian', False),
                is_disruption_focused=tm.get('is_disruption_focused', False)
            )
            db.add_ticker_mention(mention)
            added_count += 1
        except Exception as e:
            print(f"    ⚠ Failed to add mention for {tm.get('ticker')}: {e}")
    
    print(f"    ✓ Added {added_count} ticker mentions")
    
    # Mark as processed
    mark_transcript_processed(transcript_path, episode_id)
    record_transcript_hash(content, episode_id, transcript_path)
    
    return episode_id


def _send_quota_alert(error_msg: str):
    """Log ONE alert on 429/insufficient_quota (log only; no iMessage)."""
    try:
        from auto_pipeline import send_notification
        send_notification("ANALYZER QUOTA ALERT",
                          f"Batch stopped due to rate limit / insufficient quota. {error_msg[:500]}", priority=1)
    except Exception as e:
        print(f"    ⚠ ANALYZER QUOTA ALERT (could not log): {e} | {error_msg[:500]}")


def process_all_transcripts() -> Dict[str, any]:
    """Process all unprocessed transcripts in the transcripts directory."""

    print("\n" + "="*60)
    print("Processing Podcast Transcripts with AI")
    print("="*60)

    from two_pass_analyzer import is_two_pass_enabled, InsufficientQuotaError

    two_pass_mode = is_two_pass_enabled()
    if two_pass_mode:
        print("  ANALYZER_MODE=two_pass: Using two-pass cost-efficient analyzer")
    else:
        print("  ANALYZER_MODE=legacy (default): Using single-pass gpt-5.5 analyzer")

    try:
        client_info = get_ai_client()
    except ProviderKeyMissingError as e:
        print(f"✗ Provider configuration error: {e}")
        return {'processed': 0, 'errors': 1, 'provider_error': str(e)}
    if not client_info:
        print("✗ No AI client available. Check your API keys.")
        return {'processed': 0, 'errors': 1}
    
    db = get_db()
    
    # Find all transcript files
    transcript_files = list(TRANSCRIPT_DIR.glob('*.txt'))
    print(f"Found {len(transcript_files)} transcript files")
    
    processed = 0
    skipped = 0
    errors = 0
    quota_stopped = False
    
    # Load existing analysis failures (if any)
    failures_path = STATE_DIR / "analysis_failures.json"
    try:
        if failures_path.exists():
            with open(failures_path, "r") as f:
                analysis_failures = json.load(f)
        else:
            analysis_failures = {}
    except Exception:
        analysis_failures = {}
    
    def record_failure(stem: str, code: str, detail: str):
        analysis_failures[stem] = {
            "last_failed_at": datetime.now().isoformat(),
            "reason_code": code,
            "reason_detail": detail,
        }
    
    for transcript_path in transcript_files:
        if quota_stopped:
            break
            
        if is_transcript_processed(transcript_path):
            skipped += 1
            continue
        
        try:
            episode_id = process_transcript_file(transcript_path, client_info, db)
            if episode_id:
                processed += 1
        except InsufficientQuotaError as e:
            msg = str(e)
            print(f"  ✗ QUOTA EXCEEDED - stopping batch: {msg}")
            _send_quota_alert(msg)
            quota_stopped = True
            record_failure(transcript_path.stem, "quota_exceeded", msg[:300])
            errors += 1
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            print(f"  ✗ Error processing {transcript_path.name}: {msg}")
            errors += 1
            stem = transcript_path.stem
            code = "analysis_error"
            record_failure(stem, code, msg[:300])
    
    # Persist failures, if any
    try:
        failures_path.parent.mkdir(parents=True, exist_ok=True)
        with open(failures_path, "w") as f:
            json.dump(analysis_failures, f, indent=2)
    except Exception as e:
        print(f"  ⚠ Could not write analysis_failures.json: {e}")

    print(f"\n✓ Transcript processing complete: {processed} new, {skipped} skipped, {errors} errors")
    return {
        'processed': processed,
        'skipped': skipped,
        'errors': errors
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Analyze transcripts")
    parser.add_argument(
        "--reanalyze-insight-ids",
        type=str,
        default="",
        help="Comma-separated latest_insights ids to rewrite in place",
    )
    args = parser.parse_args()
    if args.reanalyze_insight_ids.strip():
        from reanalyze_insights import reanalyze_insight_ids
        ids = [int(x.strip()) for x in args.reanalyze_insight_ids.split(",") if x.strip()]
        raise SystemExit(reanalyze_insight_ids(ids))
    result = process_all_transcripts()
    print(f"\nResults: {result}")
