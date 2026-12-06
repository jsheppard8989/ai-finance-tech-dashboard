"""Dec 6 2026: G fixes so a full export of newer Mac DB rows passes the publish guard.

Tony reported the publish guard blocked on 'GroqBot' and 'betting' in content
added after the Dec 3 export. Overrides:

- global_name_replacements: GroqBot -> Grok Bot (transcription typo for the
  xAI / Grok Bot 1.0 product; card 763 title already uses Grok Bot).
- insight 763 / ep 753: drop the GROQ ticker (Groq the chip company is not
  the subject).
- global_replacements: 'Ode is betting that', 'Covenant is betting that',
  and 'are usually a poor bet today'.
"""
import copy
import json
import export_data
import publish_guard


GROK_TITLE = "Deep Dive on Grok Bot 1.0 — Lauren Tan & Matt Palmer, SpaceXSI"
ODE_TITLE = "Inside Ode with Anthropic's $1.5B AI Services Bet | Eddie Siegel & Hugh Wimberly"
COVENANT_TITLE = "The Missile Gap: Building the Arsenal for Modern Warfare"

OLD_ODE = ("Ode is betting that elite small teams can use applied AI and embedded "
           "workflow design to create trillion-dollar-scale enterprise services value.")
NEW_ODE = ("Ode's thesis is that elite small teams can use applied AI and embedded "
           "workflow design to create trillion-dollar-scale enterprise services value.")
OLD_COV = ("Covenant is betting that deep precision strike deterrence will be won "
           "by mass-producible, affordable missiles built and deployed at scale.")
NEW_COV = ("Covenant's view is that deep precision strike deterrence will be won "
           "by mass-producible, affordable missiles built and deployed at scale.")
OLD_POOR = ("The speakers say code modernization rewrites are usually a poor bet today, "
            "and they have never once seen that use case succeed reliably with their current technology.")
NEW_POOR = ("The speakers say code modernization rewrites are usually a poor use of effort today, "
            "and they have never once seen that use case succeed reliably with their current technology.")


def _payload():
    return {
        "archive": {"insights": [
            {
                "id": 763,
                "podcast_episode_id": 753,
                "title": GROK_TITLE,
                "summary": "Lauren Tan and Matt Palmer describe GroqBot 1.0 as moving beyond the old agent framing.",
                "key_takeaway": "GroqBot’s edge is not just more autonomy, but real-world usefulness.",
                "tickers_mentioned": ["GROQ", "WORK", "MSFT"],
                "notable_quotes": [{
                    "speaker": "Lauren Tan",
                    "quote": "I've connected GroqBot to everything- from a calendar to Google Sheets.",
                }],
            },
            {
                "id": 765,
                "podcast_episode_id": 756,
                "title": ODE_TITLE,
                "key_takeaway": OLD_ODE,
            },
            {
                "id": 766,
                "podcast_episode_id": 755,
                "title": COVENANT_TITLE,
                "key_takeaway": OLD_COV,
            },
        ]},
        "podcast_summaries": [
            {
                "id": 1756,
                "podcast_name": "Latent Space: The AI Engineer Podcast",
                "episode_title": ODE_TITLE,
                "investment_thesis": OLD_ODE,
                "key_takeaways": [OLD_POOR],
            },
            {
                "id": 755,
                "episode_title": COVENANT_TITLE,
                "investment_thesis": OLD_COV,
            },
        ],
    }


def test_groqbot_and_betting_fixed_and_idempotent():
    data = _payload()
    export_data._apply_summary_overrides(data)
    card = data["archive"]["insights"][0]
    assert "GroqBot" not in json.dumps(data)
    assert card["summary"] == "Lauren Tan and Matt Palmer describe Grok Bot 1.0 as moving beyond the old agent framing."
    assert card["key_takeaway"].startswith("Grok Bot’s edge")
    assert card["notable_quotes"][0]["quote"].startswith("I've connected Grok Bot to everything")
    # WORK is already in global_drop_tickers (Slack, delisted 2021).
    assert card["tickers_mentioned"] == ["MSFT"]
    assert card["title"] == GROK_TITLE  # title fields are not rewritten

    assert data["archive"]["insights"][1]["key_takeaway"] == NEW_ODE
    assert data["archive"]["insights"][2]["key_takeaway"] == NEW_COV
    assert data["podcast_summaries"][0]["investment_thesis"] == NEW_ODE
    assert data["podcast_summaries"][0]["key_takeaways"][0] == NEW_POOR
    assert data["podcast_summaries"][1]["investment_thesis"] == NEW_COV
    # Episode titles that use 'Bet' stay verbatim (title-field exemption).
    assert data["archive"]["insights"][1]["title"] == ODE_TITLE

    once = copy.deepcopy(data)
    export_data._apply_summary_overrides(data)
    assert data == once


def test_fixed_cards_pass_style_gate():
    data = _payload()
    export_data._apply_summary_overrides(data)
    assert publish_guard.find_style_gate_hits(data) == []
    raw = _payload()
    assert publish_guard.find_style_gate_hits({"k": raw["archive"]["insights"][1]["key_takeaway"]})
    assert publish_guard.find_style_gate_hits({"k": raw["archive"]["insights"][2]["key_takeaway"]})
    assert publish_guard.find_style_gate_hits({"k": raw["podcast_summaries"][0]["key_takeaways"][0]})


def test_groq_chip_name_not_rewritten():
    rec = {"title": "Other", "summary": "Groq LPUs and GroqCloud are not Grok Bot."}
    export_data._apply_summary_overrides([rec])
    assert rec["summary"] == "Groq LPUs and GroqCloud are not Grok Bot."


def test_pundit_proof_snippets_fixed():
    """last_proof_snippet is skipped by name_replacements; these must be global."""
    recs = [
        {"name": "Yasir Arafat", "last_proof_snippet": "Yasir Arafat said Alo Atomics wants to move from one-off reactors to 100 reactors per year."},
        {"name": "Bill Gross", "last_proof_snippet": "Jamoth/Paul Habatilla argues the key issue is whether Anthropic has a real failsafe.",
         "supporting_takeaway": "Jamoth/Paul Habatilla argues the key issue is whether Anthropic has a real failsafe."},
        {"name": "Dr. Anas Alhajji", "last_proof_snippet": "Vincent Gave said Saudi Arabia wants total pipeline capacity to reach 10 million bpd.",
         "last_episode_title": "MacroVoices #554 Dr. Anas Alhajji + Louis-Vincent Gave: Developing Crises in Middle-East and France"},
    ]
    export_data._apply_summary_overrides(recs)
    assert "Alo Atomics" not in recs[0]["last_proof_snippet"]
    assert "Aalo Atomics" in recs[0]["last_proof_snippet"]
    assert "Jamoth" not in recs[1]["last_proof_snippet"]
    assert recs[1]["supporting_takeaway"].startswith("Chamath Palihapitiya argues")
    assert recs[2]["last_proof_snippet"].startswith("Dr. Anas Alhajji said Saudi Arabia")
    # Do not rewrite Louis-Vincent Gave in a title field.
    assert "Louis-Vincent Gave" in recs[2]["last_episode_title"]
    assert publish_guard.find_style_gate_hits(recs) == []
