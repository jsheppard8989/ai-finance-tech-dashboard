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
    assert "rather than writing \"one host\"" in prompt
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
    assert "rather than writing \"one host\"" in prompt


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
