"""Live "Now" lines for the 7 team cards/panels in the Site Flow strip (site/data/pipeline_strip.json -> "bots").

Jared, Dec 16, 2026, 11:48 PM CT (decisions.md): "They should each have more detail about what they are doing right now".
Templates: G(ai)ndolf, /workspace/gandolf/now_lines_2026-12-16.md.

Rules
- Every value comes from real activity data in the repo (or a box log, when present). Nothing is typed by hand.
- Each entry: now (the line, without "Now: "), now_as_of (ISO, CT), now_source, template
  (primary | second | fallback), show_now (False for fallbacks: no "Now" prefix), show_stamp
  (False for Tony's primary, where {when} sits inside the line), inline_when (Tony primary),
  when (static CT fallback text for the stamp; the page recomputes it live from now_as_of).
- Newest event older than 7 days (or missing) -> the fallback line, no "Now".
  Scout exception (Wendy, Dec 17 2026): >7 days -> 'Last: {latest published piece title}' with its date stamp.
- Titles cut at 60 characters with "…". Singular when n = 1.
- Privacy filter: anything mentioning JG, the trade desk, dragonfly, paper book, positions, tickers,
  ANT, stops, cash, the word "bet", quotes, or a box path is never used; the next template/fallback is.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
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

PRIVATE_RE = re.compile(
    r"\bJG\b|trade[ -]?desk|dragonfly|paper[ -]?book|\bpositions?\b|\btickers?\b|\bANT\b|\bstops?\b|\bcash\b"
    r"|\bbets?\b|\bbetting\b|/workspace|\btrades?\b|\btrading\b",
    re.I,
)
QUOTE_RE = re.compile(r"[\"“”]")
INTERNAL_RE = re.compile(r"\b(contradiction|shallow|broken|bug|error|wrong|fail\w*|plumbing|hotfix|revert|complaint|audit)\b", re.I)  # Red Team (PR #1132): internal-critique headings are not public product calls.
RESEARCH_PAGES = ("stranded-chips.html", "ai-borrowers.html", "power-bottleneck.html", "compute-thesis.html", "healthcare.html", "qqq-filter.html")  # stranded-chips.html published Dec 20, 2026; ai-borrowers.html published Dec 17, 2026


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
    return bool(s) and not PRIVATE_RE.search(s) and "/workspace" not in s


def cut_title(t: str, n: int = TITLE_MAX) -> str:
    t = re.sub(r"\s+", " ", str(t or "")).strip()
    return t if len(t) <= n else t[:n].rstrip(" .,;:—-") + "…"


def plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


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
    return f"{MON[ts.month - 1]} {ts.day}"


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


def now_wendy(now: datetime, decisions: Optional[Path] = None) -> Optional[dict]:
    p = Path(decisions) if decisions else Path(os.environ.get("DECISIONS_PATH") or BOX_DECISIONS)
    if not p.exists():
        return None  # not on this machine (e.g. GitHub Actions): caller carries the previous entry
    best = None
    rx = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})\s*(AM|PM)?\s*CT\s*[—–-]+\s*(.+?)\s*$", re.I)
    for line in p.read_text(encoding="utf-8").splitlines():
        m = rx.match(line.strip())
        if not m:
            continue
        d, hh, mm, ap, topic = m.groups()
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
        if INTERNAL_RE.search(topic):
            continue
        if QUOTE_RE.search(topic) or "'" in topic or not safe_text(topic) or "portfolio" in topic.lower():
            continue
        topic = topic.strip().rstrip(".")
        if len(topic) > TITLE_MAX or ":" in topic and "jared" in topic.lower():
            continue
        if best is None or ts > best[0]:
            best = (ts, topic)
    if not best or not _fresh(best[0], now):
        return _fallback("wendy", now)
    return _entry("wendy", f"logged Jared's call on {best[1]}.", best[0],
                  "decisions log: latest public-safe decision heading", "second", now)


def now_ditka(now: datetime, summaries: Optional[Path] = None) -> Optional[dict]:
    p = Path(summaries) if summaries else ps.SITE_DIR / "data" / "podcast_summaries.json"
    ref = _ref()
    # A summary that is published in the checked-out tree but not yet on
    # origin/main (a publish PR before merge) has no commit on origin/main.
    # Fall back to HEAD for that summary only, so the line names the newest
    # published summary in the data being built instead of an older one.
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
    for iid, show, title in sorted(cands, reverse=True)[:15]:
        ts = _first_commit_time(f'"id": {iid},', "site/data/podcast_summaries.json", ref)
        ts_ref = ref
        if ts is None and head_ref:
            ts = _first_commit_time(f'"id": {iid},', "site/data/podcast_summaries.json", head_ref)
            ts_ref = head_ref
        if ts is None:
            continue
        if not _fresh(ts, now):
            break
        e = _entry("ditka", f"summarizing {show}: {cut_title(title)}" + ("" if len(re.sub(r"\s+", " ", title).strip()) > TITLE_MAX else "."), ts,
                   f"site/data/podcast_summaries.json: newest published summary (id {iid}); time = first commit on {ts_ref} containing it",
                   "primary", now)
        if e:
            return e
    # second: picks in the 7-day window from the scoring ledger
    sp = ps.resolve_scores_path()
    if sp is not None:
        try:
            d = json.loads(sp.read_text(encoding="utf-8"))
            start, end = ps._window(_win_day(now))
            from collections import Counter
            c = Counter()
            for ep in d.get("episodes") or []:
                t = _parse_iso(ep.get("published_at"))
                if t and ps._in(t.astimezone(timezone.utc).date(), start, end) and ep.get("publish") is True:
                    c[str(ep.get("feed_name") or "")] += 1
            ts = _parse_iso(d.get("exported_at"))
            if c and _fresh(ts, now):
                top = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                n = sum(c.values())
                e = _entry("ditka", f"picked {plural(n, 'episode')} this week. {top} leads.", ts,
                           "showrunner_scores.json: episodes published in the 7-day window with publish=true", "second", now)
                if e:
                    return e
        except Exception:
            pass
    return None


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
    if not _fresh(ts, now):
        return _fallback("ric", now)
    week = f"{MON[d.month - 1]} {d.day}"
    return _entry("ric", f"recap for week of {week} is out.", ts,
                  f"commentary/{f.name}: latest weekly recap (Published line)", "second", now)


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
        # Wendy (Dec 17 2026, follow-up on PR #1132): the >7d quiet line has no data behind it.
        # Show the last real published piece and its date instead: 'Last: {title}' + ' · {date}', no "Now:".
        e = _entry("scout", f"Last: {cut_title(best[1])}", ts,
                   f"site/{best[2]}: newest research piece ({best[3]} {MON[best[0].month-1]} {best[0].day}, {best[0].year}), more than 7 days old",
                   "fallback", now)
        if e is None:
            return None
        e["show_stamp"] = True
        e["when"] = f"{MON[best[0].month-1]} {best[0].day}"
        return e
    return _entry("scout", f'published "{cut_title(best[1])}".', ts,
                  f"site/{best[2]}: newest research piece ({best[3]} date on the page)", "second", now)


def now_gandolf(now: datetime) -> Optional[dict]:
    ref = _ref()
    out = _git(["log", ref, "-1", "--format=%H%x09%cI", "--", "pipeline/summary_overrides.json"])
    if out and out.strip():
        sha, ts_s = out.strip().split("\t")
        ts = _parse_iso(ts_s)
        if _fresh(ts, now):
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
                        e = _entry("gandolf", f"cleaned up {cut_title(title)}.", ts,
                                   f"git history of {ref}: latest commit changing pipeline/summary_overrides.json ({sha[:8]}), one summary edited",
                                   "second", now)
                        if e:
                            return e
                if npages:
                    e = _entry("gandolf", f"edited {plural(npages, 'page')}. Names, dates, sources checked.", ts,
                               f"git history of {ref}: latest commit changing pipeline/summary_overrides.json ({sha[:8]}); site pages it changed",
                               "primary", now)
                    if e:
                        return e
    # box sweep log (only on the box)
    if BOX_G_LOG.exists():
        heads = re.findall(r"^##\s+(\d{4}-\d{2}-\d{2})(?:\s+~?(\d{1,2}):(\d{2})\s*(AM|PM)\s*CT)?", BOX_G_LOG.read_text(encoding="utf-8"), re.M)
        ts_list = []
        for d, hh, mm, ap in heads:
            t = datetime.fromisoformat(d)
            if hh:
                h = int(hh) % 12 + (12 if ap.upper() == "PM" else 0)
                t = t.replace(hour=h, minute=int(mm))
            else:
                t = t.replace(hour=12)
            ts_list.append(t.replace(tzinfo=ps.CT))
        if ts_list and _fresh(max(ts_list), now):
            return _entry("gandolf", FALLBACK["gandolf"], None, "fallback: edit sweep logged, no page count", "fallback", now)
    return None


def now_redteam(now: datetime) -> Optional[dict]:
    sp = ps.resolve_scores_path()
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
        return None
    ts = max(stamps)
    if not _fresh(ts, now):
        return _fallback("redteam", now)
    # "matched" = both scores on the same side of the publish line (score >= 50)
    agree = sum(1 for e in both if (e["redteam_score"] >= 50) == (e["ditka_score"] >= 50))
    line = f"scored {plural(len(both), 'episode')}. {agree} matched Ditka."
    return _entry("redteam", line, ts,
                  "showrunner_scores.json: episodes released in the 7-day window with both a Red Team and a Ditka score; matched = same side of the score >= 50 publish line; time = latest redteam_scored_at",
                  "primary", now)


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
        if not _fresh(ts, now):
            return _fallback("tony", now)
        return _entry("tony", f"shipped #{m.group(1)}.", ts,
                      f"git history of {ref}: latest merged pull request on main", "primary", now)
    return None


# ---------------------------------------------------------------- assembly
def _carry(prev: Optional[dict], now: datetime, bot: str) -> Optional[dict]:
    if not isinstance(prev, dict) or not prev.get("now"):
        return None
    if prev.get("template") != "fallback":
        ts = _parse_iso(prev.get("now_as_of"))
        if not _fresh(ts, now):
            return None
    if not safe_text(prev.get("now")):
        return None
    kept = dict(prev)
    kept["carried_forward"] = True
    if kept.get("now_as_of") and kept.get("show_stamp") or kept.get("inline_when"):
        ts = _parse_iso(kept.get("now_as_of"))
        kept["when"] = when_text(ts, now) if ts else kept.get("when")
    return kept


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
        if e is None:
            e = _carry(prev_bots.get(bot), now, bot) or _fallback(bot, now, feeds, "source not available here")
        out[bot] = e
    return out
