#!/usr/bin/env python3
"""
Two-Pass Podcast Analyzer - Jared's cost-efficient design.

Pass 1 (gpt-5.4-nano): Extract structured intelligence from transcript
Pass 2 (gpt-5.4-mini): Synthesize REAL ALPHA brief from extraction only (never sees transcript)

Feature flag: ANALYZER_MODE=two_pass (default: legacy)

Waste guards:
- Cache by episode_id + transcript sha256 only (no prompt version). Do not add a
  prompt version to the key: that would invalidate the cache and regenerate old episodes.
- Stop batch on 429/insufficient_quota with single notification
- Log usage tokens per call
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from workspace_paths import DB_PATH
from speaker_attribution import (
    CLIP_RULES,
    EMERGING_TERM_SPEAKER_FIELD,
    HYPOTHETICAL_RULES,
    OUR_VOICE_WORDING_RULES,
    QUOTE_CHECK_RULES,
    SPEAKER_ATTRIBUTION_RULES,
    TITLE_AND_NOTES_NAME_RULES,
    episode_roster,
    is_host_panel_show,
    name_context_block,
    roster_block,
    show_roster,
    truncate_show_notes,
)

EXTRACTION_PROMPT_BASE = """
You are a high-quality research analyst processing a long-form podcast transcript.

Your job is NOT to summarize the conversation.

Instead, extract the information that could be useful for future research,
investment analysis, business decisions, or understanding important trends.

Identify:

1. Major claims made by the speakers
2. Evidence supporting those claims
3. Important statistics, numbers and estimates
4. Companies, stocks, technologies and industries mentioned
5. Predictions about the future
6. Catalysts
7. Risks and potential failure modes
8. Contrarian or non-consensus ideas
9. Investment opportunities
10. Investment threats
11. Important unanswered questions
12. Particularly insightful observations

For investment ideas, distinguish between:

FACT
OPINION
PREDICTION
SPECULATION

Do not blindly accept claims made by the speaker.

Return structured JSON.

The JSON should contain:

{
  "episode_summary": "...",
  "major_claims": [],
  "important_facts": [],
  "numbers": [],
  "companies_and_assets": [
    {
      "name": "Company Name",
      "ticker": "TICK",
      "claim": "What the speaker claims about this company",
      "evidence": "Supporting evidence from transcript",
      "key_quotes": [{"speaker": "Full Name, 'X (quoted by Y)', 'X (clip)', or '' if the speaker is unclear (never 'one host')", "quote": "Verbatim quote about this company, full sentence", "cue": "transcript words that identify the speaker"}],
      "falsification": "What would prove this claim wrong, with date/condition if stated"
    }
  ],
  "predictions": [],
  "catalysts": [],
  "risks": [],
  "investment_ideas": [],
  "contrarian_ideas": [],
  "unanswered_questions": [],
  "high_value_quotes": [],
  "guests": [{"name": "Full Name", "role": "guest", "bio": "...", "intro_cue": "transcript words that introduce them live"}],
  "hosts": [],
  "falsification_tracks": ["Track 1: What would prove the overall thesis wrong", "Track 2: ..."]
}

"""

_EXTRACTION_PROMPT_SUFFIX_TEMPLATE = """

SPEAKER ATTRIBUTION RULES:
- For high_value_quotes, name the speaker using the show-notes guest list and the cue rules below. Never write "one host". If the speaker is unclear, leave speaker as "" (neutral, no quote label).
- Credit a solo essay or monologue's author by name.
- Use the KNOWN SPEAKERS / SHOW ROSTER spellings above when the speaker is identifiable. Prefer official-bio and show-notes spellings over ASR.
- For guests, include: {"name": "Full Name", "role": "guest", "bio": "Brief bio if mentioned", "intro_cue": "transcript words that introduce them live"}
- For hosts, include: {"name": "Full Name", "role": "host"}

{SPEAKER_ATTRIBUTION_RULES}\n{CLIP_RULES}\nCLAIM WORDING:\n{HYPOTHETICAL_RULES}
HIGH_VALUE_QUOTES RULES:
- Extract 5-8 high-value quotes from the transcript.
- Each quote MUST be: verbatim from the transcript, a complete self-contained sentence or sentences (15-60 words), and carry a specific claim, number, prediction, or contrarian view.
- Do NOT pick fragments, filler phrases, or generic statements that could apply to any podcast.
- Prefer quotes with: specific numbers/percentages, named companies, concrete predictions, contrarian positions, or testable claims.
- Format: {"speaker": "Full Name", "quote": "Exact verbatim quote 15-60 words", "cue": "transcript words that identify the speaker"}
- NEVER attribute a host's words to the guest or vice versa.
- {QUOTE_CHECK_RULES}
NUMBERS FILTER:
- For numbers[], include only investment-relevant statistics: revenue, market size, growth rates, valuations, dates/timelines, percentages.
- EXCLUDE event logistics like broadcast times, masterclass schedules, Patreon amounts, episode numbers, or self-promotional timestamps.

COMPANIES_AND_ASSETS RULES:
- For each company or asset discussed with substance, include:
  - key_quotes: 1-3 verbatim quotes about this company from the transcript, each with {speaker, quote}. Use the KNOWN SPEAKERS list. Full sentences, 15-60 words.
  - falsification: What would prove the speaker's thesis about this company wrong? If the speaker states a date or condition, include it. If not stated, describe what evidence would falsify the claim.

FALSIFICATION_TRACKS:
- Include 3-5 top-level falsification tracks that would disprove the episode's overall thesis. Each track needs a date or "by <date>", a numeric threshold, and the named source that would grade it (e.g. 10-Q, 8-K, EIA, FERC docket).
- Be specific: include timeframes, metrics, or observable conditions where stated or inferable.
- Example: "If HBM supply exceeds demand by Q3 2027, the capacity shortage thesis fails."

Transcript:

"""

EXTRACTION_PROMPT_SUFFIX = (
    _EXTRACTION_PROMPT_SUFFIX_TEMPLATE
    .replace("{SPEAKER_ATTRIBUTION_RULES}", SPEAKER_ATTRIBUTION_RULES)
    .replace("{CLIP_RULES}", CLIP_RULES)
    .replace("{HYPOTHETICAL_RULES}", HYPOTHETICAL_RULES)
    .replace("{QUOTE_CHECK_RULES}", QUOTE_CHECK_RULES)
)


SYNTHESIS_PROMPT = """
You are the senior analyst of an investment research team.

You have been given structured intelligence extracted from a podcast.

Your job is to produce a concise but deep "REAL ALPHA" briefing.

Do NOT simply repeat the podcast.

Separate:

FACTS
from
SPEAKER OPINIONS
from
YOUR INFERENCES.

Identify ideas that could actually affect an investor's thinking.

For every investment idea, consider:

• What is the thesis?
• Why now?
• What is the catalyst?
• What could prove the thesis wrong?
• What is the likely time horizon?
• What evidence supports it?
• Is the idea already consensus?
• What would create an information advantage?

Be skeptical.

If the speaker makes a weak argument, say so.

If the podcast contains no meaningful investment insight, explicitly say that.

__OUR_VOICE_WORDING_RULES__
Produce ALL of the following sections (do not skip any):

# REAL ALPHA — PODCAST INTELLIGENCE BRIEF

## Executive Take

## 10 Most Important Ideas

## Investment Implications

### Bullish
### Bearish
### Watch

## Numbers Worth Remembering

## Companies / Assets Mentioned

## Contrarian / Non-Consensus Ideas

## What the Speaker May Be Wrong About

## Action Items

## Independent Analyst Take

## Confidence

You MUST complete all sections above. Do not truncate or stop early.

Here is the extracted intelligence:

"""
SYNTHESIS_PROMPT = SYNTHESIS_PROMPT.replace("__OUR_VOICE_WORDING_RULES__", OUR_VOICE_WORDING_RULES)


SITE_CONTRACT_PROMPT = """
Based on the podcast extraction data below, produce a JSON object with these site-contract fields.

RULES:
- For notable_quotes: Select the 3 MOST INSIGHTFUL quotes from high_value_quotes — those with specific claims, numbers, or contrarian views. Do NOT just pick the first 3. Keep them verbatim with the speaker label EXACTLY as the extraction gives it (including "(clip)" or "(quoted by ...)"). NEVER attribute a host's words to the guest. Never write "one host". If the extraction gives no speaker, use neutral wording with no quote label (leave speaker as "").
- Use the extraction's guests and hosts fields for those fields. Never list clip voices, quoted people or people only mentioned as guests.
- SPEAKERS IN SUMMARY AND key_takeaways: name the speaker for every claim and quote, using the extraction's guests and hosts and the show-notes guest list. Never move a claim from one person to another, never credit the person who asked the question, and keep each side of a disagreement with its own speaker. Never write "one host". If the extraction gives no speaker, use neutral wording with no quote label. Credit a solo essay or monologue's author by name. Keep figures and nouns exactly as in the source. Write complete sentences; do not truncate a sentence. A host relaying someone else's words or view: write "X raises Y's warning" or "X, quoting Y, said", not "X argues".
__HYPOTHETICAL_RULES__
__OUR_VOICE_WORDING_RULES__- For sentiment, default to "neutral". Use bullish/bearish ONLY when the speaker explicitly states a direction.
- For key_tickers and ticker_mentions: ONLY include a ticker when the speaker ACTUALLY DISCUSSED that company with investment-relevant substance (claims, numbers, catalysts, risks) as shown in the extraction's companies_and_assets, major_claims, investment_ideas, or risks. Do NOT invent "comparison points" or add tickers the speaker never discussed. If unsure, omit.
- For ticker_mentions: The context must describe what the SPEAKER said about that company, not what you infer. If there is no speaker quote or claim about that company in the extraction, do not include it.

Return ONLY this JSON object:
{
  "summary": "3-5 paragraph recap of the actual argument, numbers, dates, disagreements, predictions",
  "key_takeaways": ["5-7 bullets, each one specific claim, credited to the speaker the extraction names for it; if the speaker is unclear, use neutral wording with no quote label"],
  "investment_thesis": "ONE sentence under 40 words stating the episode's single most important specific claim",
  "sentiment": "neutral|bullish|bearish",
  "notable_quotes": [{"speaker": "Speaker label exactly as in the extraction", "quote": "Verbatim 15-60 words, the 3 most insightful"}],
  "key_tickers": ["GOOGL"],
  "ticker_mentions": [{"ticker": "GOOGL", "context": "What the SPEAKER said about this company (from extraction)", "sentiment": "neutral", "conviction_score": 75, "timeframe": "medium_term", "is_contrarian": false, "is_disruption_focused": false}],
  "emerging_terms": [{"term": "Term Name", "definition": "1-2 sentences", "investment_angle": "Why it matters", "speaker_quote": "Short verbatim line copied from a quote in the extraction", "speaker": "__TERM_SPEAKER__"}],
  "guests": [{"name": "Full Name", "role": "guest", "bio": "1-2 sentences", "intro_cue": "copied from the extraction"}],
  "hosts": [{"name": "Full Name", "role": "host"}]
}

Extraction data:
"""
SITE_CONTRACT_PROMPT = (
    SITE_CONTRACT_PROMPT
    .replace("__HYPOTHETICAL_RULES__", HYPOTHETICAL_RULES)
    .replace("__OUR_VOICE_WORDING_RULES__", OUR_VOICE_WORDING_RULES)
    .replace("__TERM_SPEAKER__", EMERGING_TERM_SPEAKER_FIELD)
)


PASS1_MODEL = "gpt-5.4-nano"
PASS2_MODEL = "gpt-5.4-mini"

CHUNK_TOKEN_BUDGET = 350_000

PREFERRED_SHARE_CLASS = {
    "alphabet inc": "GOOGL",
    "fox corporation": "FOXA",
    "news corporation": "NWSA",
}

COMPANY_TO_TICKER = {
    "alphabet": "GOOGL",
    "google": "GOOGL",
    "google x": "GOOGL",
    "x (the moonshot factory)": "GOOGL",
    "waymo": "GOOGL",
    "google brain": "GOOGL",
    "deepmind": "GOOGL",
    "youtube": "GOOGL",
    "nvidia": "NVDA",
    "apple": "AAPL",
    "microsoft": "MSFT",
    "tesla": "TSLA",
    "amazon": "AMZN",
    "meta": "META",
    "facebook": "META",
    "instagram": "META",
    "whatsapp": "META",
    "coinbase": "COIN",
    "bitcoin": "BTC",
    "microstrategy": "MSTR",
    "netflix": "NFLX",
    "salesforce": "CRM",
    "oracle": "ORCL",
    "ibm": "IBM",
    "intel": "INTC",
    "amd": "AMD",
    "qualcomm": "QCOM",
    "broadcom": "AVGO",
    "palantir": "PLTR",
    "snowflake": "SNOW",
    "uber": "UBER",
    "lyft": "LYFT",
    "airbnb": "ABNB",
    "openai": "MSFT",
    "anthropic": "GOOGL",
}

TICKER_TO_COMPANIES = {}
for company, ticker in COMPANY_TO_TICKER.items():
    if ticker not in TICKER_TO_COMPANIES:
        TICKER_TO_COMPANIES[ticker] = []
    TICKER_TO_COMPANIES[ticker].append(company)

ANALOGY_PHRASES = [
    "skunk works",
    "like lockheed",
    "similar to",
    "reminds me of",
    "analogy",
    "comparable to",
    "the way that",
]

KNOWN_HOSTS = {
    # Keyed by the real feed names (podcast_episodes.podcast_name). Panel-show rosters
    # live in speaker_attribution.py; get_known_hosts() also matches name variants.
    "Moonshots with Peter Diamandis": show_roster("Moonshots with Peter Diamandis"),
    "Monetary Matters with Jack Farley": ["Jack Farley"],
    "The a16z Show": [],
    "a16z Live": [],
    "All-In with Chamath, Jason, Sacks & Friedberg": show_roster("All-In"),
    "All-In Podcast": show_roster("All-In"),
}


def get_known_hosts(podcast_name: str, show_notes: str = "") -> List[str]:
    """Host roster for a show: panel-show roster (narrowed by show notes) or KNOWN_HOSTS."""
    roster = episode_roster(podcast_name or "", show_notes)
    if roster:
        return roster
    return list(KNOWN_HOSTS.get(podcast_name or "", []))


class InsufficientQuotaError(Exception):
    """Raised on 429 / insufficient_quota to signal batch stop."""
    pass


def extract_guest_names_from_title(episode_title: str) -> List[str]:
    """Extract guest names from episode title patterns like 'Guest Name: Topic' or 'Guest's Topic'."""
    import re
    guests = []
    
    patterns = [
        r"^([A-Z][a-z]+ [A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)[:\s]+",
        r"^([A-Z][a-z]+'s [A-Z][a-z]+ [A-Z][a-z]+)[:\s]+",
        r"(?:with|featuring|ft\.?|&)\s+([A-Z][a-z]+ [A-Z][a-z]+)",
        r"([A-Z][a-z]+ [A-Z][a-z]+)(?:'s|:)",
    ]
    
    title = episode_title.split("|")[0].strip()
    
    known_title_patterns = [
        (r"Google X's (Astro Teller)", "Astro Teller"),
        (r"([A-Z][a-z]+ [A-Z][a-z]+) on ", None),
        (r"([A-Z][a-z]+ [A-Z][a-z]+): ", None),
    ]
    
    for pattern, fixed_name in known_title_patterns:
        match = re.search(pattern, title)
        if match:
            name = fixed_name or match.group(1)
            if name and len(name.split()) >= 2:
                guests.append(name)
                break
    
    return guests


def collapse_share_class(ticker: str) -> str:
    """Collapse share classes to preferred ticker (GOOG → GOOGL)."""
    ticker = ticker.upper().strip()
    
    share_class_map = {
        "GOOG": "GOOGL",
        "FOXB": "FOXA",
        "NWSB": "NWSA",
        "BRK.B": "BRK.A",
    }
    
    return share_class_map.get(ticker, ticker)


FILLER_CONTEXT_PHRASES = [
    "not a core topic",
    "not the main topic",
    "not the focus",
    "not central",
    "comparison point",
    "natural comparison",
    "benchmark",
    "for reference",
    "as a reference",
    "for context",
    "worth noting",
    "tangentially",
    "indirectly relevant",
    "not directly discussed",
]


def filter_substantive_tickers(
    ticker_mentions: List[Dict],
    companies_and_assets: List[str],
    major_claims: List[str] = None,
    investment_ideas: List[str] = None,
) -> List[Dict]:
    """Filter ticker mentions to only those with substantive speaker discussion.
    
    A ticker is substantive ONLY if:
    - A company that maps to that ticker appears in companies_and_assets, major_claims, or investment_ideas
    
    Drops:
    - Tickers with "no substantive discussion" or filler phrases
    - Tickers mentioned only as analogies (e.g., "like Skunk Works" for LMT)
    - Tickers the model invents as "comparison points" but the speaker never discussed
    """
    if not ticker_mentions:
        return []
    
    companies_text = ""
    for c in (companies_and_assets or []):
        if isinstance(c, str):
            companies_text += " " + c.lower()
        elif isinstance(c, dict):
            companies_text += " " + (c.get("name") or c.get("ticker") or "").lower()
    
    claims_text = " ".join(str(c).lower() for c in (major_claims or []))
    ideas_text = " ".join(str(i).lower() for i in (investment_ideas or []))
    all_text = companies_text + " " + claims_text + " " + ideas_text
    
    filtered = []
    seen_tickers = set()
    
    for tm in ticker_mentions:
        ticker = collapse_share_class(tm.get("ticker") or "")
        if not ticker or ticker in seen_tickers:
            continue
        
        context = (tm.get("context") or "").strip()
        context_lower = context.lower()
        
        no_discussion_phrases = [
            "no substantive discussion",
            "not discussed",
            "not mentioned",
            "passing mention",
            "briefly mentioned",
            "not analyzed",
        ]
        if any(phrase in context_lower for phrase in no_discussion_phrases):
            continue
        
        if any(phrase in context_lower for phrase in FILLER_CONTEXT_PHRASES):
            continue
        
        company_names = TICKER_TO_COMPANIES.get(ticker, [])
        ticker_in_extraction = any(cn in all_text for cn in company_names)
        
        if not ticker_in_extraction:
            ticker_in_extraction = ticker.lower() in all_text
        
        is_analogy_only = any(phrase in context_lower for phrase in ANALOGY_PHRASES)
        if is_analogy_only:
            continue
        
        if ticker_in_extraction:
            tm_copy = dict(tm)
            tm_copy["ticker"] = ticker
            filtered.append(tm_copy)
            seen_tickers.add(ticker)
    
    return filtered


def build_extraction_prompt(
    transcript: str,
    podcast_name: str = "",
    episode_title: str = "",
    episode_date: str = "",
    guest_names: List[str] = None,
    host_names: List[str] = None,
    show_notes: str = "",
) -> str:
    """Build the full extraction prompt with episode metadata for speaker attribution."""
    
    metadata_block = ""
    notes = truncate_show_notes(show_notes)

    if podcast_name or episode_title or episode_date or notes:
        metadata_block += "EPISODE METADATA:\n"
        if podcast_name:
            metadata_block += f"- Podcast: {podcast_name}\n"
        if episode_title:
            metadata_block += f"- Episode Title: {episode_title}\n"
        if episode_date:
            metadata_block += f"- Episode Date: {episode_date}\n"
        if notes:
            metadata_block += "- Show notes (feed description):\n" + notes + "\n"
        metadata_block += "\n"
    
    panel_show = is_host_panel_show(podcast_name)
    # Change 5: never take guests from the title on host-panel shows. Elsewhere a
    # title name is only a spelling hint; the transcript must introduce the guest.
    all_guests = [] if panel_show else list(guest_names or [])
    title_hint = []
    if not all_guests and not panel_show:
        title_hint = extract_guest_names_from_title(episode_title or "")
    
    all_hosts = list(host_names or [])
    if not all_hosts and podcast_name:
        all_hosts = get_known_hosts(podcast_name, show_notes)
    
    if panel_show:
        metadata_block += roster_block(podcast_name, show_notes) + "\n"
    elif all_guests or all_hosts or title_hint:
        metadata_block += "KNOWN SPEAKERS (use these spellings for attribution when the transcript gives a cue):\n"
        for g in all_guests:
            metadata_block += f"- Guest: {g}\n"
        for g in title_hint:
            metadata_block += f"- Possibly a guest (named in the title; list as a guest ONLY if the transcript introduces them): {g}\n"
        for h in all_hosts:
            metadata_block += f"- Host: {h}\n"
        metadata_block += "\n"
    
    prompt = EXTRACTION_PROMPT_BASE
    if metadata_block:
        prompt += metadata_block
    prompt += TITLE_AND_NOTES_NAME_RULES + "\n"
    prompt += EXTRACTION_PROMPT_SUFFIX
    prompt += transcript
    
    return prompt


class TwoPassAnalyzerCache:
    """SQLite-backed cache for extraction results by episode_id + transcript sha256.

    The key is only those two fields. Do not add a prompt version: a key change
    would miss existing rows and re-analyze (regenerate) cached old episodes.
    """
    
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self._ensure_table()
    
    def _ensure_table(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS two_pass_cache (
                episode_id INTEGER NOT NULL,
                transcript_sha256 TEXT NOT NULL,
                extraction_json TEXT,
                brief_markdown TEXT,
                pass1_input_tokens INTEGER,
                pass1_output_tokens INTEGER,
                pass2_input_tokens INTEGER,
                pass2_output_tokens INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (episode_id, transcript_sha256)
            )
        """)
        conn.commit()
        conn.close()
    
    def get(self, episode_id: int, transcript_sha256: str) -> Optional[Dict]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM two_pass_cache WHERE episode_id = ? AND transcript_sha256 = ?",
            (episode_id, transcript_sha256)
        ).fetchone()
        conn.close()
        if row:
            return dict(row)
        return None
    
    def put(
        self,
        episode_id: int,
        transcript_sha256: str,
        extraction_json: str,
        brief_markdown: str,
        pass1_input_tokens: int = 0,
        pass1_output_tokens: int = 0,
        pass2_input_tokens: int = 0,
        pass2_output_tokens: int = 0,
    ):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(
            """
            INSERT OR REPLACE INTO two_pass_cache
            (episode_id, transcript_sha256, extraction_json, brief_markdown,
             pass1_input_tokens, pass1_output_tokens, pass2_input_tokens, pass2_output_tokens)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (episode_id, transcript_sha256, extraction_json, brief_markdown,
             pass1_input_tokens, pass1_output_tokens, pass2_input_tokens, pass2_output_tokens)
        )
        conn.commit()
        conn.close()


def transcript_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_for_quote_match(text: str) -> str:
    """Normalize text for fuzzy quote matching: lowercase, collapse whitespace, strip punctuation."""
    import re
    text = text.lower()
    text = re.sub(r"[''""\"']", "", text)
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def quote_match_score(quote: str, transcript: str) -> float:
    """Return the best normalized sliding-window similarity for ``quote``."""
    from difflib import SequenceMatcher

    norm_quote = normalize_for_quote_match(quote)
    norm_transcript = normalize_for_quote_match(transcript)
    if not norm_quote or not norm_transcript:
        return 0.0
    if norm_quote in norm_transcript:
        return 1.0

    quote_words = norm_quote.split()
    transcript_words = norm_transcript.split()
    if not quote_words or not transcript_words:
        return 0.0

    best_ratio = 0.0
    base = len(quote_words)
    sizes = {max(1, int(base * 0.8)), base, max(1, int(base * 1.3))}

    # Comparing every character window in a long transcript is prohibitively
    # slow at publish time. Anchor candidate windows on the longest quote words;
    # near-verbatim ASR variants still share several such words.
    positions: dict[str, list[int]] = {}
    for index, word in enumerate(transcript_words):
        positions.setdefault(word, []).append(index)
    anchors = sorted(
        ((len(word), q_index, word) for q_index, word in enumerate(quote_words) if len(word) >= 3),
        reverse=True,
    )[:5]
    starts: set[int] = set()
    for _length, q_index, word in anchors:
        for t_index in positions.get(word, []):
            estimated = t_index - q_index
            starts.update(range(max(0, estimated - 2), estimated + 3))
    if not starts:
        # All useful anchor words may carry an ASR typo. Find close token
        # anchors only in this fallback path, then score their local windows.
        for q_index, q_word in enumerate(quote_words):
            if len(q_word) < 3:
                continue
            for t_index, t_word in enumerate(transcript_words):
                if abs(len(q_word) - len(t_word)) > 2:
                    continue
                if SequenceMatcher(None, q_word, t_word).ratio() >= 0.7:
                    estimated = t_index - q_index
                    starts.update(range(max(0, estimated - 2), estimated + 3))
        if not starts:
            return 0.0

    for window_size in sorted(s for s in sizes if s <= len(transcript_words)):
        for i in starts:
            if i < 0 or i + window_size > len(transcript_words):
                continue
            window = " ".join(transcript_words[i:i + window_size])
            best_ratio = max(best_ratio, SequenceMatcher(None, norm_quote, window).ratio())
    return best_ratio


def quote_in_transcript(quote: str, transcript: str, threshold: float = 0.85) -> bool:
    """Check if a quote appears in the transcript with fuzzy matching.
    
    Uses normalized text and sliding window matching.
    Returns True if quote matches any window with similarity >= threshold.
    """
    norm_quote = normalize_for_quote_match(quote)
    if not norm_quote or len(norm_quote) < 20:
        return True
    return quote_match_score(quote, transcript) >= threshold


def validate_extraction_quotes_against_transcript(
    extraction: Dict,
    transcript: str,
    threshold: float = 0.85,
) -> Tuple[Dict, int, int]:
    """Validate and filter extraction quotes against the transcript.
    
    Checks high_value_quotes and companies_and_assets[].key_quotes.
    Drops quotes that don't pass fuzzy matching.
    
    Returns: (filtered_extraction, passed_count, dropped_count)
    """
    passed = 0
    dropped = 0
    
    filtered_hvq = []
    for q in extraction.get("high_value_quotes", []):
        if isinstance(q, dict) and q.get("quote"):
            if quote_in_transcript(q["quote"], transcript, threshold):
                filtered_hvq.append(q)
                passed += 1
            else:
                dropped += 1
        else:
            filtered_hvq.append(q)
    
    filtered_companies = []
    for ca in extraction.get("companies_and_assets", []):
        if isinstance(ca, dict):
            filtered_kq = []
            for kq in ca.get("key_quotes", []):
                if isinstance(kq, dict) and kq.get("quote"):
                    if quote_in_transcript(kq["quote"], transcript, threshold):
                        filtered_kq.append(kq)
                        passed += 1
                    else:
                        dropped += 1
                else:
                    filtered_kq.append(kq)
            ca_copy = dict(ca)
            ca_copy["key_quotes"] = filtered_kq
            filtered_companies.append(ca_copy)
        else:
            filtered_companies.append(ca)
    
    filtered = dict(extraction)
    filtered["high_value_quotes"] = filtered_hvq
    filtered["companies_and_assets"] = filtered_companies
    
    return filtered, passed, dropped


def soundex(name: str) -> str:
    """Compute Soundex code for a name."""
    if not name:
        return ""
    
    name = name.upper()
    name = "".join(c for c in name if c.isalpha())
    if not name:
        return ""
    
    soundex_map = {
        'B': '1', 'F': '1', 'P': '1', 'V': '1',
        'C': '2', 'G': '2', 'J': '2', 'K': '2', 'Q': '2', 'S': '2', 'X': '2', 'Z': '2',
        'D': '3', 'T': '3',
        'L': '4',
        'M': '5', 'N': '5',
        'R': '6',
    }
    
    first_letter = name[0]
    codes = [soundex_map.get(c, '0') for c in name[1:]]
    
    deduped = []
    prev = soundex_map.get(first_letter, '0')
    for code in codes:
        if code != '0' and code != prev:
            deduped.append(code)
        prev = code
    
    result = first_letter + "".join(deduped)
    result = (result + "000")[:4]
    
    return result


def get_phonetic_key(name: str) -> str:
    """Get phonetic key using Soundex."""
    return soundex(name)


def fuzzy_name_match(name1: str, name2: str, threshold: float = 0.65) -> bool:
    """Check if two names match fuzzy (surname + phonetic + edit distance)."""
    from difflib import SequenceMatcher
    
    n1 = name1.lower().strip()
    n2 = name2.lower().strip()
    
    if n1 == n2:
        return True
    
    parts1 = n1.split()
    parts2 = n2.split()
    surname1 = parts1[-1] if parts1 else ""
    surname2 = parts2[-1] if parts2 else ""
    
    if surname1 and surname2:
        surname_ratio = SequenceMatcher(None, surname1, surname2).ratio()
        if surname_ratio >= 0.7:
            return True
        
        soundex1 = soundex(surname1)
        soundex2 = soundex(surname2)
        if soundex1 and soundex2 and soundex1 == soundex2:
            return True
        
        first_two_1 = surname1[:2] if len(surname1) >= 2 else surname1
        first_two_2 = surname2[:2] if len(surname2) >= 2 else surname2
        if first_two_1 == first_two_2 and surname_ratio >= 0.5:
            return True
    
    ratio = SequenceMatcher(None, n1, n2).ratio()
    return ratio >= threshold


def canonicalize_speaker(
    speaker: str,
    known_hosts: List[str],
    known_guests: List[str],
) -> Optional[str]:
    """Map a speaker name to the canonical known name.
    
    Uses fuzzy matching on surname and phonetic similarity.
    Returns canonical name or None if no match found.
    """
    if not speaker or speaker.lower() in ("host", "guest", "speaker", "unidentified"):
        return None
    
    for known in known_guests + known_hosts:
        if fuzzy_name_match(speaker, known):
            return known
    
    return None


def canonicalize_extraction_speakers(
    extraction: Dict,
    known_hosts: List[str],
    known_guests: List[str],
) -> Tuple[Dict, int, int]:
    """Canonicalize all speaker names in extraction to known hosts/guests.
    
    Drops quotes whose speakers can't be mapped.
    Returns (filtered_extraction, canonicalized_count, dropped_count).
    """
    canonicalized = 0
    dropped = 0
    
    filtered_hvq = []
    for q in extraction.get("high_value_quotes", []):
        if isinstance(q, dict) and q.get("speaker"):
            canonical = canonicalize_speaker(q["speaker"], known_hosts, known_guests)
            if canonical:
                q_copy = dict(q)
                if q_copy["speaker"] != canonical:
                    canonicalized += 1
                q_copy["speaker"] = canonical
                filtered_hvq.append(q_copy)
            else:
                dropped += 1
        else:
            filtered_hvq.append(q)
    
    filtered_companies = []
    for ca in extraction.get("companies_and_assets", []):
        if isinstance(ca, dict):
            filtered_kq = []
            for kq in ca.get("key_quotes", []):
                if isinstance(kq, dict) and kq.get("speaker"):
                    canonical = canonicalize_speaker(kq["speaker"], known_hosts, known_guests)
                    if canonical:
                        kq_copy = dict(kq)
                        if kq_copy["speaker"] != canonical:
                            canonicalized += 1
                        kq_copy["speaker"] = canonical
                        filtered_kq.append(kq_copy)
                    else:
                        dropped += 1
                else:
                    filtered_kq.append(kq)
            ca_copy = dict(ca)
            ca_copy["key_quotes"] = filtered_kq
            filtered_companies.append(ca_copy)
        else:
            filtered_companies.append(ca)
    
    filtered = dict(extraction)
    filtered["high_value_quotes"] = filtered_hvq
    filtered["companies_and_assets"] = filtered_companies
    
    return filtered, canonicalized, dropped


PROPER_NOUN_CORRECTIONS = {
    "straight of hormuz": "Strait of Hormuz",
    "straight-of-harm": "Strait of Hormuz",
    "straight of harm": "Strait of Hormuz",
    "strait of harm": "Strait of Hormuz",
    "hormuz strait": "Strait of Hormuz",
    "red sea": "Red Sea",
    "cape of good hope": "Cape of Good Hope",
    "suez canal": "Suez Canal",
    "panama canal": "Panama Canal",
    "persian gulf": "Persian Gulf",
}


def load_term_aliases() -> Dict[str, str]:
    """Load term aliases from term_aliases.json."""
    aliases_path = Path(__file__).parent / "term_aliases.json"
    corrections = {}
    if aliases_path.exists():
        try:
            data = json.loads(aliases_path.read_text())
            for merge in data.get("merges", []):
                canonical = merge.get("canonical", "")
                for alias in merge.get("aliases", []):
                    corrections[alias.lower()] = canonical
        except Exception:
            pass
    return corrections


def correct_proper_nouns_in_quote(
    quote: str,
    known_entities: List[str] = None,
) -> Tuple[str, List[str]]:
    """Correct garbled proper nouns in a quote.
    
    Uses a narrow correction set: PROPER_NOUN_CORRECTIONS, term_aliases.json,
    and known entities from the extraction.
    
    Returns (corrected_quote, list_of_corrections_made).
    """
    import re
    
    corrections_made = []
    corrected = quote
    
    all_corrections = dict(PROPER_NOUN_CORRECTIONS)
    all_corrections.update(load_term_aliases())
    
    for garbled, canonical in all_corrections.items():
        pattern = re.compile(re.escape(garbled), re.IGNORECASE)
        if pattern.search(corrected):
            new_corrected = pattern.sub(canonical, corrected)
            if new_corrected != corrected:
                corrections_made.append(f"'{garbled}' → '{canonical}'")
                corrected = new_corrected
    
    return corrected, corrections_made


def correct_extraction_quotes(
    extraction: Dict,
    known_entities: List[str] = None,
) -> Tuple[Dict, List[Dict]]:
    """Correct proper nouns in all quotes in the extraction.
    
    Returns (corrected_extraction, list of {original, corrected, corrections} dicts).
    """
    all_corrections = []
    
    corrected_hvq = []
    for q in extraction.get("high_value_quotes", []):
        if isinstance(q, dict) and q.get("quote"):
            corrected, changes = correct_proper_nouns_in_quote(q["quote"], known_entities)
            q_copy = dict(q)
            if changes:
                all_corrections.append({
                    "original": q["quote"],
                    "corrected": corrected,
                    "changes": changes,
                    "speaker": q.get("speaker", ""),
                })
            q_copy["quote"] = corrected
            corrected_hvq.append(q_copy)
        else:
            corrected_hvq.append(q)
    
    corrected_companies = []
    for ca in extraction.get("companies_and_assets", []):
        if isinstance(ca, dict):
            corrected_kq = []
            for kq in ca.get("key_quotes", []):
                if isinstance(kq, dict) and kq.get("quote"):
                    corrected, changes = correct_proper_nouns_in_quote(kq["quote"], known_entities)
                    kq_copy = dict(kq)
                    if changes:
                        all_corrections.append({
                            "original": kq["quote"],
                            "corrected": corrected,
                            "changes": changes,
                            "speaker": kq.get("speaker", ""),
                        })
                    kq_copy["quote"] = corrected
                    corrected_kq.append(kq_copy)
                else:
                    corrected_kq.append(kq)
            ca_copy = dict(ca)
            ca_copy["key_quotes"] = corrected_kq
            corrected_companies.append(ca_copy)
        else:
            corrected_companies.append(ca)
    
    corrected = dict(extraction)
    corrected["high_value_quotes"] = corrected_hvq
    corrected["companies_and_assets"] = corrected_companies
    
    return corrected, all_corrections


def chunk_transcript(text: str, max_tokens: int = CHUNK_TOKEN_BUDGET) -> List[str]:
    """Split transcript into chunks if it exceeds token budget.
    
    Returns list of chunks. For transcripts under budget, returns single-element list.
    Uses approximate 4 chars/token heuristic for speed.
    """
    approx_chars = max_tokens * 4
    if len(text) <= approx_chars:
        return [text]
    
    chunks = []
    words = text.split()
    current_chunk = []
    current_len = 0
    
    for word in words:
        word_len = len(word) + 1
        if current_len + word_len > approx_chars and current_chunk:
            chunks.append(" ".join(current_chunk))
            current_chunk = [word]
            current_len = word_len
        else:
            current_chunk.append(word)
            current_len += word_len
    
    if current_chunk:
        chunks.append(" ".join(current_chunk))
    
    return chunks


def merge_extractions(extractions: List[Dict]) -> Dict:
    """Deterministically merge multiple chunk extractions.
    
    Deduplicates by content similarity. No LLM call.
    """
    if len(extractions) == 1:
        return extractions[0]
    
    merged = {
        "episode_summary": "",
        "major_claims": [],
        "important_facts": [],
        "numbers": [],
        "companies_and_assets": [],
        "predictions": [],
        "catalysts": [],
        "risks": [],
        "investment_ideas": [],
        "contrarian_ideas": [],
        "unanswered_questions": [],
        "high_value_quotes": [],
    }
    
    seen_strings: Dict[str, set] = {k: set() for k in merged if isinstance(merged[k], list)}
    
    summaries = []
    for ext in extractions:
        if ext.get("episode_summary"):
            summaries.append(ext["episode_summary"])
        
        for key in merged:
            if key == "episode_summary":
                continue
            items = ext.get(key) or []
            for item in items:
                if isinstance(item, dict):
                    item_key = json.dumps(item, sort_keys=True)
                else:
                    item_key = str(item).lower().strip()
                
                if item_key not in seen_strings[key]:
                    seen_strings[key].add(item_key)
                    merged[key].append(item)
    
    merged["episode_summary"] = " ".join(summaries)
    
    return merged


def call_openai_json(
    client,
    model: str,
    prompt: str,
    system_prompt: str = "You are a precise financial analyst. Return only valid JSON.",
) -> Tuple[Dict, int, int]:
    """Call OpenAI with JSON mode. Returns (parsed_json, input_tokens, output_tokens).
    
    Raises InsufficientQuotaError on 429/insufficient_quota.
    """
    from openai import RateLimitError
    
    try:
        from openai_flex import create_chat
        response, _tier = create_chat(
            client,
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt}
            ],
            response_format={"type": "json_object"},
            max_completion_tokens=16000,
        )
    except RateLimitError as e:
        from openai_flex import is_flex_unavailable
        if not is_flex_unavailable(e) and ("insufficient_quota" in str(e).lower() or "429" in str(e)):
            raise InsufficientQuotaError(f"Rate limit / quota exceeded: {e}")
        raise
    
    content = response.choices[0].message.content or ""
    content = content.strip()
    
    if content.startswith("```json"):
        content = content[7:]
    if content.startswith("```"):
        content = content[3:]
    if content.endswith("```"):
        content = content[:-3]
    content = content.strip()
    
    usage = response.usage
    input_tokens = usage.prompt_tokens if usage else 0
    output_tokens = usage.completion_tokens if usage else 0
    
    parsed = json.loads(content)
    return parsed, input_tokens, output_tokens


def call_openai_text(
    client,
    model: str,
    prompt: str,
    system_prompt: str = "You are a senior investment analyst.",
    max_tokens: int = 24000,
) -> Tuple[str, int, int, bool]:
    """Call OpenAI for text output. Returns (text, input_tokens, output_tokens, was_truncated).
    
    Raises InsufficientQuotaError on 429/insufficient_quota.
    """
    from openai import RateLimitError
    
    try:
        from openai_flex import create_chat
        response, _tier = create_chat(
            client,
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt}
            ],
            max_completion_tokens=max_tokens,
        )
    except RateLimitError as e:
        from openai_flex import is_flex_unavailable
        if not is_flex_unavailable(e) and ("insufficient_quota" in str(e).lower() or "429" in str(e)):
            raise InsufficientQuotaError(f"Rate limit / quota exceeded: {e}")
        raise
    
    content = response.choices[0].message.content or ""
    finish_reason = response.choices[0].finish_reason
    
    was_truncated = finish_reason == "length"
    if was_truncated:
        print(f"    ⚠ Response truncated (finish_reason=length)", flush=True)
    
    usage = response.usage
    input_tokens = usage.prompt_tokens if usage else 0
    output_tokens = usage.completion_tokens if usage else 0
    
    return content, input_tokens, output_tokens, was_truncated


def pass1_extract(
    client,
    transcript: str,
    podcast_name: str = "",
    episode_title: str = "",
    episode_date: str = "",
    guest_names: List[str] = None,
    host_names: List[str] = None,
    show_notes: str = "",
) -> Tuple[Dict, int, int]:
    """Pass 1: Extract structured intelligence from transcript using nano.
    
    Handles chunking for overlong transcripts.
    Returns (extraction_dict, total_input_tokens, total_output_tokens).
    """
    chunks = chunk_transcript(transcript)
    
    extractions = []
    total_input = 0
    total_output = 0
    
    for i, chunk in enumerate(chunks):
        print(f"    Pass 1 chunk {i+1}/{len(chunks)}...", flush=True)
        
        prompt = build_extraction_prompt(
            transcript=chunk,
            podcast_name=podcast_name,
            episode_title=episode_title,
            episode_date=episode_date,
            guest_names=guest_names,
            host_names=host_names,
            show_notes=show_notes,
        )
        
        extraction, inp, out = call_openai_json(client, PASS1_MODEL, prompt)
        extractions.append(extraction)
        total_input += inp
        total_output += out
        
        print(f"      Tokens: {inp:,} in / {out:,} out", flush=True)
    
    merged = merge_extractions(extractions)
    return merged, total_input, total_output


def build_pass2_brief_prompt(
    extraction_json: str,
    episode_title: str = "",
    show_notes: str = "",
) -> str:
    """REAL ALPHA brief prompt, with episode title and show notes for name spelling."""
    return name_context_block(episode_title, show_notes) + SYNTHESIS_PROMPT + extraction_json


def build_pass2_contract_prompt(
    extraction_json: str,
    podcast_name: str = "",
    episode_title: str = "",
    show_notes: str = "",
) -> str:
    """Site-contract prompt, with roster, title, and show notes for name spelling."""
    roster_txt = roster_block(podcast_name, show_notes) if podcast_name else ""
    prefix = (roster_txt + "\n" if roster_txt else "") + name_context_block(episode_title, show_notes)
    return SITE_CONTRACT_PROMPT.replace(
        "Extraction data:\n", prefix + "Extraction data:\n", 1
    ) + extraction_json


def pass2_synthesize(
    client,
    extraction_json: str,
    podcast_name: str = "",
    extraction_dict: Dict = None,
    show_notes: str = "",
    episode_title: str = "",
) -> Tuple[str, Dict, int, int, bool]:
    """Pass 2: Synthesize REAL ALPHA brief + site contract from extraction JSON using mini.
    
    Split into two calls to avoid truncation:
    1. Brief markdown (full REAL ALPHA sections)
    2. Site contract JSON
    
    Never sees the transcript.
    Returns (brief_markdown, site_contract_dict, total_input_tokens, total_output_tokens, was_truncated).
    """
    total_inp = 0
    total_out = 0
    was_truncated = False
    
    prompt_brief = build_pass2_brief_prompt(
        extraction_json, episode_title=episode_title, show_notes=show_notes
    )
    brief_content, inp1, out1, truncated1 = call_openai_text(
        client, PASS2_MODEL, prompt_brief, max_tokens=12000
    )
    total_inp += inp1
    total_out += out1
    was_truncated = was_truncated or truncated1
    
    print(f"    Pass 2a (brief) tokens: {inp1:,} in / {out1:,} out", flush=True)
    
    prompt_contract = build_pass2_contract_prompt(
        extraction_json,
        podcast_name=podcast_name,
        episode_title=episode_title,
        show_notes=show_notes,
    )
    site_contract, inp2, out2 = call_openai_json(client, PASS2_MODEL, prompt_contract)
    total_inp += inp2
    total_out += out2
    
    print(f"    Pass 2b (contract) tokens: {inp2:,} in / {out2:,} out", flush=True)
    
    if extraction_dict:
        ext_guests = extraction_dict.get("guests") or []
        ext_hosts = extraction_dict.get("hosts") or []
        if ext_guests and not site_contract.get("guests"):
            site_contract["guests"] = ext_guests
        if ext_hosts and not site_contract.get("hosts"):
            site_contract["hosts"] = ext_hosts
        
        ext_quotes = extraction_dict.get("high_value_quotes") or []
        if ext_quotes and not site_contract.get("notable_quotes"):
            site_contract["notable_quotes"] = [
                {"speaker": q.get("speaker", ""), "quote": q.get("quote", "")}
                for q in ext_quotes[:3]
                if q.get("speaker") and q.get("quote")
            ]
    
    return brief_content, site_contract, total_inp, total_out, was_truncated


def map_to_site_fields(
    extraction: Dict,
    site_contract: Dict,
    brief_markdown: str,
    episode_title: str = "",
    episode_date: str = "",
) -> Dict:
    """Map REAL ALPHA extraction + synthesis to the site contract fields.
    
    Args:
        extraction: Pass 1 extraction dict
        site_contract: Pass 2 site contract dict
        brief_markdown: Pass 2 REAL ALPHA brief
        episode_title: From DB/sidecar (not model-generated)
        episode_date: From DB/sidecar (not model-generated)
    
    Returns dict compatible with the current analyzer's output format.
    """
    quotes = site_contract.get("notable_quotes") or []
    if not quotes:
        hvq = extraction.get("high_value_quotes") or []
        for q in hvq[:3]:
            if isinstance(q, dict) and q.get("speaker") and q.get("quote"):
                speaker = q["speaker"]
                if speaker.lower().startswith("unidentified") or speaker.lower() in ("guest", "host", "speaker"):
                    continue
                quotes.append({
                    "speaker": speaker[:120],
                    "quote": q["quote"][:400]
                })
    
    raw_ticker_mentions = site_contract.get("ticker_mentions") or []
    companies = extraction.get("companies_and_assets") or []
    major_claims = extraction.get("major_claims") or []
    investment_ideas = extraction.get("investment_ideas") or []
    filtered_tickers = filter_substantive_tickers(raw_ticker_mentions, companies, major_claims, investment_ideas)
    
    for tm in filtered_tickers:
        tm["ticker"] = collapse_share_class(tm.get("ticker", ""))
    
    tickers = []
    seen = set()
    for tm in filtered_tickers:
        t = tm.get("ticker", "")
        if t and t not in seen:
            tickers.append(t)
            seen.add(t)
    
    if not tickers:
        raw_tickers = site_contract.get("key_tickers") or []
        for t in raw_tickers:
            tc = collapse_share_class(t)
            if tc and tc not in seen:
                tickers.append(tc)
                seen.add(tc)
    
    guests = site_contract.get("guests") or extraction.get("guests") or []
    hosts = site_contract.get("hosts") or extraction.get("hosts") or []
    
    result = {
        "episode_title": episode_title or site_contract.get("episode_title", ""),
        "episode_date": episode_date or date.today().isoformat(),
        "summary": site_contract.get("summary") or extraction.get("episode_summary", ""),
        "key_takeaways": site_contract.get("key_takeaways") or [],
        "key_tickers": tickers[:6],
        "investment_thesis": site_contract.get("investment_thesis", ""),
        "notable_quotes": quotes[:3],
        "ticker_mentions": filtered_tickers,
        "emerging_terms": site_contract.get("emerging_terms") or [],
        "guests": guests,
        "hosts": hosts,
        "sentiment": site_contract.get("sentiment", "neutral"),
        "_extraction_json": json.dumps(extraction),
        "_brief_markdown": brief_markdown,
    }
    
    if result["sentiment"] not in ("bullish", "bearish", "neutral"):
        result["sentiment"] = "neutral"
    
    return result


def analyze_transcript_two_pass(
    client,
    transcript: str,
    podcast_name: str,
    episode_id: Optional[int] = None,
    cache: Optional[TwoPassAnalyzerCache] = None,
    episode_title: str = "",
    episode_date: str = "",
    guest_names: List[str] = None,
    host_names: List[str] = None,
    show_notes: str = "",
    turns=None,
) -> Optional[Dict]:
    """Full two-pass analysis. Returns dict compatible with existing analyzer output.

    ``turns``: optional caption_turns.TurnMap (YouTube '>>' speaker turns) for panel shows; pass-1
    speaker labels are set from it before pass 2 writes the prose.
    
    Args:
        client: OpenAI client
        transcript: Full transcript text
        podcast_name: Name of podcast
        episode_id: Episode ID for caching (optional)
        cache: Cache instance (optional)
        episode_title: From DB/sidecar (used for speaker extraction and stored as-is)
        episode_date: From DB/sidecar (used as-is, not model-generated)
        guest_names: Known guest names for attribution
        host_names: Known host names for attribution
    
    Returns:
        Analysis dict, or None on failure
    
    Raises:
        InsufficientQuotaError: On 429/insufficient_quota (caller should stop batch)
    """
    sha = transcript_sha256(transcript)
    
    if cache and episode_id:
        cached = cache.get(episode_id, sha)
        if cached and cached.get("extraction_json") and cached.get("brief_markdown"):
            print(f"    Cache hit for episode {episode_id}", flush=True)
            extraction = json.loads(cached["extraction_json"])
            brief = cached["brief_markdown"]
            
            if "---SITE_CONTRACT_JSON---" in brief:
                parts = brief.split("---SITE_CONTRACT_JSON---", 1)
                brief_clean = parts[0].strip()
                try:
                    site_contract = json.loads(parts[1].strip())
                except:
                    site_contract = {}
            else:
                site_contract = {}
                brief_clean = brief
            
            return map_to_site_fields(
                extraction, site_contract, brief_clean,
                episode_title=episode_title, episode_date=episode_date
            )
    
    import openai_flex as _flex
    _ledger_start = len(_flex.LEDGER)
    print(f"    Pass 1: Extracting with {PASS1_MODEL}...", flush=True)
    extraction, p1_in, p1_out = pass1_extract(
        client, transcript,
        podcast_name=podcast_name,
        episode_title=episode_title,
        episode_date=episode_date,
        guest_names=guest_names,
        host_names=host_names,
        show_notes=show_notes,
    )
    
    # Change 4: extraction quotes (the Deep Dive evidence pool) must be verbatim.
    extraction, _q_pass, _q_drop = validate_extraction_quotes_against_transcript(extraction, transcript)
    if _q_drop:
        print(f"    ✂ Dropped {_q_drop} extraction quote(s) not found verbatim in transcript", flush=True)
        try:
            from speaker_attribution import _log_drops
            _log_drops([{"episode": f"{podcast_name} | {episode_title}"[:200], "field": "extraction_quotes",
                         "speaker": "", "quote": f"{_q_drop} extraction quote(s) dropped"}])
        except Exception:
            pass
    
    # Change 1 in code: on panel shows a named speaker needs a transcript cue, else "one host".
    try:
        from speaker_attribution import enforce_speaker_cues
        _relabels = enforce_speaker_cues(
            extraction, transcript, podcast_name, show_notes=show_notes,
            episode_ref=f"{podcast_name} | {episode_title}"[:200],
            turns=turns,
        )
        if _relabels:
            print(f"    ↺ {len(_relabels)} extraction speaker label(s) had no transcript cue → 'one host'", flush=True)
    except Exception as _exc:
        print(f"    ⚠ Speaker cue check skipped: {_exc}", flush=True)
    
    extraction_json = json.dumps(extraction, indent=2)
    
    print(f"    Pass 2: Synthesizing with {PASS2_MODEL}...", flush=True)
    brief, site_contract, p2_in, p2_out, was_truncated = pass2_synthesize(
        client, extraction_json, podcast_name, extraction_dict=extraction,
        show_notes=show_notes, episode_title=episode_title,
    )
    
    if was_truncated:
        print(f"    ⚠ Brief may be incomplete - check sections", flush=True)
    
    # Priced per call from the tier OpenAI actually used (flex = half price); see openai_flex.PRICES.
    total_cost = _flex.ledger_cost(_ledger_start)
    if not total_cost:  # e.g. calls mocked in tests: standard-tier estimate
        total_cost = _flex.price(PASS1_MODEL, p1_in, p1_out) + _flex.price(PASS2_MODEL, p2_in, p2_out)
    print(f"    Total tokens: {p1_in + p2_in:,} in / {p1_out + p2_out:,} out", flush=True)
    print(f"    Estimated cost: ${total_cost:.4f}", flush=True)
    
    if cache and episode_id:
        cache.put(
            episode_id, sha, extraction_json, brief,
            p1_in, p1_out, p2_in, p2_out
        )
    
    result = map_to_site_fields(
        extraction, site_contract, brief,
        episode_title=episode_title, episode_date=episode_date
    )
    
    result["_pass1_input_tokens"] = p1_in
    result["_pass1_output_tokens"] = p1_out
    result["_pass2_input_tokens"] = p2_in
    result["_pass2_output_tokens"] = p2_out
    result["_analysis_cost_usd"] = total_cost
    result["_transcript_sha256"] = sha
    
    return result


def is_two_pass_enabled() -> bool:
    """Check if two-pass mode is enabled via ANALYZER_MODE env var."""
    mode = os.environ.get("ANALYZER_MODE", "").strip().lower()
    return mode == "two_pass"


def get_deepdive_mode() -> str:
    """Get deep dive mode: 'legacy' (gpt-5.5 over transcript) or 'extraction' (gpt-5.4-mini over extraction).
    
    DEEPDIVE_MODE=legacy|extraction, default legacy.
    """
    mode = os.environ.get("DEEPDIVE_MODE", "").strip().lower()
    if mode == "extraction":
        return "extraction"
    return "legacy"


def get_two_pass_client():
    """Get OpenAI client for two-pass analysis.
    
    Reads OPENAI_API_KEY from environment (loaded from .env by caller).
    """
    from openai import OpenAI
    
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY not set")
    
    return OpenAI(api_key=api_key)


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python two_pass_analyzer.py <transcript_path> [episode_id]")
        sys.exit(1)
    
    transcript_path = Path(sys.argv[1])
    episode_id = int(sys.argv[2]) if len(sys.argv) > 2 else None
    
    if not transcript_path.exists():
        print(f"Transcript not found: {transcript_path}")
        sys.exit(1)
    
    from dotenv import load_dotenv
    load_dotenv()
    
    transcript = transcript_path.read_text(encoding="utf-8", errors="ignore")
    client = get_two_pass_client()
    
    cache = TwoPassAnalyzerCache()
    
    result = analyze_transcript_two_pass(
        client, transcript, "Test Podcast", episode_id, cache
    )
    
    if result:
        print("\n" + "="*60)
        print("ANALYSIS RESULT")
        print("="*60)
        print(json.dumps({k: v for k, v in result.items() if not k.startswith("_")}, indent=2))
        print("\n" + "="*60)
        print("REAL ALPHA BRIEF")
        print("="*60)
        print(result.get("_brief_markdown", ""))
    else:
        print("Analysis failed")
        sys.exit(1)
