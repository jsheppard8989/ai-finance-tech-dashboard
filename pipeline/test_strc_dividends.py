"""STRC daily dividend credit to the cash sleeve (pipeline/strc_dividends.py).

Fixtures: plain-text excerpts of Strategy's Oct 15 and Nov 16, 2026 8-Ks (SEC EDGAR, CIK
1050446), a text copy of strategy.com/strc/dividends read Nov 29, 2026, and the sanitized
Nov 23 paper book under pipeline/fixtures/scoreboard."""
from __future__ import annotations

import copy
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import build_scoreboard as bs
import pull_scoreboard_quotes as pq
import strc_dividends as sd

CT = ZoneInfo("America/Chicago")
HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures" / "strc"
SB_FIX = HERE / "fixtures" / "scoreboard"
NOW = datetime(2026, 11, 29, 17, 15, tzinfo=CT)
SRC_OCT = {"type": "sec_8k", "url": "https://www.sec.gov/Archives/edgar/data/1050446/000119312526423400/mstr-20261015.htm"}
SRC_NOV = {"type": "sec_8k", "url": "https://www.sec.gov/Archives/edgar/data/1050446/000119312526462151/mstr-20261116.htm"}


def _schedule() -> dict:
    sched = sd.empty_schedule()
    for name, src in (("8k_2026-10-15_excerpt.txt", SRC_OCT), ("8k_2026-11-16_excerpt.txt", SRC_NOV)):
        rows, problems = sd.parse_8k((FIX / name).read_text(), src)
        assert not problems
        sd.merge_rows(sched, rows)
    return sched


def _book(as_of: str, strc_shares: int | None, **extra) -> dict:
    b = json.loads((SB_FIX / "paper_book.json").read_text())
    b["as_of_ct"] = as_of
    b["open"] = [p for p in b["open"] if p["id"] != "strc-park" or strc_shares]
    for p in b["open"]:
        if p["id"] == "strc-park":
            p["shares"] = strc_shares
            p.update(extra)
    return b


def _history(*more) -> list[dict]:
    return [_book("2026-11-15T12:00:00-06:00", None),
            _book("2026-11-16T09:33:00-06:00", 805),
            _book("2026-11-23T09:17:00-06:00", 805), *more]


def _rows(div):
    return {r["record_date"]: r for r in div["rows"]}


# --------------------------------------------------------------------------- sources
def test_parse_8k_november_and_december_tables():
    sched = _schedule()
    rows = {r["record_date"]: r for r in sched["rows"]}
    assert len(rows) == 61 and min(rows) == "2026-11-01" and max(rows) == "2026-12-31"
    assert all(r["rate_pct"] == 12.0 for r in rows.values())
    nov = [r["per_share"] for k, r in rows.items() if k.startswith("2026-11")]
    assert round(sum(nov), 2) == 1.00 and set(nov) == {0.03, 0.04}
    assert rows["2026-12-31"]["payment_date"] == "2027-01-04"


def test_issuer_page_rows_agree_with_8k():
    sched = _schedule()
    page = sd.parse_issuer_page((FIX / "issuer_page_2026-11-29.txt").read_text(),
                                {"type": "issuer_page", "url": sd.ISSUER_URL})
    assert len(page) == 30
    log: list[str] = []
    sd.merge_rows(sched, page, log.append)
    assert not log  # no conflicts
    assert all(len(r["sources"]) == 2 for r in sched["rows"] if r["record_date"].startswith("2026-11"))


def test_bad_table_total_is_rejected():
    text = (FIX / "8k_2026-10-15_excerpt.txt").read_text().replace("November 30 December 1 $0.04", "November 30 December 1 $0.05")
    rows, problems = sd.parse_8k(text, SRC_OCT)
    assert rows == [] and problems


# --------------------------------------------------------------------------- payment-date rolling
@pytest.mark.parametrize("record,paid", [
    ("2026-11-24", "2026-11-25"),   # Tue -> Wed
    ("2026-11-25", "2026-11-27"),   # Wed -> Fri: Thanksgiving Nov 26 rolls
    ("2026-11-26", "2026-11-27"),   # Thanksgiving record date -> Fri
    ("2026-11-27", "2026-11-30"),   # Fri (NYSE half day, Fed open) -> Mon
    ("2026-11-28", "2026-11-30"),   # Sat -> Mon
    ("2026-11-29", "2026-11-30"),   # Sun -> Mon
    ("2026-11-10", "2026-11-12"),   # Veterans Day: Fed closed, NYSE open
    ("2026-12-24", "2026-12-28"),   # Christmas Fri + weekend
    ("2026-12-31", "2027-01-04"),   # New Year's Day + weekend
])
def test_payment_date_rolls_past_weekends_and_holidays(record, paid):
    assert sd.next_payment_date(date.fromisoformat(record)).isoformat() == paid
    rows = {r["record_date"]: r for r in _schedule()["rows"]}
    assert rows[record]["payment_date"] == paid  # the issuer's own dates agree


def test_committed_schedule_payment_dates_match_calendar():
    sched = sd.load_schedule()
    assert sched["rows"], "pipeline/data/strc_dividend_schedule.json is empty"
    for r in sched["rows"]:
        assert sd.next_payment_date(date.fromisoformat(r["record_date"])).isoformat() == r["payment_date"]
        assert r["sources"] and all(s.get("url") for s in r["sources"])


# --------------------------------------------------------------------------- accrual
def test_backfill_from_nov_16_entry():
    div = sd.compute_dividends(_schedule(), sd.share_events(_history()), NOW)
    rows = _rows(div)
    assert div["first_record_date"] == "2026-11-17"      # bought on the Nov 16 record date: not entitled that day
    assert "2026-11-16" not in rows
    assert div["paid_total"] == 265.65 and div["paid_through"] == "2026-11-27"
    assert div["pending_total"] == 80.50
    assert {k for k, r in rows.items() if r["status"] == "pending"} == {"2026-11-27", "2026-11-28", "2026-11-29"}
    assert rows["2026-11-25"]["payment_date"] == rows["2026-11-26"]["payment_date"] == "2026-11-27"
    assert all(r["shares"] == 805 for r in div["rows"])


def test_record_date_counts_only_after_5pm_et():
    before = sd.compute_dividends(_schedule(), sd.share_events(_history()), datetime(2026, 11, 29, 15, 59, tzinfo=CT))
    after = sd.compute_dividends(_schedule(), sd.share_events(_history()), datetime(2026, 11, 29, 16, 0, tzinfo=CT))
    assert before["last_record_date"] == "2026-11-28" and after["last_record_date"] == "2026-11-29"


def test_paid_on_payment_date():
    mon = sd.compute_dividends(_schedule(), sd.share_events(_history()), datetime(2026, 11, 30, 8, 0, tzinfo=CT))
    assert mon["paid_total"] == round(265.65 + 80.50, 2) and mon["paid_through"] == "2026-11-30"


def test_idempotent_rerun():
    hist = _history()
    sched = _schedule()
    a = sd.compute_dividends(sched, sd.share_events(hist), NOW)
    b = sd.compute_dividends(sched, sd.share_events(hist), NOW)
    assert a == b
    snapshot = json.dumps(sched, sort_keys=True)
    for name, src in (("8k_2026-10-15_excerpt.txt", SRC_OCT), ("8k_2026-11-16_excerpt.txt", SRC_NOV)):
        rows, _ = sd.parse_8k((FIX / name).read_text(), src)
        assert sd.merge_rows(sched, rows) == 0
    assert json.dumps(sched, sort_keys=True) == snapshot
    # build twice: same cash, no double credit
    book = hist[-1]
    sb1, _ = bs.build_scoreboard(book, {"equity": {}, "options": {}}, [], [], {}, NOW, a)
    sb2, _ = bs.build_scoreboard(book, {"equity": {}, "options": {}}, [], [], {}, NOW, b)
    assert sb1["book"]["cash"] == sb2["book"]["cash"]


def test_update_schedule_twice_changes_nothing_second_time(tmp_path):
    subs = {"filings": {"recent": {"form": ["8-K", "8-K"], "filingDate": ["2026-11-16", "2026-10-16"],
                                   "accessionNumber": ["0001193125-26-462151", "0001193125-26-423400"],
                                   "primaryDocument": ["mstr-20261116.htm", "mstr-20261015.htm"]}}}
    pages = {"mstr-20261116.htm": (FIX / "8k_2026-11-16_excerpt.txt").read_text(),
             "mstr-20261015.htm": (FIX / "8k_2026-10-15_excerpt.txt").read_text()}
    calls: list[str] = []

    def fake_get(url):
        calls.append(url)
        if url == sd.EDGAR_SUBMISSIONS:
            return json.dumps(subs)
        if url == sd.ISSUER_URL:
            raise OSError("403")
        return pages[url.rsplit("/", 1)[1]]

    sched = sd.empty_schedule()
    assert sd.update_schedule(sched, now=NOW, http_get=fake_get, log=lambda m: None) == 61
    path = tmp_path / "s.json"
    assert sd.save_schedule(sched, path)
    calls.clear()
    assert sd.update_schedule(sched, now=NOW, http_get=fake_get, log=lambda m: None) == 0
    assert not any(u.endswith(".htm") for u in calls)  # checked filings are not re-read
    assert not sd.save_schedule(sched, path)


def test_sale_cuts_share_count_from_sale_day():
    sale = _book("2026-11-30T10:05:00-06:00", 665)
    later = datetime(2026, 12, 2, 17, 0, tzinfo=CT)
    div = sd.compute_dividends(_schedule(), sd.share_events(_history(sale)), later)
    rows = _rows(div)
    assert rows["2026-11-29"]["shares"] == 805
    assert rows["2026-11-30"]["shares"] == 665 and rows["2026-11-30"]["amount"] == 26.60
    assert rows["2026-12-01"]["shares"] == 665
    assert rows["2026-11-30"]["payment_date"] == "2026-12-01"


def test_sale_time_from_explicit_fields():
    sale = _book("2026-12-01T08:00:00-06:00", 665, shares_changed_at_ct="2026-11-30T09:45:00-06:00")
    ev = sd.share_events(_history(sale))
    assert ev[-1] == (datetime.fromisoformat("2026-11-30T09:45:00-06:00"), 665)
    flat = _book("2026-12-03T10:00:00-06:00", None)
    flat["closed"] = flat.get("closed", []) + [{"id": "strc-park", "ticker": "STRC", "closed_at_ct": "2026-12-02T09:40:00-06:00"}]
    ev = sd.share_events(_history(sale, flat))
    assert ev[-1] == (datetime.fromisoformat("2026-12-02T09:40:00-06:00"), 0)
    div = sd.compute_dividends(_schedule(), ev, datetime(2026, 12, 5, 17, 0, tzinfo=CT))
    assert div["last_record_date"] == "2026-12-01"  # flat from Dec 2 on: no more credits


def test_missing_rate_stops_accrual_and_logs():
    sched = _schedule()
    sched["rows"] = [r for r in sched["rows"] if r["record_date"] <= "2026-11-25"]
    div = sd.compute_dividends(sched, sd.share_events(_history()), NOW)
    assert div["last_record_date"] == "2026-11-25"
    assert div["gap"]["record_date"] == "2026-11-26" and "not credited" in div["gap"]["note"]
    assert div["paid_total"] == round(265.65 - 24.15, 2) and div["pending_total"] == 0
    # December has no declaration in this schedule either: nothing is guessed past the gap
    jan = sd.compute_dividends(_schedule(), sd.share_events(_history()), datetime(2027, 1, 5, 17, 0, tzinfo=CT))
    assert jan["last_record_date"] == "2026-12-31" and jan["gap"]["record_date"] == "2027-01-01"


def test_conflicting_sources_stop_accrual():
    sched = _schedule()
    bad = {"record_date": "2026-11-20", "payment_date": "2026-11-23", "per_share": 0.05, "rate_pct": 12.0,
           "sources": [{"type": "issuer_page", "url": sd.ISSUER_URL}]}
    log: list[str] = []
    sd.merge_rows(sched, [bad], log.append)
    assert log and "CONFLICT" in log[0]
    div = sd.compute_dividends(sched, sd.share_events(_history()), NOW)
    assert div["last_record_date"] == "2026-11-19" and div["gap"]["reason"] == "sources disagree"


# --------------------------------------------------------------------------- scoreboard
def _sb(book, div):
    quotes = pq.normalize_quotes(book, quotes_dir=SB_FIX / "quotes", now=NOW,
                                 saved_legs=pq.load_saved_legs(SB_FIX / "quotes" / "saved_legs.csv"))
    return bs.build_scoreboard(book, quotes, pq.load_saved_legs(SB_FIX / "quotes" / "saved_legs.csv"),
                               pq.load_csv_history(SB_FIX / "quotes"), pq.load_closes(SB_FIX / "quotes" / "spy_closes.csv"),
                               NOW, div)


def test_scoreboard_cash_park_dividend_line():
    hist = _history()
    book = hist[-1]
    div = sd.compute_dividends(_schedule(), sd.share_events(hist), NOW)
    base, held0 = _sb(book, None)
    sb, held = _sb(book, div)
    assert not held and not held0
    assert sb["book"]["cash"] == round(353.98 + 265.65, 2)
    assert sb["book"]["cash_before_dividends"] == 353.98 and sb["book"]["dividends_paid"] == 265.65
    assert sb["book"]["dividends_pending"] == 80.50
    assert round(sb["book"]["book_value"] - base["book"]["book_value"], 2) == 265.65
    d = sb["cash_park"]["dividends"]
    assert d["paid_total"] == 265.65 and d["label"] == "STRC dividends to cash" and d["rows"]
    assert bs.verify_existing_scoreboard(sb, book) == []
    # equity curve points carry dividends paid by that date
    pts = {p["date"]: p for p in sb["equity_curve"]["points"]}
    bpts = {p["date"]: p for p in base["equity_curve"]["points"]}
    for k in pts:
        if k == bs.RESET_DATE:
            continue
        paid = sum(r["amount"] for r in div["rows"] if r["payment_date"] <= k)
        assert round(pts[k]["book_value"] - bpts[k]["book_value"], 2) == round(paid, 2)


def test_dividends_already_in_book_cash_are_not_added_again():
    hist = _history()
    book = copy.deepcopy(hist[-1])
    book["book"]["dividends_in_cash_through"] = "2026-11-20"
    book["book"]["cash"] = round(353.98 + 24.15 + 32.20 + 24.15, 2)  # Nov 18-20 payments booked by hand
    div = sd.compute_dividends(_schedule(), sd.share_events(hist), NOW, "2026-11-20")
    assert div["paid_total"] == 265.65 and div["cash_credit"] == round(265.65 - 80.50, 2)
    sb, _ = bs.build_scoreboard(book, {"equity": {}, "options": {}}, [], [], {}, NOW, div)
    assert sb["book"]["cash"] == round(353.98 + 265.65, 2)


def test_committed_scoreboard_dividend_line_ties():
    sb = json.loads((HERE.parent / "site" / "data" / "scoreboard.json").read_text())
    d = (sb.get("cash_park") or {}).get("dividends")
    if not d:
        pytest.skip("committed scoreboard predates the dividend line (the next data refresh adds it)")
    assert abs(sb["book"]["cash"] - sb["book"]["cash_before_dividends"] - sb["book"]["dividends_paid"]) < 0.02
    assert len({r["record_date"] for r in d["rows"]}) == len(d["rows"])
    assert abs(d["paid_total"] - sum(r["amount"] for r in d["rows"] if r["status"] == "paid")) < 0.02
