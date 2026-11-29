#!/usr/bin/env python3
"""STRC daily dividends for the paper book's cash park (credited to the cash sleeve).

Rule (Nov 16 book rule, Jared 2026-11-29 5:05 PM CT): dividends received while cash is
parked in STRC go to the cash sleeve.

Schedule: Strategy declares STRC dividends for every calendar day (record date), payable
the next business day (Federal Reserve Bank of New York calendar, so Veterans Day and
Thanksgiving roll). Per-share amounts and the annual rate come only from the issuer:
  * SEC EDGAR 8-Ks for Strategy Inc (CIK 1050446): the monthly declaration table
  * https://www.strategy.com/strc/dividends (the issuer page; its CDN blocks the box, so
    rows read there are passed in with --issuer-text)
Fetched rows are stored with their sources in pipeline/data/strc_dividend_schedule.json.
Future months are never filled in by hand or by formula: if a record date has no declared
amount, accrual stops at the last known one and the gap is logged.

Entitlement: ex-date = record date. Shares count for a record date only if they were held
at the start of that day and are still held at 5:00 PM ET on it, so a buy on the record
date earns nothing that day (the Nov 16 buy counts from the Nov 17 record date) and a sale
on the record date cuts the count that day. Share counts come from the dated paper book
files, so a recorded sale flows in automatically. Cash is credited on the payment date.

The accrual is a pure function of (schedule, book history, now): rerunning it never
double-credits. If a book records dividends in its own cash, set
book.dividends_in_cash_through (a payment date) and those payments are not added again.

CLI:
  python3 pipeline/strc_dividends.py update [--issuer-text page.txt] [--no-network]
  python3 pipeline/strc_dividends.py report [--book-dir /workspace/cos/paper_book] [--now ISO]
"""
from __future__ import annotations

import argparse
import html as htmllib
import json
import re
import sys
import urllib.request
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

CT = ZoneInfo("America/Chicago")
ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent.parent
SCHEDULE_PATH = ROOT / "pipeline" / "data" / "strc_dividend_schedule.json"
TICKER = "STRC"
CIK = "1050446"
ISSUER_URL = "https://www.strategy.com/strc/dividends"
EDGAR_SUBMISSIONS = f"https://data.sec.gov/submissions/CIK{int(CIK):010d}.json"
EDGAR_DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
USER_AGENT = "ai-finance-tech-dashboard scoreboard jsheppard8989@gmail.com"
RECORD_CUTOFF_ET = time(17, 0)
EDGAR_LOOKBACK_DAYS = 120

# Days the Federal Reserve Bank of New York is closed (payment dates roll past these).
# Saturday holidays are not moved to Friday on the Fed calendar. Used to check the issuer's
# payment dates and to fill one only if a source row leaves it out. Extend before 2028.
FED_HOLIDAYS: frozenset[date] = frozenset(
    date.fromisoformat(d)
    for d in (
        # 2026 (Jul 4 is a Saturday: not observed)
        "2026-01-01", "2026-01-19", "2026-02-16", "2026-05-25", "2026-06-19",
        "2026-09-07", "2026-10-12", "2026-11-11", "2026-11-26", "2026-12-25",
        # 2027 (Jun 19 and Dec 25 are Saturdays: not observed)
        "2027-01-01", "2027-01-18", "2027-02-15", "2027-05-31", "2027-07-05",
        "2027-09-06", "2027-10-11", "2027-11-11", "2027-11-25",
    )
)

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
_M = "(" + "|".join(MONTHS) + ")"
_DATE_LONG = _M + r" (\d{1,2}), (\d{4})"


def r2(x: float) -> float:
    return round(float(x) + 0.0, 2)


def is_fed_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in FED_HOLIDAYS


def next_payment_date(record: date) -> date:
    """Business day immediately following the record date (FRBNY calendar)."""
    d = record + timedelta(days=1)
    while not is_fed_business_day(d):
        d += timedelta(days=1)
    return d


def _long_date(month: str, day: str, year: str) -> date:
    return date(int(year), MONTHS.index(month) + 1, int(day))


# --------------------------------------------------------------------------- parsing
def html_to_text(raw: str) -> str:
    t = re.sub(r"<[^>]+>", " ", raw)
    t = htmllib.unescape(t).replace("\u201c", '"').replace("\u201d", '"').replace("\xa0", " ")
    return re.sub(r"\s+", " ", t)


def parse_8k(text: str, source: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse the STRC daily declaration table out of one 8-K's plain text.

    Returns (rows, problems). Rows carry record_date, payment_date, per_share, rate_pct
    and the source. A table whose rows do not add up to the stated monthly total is
    rejected whole.
    """
    problems: list[str] = []
    decl = re.search(r"declared daily cash dividends on STRC(?: Stock)?(?: \([^)]*\))? for each calendar day from "
                     + _DATE_LONG + " through " + _DATE_LONG, text)
    if not decl:
        return [], []
    start = _long_date(*decl.group(1, 2, 3))
    end = _long_date(*decl.group(4, 5, 6))
    rate = None
    for m in re.finditer(r"STRC[^.]{0,200}?record dates from " + _DATE_LONG + " through " + _DATE_LONG
                         + r"[^.%]{0,40}?(?:will be|at) (\d+(?:\.\d+)?)%", text):
        if _long_date(*m.group(1, 2, 3)) <= start and _long_date(*m.group(4, 5, 6)) >= end:
            rate = float(m.group(7))
    seg_start = text.find("Record Date Payment Date Cash Dividend Per Share", decl.end())
    seg_end = text.find("Total Attributable", seg_start)
    if seg_start < 0 or seg_end < 0:
        return [], [f"{source.get('url')}: STRC declaration without a readable table"]
    seg = text[seg_start:seg_end]
    total_m = re.match(r"Total Attributable to [A-Za-z]+ \d{4} Record Dates \$(\d+\.\d+)", text[seg_end:])
    rows = []
    for m in re.finditer(_M + r" (\d{1,2}) " + _M + r" (\d{1,2})(?:, (\d{4}))? \$(\d+\.\d+)", seg):
        rec = None
        for yr in (start.year, end.year):
            cand = _long_date(m.group(1), m.group(2), str(yr))
            if start <= cand <= end:
                rec = cand
        if rec is None:
            problems.append(f"{source.get('url')}: record date {m.group(1)} {m.group(2)} outside {start}..{end}")
            continue
        pyear = int(m.group(5)) if m.group(5) else rec.year
        pay = _long_date(m.group(3), m.group(4), str(pyear))
        if not m.group(5) and pay < rec:
            pay = _long_date(m.group(3), m.group(4), str(rec.year + 1))
        rows.append({"record_date": rec.isoformat(), "payment_date": pay.isoformat(),
                     "per_share": float(m.group(6)), "rate_pct": rate, "sources": [source]})
    expected_days = (end - start).days + 1
    if len({r["record_date"] for r in rows}) != expected_days:
        problems.append(f"{source.get('url')}: table has {len(rows)} rows, expected {expected_days}")
        return [], problems
    if total_m and abs(sum(r["per_share"] for r in rows) - float(total_m.group(1))) > 0.001:
        problems.append(f"{source.get('url')}: rows add to {sum(r['per_share'] for r in rows):.2f}, "
                        f"table total {total_m.group(1)}")
        return [], problems
    if rate is None:
        problems.append(f"{source.get('url')}: no STRC annual rate found for {start}..{end}")
    return sorted(rows, key=lambda r: r["record_date"]), problems


_ISSUER_ROW = re.compile(r"(\d{2})/(\d{2})/(\d{4})\s*\|?\s*(\d{2})/(\d{2})/(\d{4})\s*\|?\s*(\d+(?:\.\d+)?)%\s*\|?\s*\$(\d+\.\d+)")


def parse_issuer_page(text: str, source: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows from the issuer dividends page (HTML or a text/markdown copy of it)."""
    plain = html_to_text(text) if "<" in text else text
    rows = []
    for m in _ISSUER_ROW.finditer(plain):
        rec = date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        pay = date(int(m.group(6)), int(m.group(4)), int(m.group(5)))
        rows.append({"record_date": rec.isoformat(), "payment_date": pay.isoformat(),
                     "per_share": float(m.group(8)), "rate_pct": float(m.group(7)), "sources": [source]})
    return rows


# --------------------------------------------------------------------------- schedule file
def empty_schedule() -> dict[str, Any]:
    return {
        "security": TICKER,
        "name": "Strategy Variable Rate Series A Perpetual Stretch Preferred Stock",
        "issuer_cik": CIK,
        "about": ("Declared STRC daily dividends: one row per record date with the issuer's payment date, "
                  "cash per share and annual rate, and where each row was read. Written by "
                  "pipeline/strc_dividends.py; never filled in by hand or extrapolated."),
        "rows": [],
        "checked_filings": {},
    }


def load_schedule(path: Path = SCHEDULE_PATH) -> dict[str, Any]:
    if not Path(path).is_file():
        return empty_schedule()
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_schedule(sched: dict[str, Any], path: Path = SCHEDULE_PATH) -> bool:
    """Write only when the content changed. Returns True if written."""
    path = Path(path)
    new = json.dumps(sched, indent=2, ensure_ascii=False) + "\n"
    if path.is_file() and path.read_text(encoding="utf-8") == new:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(path)
    return True


def _source_key(s: dict[str, Any]) -> str:
    return f"{s.get('type')}|{s.get('url')}"


def merge_rows(sched: dict[str, Any], rows: Iterable[dict[str, Any]], log: Callable[[str], None] = print) -> int:
    """Merge rows by record date. Same values: add the source. Different values: keep the
    stored row, flag the conflict (accrual stops there until it is resolved). Idempotent."""
    by_date = {r["record_date"]: r for r in sched.setdefault("rows", [])}
    changed = 0
    for new in rows:
        old = by_date.get(new["record_date"])
        if old is None:
            by_date[new["record_date"]] = json.loads(json.dumps(new))
            changed += 1
            continue
        same = (abs(old["per_share"] - new["per_share"]) < 1e-9 and old["payment_date"] == new["payment_date"]
                and (old.get("rate_pct") is None or new.get("rate_pct") is None
                     or abs(old["rate_pct"] - new["rate_pct"]) < 1e-9))
        if not same:
            conflict = {k: new[k] for k in ("payment_date", "per_share", "rate_pct")}
            conflict["source"] = new["sources"][0]
            if conflict not in old.setdefault("conflicts", []):
                old["conflicts"].append(conflict)
                changed += 1
                log(f"STRC dividend CONFLICT for record date {new['record_date']}: stored "
                    f"{old['payment_date']} ${old['per_share']} vs {conflict}")
            continue
        if old.get("rate_pct") is None and new.get("rate_pct") is not None:
            old["rate_pct"] = new["rate_pct"]
            changed += 1
        keys = {_source_key(s) for s in old["sources"]}
        for s in new["sources"]:
            if _source_key(s) not in keys:
                old["sources"].append(s)
                changed += 1
    sched["rows"] = [by_date[k] for k in sorted(by_date)]
    return changed


def _http_get(url: str, timeout: float = 20.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def update_schedule(sched: dict[str, Any], *, now: datetime | None = None, http_get: Callable[[str], str] = _http_get,
                    issuer_text: str | None = None, issuer_fetched_at: str | None = None,
                    try_issuer_page: bool = True, log: Callable[[str], None] = print) -> int:
    """Pull new declarations from EDGAR (and the issuer page when reachable). Returns rows changed."""
    now = (now or datetime.now(CT)).astimezone(CT)
    changed = 0
    checked = sched.setdefault("checked_filings", {})
    try:
        subs = json.loads(http_get(EDGAR_SUBMISSIONS))
        rec = subs["filings"]["recent"]
        cutoff = (now.date() - timedelta(days=EDGAR_LOOKBACK_DAYS)).isoformat()
        for i, form in enumerate(rec["form"]):
            if form not in ("8-K", "8-K/A") or rec["filingDate"][i] < cutoff:
                continue
            acc = rec["accessionNumber"][i]
            if acc in checked:
                continue
            url = EDGAR_DOC.format(cik=CIK, acc=acc.replace("-", ""), doc=rec["primaryDocument"][i])
            text = html_to_text(http_get(url))
            source = {"type": "sec_8k", "url": url, "filed": rec["filingDate"][i], "accession": acc}
            rows, problems = parse_8k(text, source)
            for p in problems:
                log("STRC dividend 8-K problem: " + p)
            if rows:
                changed += merge_rows(sched, rows, log)
                checked[acc] = f"{len(rows)} STRC record dates {rows[0]['record_date']}..{rows[-1]['record_date']}"
            elif not problems:
                checked[acc] = "no STRC daily table"
            # a filing with a table problem stays unchecked so a later run retries it
    except Exception as exc:  # network or format trouble: keep the stored schedule
        log(f"STRC dividend EDGAR fetch failed: {exc!r}")
    page_rows: list[dict[str, Any]] = []
    if issuer_text is not None:
        page_rows = parse_issuer_page(issuer_text, {"type": "issuer_page", "url": ISSUER_URL,
                                                    "read_at_ct": issuer_fetched_at or now.isoformat(timespec="minutes")})
    elif try_issuer_page:
        try:
            page_rows = parse_issuer_page(http_get(ISSUER_URL), {"type": "issuer_page", "url": ISSUER_URL,
                                                                  "read_at_ct": now.isoformat(timespec="minutes")})
        except Exception as exc:
            log(f"STRC dividend issuer page not reachable from here ({exc!r}); using EDGAR rows")
    if page_rows:
        changed += merge_rows(sched, page_rows, log)
    for r in sched.get("rows", []):
        calc = next_payment_date(date.fromisoformat(r["record_date"])).isoformat()
        if calc != r["payment_date"]:
            log(f"STRC dividend note: issuer pays record date {r['record_date']} on {r['payment_date']}; "
                f"the FRBNY calendar here says {calc}. Using the issuer's date.")
    return changed


# --------------------------------------------------------------------------- share history
def _ts(raw: Any) -> datetime | None:
    if not raw:
        return None
    dt = datetime.fromisoformat(str(raw))
    return dt if dt.tzinfo else dt.replace(tzinfo=CT)


def _strc_positions(book: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in book.get("open") or []
            if str(p.get("ticker") or "").upper() == TICKER and p.get("shares")]


def share_events(books: Iterable[dict[str, Any]]) -> list[tuple[datetime, int]]:
    """(time, shares held after) for every STRC share change across the dated books.

    A position's own share_history ([{"at_ct", "shares"}]) wins when present. Otherwise a
    change between two books is dated at the position's shares_changed_at_ct, a closed
    STRC row's closed_at_ct, the opening time for a new position, or the book's as_of_ct.
    """
    ordered = sorted((b for b in books if b.get("as_of_ct")), key=lambda b: _ts(b["as_of_ct"]))
    events: list[tuple[datetime, int]] = []
    prev = 0
    for b in ordered:
        pos = _strc_positions(b)
        explicit = [h for p in pos for h in (p.get("share_history") or [])]
        if explicit:
            for h in sorted(explicit, key=lambda h: _ts(h["at_ct"])):
                if not events or events[-1][1] != int(h["shares"]):
                    events.append((_ts(h["at_ct"]), int(h["shares"])))
            prev = events[-1][1] if events else 0
            continue
        shares = sum(int(p["shares"]) for p in pos)
        if shares == prev:
            continue
        when = None
        for p in pos:
            when = when or _ts(p.get("shares_changed_at_ct"))
        if when is None and prev == 0 and pos:
            when = min((_ts(p.get("opened_at_ct")) for p in pos if p.get("opened_at_ct")), default=None)
        if when is None:
            closes = [_ts(c.get("closed_at_ct")) for c in b.get("closed") or []
                      if str(c.get("ticker") or "").upper() == TICKER and c.get("closed_at_ct")]
            closes = [c for c in closes if not events or c > events[-1][0]]
            when = max(closes) if closes else None
        when = when or _ts(b["as_of_ct"])
        events.append((when, shares))
        prev = shares
    return events


def shares_at(events: list[tuple[datetime, int]], t: datetime) -> int:
    held = 0
    for when, shares in events:
        if when <= t:
            held = shares
        else:
            break
    return held


def load_book_history(book_dir: Path | None, current: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    books: list[dict[str, Any]] = []
    if book_dir and Path(book_dir).is_dir():
        for p in sorted(Path(book_dir).glob("*_book.json")):
            if re.match(r"^\d{4}-\d{2}-\d{2}_book\.json$", p.name):
                books.append(json.loads(p.read_text(encoding="utf-8")))
    if current is not None and not any(b.get("as_of_ct") == current.get("as_of_ct") for b in books):
        books.append(current)
    return books


# --------------------------------------------------------------------------- accrual
def compute_dividends(schedule: dict[str, Any], events: list[tuple[datetime, int]], now: datetime,
                      cash_included_through: str | None = None) -> dict[str, Any]:
    """Per-record-date credits from the first STRC holding through the last record date
    whose 5 PM ET cutoff has passed. Pure: same inputs, same answer."""
    now = now.astimezone(CT)
    today = now.date()
    by_date = {r["record_date"]: r for r in schedule.get("rows") or []}
    rows: list[dict[str, Any]] = []
    gap = None
    if events:
        d = events[0][0].astimezone(ET).date()
        while datetime.combine(d, RECORD_CUTOFF_ET, ET) <= now:
            start = shares_at(events, datetime.combine(d, time(0, 0), ET))
            at_cut = shares_at(events, datetime.combine(d, RECORD_CUTOFF_ET, ET))
            held = min(start, at_cut)
            if held > 0:
                src = by_date.get(d.isoformat())
                if src is None or src.get("conflicts"):
                    why = "sources disagree" if src else "no declared amount found"
                    gap = {"record_date": d.isoformat(), "reason": why,
                           "note": (f"Dividend for record date {fmt(d)} not credited yet ({why}); "
                                    f"accrual stops at the last declared day until the issuer's figure is read.")}
                    break
                pay = date.fromisoformat(src["payment_date"])
                amount = r2(held * src["per_share"])
                in_book = bool(cash_included_through and pay.isoformat() <= cash_included_through)
                rows.append({
                    "record_date": d.isoformat(), "record_label": fmt(d),
                    "payment_date": pay.isoformat(), "payment_label": fmt(pay),
                    "shares": held, "per_share": src["per_share"], "rate_pct": src.get("rate_pct"),
                    "amount": amount,
                    "status": "paid" if pay <= today else "pending",
                    "in_book_cash": in_book,
                })
            d += timedelta(days=1)
    paid = [r for r in rows if r["status"] == "paid"]
    pending = [r for r in rows if r["status"] == "pending"]
    credit = r2(sum(r["amount"] for r in paid if not r["in_book_cash"]))
    last_rate = next((r["rate_pct"] for r in reversed(rows) if r.get("rate_pct") is not None), None)
    return {
        "ticker": TICKER,
        "paid_total": r2(sum(r["amount"] for r in paid)),
        "cash_credit": credit,
        "pending_total": r2(sum(r["amount"] for r in pending)),
        "paid_through": paid[-1]["payment_date"] if paid else None,
        "paid_through_label": paid[-1]["payment_label"] if paid else "",
        "first_record_date": rows[0]["record_date"] if rows else None,
        "last_record_date": rows[-1]["record_date"] if rows else None,
        "rate_pct": last_rate,
        "rows": rows,
        "gap": gap,
    }


def fmt(d: date) -> str:
    return d.strftime("%a %b ") + str(d.day)


def describe(div: dict[str, Any]) -> dict[str, Any]:
    """Public summary block for cash_park.dividends."""
    rate = f"{div['rate_pct']:.2f}%/yr" if div.get("rate_pct") is not None else "the declared rate"
    return {
        **div,
        "label": "STRC dividends to cash",
        "rule": (f"STRC pays a dividend for every calendar day ({rate}, as declared by Strategy), paid the next "
                 "business day. Shares count for a record date if held at the start of that day and at 5:00 PM ET; "
                 "cash is credited on the payment date and stays in the cash sleeve."),
        "source": ("Strategy Inc 8-K dividend declarations on SEC EDGAR and strategy.com/strc/dividends "
                   "(pipeline/data/strc_dividend_schedule.json)."),
    }


# --------------------------------------------------------------------------- CLI
def _table(div: dict[str, Any]) -> str:
    lines = ["record     payment    shares  $/sh   amount   status"]
    for r in div["rows"]:
        lines.append(f"{r['record_date']} {r['payment_date']} {r['shares']:>6} {r['per_share']:.2f} "
                     f"{r['amount']:>8.2f}  {r['status']}")
    lines.append(f"paid ${div['paid_total']:,.2f} (through {div['paid_through']}), pending ${div['pending_total']:,.2f}")
    if div.get("gap"):
        lines.append("GAP: " + div["gap"]["note"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser("update", help="fetch new declarations into the schedule file")
    up.add_argument("--schedule", type=Path, default=SCHEDULE_PATH)
    up.add_argument("--issuer-text", type=Path, default=None, help="saved copy of strategy.com/strc/dividends")
    up.add_argument("--issuer-read-at", default=None, help="when that copy was read (ISO, CT)")
    up.add_argument("--no-issuer-page", action="store_true")
    rp = sub.add_parser("report", help="print the per-day accrual")
    rp.add_argument("--schedule", type=Path, default=SCHEDULE_PATH)
    rp.add_argument("--book-dir", type=Path, default=Path("/workspace/cos/paper_book"))
    rp.add_argument("--now", default=None)
    args = ap.parse_args(argv)
    if args.cmd == "update":
        sched = load_schedule(args.schedule)
        n = update_schedule(sched, issuer_text=args.issuer_text.read_text(encoding="utf-8") if args.issuer_text else None,
                            issuer_fetched_at=args.issuer_read_at, try_issuer_page=not args.no_issuer_page)
        wrote = save_schedule(sched, args.schedule)
        rows = sched.get("rows") or []
        print(f"STRC schedule: {len(rows)} record dates"
              + (f" {rows[0]['record_date']}..{rows[-1]['record_date']}" if rows else "")
              + f"; {n} changes; {'written' if wrote else 'unchanged'}")
        return 0
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(CT)
    now = now if now.tzinfo else now.replace(tzinfo=CT)
    books = load_book_history(args.book_dir)
    cur = max(books, key=lambda b: _ts(b["as_of_ct"])) if books else {}
    div = compute_dividends(load_schedule(args.schedule), share_events(books), now,
                            (cur.get("book") or {}).get("dividends_in_cash_through"))
    print(_table(div))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
