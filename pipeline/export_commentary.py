#!/usr/bin/env python3
"""Market Commentary export (Oct 22 2026).

Reads Ric's posts from commentary/YYYY-MM-DD.md (repo root), picks the newest by
front-matter date, and writes site/data/commentary/latest.json:
  {"title", "date", "author", "html"}  or  {"empty": true} when there is no post.

The body is rendered as plain HTML from a small Markdown subset (paragraphs, #/##/###
headings, "- " lists, GFM pipe tables, **bold**, *italic*, [text](https://...) links). ALL text from the
file is HTML-escaped first, so raw HTML in a post is shown as text, never rendered.
Stdlib only: also runs in the Pages deploy workflow.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "commentary"
OUT_PATH = ROOT / "site" / "data" / "commentary" / "latest.json"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BULLET_RE = re.compile(r"^\s*[-*] ")
_FILE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.md$")


def parse_post(text: str) -> dict:
    """Split '---' front matter (title/date/author) from the Markdown body."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        raise ValueError("missing front matter (file must start with ---)")
    end = text.find("\n---", 4)
    if end < 0:
        raise ValueError("unterminated front matter")
    meta = {}
    for line in text[4:end].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    body = text[end + 4:].split("\n", 1)[1] if "\n" in text[end + 4:] else ""
    for k in ("title", "date", "author"):
        if not meta.get(k):
            raise ValueError(f"front matter missing {k}")
    if not _DATE_RE.match(meta["date"]):
        raise ValueError("date must be YYYY-MM-DD")
    return {"title": meta["title"], "date": meta["date"], "author": meta["author"], "body": body.strip()}


def _inline(escaped: str) -> str:
    s = re.sub(r"\[([^\]]+)\]\((https?://[^\s)\"'<>]+)\)",
               lambda m: f'<a href="{m.group(2)}" target="_blank" rel="noopener noreferrer">{m.group(1)}</a>', escaped)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
    return s


_TABLE_SEP_CELL_RE = re.compile(r"^:?-{3,}:?$")


def _table_cells(line: str) -> list[str]:
    """Split one GFM pipe-table row into cells (outer pipes optional, \\| is a literal pipe)."""
    s = line.strip()
    cells, cur, i = [], "", 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur += "|"; i += 2; continue
        if c == "|":
            cells.append(cur); cur = ""
        else:
            cur += c
        i += 1
    cells.append(cur)
    if s.startswith("|") and cells:
        cells = cells[1:]
    if s.endswith("|") and not s.endswith("\\|") and cells:
        cells = cells[:-1]
    return [c.strip() for c in cells]


def _is_table(lines: list[str]) -> bool:
    if len(lines) < 2 or not all("|" in l for l in lines):
        return False
    sep = _table_cells(lines[1])
    return bool(sep) and all(_TABLE_SEP_CELL_RE.match(c) for c in sep) and len(sep) == len(_table_cells(lines[0]))


def _render_table(lines: list[str]) -> str:
    def cell(text: str, tag: str) -> str:
        return f"<{tag}>" + _inline(html.escape(text, quote=False)) + f"</{tag}>"
    head = _table_cells(lines[0])
    n = len(head)
    out = ['<div class="table-wrap"><table><thead><tr>' + "".join(cell(c, "th") for c in head) + "</tr></thead><tbody>"]
    for l in lines[2:]:
        row = (_table_cells(l) + [""] * n)[:n]
        out.append("<tr>" + "".join(cell(c, "td") for c in row) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def render_markdown(body: str) -> str:
    """Markdown subset -> HTML. Input is escaped before any tag is added."""
    out = []
    # A heading on its own line starts a new block even when the next line follows
    # directly (e.g. "## Sources" right above its list), as standard Markdown does.
    body = re.sub(r"^(#{1,3} [^\n]+)\n(?=\S)", r"\1\n\n", body.strip(), flags=re.M)
    for block in re.split(r"\n\s*\n", body):
        lines = [l.rstrip() for l in block.strip().splitlines() if l.strip()]
        if not lines:
            continue
        esc = [html.escape(l, quote=False) for l in lines]
        if _is_table(lines):  # GFM pipe table (Dec 17 2026)
            out.append(_render_table(lines))
            continue
        if all(re.match(r"^\s*[-*] ", l) for l in lines):
            items = "".join("<li>" + _inline(_BULLET_RE.sub("", e)) + "</li>" for e in esc)
            out.append(f"<ul>{items}</ul>")
            continue
        om = re.match(r"^(\d{1,3})\. ", lines[0])
        if om and all(re.match(r"^\d{1,3}\. ", l) for l in lines):
            items = "".join("<li>" + _inline(re.sub(r"^\d{1,3}\. ", "", e)) + "</li>" for e in esc)
            start = int(om.group(1))
            out.append(f'<ol start="{start}">{items}</ol>' if start != 1 else f"<ol>{items}</ol>")
            continue
        m = re.match(r"^(#{1,3}) (.+)$", lines[0])
        if m and len(lines) == 1:
            lvl = len(m.group(1)) + 3  # h4..h6 inside the card
            out.append(f"<h{lvl}>{_inline(html.escape(m.group(2), quote=False))}</h{lvl}>")
            continue
        out.append("<p>" + "<br>".join(_inline(e) for e in esc) + "</p>")
    return "\n".join(out)


# Dec 16 2026 (Jared): signups retired. Older posts end with a "Get new research by email"
# section that points readers to the signup form. Drop that section (and only that section)
# when rendering (keeping the disclaimer that follows it), so the public commentary never
# shows an email-signup prompt. Source files under commentary/ are left as written.
_SIGNUP_SECTION_RE = re.compile(
    # the section runs to the next "## " heading, the trailing "*Disclaimer:" paragraph, or the end
    r"^##[ \t]+Get new research by email[ \t]*\n.*?(?=^##[ \t]|^\*Disclaimer:|\Z)", re.S | re.M)


def strip_signup_section(body: str) -> str:
    return _SIGNUP_SECTION_RE.sub("", body).strip()


def thesis_summary(body: str) -> str:
    """The Thesis section's bold sentence, verbatim (markers stripped), or '' if there is none.
    Used for the short homepage summary card; the full piece opens in a modal."""
    m = re.search(r"^## Thesis\b[^\n]*\n+(.*?)(?=^## |\Z)", body, re.S | re.M)
    if not m:
        return ""
    for para in re.split(r"\n\s*\n", m.group(1).strip()):
        pm = re.fullmatch(r"\*\*(.+?)\*\*", para.strip(), re.S)
        if pm:
            return " ".join(pm.group(1).split())
    return ""


def latest_post(src_dir: Path = SRC_DIR):
    posts = []
    for p in sorted(src_dir.glob("*.md")) if src_dir.is_dir() else []:
        if not _FILE_RE.match(p.name):
            continue
        try:
            posts.append(parse_post(p.read_text(encoding="utf-8")))
        except ValueError as e:
            print(f"  ⚠ commentary: skipping {p.name}: {e}", file=sys.stderr)
    if not posts:
        return None
    return max(posts, key=lambda x: x["date"])


def build(src_dir: Path = SRC_DIR) -> dict:
    post = latest_post(src_dir)
    if not post:
        return {"empty": True}
    body = strip_signup_section(post["body"])
    out = {"title": html.escape(post["title"], quote=False), "date": post["date"],
           "author": html.escape(post["author"], quote=False), "html": render_markdown(body)}
    summary = thesis_summary(post["body"])
    if summary:  # optional: the homepage card shows it above a "Read the full commentary" button
        out["summary"] = _inline(html.escape(summary, quote=False))
    return out


BAKE_START = "<!--commentary-lastgood:start-->"
BAKE_END = "<!--commentary-lastgood:end-->"


def bake(page: Path, data: dict) -> bool:
    """Embed the last good post in the page between the BAKE markers, so the card can still
    show it when latest.json fails to load. An empty export never overwrites a baked copy."""
    if data.get("empty") or not data.get("html"):
        return False
    text = page.read_text(encoding="utf-8")
    a, b = text.find(BAKE_START), text.find(BAKE_END)
    if a < 0 or b < a:
        raise ValueError(f"{page}: commentary bake markers not found")
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    tag = f'<script type="application/json" id="commentary-lastgood">{blob}</script>'
    page.write_text(text[:a + len(BAKE_START)] + tag + text[b:], encoding="utf-8")
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=SRC_DIR)
    ap.add_argument("--out", type=Path, default=OUT_PATH)
    ap.add_argument("--check", type=Path, help="validate one post file and exit")
    ap.add_argument("--bake", type=Path, help="also embed the post in this HTML page as the last-good fallback")
    a = ap.parse_args(argv)
    if a.check:
        if not _FILE_RE.match(a.check.name):
            print("file name must be YYYY-MM-DD.md"); return 1
        try:
            p = parse_post(a.check.read_text(encoding="utf-8"))
        except ValueError as e:
            print(f"invalid: {e}"); return 1
        if p["date"] != a.check.stem:
            print("front-matter date must match the file name"); return 1
        print(f"ok: {p['date']} · {p['title']} · {p['author']}"); return 0
    data = build(a.src)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if a.bake and bake(a.bake, data):
        print(f"  ✓ commentary: baked last-good copy into {a.bake}")
    print(f"  ✓ commentary: {'no post yet' if data.get('empty') else data['date'] + ' ' + data['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
