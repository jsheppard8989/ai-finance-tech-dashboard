#!/usr/bin/env python3
"""Regenerate MU research from tracked source through the existing converter.

Layout, captions and chart alt text live in docs/research/mu/page_shell.html.
No quote fetching, database access or publishing.
"""
from pathlib import Path

import md_to_research_page

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs/research/mu"
PAGE = ROOT / "site/mu-memory-cycle.html"


def main():
    # Dec 4 2026: the public MU page was retired (all trade content left the site). The URL is a noindex
    # stub that must not be regenerated; the source stays under docs/research/mu for private reference.
    print("build_mu_research: retired; site/mu-memory-cycle.html is a stub and is not regenerated.")
    return 0


def _build_unpublished():  # kept for reference only; not called
    return md_to_research_page.main([
        str(SOURCE / "mu_page.md"), "--summary-md", str(SOURCE / "mu_summary.md"),
        "--title", "Micron and the Memory Cycle",
        "--asof", "Oct 30, 2026, before the open; entry model corrected Nov 5, 2026",
        "--page", str(SOURCE / "page_shell.html"), "--out", str(PAGE),
        "--strict", "--strip-comments",
    ])


if __name__ == "__main__":
    raise SystemExit(main())
