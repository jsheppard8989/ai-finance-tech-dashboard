import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

import export_commentary as ec
from market_data_io import strip_internal_notes

POST = """---
title: Rates & <b>risk</b>
date: 2026-10-23
author: Ric Santori
---
Funding is **tight**; see [the H.4.1](https://www.federalreserve.gov/releases/h41/).

<script>alert(1)</script>

- one
- *two*
"""


def test_render_escapes_raw_html(tmp_path):
    (tmp_path / "2026-10-23.md").write_text(POST)
    (tmp_path / "2026-10-20.md").write_text(POST.replace("2026-10-23", "2026-10-20").replace("Rates", "Old"))
    d = ec.build(tmp_path)
    assert d["date"] == "2026-10-23" and d["author"] == "Ric Santori"
    assert d["title"] == "Rates &amp; &lt;b&gt;risk&lt;/b&gt;"
    assert "<script" not in d["html"] and "&lt;script&gt;" in d["html"]
    assert "<strong>tight</strong>" in d["html"]
    assert '<a href="https://www.federalreserve.gov/releases/h41/" target="_blank" rel="noopener noreferrer">the H.4.1</a>' in d["html"]
    assert "<ul><li>one</li><li><em>two</em></li></ul>" in d["html"]


def test_no_javascript_links():
    assert "<a" not in ec.render_markdown("[x](javascript:alert(1))")


def test_empty_and_bad_files(tmp_path):
    assert ec.build(tmp_path) == {"empty": True}
    (tmp_path / "2026-10-24.md").write_text("no front matter")
    (tmp_path / "notes.md").write_text(POST)
    assert ec.build(tmp_path) == {"empty": True}


def test_check_mode(tmp_path):
    f = tmp_path / "2026-10-23.md"
    f.write_text(POST)
    assert ec.main(["--check", str(f)]) == 0
    g = tmp_path / "2026-10-22.md"
    g.write_text(POST)
    assert ec.main(["--check", str(g)]) == 1  # date mismatch


def test_retired_market_sections_stripped():
    md = {
        "curve_data": {"x": 1},
        "treasury_calendar": {"y": 2},
        "compute_forward": {"z": 3},
        "data_fetch_status": {"curve_data": "live", "treasury_calendar": "live", "compute_forward": "live"},
    }
    strip_internal_notes(md)
    assert "curve_data" not in md
    assert "treasury_calendar" not in md
    assert md["compute_forward"] == {"z": 3}
    assert md["data_fetch_status"] == {"compute_forward": "live"}


def test_home_has_commentary_not_curve():
    html = (Path(__file__).resolve().parents[1] / "site" / "index.html").read_text()
    assert "Market Commentary" in html and "First commentary coming soon" in html
    assert "Curve Snapshot" not in html and "curve-widget" not in html
    assert html.count("<strong>Disclaimer:</strong>") == 1


def test_no_quote_entities_and_quote_safe_links():
    out = ec.render_markdown("Amazon's \"view\" [x](https://e.com/\"onmouseover=alert(1))")
    assert "&#x27;" not in out and "&quot;" not in out
    assert "Amazon's" in out and "<a" not in out


def test_bake_embeds_last_good_and_keeps_it_on_empty(tmp_path):
    page = tmp_path / "index.html"
    page.write_text("<div>" + ec.BAKE_START + ec.BAKE_END + "</div>")
    data = {"title": "T", "date": "2026-10-29", "author": "Ric", "html": "<p>a</script>&b</p>"}
    assert ec.bake(page, data)
    out = page.read_text()
    assert out.count('id="commentary-lastgood"') == 1 and "</script>&b" not in out
    blob = out.split('id="commentary-lastgood">', 1)[1].split("</script>", 1)[0]
    assert json.loads(blob) == data
    assert ec.bake(page, data) and page.read_text().count('id="commentary-lastgood"') == 1
    assert not ec.bake(page, {"empty": True}) and json.loads(page.read_text().split('lastgood">', 1)[1].split("</script>", 1)[0]) == data


THESIS_POST = """---
title: T
date: 2026-12-06
author: Ric Santori
---
**Published now.**

## Thesis (OPINION)

**The rally is "real" & it buys time.**

Not this one.

## Why

1. **First (OPINION).** body

2. second [x](https://e.com/a)

- bullet
"""


def test_summary_is_thesis_bold_sentence_verbatim_and_escaped(tmp_path):
    (tmp_path / "2026-12-06.md").write_text(THESIS_POST)
    d = ec.build(tmp_path)
    assert d["summary"] == 'The rally is "real" &amp; it buys time.'
    assert "Not this one" not in d["summary"]


def test_no_thesis_means_no_summary(tmp_path):
    (tmp_path / "2026-10-23.md").write_text(POST)
    assert "summary" not in ec.build(tmp_path)


def test_numbered_items_render_as_ordered_lists(tmp_path):
    (tmp_path / "2026-12-06.md").write_text(THESIS_POST)
    h = ec.build(tmp_path)["html"]
    assert "<ol><li><strong>First (OPINION).</strong> body</li></ol>" in h
    assert '<ol start="2"><li>second <a href="https://e.com/a"' in h
    assert "<ul><li>bullet</li></ul>" in h


def test_home_card_has_modal_and_no_signup_hook():
    """Dec 16 2026: signups retired; the modal footer keeps only Close."""
    html = (Path(__file__).resolve().parents[1] / "site" / "index.html").read_text()
    assert 'id="commentary-modal"' in html and "Read the full recap" in html
    assert "showModal" in html and 'id="commentary-close2"' in html
    assert 'id="commentary-to-signup"' not in html


def test_signup_section_is_dropped_but_disclaimer_kept():
    body = "## Sources\n\n- a\n\n## Get new research by email\n\nUse the signup form.\n\n*Disclaimer: info only.*\n"
    out = ec.strip_signup_section(body)
    assert "Get new research by email" not in out and "signup form" not in out
    assert "## Sources" in out and "*Disclaimer: info only.*" in out


TABLE_MD = """| Group | Fits? | Why |
|---|:---:|---:|
| GPU loans | **Yes** | see [West](https://example.com/w) |
| Chips <b>x</b> & y | No | a \\| b |
"""


def test_pipe_table_renders_header_body_and_inline():
    h = ec.render_markdown(TABLE_MD)
    assert h.startswith('<div class="table-wrap"><table><thead><tr>')
    assert "<th>Group</th><th>Fits?</th><th>Why</th>" in h
    assert "<tr><td>GPU loans</td><td><strong>Yes</strong></td><td>see <a href=\"https://example.com/w\" target=\"_blank\" rel=\"noopener noreferrer\">West</a></td></tr>" in h
    assert "<td>Chips &lt;b&gt;x&lt;/b&gt; &amp; y</td>" in h and "<b>" not in h
    assert "<td>a | b</td>" in h
    assert h.count("<tr>") == 3 and "|---" not in h
    assert "<p>" not in h


def test_non_table_pipe_lines_stay_paragraphs():
    h = ec.render_markdown("a | b\nc | d")
    assert h == "<p>a | b<br>c | d</p>"


def test_dec17_recap_exports_both_tables_without_raw_pipes():
    src = Path(__file__).resolve().parents[1] / "commentary" / "2026-12-17.md"
    if not src.exists():
        import pytest
        pytest.skip("commentary/2026-12-17.md not present")
    # Parse this file directly so a newer weekly recap does not shadow it.
    post = ec.parse_post(src.read_text(encoding="utf-8"))
    h = ec.render_markdown(ec.strip_signup_section(post["body"]))
    assert h.count('<div class="table-wrap"><table>') == 2
    assert "|---" not in h and "<p>|" not in h
    assert "<th>Group</th><th>Fits the thesis?</th><th>Why</th>" in h
    assert "<th>We are wrong if</th><th>Dated test</th><th>Weakens the thesis</th><th>Supports it</th>" in h


def test_dec24_recap_exports_tables_with_episode_links():
    src = Path(__file__).resolve().parents[1] / "commentary" / "2026-12-24.md"
    if not src.exists():
        import pytest
        pytest.skip("commentary/2026-12-24.md not present")
    # Parse this file directly so a newer weekly recap does not shadow it.
    post = ec.parse_post(src.read_text(encoding="utf-8"))
    h = ec.render_markdown(ec.strip_signup_section(post["body"]))
    assert post["date"] == "2026-12-24"
    assert "Crowding Out" in post["title"]
    assert h.count('<div class="table-wrap"><table>') == 2
    assert "|---" not in h and "##" not in h
    assert "1000808056452" in h  # Howell Apple episode id
    assert "oaktree-gets-ready-for-the-biggest-debt-wall" in h  # Parker Omny
    assert "1669-macrovoices-563-lyn-alden" in h
    assert "Not investment advice. The author may hold positions in companies discussed." in h
    assert "Consistency check" not in h
    assert "Deeper look" not in h


def test_dec31_recap_is_latest_and_exports_episode_links_without_tables():
    src = Path(__file__).resolve().parents[1] / "commentary" / "2026-12-31.md"
    if not src.exists():
        import pytest
        pytest.skip("commentary/2026-12-31.md not present")
    d = ec.build(src.parent)
    assert d["date"] == "2026-12-31"
    assert "Inputs Are Getting Pricier" in d["title"]
    assert d["author"] == "Ric Rations"
    h = d["html"]
    assert "<table>" not in h
    assert "|---" not in h and "##" not in h
    assert "1662-macrovoices-564-nat-bullard" in h
    assert "1000809182331" in h  # Delangue All-In Apple episode id
    assert "1000810191310" in h  # Parthasarathy Latent Space
    assert "1000809962943" in h  # Paolini Monetary Matters
    assert "1000809104168" in h  # Menon Monetary Matters (same URL as Dec 24)
    assert "1000809551460" in h  # Balsam Latent Space
    assert "1000809799260" in h  # Moonshots EP #324
    assert "Not investment advice. The author may hold positions in companies discussed." in h
    assert "Consistency check" not in h
    assert "Deeper look" not in h
    assert "Candidate research angles" in h


def test_heading_directly_above_list_still_renders_as_heading():
    h = ec.render_markdown("## Sources\n- one\n- two\n\n## Angles\n1. first\n2. second")
    assert "<h5>Sources</h5>\n<ul><li>one</li><li>two</li></ul>" in h
    assert '<h5>Angles</h5>\n<ol><li>first</li><li>second</li></ol>' in h
    assert "##" not in h
