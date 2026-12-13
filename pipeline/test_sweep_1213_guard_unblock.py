"""Dec 13 2026 (Tony, plumbing): the Mac export was blocked by publish_guard since Dec 9
("override fix undone": summaries[601]/[680] 'open AI', summaries[622] 'Satrini',
summaries[528] 'Jack Farley discusses"). The guard counts each override needle across the
whole public file, so NEW cards (781/787/790/792/793), Overton term 400 and suggested term
1469 carrying the same raw strings looked like regressions. These rules clear them.
"""
import json

import export_data as ed


def _card(iid, eid, **fields):
    rec = {"insight_id": iid, "podcast_episode_id": eid}
    rec.update(fields)
    return rec


def test_new_cards_open_ai_fixed():
    cards = [
        _card(781, 771, episode_evidence="one host: The Wall Street Journal reported open AI ended November at about $50 billion"),
        _card(787, 776, notable_quotes=[{"speaker": "Jim Bianco", "quote": "Essentially, anthropic and open AI jointly delivered a secret memo"}]),
        _card(790, 780, notable_quotes=[{"speaker": "one host", "quote": "Open router released a report that says anthropic and open AI are losing market share to open weight models."}]),
        _card(792, 782, overview="The non-obvious angle here is not just that Prime Intellect wants open AI, but that it frames openness"),
    ]
    ed._apply_summary_overrides(cards)
    s = json.dumps(cards)
    assert "open AI" not in s
    assert "reported OpenAI ended November" in s
    assert "Anthropic and OpenAI jointly delivered" in s
    assert "says Anthropic and OpenAI are losing" in s
    assert "Prime Intellect wants open-source AI," in s


def test_card_793_garbled_quote_removed():
    q = ("In an open AI, they're seeking to capitalize in the end by a bankruptcy, and they're going to force a the "
         "largest bankruptcy ever in bankruptcy court in the United States, and that's where their capitalization will come from.")
    card = _card(793, 783, notable_quotes=[{"speaker": "George Robertson", "quote": q},
                                           {"speaker": "George Robertson", "quote": "What does matter"}],
                 episode_evidence='George Robertson: "' + q + '"\nGeorge Robertson: "What does matter"')
    ed._apply_summary_overrides(card)
    s = json.dumps(card)
    assert "open AI" not in s
    assert [x["quote"] for x in card["notable_quotes"]] == ["What does matter"]
    assert card["episode_evidence"] == 'George Robertson: "What does matter"'


def test_overton_satrini_and_suggested_term_wording():
    main = {"overton": [{"id": 400, "term": "Japanese paradox", "first_detected_episode_id": 611,
                         "first_detected_speaker": "Satrini (full name not provided in transcript)"}]}
    terms = [{"id": 1469, "term": "Distance to default",
              "definition": "A credit-risk measure that Jack Farley discusses and Robertson uses as an indicator of mounting stress."}]
    ed._apply_summary_overrides(main)
    ed._apply_summary_overrides(terms)
    assert main["overton"][0]["first_detected_speaker"] == "Citrini"
    assert "Jack Farley discusses" not in terms[0]["definition"]
    assert terms[0]["definition"].startswith("A credit-risk measure discussed by Jack Farley and used by Robertson")


def test_held_items_untouched():
    card = _card(755, 745, summary="dangerous internal RSI")
    ed._apply_summary_overrides(card)
    assert "dangerous internal RSI" in card["summary"]
