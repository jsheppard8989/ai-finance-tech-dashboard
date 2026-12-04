"""Title and show notes reach podcast summary prompts (Jared, 2026-11-29)."""

from __future__ import annotations

import json

import analyze_transcript as at
import generate_deepdives as gd
import speaker_attribution as sa
from two_pass_analyzer import (
    build_extraction_prompt,
    build_pass2_brief_prompt,
    build_pass2_contract_prompt,
)


TITLE = "Why the Road to Rosie Starts With a Vacuum | Matic"
NOTES = (
    "Guest Mehul Nariyawala, co-founder of Matic, joins host Sophia Dew "
    "to talk about the Rosie home robot."
)
LONG_TAIL = " UNIQUE_TAIL_TOKEN_SHOULD_NOT_APPEAR"
LONG_NOTES = ("Guest Mehul Nariyawala of Matic. " + ("padding phrase " * 400) + LONG_TAIL)


def _legacy_prompt(title: str, show_notes: str) -> str:
    seen = {}

    class _Resp:
        class _C:
            class message:
                content = json.dumps({"summary": "s", "notable_quotes": [], "guests": [], "hosts": []})
            finish_reason = "stop"
        choices = [_C()]

    class _Client:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    seen["prompt"] = kw["messages"][1]["content"]
                    return _Resp()

    at.analyze_transcript_with_ai(
        ("openai", _Client()),
        "Welcome to the show. " * 20,
        "The a16z Show",
        name_hint=title,
        show_notes=show_notes,
    )
    return seen["prompt"]


def test_truncate_show_notes_strips_html_and_caps_length():
    html = "<p>Guest <strong>Mehul Nariyawala</strong> of Matic.</p>"
    assert sa.truncate_show_notes(html) == "Guest Mehul Nariyawala of Matic."
    clipped = sa.truncate_show_notes(LONG_NOTES, limit=200)
    assert "Mehul Nariyawala" in clipped
    assert "UNIQUE_TAIL_TOKEN_SHOULD_NOT_APPEAR" not in clipped
    assert clipped.endswith("...")
    assert len(clipped) <= 203


def test_extraction_prompt_includes_title_show_notes_and_spelling_rule():
    prompt = build_extraction_prompt(
        "transcript text",
        podcast_name="The a16z Show",
        episode_title=TITLE,
        show_notes=NOTES,
    )
    assert TITLE in prompt
    assert "Show notes (feed description):" in prompt
    assert "Mehul Nariyawala" in prompt
    assert "Sophia Dew" in prompt
    assert "Copy guest, host and company names exactly as spelled" in prompt
    assert "Prefer those spellings over the transcript's automatic speech recognition" in prompt
    assert 'Never write "one host"' in prompt
    assert "Never invent a name that is not supported" in prompt


def test_extraction_prompt_truncates_long_show_notes():
    prompt = build_extraction_prompt(
        "transcript text",
        podcast_name="The a16z Show",
        episode_title=TITLE,
        show_notes=LONG_NOTES,
    )
    assert "Mehul Nariyawala" in prompt
    assert "UNIQUE_TAIL_TOKEN_SHOULD_NOT_APPEAR" not in prompt


def test_pass2_prompts_include_title_and_show_notes():
    extraction = json.dumps({"high_value_quotes": []})
    brief = build_pass2_brief_prompt(extraction, episode_title=TITLE, show_notes=NOTES)
    contract = build_pass2_contract_prompt(
        extraction,
        podcast_name="The a16z Show",
        episode_title=TITLE,
        show_notes=NOTES,
    )
    for prompt in (brief, contract):
        assert TITLE in prompt
        assert "Show notes (feed description):" in prompt
        assert "Mehul Nariyawala" in prompt
        assert "Copy guest, host and company names exactly as spelled" in prompt
        assert "Never invent a name that is not supported" in prompt


def test_legacy_prompt_includes_title_and_show_notes():
    prompt = _legacy_prompt(TITLE, NOTES)
    assert TITLE in prompt
    assert "Show notes (feed description):" in prompt
    assert "Mehul Nariyawala" in prompt
    assert "Copy guest, host and company names exactly as spelled" in prompt
    assert 'Never write "one host"' in prompt


def test_deepdive_prompt_includes_title_and_show_notes():
    prompt = gd._build_extraction_deepdive_prompt(
        json.dumps({"high_value_quotes": []}),
        "summary",
        "takeaway",
        episode_title=TITLE,
        show_notes=NOTES,
    )
    assert TITLE in prompt
    assert "Show notes (feed description):" in prompt
    assert "Mehul Nariyawala" in prompt
    assert "copy person and company names exactly as spelled" in prompt
    # Quote labels stay with the extraction, including generic "one host".
    assert "Quote speaker labels must still match the extraction exactly" in prompt


FIVE_RULE_PHRASES = [
    'Name the speaker for every claim and quote, using the show-notes guest list',
    'Never write "one host"',
    'If the speaker is unclear, use neutral wording with no quote label',
    "Credit a solo essay or monologue's author by name",
    'Check every person and firm name against the show notes or official bio, never the ASR spelling',
    'Keep figures and nouns exactly as in the source',
    'do not write "cloud" when the source said "Claude"',
    'Do not truncate a sentence',
]


def test_extraction_and_legacy_prompts_include_five_summary_rules():
    extraction = build_extraction_prompt(
        "transcript text",
        podcast_name="The a16z Show",
        episode_title=TITLE,
        show_notes=NOTES,
    )
    legacy = _legacy_prompt(TITLE, NOTES)
    contract = build_pass2_contract_prompt(
        '{"high_value_quotes": []}',
        podcast_name="The a16z Show",
        episode_title=TITLE,
        show_notes=NOTES,
    )
    brief = build_pass2_brief_prompt('{"high_value_quotes": []}', episode_title=TITLE, show_notes=NOTES)
    for prompt in (extraction, legacy, contract, brief):
        for phrase in FIVE_RULE_PHRASES:
            assert phrase in prompt, phrase
        # Conflicting fallback from the Nov 15 rules must not remain.
        assert 'write "one host" / "a panelist"' not in prompt
        assert "write \"one host\" / \"the hosts\"" not in prompt
        assert "(else 'one host')" not in prompt


def test_site_contract_prompt_does_not_instruct_one_host_fallback():
    from two_pass_analyzer import SITE_CONTRACT_PROMPT
    assert 'Never write "one host"' in SITE_CONTRACT_PROMPT
    assert 'If the extraction says "one host" or gives no speaker, write "one host"' not in SITE_CONTRACT_PROMPT
    assert "else 'one host'" not in SITE_CONTRACT_PROMPT


def test_two_pass_cache_key_is_only_episode_id_and_transcript_sha():
    """Prompt changes must not add a prompt version to the cache key (would regenerate old episodes)."""
    import inspect
    import sqlite3
    import tempfile
    from pathlib import Path

    import two_pass_analyzer as tpa

    src = inspect.getsource(tpa.TwoPassAnalyzerCache)
    assert "prompt_version" not in src
    assert "PRIMARY KEY (episode_id, transcript_sha256)" in src
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "t.db"
        cache = tpa.TwoPassAnalyzerCache(db)
        cache.put(123, "sha-abc", "{}", "brief")
        assert cache.get(123, "sha-abc") is not None
        con = sqlite3.connect(str(db))
        cols = [r[1] for r in con.execute("PRAGMA table_info(two_pass_cache)")]
        con.close()
        assert "prompt_version" not in cols
        assert {"episode_id", "transcript_sha256"}.issubset(set(cols))
