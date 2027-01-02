#!/usr/bin/env python3
"""
Retired Trap Map (Nov 5, 2026): require its private-archive locator and no record
payloads anywhere in this public repository or Pages. The original Trap Map rules below remain for historical fixtures.

Evening publish guard (decisions log 2026-10-14 8:27 AM CT, packet item #4):
block any export that regresses public site content. Built after the 10/13
11:04 PM publish (c11bf113) wiped the Trap Map card ids and the
open-linked-card script, which #411 had to restore.

Runs in the publish path before anything is staged, committed or pushed:
  - publish_site.main() right after validate_site_bundle (also on --dry-run)
  - auto_pipeline.git_push() after fetch/pull --rebase, before `git add`

Fails closed. Each failure prints one line starting with
"ALERT publish guard:" plus the reason; the caller then refuses to publish.

Checks (candidate = working-tree site/, baseline = committed HEAD and
origin/main, i.e. what is live):
  1. Trap Map card ids: every <details class="ev" id=...> in the baseline
     trap-map.html, and every id pinned by pipeline/trap_home_override.json /
     site/data/trap_map_home.json, is still a card in trap-map.html.
  2. The open-linked-card script (hash -> open the matching <details>) is
     still in trap-map.html.
  3. No override fix undone: for every [old, new] pair in
     summary_overrides.json name_replacements, global_replacements,
     global_name_replacements and
     summaries[].replacements, the count of `old` in public site files is not
     higher than in the baseline. Nov 15 2026 (Jared, decisions.md 10:37 PM CT):
     only ACCURACY fixes block (name lists, any pair whose changed words carry
     a capital letter or a digit, i.e. names/figures/dates, and any pair whose
     old text has 'bet' wording). A plain-wording fix that comes back (changed
     words all lowercase) prints "WARN publish guard wording: ..." and never
     stops an export or PR. When unsure, a pair counts as accuracy. The Moonshots fix (#413) stays applied: no
     global "Moonshots Live" guest fix, and no record tying Cathie Wood to a
     Moonshots Live episode other than EP #296.
  4. Style gate: 'bet' wording hits (site_text_sanitize rules) in
     data.js, site/data/*.json and the Trap Map card text. Dec 20 2026
     (Jared, decisions.md 10:34 AM CT): hits in the podcast export data
     (data.js, site/data/*.json) are WARN-ONLY and print
     "WARN publish guard style: ..."; they never block an export or PR.
     The no-'bet' rule stays in force for our original research copy.
     The legacy Trap Map card-text check stays blocking.
     Scope (Nov 9
     2026, decisions.md ~11:15 PM CT): our own voice only. Attributed guest
     quotes (speaker-named quote records, "Name: ..." speaker lines in quote
     fields, inline quotes with a speaker cue) pass verbatim; unattributed
     quotes and all other copy stay strict.
  5. data.js generatedAt present and non-empty.
  6. data.js priceSnapshot present and non-empty.
  7. Homepage guest cites (Dec 30 2026): when pundit_appearances.json is
     missing, home_data.js must not drop below the committed cited-card
     count (and must not wipe to 0 while the baseline still had cites).
  8. podcast_summaries.json publish:true count (Dec 30 2026): must not drop
     to 0, or by more than PUBLISH_TRUE_DROP_MAX_FRAC (20%) versus the
     committed baseline. Catches failed-closed Ditka/stale-scores exports
     that strip publish flags (as #1217 / #1191 did).
  9. Staleness (check_staleness, Oct 15 2026; warn-only, prints
     "WARN publish guard staleness: ..."):
       a. debate contract: friday_iso > 7 days old and NOT resolved. A
          resolved last contract (resolution_status yes/no/void/resolved, or
          resolved_at set) is fine: debates are paused by Jared's decision.
          Becomes BLOCKING on CONTRACT_AGE_BLOCK_FROM (2026-10-29).
       b. "As of <date>, nothing new / checked ..." check-dates on live
          surfaces (trap-map.html, trap_map_home.json, debait.html) older
          than ASOF_MAX_DAYS. Reference dates ("cash as of Jun 30") are
          ignored. Warn-only.
       c. signed % moves on live surfaces with no date/period nearby.
          Warn-only.
  10. Red Team process fixes (process_checks.py, Oct 16 2026; prints
     "WARN publish guard process: ..." and logs JSON to
     $PUBLISH_GUARD_LOG_DIR or ~/.cache/publish_guard): wrong-if lint (a),
     derived-figure map site/data/derived_figures.json (b), ungraded items (c),
     STALE cards/tickets (e) are warn-only. The FACT gate (d) BLOCKS: a FACT
     label with no URL that is not "PENDING owner: .. due: .." (from
     process_checks.FACT_GATE_BLOCK_FROM, 2026-10-16; 0 violations that day).

CLI: python3 publish_guard.py [--site DIR] [--repo DIR]   (exit 1 = blocked)
"""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
from pathlib import Path
from datetime import date, datetime, timedelta
from typing import Iterable

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from site_text_sanitize import find_style_gate_hits, style_gate_hits  # noqa: E402

ALERT = "ALERT publish guard"
CARD_ID_RE = re.compile(r"<details\b[^>]*\bclass=\"ev\"[^>]*\bid=\"([^\"]+)\"|<details\b[^>]*\bid=\"([^\"]+)\"[^>]*\bclass=\"ev\"")
SCRIPT_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.S | re.I)
BASELINE_REFS = ("HEAD", "origin/main")


# ---------------------------------------------------------------- helpers
def _git_show(repo: Path, ref: str, relpath: str) -> str | None:
    try:
        r = subprocess.run(["git", "show", f"{ref}:{relpath}"], cwd=repo,
                           capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    return r.stdout if r.returncode == 0 else None


def _git_ls(repo: Path, ref: str, reldir: str) -> list[str]:
    try:
        r = subprocess.run(["git", "ls-tree", "--name-only", f"{ref}:{reldir}"], cwd=repo,
                           capture_output=True, text=True, timeout=30)
    except Exception:
        return []
    return r.stdout.split() if r.returncode == 0 else []


def card_ids(page: str) -> set[str]:
    return {a or b for a, b in CARD_ID_RE.findall(page or "")}


def has_open_linked_card_script(page: str) -> bool:
    for body in SCRIPT_RE.findall(page or ""):
        if ("location.hash" in body and "getElementById" in body
                and re.search(r"\.open\s*=\s*true", body) and "hashchange" in body):
            return True
    return False


def parse_data_js(text: str) -> dict:
    """Parse site/data/data.js (`const dashboardData = {...};`) into a dict."""
    a = text.index("{", text.index("const dashboardData"))
    b = text.index("\n};", a)
    body = re.sub(r"(?m)^\s*//.*$", "", text[a:b + 2])
    body = re.sub(r"(?m)^(\s*)([A-Za-z_]\w*):", r'\1"\2":', body)
    return json.loads(body)


def _public_rel_files(site: Path) -> list[str]:
    rel = ["data/data.js"] + (["data/home_data.js"] if (site / "data" / "home_data.js").is_file() else [])
    rel += sorted(f"data/{p.name}" for p in (site / "data").glob("*.json"))
    return rel + sorted(p.name for p in site.glob("*.html"))


def _scoped_rules(overrides: dict) -> list[tuple[str, dict, str, str]]:
    """Per-card (summaries[]) replacement pairs with their rule, for the per-card check."""
    out = []
    for rule in overrides.get("summaries") or []:
        if not isinstance(rule, dict):
            continue
        for pair in rule.get("replacements") or []:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                old, new = str(pair[0]), str(pair[1])
                if old and old not in new:
                    out.append((f"summaries[{rule.get('insight_id', '?')}]", rule, old, new))
    return out


# Card identity, mirroring export_data._rule_matches_episode_id / title matching.
def _is_episode_record(o: dict, episode_id) -> bool:
    return o.get("id") == episode_id and "podcast_name" in o and "episode_title" in o


def _norm_podcast_name(s: str) -> str:
    if not isinstance(s, str):
        return ""
    s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    return " ".join(s.split())


def _card_matches_rule(card: tuple, rule: dict) -> bool:
    """card = (insight_id, podcast_episode_id, own_id, titles[, podcast_name]).

    Legacy path is byte-compatible with main: when podcast_episode_id is set, match that
    episode id (or fall through to insight_id/own id). match_all_anchors is a separate
    AND path: episode id only against episode-id fields, podcast_name exact after norm.
    """
    c_iid, c_pe, c_id, titles = card[0], card[1], card[2], card[3]
    pod = card[4] if len(card) > 4 else ""
    pe, iid, et = rule.get("podcast_episode_id"), rule.get("insight_id"), rule.get("episode_title")
    pn = rule.get("podcast_name")

    if rule.get("match_all_anchors"):
        checks = []
        if pe is not None:
            # Episode id only — never treat insight id / own insight id as the episode id.
            checks.append(c_pe == pe or (c_id == pe and titles.get("episode_title")))
        elif iid is not None:
            checks.append(c_iid == iid)
        if et:
            checks.append(any(isinstance(v, str) and et in v for v in titles.values()))
        if pn:
            checks.append(bool(pod) and _norm_podcast_name(pn) == _norm_podcast_name(pod))
        return bool(checks) and all(checks)

    # Legacy (main):
    if pe is not None:
        if c_pe == pe or (c_id == pe and c_pe is None and titles.get("episode_title")):
            return True
        return iid is not None and (c_iid == iid or c_id == iid)
    if et:
        return any(isinstance(v, str) and et in v for v in titles.values())
    if iid is not None:
        return c_iid == iid or c_id == iid
    return False


def _card_identity(o: dict):
    """Return a card tuple if dict o is a card/episode/insight/deep-dive record, else None."""
    titles = {k: o.get(k) for k in ("episode_title", "title", "insight_title") if isinstance(o.get(k), str)}
    pod = ""
    for k in ("podcast_name", "source_name", "podcast"):
        if isinstance(o.get(k), str) and o.get(k).strip():
            pod = o[k]
            break
    # Fifth element is optional podcast/source name for match_all_anchors; legacy callers
    # that unpack four values still work via card[0:4].
    if "podcast_episode_id" in o or "insight_id" in o:
        return (o.get("insight_id"), o.get("podcast_episode_id"), o.get("id"), titles, pod)
    if "podcast_name" in o and "episode_title" in o and "id" in o:
        return (None, None, o.get("id"), titles, pod)  # podcast_summaries episode record
    if "id" in o and ("summary" in o or "key_takeaway" in o) and titles:
        return (None, None, o.get("id"), titles, pod)
    return None


def _count_scoped(obj, rules, acc_match, acc_unattr, card=None, attributed=False):
    """Count each rule's `old` inside its own card (acc_match) and in text that belongs to no
    card at all (acc_unattr). Text inside a different card is ignored."""
    if isinstance(obj, dict):
        ident = _card_identity(obj)
        if ident is not None:
            card, attributed = ident, True
        elif "id" in obj and not attributed:
            attributed = True  # some other identified record (pundit, Overton term, guest...)
        for v in obj.values():
            _count_scoped(v, rules, acc_match, acc_unattr, card, attributed)
    elif isinstance(obj, list):
        for v in obj:
            _count_scoped(v, rules, acc_match, acc_unattr, card, attributed)
    elif isinstance(obj, str):
        for i, (_key, rule, old, _new) in enumerate(rules):
            if old not in obj:
                continue
            n = obj.count(old)
            if card is not None:
                if _card_matches_rule(card, rule):
                    acc_match[i] += n
            elif not attributed:
                acc_unattr[i] += n


def _parse_public(rel: str, text: str):
    try:
        if rel.endswith(".js"):
            return parse_data_js(text) if "dashboardData" in text else None
        if rel.endswith(".json"):
            return json.loads(text)
    except Exception:
        return None
    return None


def _pairs(overrides: dict) -> list[tuple[str, str, str]]:
    out = []
    for key in ("name_replacements", "global_replacements", "global_name_replacements"):
        for pair in overrides.get(key) or []:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                out.append((key, str(pair[0]), str(pair[1])))
    for rule in overrides.get("summaries") or []:
        for pair in (rule or {}).get("replacements") or []:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                out.append((f"summaries[{rule.get('insight_id', '?')}]", str(pair[0]), str(pair[1])))
    # A swap whose old text survives inside the new text can't be counted.
    return [(k, o, n) for k, o, n in out if o and o not in n]


def _walk(obj, parent_title: str = ""):
    if isinstance(obj, dict):
        title = ""
        for k in ("last_episode_title", "episode_title", "title"):
            if isinstance(obj.get(k), str):
                title = obj[k]
                break
        yield obj, title or parent_title
        for v in obj.values():
            yield from _walk(v, title or parent_title)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v, parent_title)


# ---------------------------------------------------------------- staleness
WARN_STALE = "WARN publish guard staleness"
CONTRACT_AGE_BLOCK_FROM = date(2026, 10, 29)  # contract-age check blocks from this date
CONTRACT_MAX_AGE_DAYS = 7
ASOF_MAX_DAYS = 14
RESOLVED_STATUSES = {"yes", "no", "void", "resolved", "resolved_yes", "resolved_no", "resolved_void"}
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MON = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
ASOF_RE = re.compile(r"(?i)\bas of (?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+)?" + _MON
                     + r"\s+(\d{1,2})(?:,?\s+(\d{4}))?")
# Only "as of" dates that describe when we last checked count as check-dates.
CHECK_CUE_RE = re.compile(r"(?i)nothing new|no new|hasn.t|has not|haven.t|no filing|not yet|checked|no change|still")
PCT_RE = re.compile(r"(?<![\w.])[+\-\u2212]\d+(?:\.\d+)?%")
PERIOD_RE = re.compile(r"(?i)\b(since|from|through|to|between|as of|ytd|year[- ]to[- ]date|\d+[- ]day|week|month|quarter|q[1-4]|"
                       r"close|closes|session|intraday|today|yesterday)\b|" + _MON + r"\s+\d{1,2}|\b20\d\d\b")
TAG_RE = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.S | re.I)


def _today() -> date:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Chicago")).date()
    except Exception:
        return date.today()


def _md_date(mon: str, day: str, year: str | None, today: date) -> date | None:
    m = _MONTHS.get(mon[:3].lower())
    try:
        if year:
            return date(int(year), m, int(day))
        d = date(today.year, m, int(day))
        return date(today.year - 1, m, int(day)) if d > today + timedelta(days=60) else d
    except (TypeError, ValueError):
        return None


def _text(html_text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", html_text or "")))


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if not str(k).startswith("_"):
                yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _live_texts(site: Path) -> list[tuple[str, str]]:
    out = []
    for name in ("trap-map.html", "debait.html"):
        p = site / name
        if p.exists():
            out.append((name, _text(p.read_text(encoding="utf-8"))))
    p = site / "data" / "trap_map_home.json"
    if p.exists():
        try:
            out += [("trap_map_home.json", s) for s in _strings(json.loads(p.read_text(encoding="utf-8")))]
        except Exception:
            pass
    return out


def contract_is_resolved(c: dict) -> bool:
    st = str(c.get("resolution_status") or "").strip().lower()
    return st in RESOLVED_STATUSES or bool(str(c.get("resolved_at") or "").strip())


def check_contract_age(site: Path, today: date) -> list[str]:
    p = site / "audio" / "debate_contract.json"
    if not p.exists():
        return []
    try:
        c = json.loads(p.read_text(encoding="utf-8"))
        fri = date.fromisoformat(str(c.get("friday_iso") or "")[:10])
    except Exception:
        return []
    age = (today - fri).days
    if age <= CONTRACT_MAX_AGE_DAYS or contract_is_resolved(c) or c.get("paused") is True:
        return []
    return [f"debate contract friday_iso {fri} is {age} days old and not resolved "
            f"(still shown as this week's contract)"]


def check_asof_age(site: Path, today: date, max_days: int = ASOF_MAX_DAYS) -> list[str]:
    out = []
    for src, t in _live_texts(site):
        for m in ASOF_RE.finditer(t):
            if not CHECK_CUE_RE.search(t[m.end():m.end() + 120]):
                continue
            d = _md_date(m.group(1), m.group(2), m.group(3), today)
            if d and (today - d).days > max_days:
                out.append(f"{src}: '{m.group(0)}' is {(today - d).days} days old (> {max_days})")
    return out


def check_undated_pct(site: Path) -> list[str]:
    out = []
    for src, t in _live_texts(site):
        for m in PCT_RE.finditer(t):
            a, b = max(0, m.start() - 120), m.end() + 120
            if not PERIOD_RE.search(t[a:b]):
                out.append(f"{src}: % move {m.group(0)!r} has no date or period nearby: ...{t[max(0, m.start() - 50):m.end() + 30].strip()}...")
    return out


def check_staleness(site: Path, today: date | None = None) -> tuple[list[str], list[str]]:
    """Return (blocking, warnings). Only the contract-age check can block, from CONTRACT_AGE_BLOCK_FROM."""
    today = today or _today()
    contract = check_contract_age(site, today)
    warnings = check_asof_age(site, today) + check_undated_pct(site)
    if today >= CONTRACT_AGE_BLOCK_FROM:
        return [f"staleness: {r}" for r in contract], warnings
    return [], contract + warnings


# ---------------------------------------------------------------- checks
def check_trap_map(site: Path, pipeline: Path, baselines: dict[str, dict[str, str]]) -> list[str]:
    reasons = []
    page_path = site / "trap-map.html"
    pointer = pipeline / "TRAP_MAP_RETIREMENT.md"
    locator = pipeline / "trap_map_archive_locator.json"
    actual_pipeline = pipeline.resolve() == Path(__file__).resolve().parent
    if actual_pipeline or (pipeline / "trap_map_archive.py").is_file() or pointer.is_file() or locator.is_file() or not page_path.is_file():
        # Nov 5 retirement replaces the old missing-page bypass with a stronger
        # private-locator + zero-public-record requirement. All other guards stay.
        from trap_map_archive import check_retirement
        return check_retirement(site, pipeline, baselines)
    page = page_path.read_text(encoding="utf-8", errors="replace")
    have = card_ids(page)

    want: dict[str, str] = {}
    for ref, files in baselines.items():
        for cid in card_ids(files.get("trap-map.html") or ""):
            want.setdefault(cid, f"live trap-map.html ({ref})")
    for label, path in (("pipeline/trap_home_override.json", pipeline / "trap_home_override.json"),
                        ("site/data/trap_map_home.json", site / "data" / "trap_map_home.json")):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for e in (d.get("last_monitored") or []) + (d.get("upcoming_watches") or []):
            cid = (e or {}).get("id") or (e or {}).get("trap_id")
            if cid:
                want.setdefault(str(cid), label)
    missing = sorted(c for c in want if c not in have)
    if missing:
        reasons.append("Trap Map card ids dropped from trap-map.html: "
                       + ", ".join(f"#{c} (in {want[c]})" for c in missing))
    if not has_open_linked_card_script(page):
        reasons.append("trap-map.html lost the open-linked-card script (#id link no longer opens its card)")

    # Style gate on the visible card text.
    text = html.unescape(re.sub(r"<[^>]+>", " ", SCRIPT_RE.sub(" ", page)))
    hits = style_gate_hits(text)
    if hits:
        reasons.append(f"style gate: {len(hits)} 'bet' wording hit(s) in trap-map.html, e.g. {hits[0]!r}")
    return reasons


WARN_WORDING = "WARN publish guard wording"
NAME_KEYS = ("name_replacements", "global_name_replacements")
_TOKEN_RE = re.compile(r"[\w$%.,'’-]+")


def is_accuracy_pair(key: str, old: str, new: str) -> bool:
    """True if an undone [old, new] fix is an accuracy fix (blocks); False = plain wording (warns).

    Accuracy: name lists; changed words with a capital letter or digit (names, tickers, figures,
    dates); old text with 'bet' wording. Plain wording: every changed word is lowercase, e.g.
    'long-duration Treasuries' -> 'long-term Treasuries' (only 'long-duration'/'long-term' differ).
    """
    if key in NAME_KEYS:
        return True
    try:
        if style_gate_hits(old):
            return True
    except Exception:
        return True
    a, b = _TOKEN_RE.findall(old), _TOKEN_RE.findall(new)
    changed = set(a) ^ set(b)
    if not changed:
        return True
    return any(any(ch.isupper() or ch.isdigit() for ch in t) for t in changed)


# Plain-wording regressions found by the last check_overrides call (warn-only).
LAST_WORDING_WARNINGS: list[str] = []


def check_overrides(site: Path, pipeline: Path, baselines: dict[str, dict[str, str]]) -> list[str]:
    reasons = []
    LAST_WORDING_WARNINGS.clear()
    try:
        ov = json.loads((pipeline / "summary_overrides.json").read_text(encoding="utf-8"))
    except Exception as e:
        return [f"pipeline/summary_overrides.json unreadable: {e}"]
    pairs = _pairs(ov)
    if baselines:
        undone, wording = [], []
        for rel in _public_rel_files(site):
            try:
                cand = (site / rel).read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            base_texts = [b[rel] for b in baselines.values() if b.get(rel) is not None]
            if not base_texts:
                continue
            for key, old, _new in pairs:
                if key.startswith("summaries["):
                    continue  # per-card rules: checked per card below
                c = cand.count(old)
                if c and c > min(t.count(old) for t in base_texts):
                    line = f"{key} {old!r} back in site/{rel}"
                    (undone if is_accuracy_pair(key, old, _new) else wording).append(line)
        scoped = _scoped_rules(ov)
        if scoped:
            n = len(scoped)
            names = list(baselines)
            cand_m, cand_u = [0] * n, [0] * n
            base_m = {b: [0] * n for b in names}
            base_u = {b: [0] * n for b in names}
            seen = {b: False for b in names}
            for rel in _public_rel_files(site):
                try:
                    cand_text = (site / rel).read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                present = [b for b in names if baselines[b].get(rel) is not None]
                if not present:
                    continue
                cand_obj = _parse_public(rel, cand_text)
                if cand_obj is None:
                    # HTML or unparsable: file-wide count, as before
                    for i, (_k, _r, old, _n) in enumerate(scoped):
                        cand_u[i] += cand_text.count(old)
                    for b in present:
                        seen[b] = True
                        for i, (_k, _r, old, _n) in enumerate(scoped):
                            base_u[b][i] += baselines[b][rel].count(old)
                    continue
                _count_scoped(cand_obj, scoped, cand_m, cand_u)
                for b in present:
                    seen[b] = True
                    bt = baselines[b][rel]
                    bo = _parse_public(rel, bt)
                    if bo is None:
                        for i, (_k, _r, old, _n) in enumerate(scoped):
                            base_u[b][i] += bt.count(old)
                    else:
                        _count_scoped(bo, scoped, base_m[b], base_u[b])
            used = [b for b in names if seen[b]]
            for i, (key, _rule, old, _new) in enumerate(scoped):
                if not used:
                    break
                bm = min(base_m[b][i] for b in used)
                bu = min(base_u[b][i] for b in used)
                hit = None
                if cand_m[i] > bm:
                    hit = f"{key} {old!r} back on its own card"
                elif cand_u[i] > bu:
                    hit = f"{key} {old!r} back in unattributed site text"
                if hit:
                    (undone if is_accuracy_pair(key, old, _new) else wording).append(hit)
        if undone:
            reasons.append(f"override fix undone ({len(undone)}): " + "; ".join(undone[:8]))
        LAST_WORDING_WARNINGS.extend(wording)

    # Moonshots fix (#413): guest fix scoped to EP #296 only.
    try:
        gov = json.loads((pipeline / "guest_overrides.json").read_text(encoding="utf-8"))
        for section, m in gov.items():
            if isinstance(m, dict) and section != "episode_title_guest" and "Moonshots Live" in m:
                reasons.append(f"Moonshots fix undone: guest_overrides.json {section} has a global 'Moonshots Live' guest fix")
    except Exception as e:
        reasons.append(f"pipeline/guest_overrides.json unreadable: {e}")
    bad = set()
    for rel in ("data/podcast_guests.json", "data/podcast_summaries.json", "data/archive.json"):
        try:
            obj = json.loads((site / rel).read_text(encoding="utf-8"))
        except Exception:
            continue
        for rec, title in _walk(obj):
            if "Moonshots Live" in title and "#296" not in title:
                vals = [rec.get(k) for k in ("name", "guest", "guest_name", "guests")]
                if any(isinstance(v, str) and "Cathie Wood" in v for v in vals):
                    bad.add(f"{title[:70]!r} in site/{rel}")
    if bad:
        reasons.append("Moonshots fix undone: Cathie Wood named as guest of non-#296 Moonshots Live episode(s): "
                       + "; ".join(sorted(bad)[:4]))
    return reasons


# Style-gate hits in podcast export data from the last check_data call (warn-only, Dec 20 2026).
LAST_STYLE_WARNINGS: list[str] = []
WARN_STYLE = "WARN publish guard style"


def check_data(site: Path) -> list[str]:
    reasons = []
    LAST_STYLE_WARNINGS.clear()
    try:
        data = parse_data_js((site / "data" / "data.js").read_text(encoding="utf-8"))
    except Exception as e:
        return [f"data.js unreadable for guard checks: {e}"]
    if not str(data.get("generatedAt") or "").strip():
        reasons.append("data.js generatedAt is missing or empty")
    snap = data.get("priceSnapshot")
    if not isinstance(snap, dict) or not snap:
        reasons.append("data.js priceSnapshot is missing or empty")
    hits = [("data.js", p, s) for p, s in find_style_gate_hits(data)]
    for p in sorted((site / "data").glob("*.json")):
        try:
            hits += [(p.name, hp, s) for hp, s in find_style_gate_hits(json.loads(p.read_text(encoding="utf-8")))]
        except Exception:
            continue
    if hits:
        # Dec 20 2026 (Jared): podcast export style gate is warn-only.
        f, hp, s = hits[0]
        LAST_STYLE_WARNINGS.append(
            f"style gate: {len(hits)} 'bet' wording hit(s) in public data, e.g. {f}{hp}: {s!r}")
    return reasons


def _count_cited_home_pundits(home: dict | None) -> int:
    if not isinstance(home, dict):
        return 0
    n = 0
    for p in home.get("pundits") or []:
        if isinstance(p, dict) and str(p.get("last_main_idea") or "").strip():
            n += 1
    return n


def _sidecar_present(site: Path) -> bool:
    path = site / "data" / "pundit_appearances.json"
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(data, dict) and bool(data)


def check_home_guest_cites(site: Path, baselines: dict[str, dict[str, str]]) -> list[str]:
    """Block silent homepage guest-cite wipes when the appearances sidecar is absent.

    pundit_appearances.json is gitignored and often missing on automated export hosts.
    Without it, home_bundle would clear every card's last_main_idea. Refuse to publish
    when the candidate home_data.js drops to 0 cites, or below the committed count,
    while that sidecar is missing.
    """
    home_path = site / "data" / "home_data.js"
    if not home_path.is_file():
        return []
    try:
        home = parse_data_js(home_path.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"home_data.js unreadable for guest-cite guard: {e}"]
    cited = _count_cited_home_pundits(home)
    if _sidecar_present(site):
        return []

    baseline_cited = 0
    for files in (baselines or {}).values():
        text = (files or {}).get("data/home_data.js")
        if not text:
            continue
        try:
            baseline_cited = max(baseline_cited, _count_cited_home_pundits(parse_data_js(text)))
        except Exception:
            continue

    if cited == 0 and baseline_cited > 0:
        return [
            f"homepage guest cites wiped: home_data.js has 0 cited cards "
            f"(baseline had {baseline_cited}) and pundit_appearances.json is missing"
        ]
    if baseline_cited > 0 and cited < baseline_cited:
        return [
            f"homepage guest cites dropped: home_data.js has {cited} cited cards "
            f"(baseline had {baseline_cited}) and pundit_appearances.json is missing"
        ]
    return []


# Max fractional drop of publish:true rows vs committed baseline before we refuse
# to ship (Dec 30 2026; #1217 / #1191 stripped nearly all flags on a failed-closed export).
PUBLISH_TRUE_DROP_MAX_FRAC = 0.20


def _count_publish_true(rows) -> int:
    if not isinstance(rows, list):
        return 0
    return sum(1 for s in rows if isinstance(s, dict) and s.get("publish") is True)


def check_publish_flags(site: Path, baselines: dict[str, dict[str, str]]) -> list[str]:
    """Block exports that wipe or massively drop podcast_summaries publish:true flags.

    A stale/missing Ditka scores file fails the gate closed and has twice shipped
    podcast_summaries.json with 0 publish:true (keeping a handful of false). Refuse
    that shape versus the committed baseline.
    """
    path = site / "data" / "podcast_summaries.json"
    if not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"podcast_summaries.json unreadable for publish-flag guard: {e}"]
    if not isinstance(rows, list):
        return ["podcast_summaries.json is not a list"]
    cur = _count_publish_true(rows)

    baseline = 0
    for files in (baselines or {}).values():
        text = (files or {}).get("data/podcast_summaries.json")
        if not text:
            continue
        try:
            base_rows = json.loads(text)
        except Exception:
            continue
        baseline = max(baseline, _count_publish_true(base_rows))

    if cur == 0 and baseline > 0:
        return [
            f"publish: true wiped: podcast_summaries.json has 0 publish:true "
            f"(baseline had {baseline})"
        ]
    if baseline > 0 and cur < baseline * (1.0 - PUBLISH_TRUE_DROP_MAX_FRAC):
        pct = 100.0 * (1.0 - cur / baseline)
        return [
            f"publish: true dropped {pct:.0f}%: podcast_summaries.json has {cur} "
            f"publish:true (baseline had {baseline}; max drop "
            f"{PUBLISH_TRUE_DROP_MAX_FRAC:.0%})"
        ]
    return []


def load_baselines(repo: Path, site_rel: str = "site", refs: Iterable[str] = BASELINE_REFS) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for ref in refs:
        page = _git_show(repo, ref, f"{site_rel}/trap-map.html")
        if page is None and _git_show(repo, ref, f"{site_rel}/index.html") is None:
            continue
        # Trap Map retired 2026-10-22: keep the baseline for other checks even without it.
        files = {"trap-map.html": page} if page is not None else {}
        for name in _git_ls(repo, ref, f"{site_rel}/data"):
            if name in ("data.js", "home_data.js") or name.endswith(".json"):
                t = _git_show(repo, ref, f"{site_rel}/data/{name}")
                if t is not None:
                    files[f"data/{name}"] = t
        for name in _git_ls(repo, ref, site_rel):
            if name.endswith(".html") and name != "trap-map.html":
                t = _git_show(repo, ref, f"{site_rel}/{name}")
                if t is not None:
                    files[name] = t
        out[ref] = files
    return out


def run_publish_guard(site: Path, pipeline: Path | None = None, repo: Path | None = None,
                      baselines: dict | None = None, today: date | None = None) -> tuple[bool, list[str]]:
    """Return (ok, reasons). Prints one 'ALERT publish guard: ...' line per reason."""
    site = Path(site)
    pipeline = Path(pipeline) if pipeline else site.parent / "pipeline"
    repo = Path(repo) if repo else site.parent
    if baselines is None:
        baselines = load_baselines(repo, site.name)
    reasons = []
    if not baselines:
        print("  ⚠ publish guard: no git baseline (HEAD/origin/main); running absolute checks only")
    for fn in (check_trap_map, check_overrides):
        try:
            reasons += fn(site, pipeline, baselines)
        except Exception as e:
            reasons.append(f"{fn.__name__} crashed: {e}")
    for w in LAST_WORDING_WARNINGS:
        print(f"{WARN_WORDING}: plain-wording override undone (not blocking): {w}")
    try:
        reasons += check_data(site)
    except Exception as e:
        reasons.append(f"check_data crashed: {e}")
    for w in LAST_STYLE_WARNINGS:
        print(f"{WARN_STYLE}: {w} (podcast export, not blocking; "
              "no-'bet' rule still applies to original research)")
    try:
        reasons += check_home_guest_cites(site, baselines)
    except Exception as e:
        reasons.append(f"check_home_guest_cites crashed: {e}")
    try:
        reasons += check_publish_flags(site, baselines)
    except Exception as e:
        reasons.append(f"check_publish_flags crashed: {e}")
    try:
        stale_block, stale_warn = check_staleness(site, today)
        reasons += stale_block
        for w in stale_warn:
            print(f"{WARN_STALE}: {w}")
    except Exception as e:
        print(f"{WARN_STALE}: check_staleness crashed: {e}")
    try:
        from process_checks import run_process_checks
        proc_block, _proc_warn, _rep = run_process_checks(site, today)
        reasons += proc_block
    except Exception as e:
        reasons.append(f"process checks (FACT gate) crashed: {e}")
    for r in reasons:
        print(f"{ALERT}: {r}")
    if not reasons:
        print("✓ publish guard: Trap Map preservation, override fixes, style gate, generatedAt, priceSnapshot OK")
    return (not reasons), reasons


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--site", default=str(_HERE.parent / "site"))
    ap.add_argument("--repo", default=str(_HERE.parent))
    a = ap.parse_args()
    ok, _ = run_publish_guard(Path(a.site), _HERE, Path(a.repo))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
