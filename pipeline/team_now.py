"""Live "Now" lines for the 7 team cards/panels in the Site Flow strip (site/data/pipeline_strip.json -> "bots").

Jared, Dec 16, 2026, 11:48 PM CT (decisions.md): "They should each have more detail about what they are doing right now".
Jared, Dec 21, 2026, 3:29 PM CT (decisions.md): "Let's not wait for manual PRs to keep them up to date."
Templates: G(ai)ndolf, now_lines_2026-12-16.

Rules
- Every value comes from real activity data in the repo (or a box log, when present). Nothing is typed by hand.
- Each entry: now (the line, without "Now: "), now_as_of (ISO, CT), now_source, template
  (primary | second | fallback), show_now (False for fallbacks: no "Now" prefix), show_stamp
  (False for Tony's primary, where {when} sits inside the line), inline_when (Tony primary),
  when (static CT fallback text for the stamp; the page recomputes it live from now_as_of).
- Newest real dated event older than 7 days -> 'Last: {item}' with show_now=False, show_stamp=True,
  and when='{Mon D}' (rendered as 'Last: {item} · {date}'). Generic fallback only when no dated event exists.
- Titles cut at 60 characters with "…". Singular when n = 1.
- Strict public-only privacy filter (fail-closed): anything mentioning JG, the trade desk, options desk,
  dragonfly, paper book/trade, IRA, personal portfolio, positions, tickers, price targets, spreads, stops,
  cash, margin, the word "bet", quotes, or a box path is never used. Decisions log headings must also match
  the explicit public-team allowlist and have a clean non-private section body.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import pipeline_strip as ps

BOT_IDS = ("wendy", "ditka", "ric", "scout", "gandolf", "redteam", "tony")
MAX_AGE = timedelta(days=7)
TITLE_MAX = 60
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

FALLBACK = {
    "wendy": "setting the week's plan.",
    "ditka": "scanning {feeds} feeds.",
    "ric": "reading the week's tape.",
    "scout": "digging for the next piece.",
    "gandolf": "sweeping the site.",
    "redteam": "grading the latest picks.",
    "tony": "keeping the lights on.",
}

BOX_DECISIONS = Path("/workspace/cos/decisions.md")
BOX_G_LOG = Path("/workspace/gandolf/sent-log.md")

# Strict blocklist: zero private trade desk / JG / options / IRA / personal portfolio / ticker-pick / box path leaks.
PRIVATE_RE = re.compile(
    r"\bJG\b|trade[ -]?desk|options?[ -]?desk|private[ -]?desk|dragonfly|paper[ -]?book|paper[ -]?trade"
    r"|\brulebook\b|bot[ _-]?game|4_megacap|\bmegacap\b"
    r"|\bIRA\b|traditional\s+ira|roth\s+ira|robinhood|brokerage|personal\s+portfolio|\bportfolio\b"
    r"|\bpositions?\b|\bholdings?\b|\bshares?\b|\bcash\b|\bmargin\b"
    r"|\btickers?\b|ticker\s+picks?|price\s+targets?|\boptions?\b"
    r"|(?:call|put|credit|debit|box)\s+spreads?|covered\s+calls?|iron\s+condors?|\bstrikes?\b"
    r"|max\s+(?:loss|gain)|\bbreakeven\b|\bstops?\b|stop[ -]?out|entry\s*/\s*exit|\bP&L\b|\bPnL\b"
    r"|\bwatchlist\b|\bscoreboard\b|\bbasket\b"
    r"|\b(?:ANT|MSTR|GOOGL|LRCX|TLT|SPCX|ASTS|FRMI|CIFR|SPY|QQQ)\b"
    r"|\bbets?\b|\bbetting\b|/workspace|/cursor|~/|\btrades?\b|\btrading\b",
    re.I,
)

# Section-body blocklist for decisions.md: catches private-desk calls even when the heading itself looks innocuous.
PRIVATE_BODY_RE = re.compile(
    r"\bJG\s+chat\b|\bin\s+JG\b|\bfrom\s+JG\b|dragonfly-private|4_megacap"
    r"|options?[ -]?desk|private[ -]?desk|paper[ -]?trade|paper[ -]?book"
    r"|(?:call|put|credit|debit|box)\s+spreads?|covered\s+calls?|iron\s+condors?"
    r"|max\s+(?:loss|gain)|stop[ -]?out|\bIRA\b|traditional\s+ira|roth\s+ira"
    r"|robinhood|brokerage|personal\s+portfolio|price\s+targets?|ticker\s+picks?"
    r"|\b(?:MSTR|ANT)\b",
    re.I,
)

# Fail-closed public-team allowlist for decisions.md headings: only public-team / public-site calls are eligible.
PUBLIC_TEAM_ALLOWLIST_RE = re.compile(
    r"\b(?:wendy|scout|ditka|ditka89|ric|g\(ai\)ndolf|gandolf|red\s+team|tony|tony\s+b)\b"
    r"|\b(?:site\s+flow|pipeline_strip|bot\s+cards?|team\s+cards?|homepage|public\s+site|github\s+pages)\b"
    r"|\b(?:podcast|podcasts|showrunner|summaries|feeds?|moonshots|lyn\s+alden|commentary|recap|research)\b"
    r"|\b(?:stranded-chips|ai-borrowers|power-bottleneck|compute-thesis|healthcare|linkedin|publish_guard)\b"
    r"|\b(?:voice\s+pass|focus\s+line|card\s+format|header|about|strip|billions|signup|signups|newsletter)\b"
    r"|\bPR\s*#\d+\b",
    re.I,
)

QUOTE_RE = re.compile(r'["“”]')
INTERNAL_RE = re.compile(
    r"\b(contradiction|shallow|broken|bug|error|wrong|fail\w*|plumbing|hotfix|revert|complaint|audit)\b",
    re.I,
)  # Red Team (PR #1132): internal-critique headings are not public product calls.
RESEARCH_PAGES = (
    "stranded-chips.html",
    "ai-borrowers.html",
    "power-bottleneck.html",
    "compute-thesis.html",
    "healthcare.html",
    "qqq-filter.html",
)  # stranded-chips.html published Dec 20, 2026; ai-borrowers.html published Dec 17, 2026


# ---------------------------------------------------------------- helpers
def _git(args: list[str], cwd: Optional[Path] = None) -> Optional[str]:
    try:
        r = subprocess.run(["git", *args], cwd=cwd or ps.REPO_ROOT, capture_output=True, text=True, timeout=60)
        return r.stdout if r.returncode == 0 else None
    except Exception:
        return None


def _ref() -> str:
    return "origin/main" if _git(["rev-parse", "--verify", "-q", "origin/main"]) is not None else "HEAD"


def _parse_iso(s) -> Optional[datetime]:
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.replace(tzinfo=ps.CT) if t.tzinfo is None else t.astimezone(ps.CT)


def safe_text(s: Optional[str]) -> bool:
    return bool(s) and not PRIVATE_RE.search(s) and "/workspace" not in s and "/cursor" not in s


def validate_bots_public_safe(bots: dict) -> list[str]:
    """Fail-closed privacy check over an assembled bots dict. Returns list of violations (empty = safe)."""
    violations: list[str] = []
    if not isinstance(bots, dict):
        return ["bots payload is not a dict"]
    for bot, entry in bots.items():
        if not isinstance(entry, dict):
            violations.append(f"{bot}: entry is not a dict")
            continue
        for field in ("now", "now_source", "when"):
            val = entry.get(field)
            if val is None:
                continue
            s = str(val)
            if not safe_text(s):
                m = PRIVATE_RE.search(s)
                hit = m.group(0) if m else "unsafe path"
                violations.append(f"{bot}.{field}: blocked pattern {hit!r} in {s!r}")
    return violations


def cut_title(t: str, n: int = TITLE_MAX) -> str:
    t = re.sub(r"\s+", " ", str(t or "")).strip()
    return t if len(t) <= n else t[:n].rstrip(" .,;:—-") + "…"


def plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def short_date(ts: datetime) -> str:
    ts = ts.astimezone(ps.CT)
    return f"{MON[ts.month - 1]} {ts.day}"


def when_text(ts: datetime, now: datetime) -> str:
    """Static fallback stamp: '2h ago' / 'today 9:40 AM CT' / 'Dec 15' (the page recomputes it live)."""
    ts = ts.astimezone(ps.CT)
    now = now.astimezone(ps.CT)
    age = now - ts
    if timedelta(0) <= age < timedelta(hours=1):
        return f"{max(1, int(age.total_seconds() // 60))}m ago"
    if timedelta(0) <= age < timedelta(hours=6):
        return f"{int(age.total_seconds() // 3600)}h ago"
    clock = ts.strftime("%I:%M %p").lstrip("0") + " CT"
    if ts.date() == now.date():
        return f"today {clock}"
    return short_date(ts)


def _fresh(ts: Optional[datetime], now: datetime) -> bool:
    return ts is not None and timedelta(days=-1) <= (now - ts) <= MAX_AGE


def _entry(bot: str, line: str, ts: Optional[datetime], source: str, template: str, now: datetime) -> Optional[dict]:
    check = line
    if bot == "scout" and template == "second" and line.startswith('published "') and line.endswith('".'):
        check = line[len('published "'):-2]  # the template's own quotes around the title
    if not safe_text(check) or QUOTE_RE.search(check):
        return None
    fallback = template == "fallback"
    e = {
        "now": line,
        "now_as_of": ps._iso(ts) if ts else None,
        "now_source": source,
        "template": template,
        "show_now": not fallback,
        "show_stamp": (not fallback) and not (bot == "tony" and template == "primary"),
        "inline_when": bot == "tony" and template == "primary",
        "when": when_text(ts, now) if (ts and not fallback) else None,
    }
    if not safe_text(source):
        e["now_source"] = "repo data"
    return e


def _last_entry(bot: str, item: str, ts: datetime, source: str, now: datetime) -> Optional[dict]:
    """Format >7d quiet activity cleanly as 'Last: {item}' with date stamp ('· {Mon D}'), no 'Now:'."""
    cleaned = str(item or "").strip()
    if cleaned.startswith("Last: "):
        cleaned = cleaned[len("Last: "):].strip()
    cleaned = cleaned.rstrip(".")
    e = _entry(bot, f"Last: {cleaned}", ts, f"{source} (more than 7 days old)", "fallback", now)
    if e is None:
        return None
    e["show_stamp"] = True
    e["inline_when"] = False
    e["when"] = short_date(ts)
    return e


def _fallback(bot: str, now: datetime, feeds: Optional[int] = None, why: str = "no fresh event in the last 7 days") -> dict:
    line = FALLBACK[bot]
    if bot == "ditka":
        line = f"scanning {plural(feeds, 'feed')}." if feeds else "scanning the feeds."
    return _entry(bot, line, None, f"fallback: {why}", "fallback", now)


# ---------------------------------------------------------------- sources
def _first_commit_time(needle: str, path: str, ref: str) -> Optional[datetime]:
    out = _git(["log", ref, "--format=%cI", "-S", needle, "--", path])
    if not out or not out.strip():
        return None
    return _parse_iso(out.strip().splitlines()[-1])


def _clean_decision_topic(topic: str) -> str:
    # Strip short hex sha256 prefixes (7-12 lowercase hex chars with both a digit and a-f letter, e.g. 19a292d3)
    topic = re.sub(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,12}\b", "", topic)
    topic = re.sub(r"\s+", " ", topic).strip().rstrip(".")
    if len(topic) > TITLE_MAX:
        # Strip trailing parenthetical if that cleanly fits within TITLE_MAX
        stripped = re.sub(r"\s*\([^()]*\)\s*$", "", topic).strip().rstrip(".")
        if stripped and len(stripped) <= TITLE_MAX:
            return stripped
        return cut_title(topic, TITLE_MAX)
    return topic


def now_wendy(now: datetime, decisions: Optional[Path] = None) -> Optional[dict]:
    p = Path(decisions) if decisions else Path(os.environ.get("DECISIONS_PATH") or BOX_DECISIONS)
    if not p.exists():
        return None  # not on this machine (e.g. GitHub Actions): caller carries the previous entry
    rx = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})\s*(AM|PM)?\s*CT\s*[—–-]+\s*(.+?)\s*$", re.I)

    # Parse into (heading_match, body_lines) sections so both heading and body are privacy-checked.
    sections: list[tuple[re.Match, list[str]]] = []
    cur_m: Optional[re.Match] = None
    cur_body: list[str] = []
    for raw_line in p.read_text(encoding="utf-8").splitlines():
        m = rx.match(raw_line.strip())
        if m:
            if cur_m is not None:
                sections.append((cur_m, cur_body))
            cur_m, cur_body = m, []
        elif cur_m is not None:
            cur_body.append(raw_line)
    if cur_m is not None:
        sections.append((cur_m, cur_body))

    best = None
    for m, body_lines in sections:
        d, hh, mm, ap, raw_topic = m.groups()
        hh = int(hh)
        if ap:
            ap = ap.upper()
            if ap == "PM" and hh != 12:
                hh += 12
            if ap == "AM" and hh == 12:
                hh = 0
        try:
            ts = datetime.fromisoformat(d).replace(hour=hh, minute=int(mm), tzinfo=ps.CT)
        except ValueError:
            continue
        body_text = "\n".join(body_lines)
        if INTERNAL_RE.search(raw_topic):
            continue
        if QUOTE_RE.search(raw_topic) or "'" in raw_topic or not safe_text(raw_topic):
            continue
        if PRIVATE_BODY_RE.search(body_text):
            continue
        if not PUBLIC_TEAM_ALLOWLIST_RE.search(raw_topic):
            continue
        if ":" in raw_topic and "jared" in raw_topic.lower():
            continue
        topic = _clean_decision_topic(raw_topic)
        if not topic or not safe_text(topic):
            continue
        if best is None or ts > best[0]:
            best = (ts, topic)
    if not best:
        return _fallback("wendy", now)
    ts, topic = best
    if re.match(r"^ship\b", topic, re.I):
        call_phrase = f"logged Jared's call to {topic[0].lower() + topic[1:]}"
    else:
        call_phrase = f"logged Jared's call on {topic}"
    if not _fresh(ts, now):
        return _last_entry("wendy", call_phrase, ts,
                           "decisions log: latest public-safe decision heading", now)
    return _entry("wendy", f"{call_phrase}.", ts,
                  "decisions log: latest public-safe decision heading", "second", now)


def now_ditka(now: datetime, summaries: Optional[Path] = None,
              scores_path: Optional[Path] = None) -> Optional[dict]:
    p = Path(summaries) if summaries else ps.SITE_DIR / "data" / "podcast_summaries.json"
    ref = _ref()
    head_ref = "HEAD" if ref != "HEAD" and _git(["rev-parse", "--verify", "-q", "HEAD"]) is not None else None
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(items, dict):
            items = next((v for v in items.values() if isinstance(v, list)), [])
    except Exception:
        items = []
    cands = []
    for it in items:
        try:
            iid = int(it.get("id"))
        except (TypeError, ValueError):
            continue
        if it.get("publish") is False:
            continue  # held back by the publish gate: not shown on the site
        show, title = str(it.get("podcast_name") or "").strip(), str(it.get("episode_title") or "").strip()
        if not show or not title or not safe_text(show) or not safe_text(title):
            continue
        cands.append((iid, show, title))

    # Candidate A: newest published summary in site/data/podcast_summaries.json
    cand_summary: Optional[tuple[datetime, str, str, str]] = None
    for iid, show, title in sorted(cands, reverse=True)[:15]:
        ts = _first_commit_time(f'"id": {iid},', "site/data/podcast_summaries.json", ref)
        ts_ref = ref
        if ts is None and head_ref:
            ts = _first_commit_time(f'"id": {iid},', "site/data/podcast_summaries.json", head_ref)
            ts_ref = head_ref
        if ts is None:
            continue
        line = f"summarizing {show}: {cut_title(title)}" + ("" if len(re.sub(r"\s+", " ", title).strip()) > TITLE_MAX else ".")
        src = f"site/data/podcast_summaries.json: newest published summary (id {iid}); time = first commit on {ts_ref} containing it"
        if _entry("ditka", line, ts, src, "primary", now) is not None:
            cand_summary = (ts, line, src, "primary")
            break

    # Candidate B: Show Runner scoring/picks run (showrunner_scores.json)
    cand_scores: Optional[tuple[datetime, str, str, str]] = None
    sp = Path(scores_path) if scores_path else ps.resolve_scores_path()
    if sp is not None:
        try:
            d = json.loads(sp.read_text(encoding="utf-8"))
            start, end = ps._window(_win_day(now))
            c = Counter()
            for ep in d.get("episodes") or []:
                t = _parse_iso(ep.get("published_at"))
                if t and ps._in(t.astimezone(timezone.utc).date(), start, end) and ep.get("publish") is True:
                    c[str(ep.get("feed_name") or "")] += 1
            ts = _parse_iso(d.get("exported_at"))
            if c and ts is not None:
                top = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                n = sum(c.values())
                line = f"picked {plural(n, 'episode')} this week. {top} leads."
                src = "showrunner_scores.json: episodes published in the 7-day window with publish=true"
                if _entry("ditka", line, ts, src, "second", now) is not None:
                    cand_scores = (ts, line, src, "second")
        except Exception:
            pass

    available = [x for x in (cand_summary, cand_scores) if x is not None]
    if not available:
        return None
    # Pick whichever real activity is newer (e.g., today's midday Show Runner run beats yesterday's summary commit).
    ts, line, src, tpl = max(available, key=lambda x: x[0])
    if not _fresh(ts, now):
        return _last_entry("ditka", line, ts, src, now)
    return _entry("ditka", line, ts, src, tpl, now)


def now_ric(now: datetime, cdir: Optional[Path] = None) -> Optional[dict]:
    cdir = Path(cdir) if cdir else ps.REPO_ROOT / "commentary"
    files = sorted(f for f in cdir.glob("*.md") if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", f.name)) if cdir.exists() else []
    if not files:
        return None
    f = files[-1]
    text = f.read_text(encoding="utf-8")
    m = re.search(r"\*\*Published[^*]*?(\d{1,2}):(\d{2})\s*(AM|PM)\s*CT", text)
    d = date.fromisoformat(f.stem)
    if m:
        hh = int(m.group(1)) % 12 + (12 if m.group(3).upper() == "PM" else 0)
        ts = datetime(d.year, d.month, d.day, hh, int(m.group(2)), tzinfo=ps.CT)
    else:
        ts = datetime(d.year, d.month, d.day, 12, 0, tzinfo=ps.CT)
    week = f"{MON[d.month - 1]} {d.day}"
    src = f"commentary/{f.name}: latest weekly recap (Published line)"
    if not _fresh(ts, now):
        return _last_entry("ric", f"recap for week of {week}", ts, src, now)
    return _entry("ric", f"recap for week of {week} is out.", ts, src, "second", now)


def _page_date(html: str) -> Optional[tuple[date, str]]:
    """Newest dated 'Updated/Revised/As of/First published Mon D, YYYY' line on a research page."""
    best = None
    for m in re.finditer(r"(Updated|Revised|As of|First published|Published):?\s+([A-Z][a-z]{2})[a-z]*\.?\s+(\d{1,2}),\s+(\d{4})", html):
        try:
            d = date(int(m.group(4)), MON.index(m.group(2)) + 1, int(m.group(3)))
        except ValueError:
            continue
        if best is None or d > best[0]:
            best = (d, m.group(1))
    return best


def now_scout(now: datetime, site: Optional[Path] = None) -> Optional[dict]:
    site = Path(site) if site else ps.SITE_DIR
    best = None
    for name in RESEARCH_PAGES:
        p = site / name
        if not p.exists():
            continue
        html = p.read_text(encoding="utf-8", errors="replace")
        if "This page has been retired" in html:
            continue
        t = re.search(r"<title>([^<|]+)", html)
        pd = _page_date(html)
        if not t or not pd:
            continue
        title = t.group(1).strip()
        if best is None or pd[0] > best[0]:
            best = (pd[0], title, name, pd[1])
    if not best:
        return None
    ts = datetime(best[0].year, best[0].month, best[0].day, 12, 0, tzinfo=ps.CT)
    if not _fresh(ts, now):
        return _last_entry(
            "scout",
            cut_title(best[1]),
            ts,
            f"site/{best[2]}: newest research piece ({best[3]} {MON[best[0].month-1]} {best[0].day}, {best[0].year})",
            now,
        )
    return _entry("scout", f'published "{cut_title(best[1])}".', ts,
                  f"site/{best[2]}: newest research piece ({best[3]} date on the page)", "second", now)


def now_gandolf(now: datetime) -> Optional[dict]:
    ref = _ref()
    out = _git(["log", ref, "-1", "--format=%H%x09%cI", "--", "pipeline/summary_overrides.json"])
    last_git: Optional[tuple[datetime, str, str]] = None
    if out and out.strip():
        sha, ts_s = out.strip().split("\t")
        ts = _parse_iso(ts_s)
        if ts is not None:
            parent = _git(["rev-parse", f"{sha}^"])
            if parent:
                old = _git(["show", f"{parent.strip()}:pipeline/summary_overrides.json"]) or "{}"
                new = _git(["show", f"{sha}:pipeline/summary_overrides.json"]) or "{}"
                try:
                    o, n = json.loads(old), json.loads(new)
                except Exception:
                    o, n = {}, {}
                ids = set()
                for key in ("summaries", "title_overrides"):
                    a, b = o.get(key) or {}, n.get(key) or {}
                    if isinstance(a, dict) and isinstance(b, dict):
                        ids |= {k for k in set(a) | set(b) if a.get(k) != b.get(k)}
                pages = _git(["show", "--name-only", "--format=", sha]) or ""
                npages = len([l for l in pages.splitlines() if l.startswith("site/") and l.endswith(".html")])
                if len(ids) == 1:
                    try:
                        summ = json.loads((ps.SITE_DIR / "data" / "podcast_summaries.json").read_text(encoding="utf-8"))
                        title = next((s.get("episode_title") for s in summ if str(s.get("id")) == str(next(iter(ids)))), None)
                    except Exception:
                        title = None
                    if title:
                        line = f"cleaned up {cut_title(title)}."
                        src = f"git history of {ref}: latest commit changing pipeline/summary_overrides.json ({sha[:8]}), one summary edited"
                        if _fresh(ts, now):
                            e = _entry("gandolf", line, ts, src, "second", now)
                            if e:
                                return e
                        else:
                            last_git = (ts, line, src)
                if npages:
                    line = f"edited {plural(npages, 'page')}. Names, dates, sources checked."
                    src = f"git history of {ref}: latest commit changing pipeline/summary_overrides.json ({sha[:8]}); site pages it changed"
                    if _fresh(ts, now):
                        e = _entry("gandolf", line, ts, src, "primary", now)
                        if e:
                            return e
                    elif last_git is None:
                        last_git = (ts, f"edited {plural(npages, 'page')}", src)
    # box sweep log (only on the box)
    if BOX_G_LOG.exists():
        heads = re.findall(r"^##\s+(\d{4}-\d{2}-\d{2})(?:\s+~?(\d{1,2}):(\d{2})\s*(AM|PM)\s*CT)?",
                           BOX_G_LOG.read_text(encoding="utf-8"), re.M)
        ts_list = []
        for d, hh, mm, ap in heads:
            t = datetime.fromisoformat(d)
            if hh:
                h = int(hh) % 12 + (12 if ap.upper() == "PM" else 0)
                t = t.replace(hour=h, minute=int(mm))
            else:
                t = t.replace(hour=12)
            ts_list.append(t.replace(tzinfo=ps.CT))
        if ts_list:
            latest_sweep = max(ts_list)
            if _fresh(latest_sweep, now):
                return _entry("gandolf", "completed daily site sweep.", latest_sweep,
                              "editor sweep log: latest daily sweep", "second", now)
            if last_git is None or latest_sweep > last_git[0]:
                return _last_entry("gandolf", "daily site sweep", latest_sweep,
                                   "editor sweep log: latest daily sweep", now)
    if last_git is not None:
        return _last_entry("gandolf", last_git[1], last_git[0], last_git[2], now)
    return None


def now_redteam(now: datetime, scores_path: Optional[Path] = None) -> Optional[dict]:
    sp = Path(scores_path) if scores_path else ps.resolve_scores_path()
    if sp is None:
        return None
    try:
        d = json.loads(sp.read_text(encoding="utf-8"))
    except Exception:
        return None
    start, end = ps._window(_win_day(now))

    def _rel(e):
        t = _parse_iso(e.get("published_at"))
        return t.astimezone(timezone.utc).date() if t else None

    both = [e for e in d.get("episodes") or []
            if isinstance(e.get("redteam_score"), (int, float)) and isinstance(e.get("ditka_score"), (int, float))
            and ps._in(_rel(e), start, end)]
    stamps = [_parse_iso(e.get("redteam_scored_at")) for e in both]
    stamps = [s for s in stamps if s]
    if not both or not stamps:
        # Check if there are older scored episodes for the >7d Last: line
        all_both = [e for e in d.get("episodes") or []
                    if isinstance(e.get("redteam_score"), (int, float))
                    and isinstance(e.get("ditka_score"), (int, float))
                    and _parse_iso(e.get("redteam_scored_at"))]
        if not all_both:
            return None
        latest_ts = max(_parse_iso(e["redteam_scored_at"]) for e in all_both)
        return _last_entry("redteam", f"scored {plural(len(all_both), 'episode')}", latest_ts,
                           "showrunner_scores.json: latest Red Team scored episode", now)
    ts = max(stamps)
    # "matched" = both scores on the same side of the publish line (score >= 50)
    agree = sum(1 for e in both if (e["redteam_score"] >= 50) == (e["ditka_score"] >= 50))
    line = f"scored {plural(len(both), 'episode')}. {agree} matched Ditka."
    src = ("showrunner_scores.json: episodes released in the 7-day window with both a Red Team and a Ditka score; "
           "matched = same side of the score >= 50 publish line; time = latest redteam_scored_at")
    if not _fresh(ts, now):
        return _last_entry("redteam", line, ts, src, now)
    return _entry("redteam", line, ts, src, "primary", now)


def now_tony(now: datetime) -> Optional[dict]:
    ref = _ref()
    out = _git(["log", ref, "--format=%cI%x09%s", "-n", "200"])
    if out is None:
        return None
    for line in out.splitlines():
        if "\t" not in line:
            continue
        ts_s, subj = line.split("\t", 1)
        m = re.search(r"\(#(\d+)\)\s*$", subj) or re.match(r"Merge pull request #(\d+)\b", subj)
        if not m:
            continue
        ts = _parse_iso(ts_s)
        if ts is None:
            continue
        src = f"git history of {ref}: latest merged pull request on main"
        if not _fresh(ts, now):
            return _last_entry("tony", f"shipped #{m.group(1)}", ts, src, now)
        return _entry("tony", f"shipped #{m.group(1)}.", ts, src, "primary", now)
    return None


# ---------------------------------------------------------------- assembly
def _carry(prev: Optional[dict], now: datetime, bot: str) -> Optional[dict]:
    if not isinstance(prev, dict) or not prev.get("now"):
        return None
    if not safe_text(prev.get("now")):
        return None
    ts = _parse_iso(prev.get("now_as_of"))
    if prev.get("template") != "fallback":
        if not _fresh(ts, now):
            if ts is not None:
                # Carried-forward real entry aged past 7 days: convert cleanly to 'Last: {item} · {date}'.
                src = str(prev.get("now_source") or "previous synced card")
                last = _last_entry(bot, str(prev["now"]), ts, src, now)
                if last is not None:
                    last["carried_forward"] = True
                    return last
            return None
    kept = dict(prev)
    kept["carried_forward"] = True
    if kept.get("now_as_of") and (kept.get("show_stamp") or kept.get("inline_when")):
        kept["when"] = when_text(ts, now) if ts else kept.get("when")
    return kept


def _should_prefer_prev(new_entry: dict, prev_entry: Optional[dict]) -> bool:
    """True when prev_entry is a safe, strictly newer real entry (e.g., CI lacks box files or has stale scores)."""
    if not isinstance(prev_entry, dict) or not prev_entry.get("now") or not safe_text(prev_entry.get("now")):
        return False
    prev_ts = _parse_iso(prev_entry.get("now_as_of"))
    if prev_ts is None:
        return False
    new_ts = _parse_iso(new_entry.get("now_as_of"))
    if new_ts is None:
        return True
    return prev_ts > new_ts


def _win_day(now: datetime) -> date:
    return WINDOW_DAY or now.date()


WINDOW_DAY: Optional[date] = None


def build_bots(now: Optional[datetime] = None, prev_bots: Optional[dict] = None,
               feeds: Optional[int] = None, as_of: Optional[date] = None) -> dict:
    """now = the real clock (freshness, relative stamps). as_of = the strip's as-of date, which
    anchors the 7-day windows; defaults to today (CT)."""
    now = now or ps._now_ct()
    global WINDOW_DAY
    WINDOW_DAY = as_of
    prev_bots = prev_bots or {}
    fns = {"wendy": now_wendy, "ditka": now_ditka, "ric": now_ric, "scout": now_scout,
           "gandolf": now_gandolf, "redteam": now_redteam, "tony": now_tony}
    out = {}
    for bot in BOT_IDS:
        try:
            e = fns[bot](now)
        except Exception:
            e = None
        prev_bot = prev_bots.get(bot)
        if e is None:
            e = _carry(prev_bot, now, bot) or _fallback(bot, now, feeds, "source not available here")
        elif _should_prefer_prev(e, prev_bot):
            carried = _carry(prev_bot, now, bot)
            if carried is not None:
                e = carried
        out[bot] = e
    return out
