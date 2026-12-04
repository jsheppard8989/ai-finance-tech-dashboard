"""Dec 3 2026: summary 748 key_takeaways[6] 'a long technical bet' blocked the Mac publish (style gate)."""
import copy
import json
from pathlib import Path

import export_data
import publish_guard

OLD = (
    "David George says Waymo illustrates how a long technical bet can look "
    "uncertain for years and then become a visible consumer product quickly once it works."
)
NEW = (
    "David George says Waymo illustrates how a long technical effort can look "
    "uncertain for years and then become a visible consumer product quickly once it works."
)
PAIR = ["a long technical bet can look uncertain", "a long technical effort can look uncertain"]
# A verbatim guest quote must stay unchanged.
QUOTE = '"Waymo was a long technical bet," David George said.'


def _payload():
    return {
        "podcast_summaries": [
            {
                "id": 748,
                "title": "David George - Building a16z Growth",
                "podcast_name": "Invest Like the Best with Patrick O'Shaughnessy",
                "key_takeaways": ["other", OLD],
            }
        ],
        "archive": {"insights": [{"id": 748, "key_takeaway": OLD, "quotes": [{"text": QUOTE}]}]},
    }


def test_pair_is_in_checked_in_overrides():
    rules = json.loads((Path(__file__).resolve().parent / "summary_overrides.json").read_text())
    assert PAIR in rules["global_replacements"]


def test_748_takeaway_swapped_and_idempotent():
    d = _payload()
    export_data._apply_summary_overrides(d)
    assert d["podcast_summaries"][0]["key_takeaways"][1] == NEW
    assert d["archive"]["insights"][0]["key_takeaway"] == NEW
    once = copy.deepcopy(d)
    export_data._apply_summary_overrides(d)
    assert d == once


def test_748_quotes_untouched():
    d = _payload()
    export_data._apply_summary_overrides(d)
    assert d["archive"]["insights"][0]["quotes"][0]["text"] == QUOTE


def test_748_passes_style_gate_after_override():
    d = _payload()
    assert publish_guard.find_style_gate_hits({"takeaway": OLD})
    export_data._apply_summary_overrides(d)
    assert not publish_guard.find_style_gate_hits(
        {"takeaway": d["podcast_summaries"][0]["key_takeaways"][1]}
    )
    assert not publish_guard.find_style_gate_hits(
        {"takeaway": d["archive"]["insights"][0]["key_takeaway"]}
    )
