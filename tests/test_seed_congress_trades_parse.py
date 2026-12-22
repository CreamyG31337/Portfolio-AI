"""Tests for congress trade scraper Next.js flight ref resolution, fail-loudly guard,
cutoff counter preservation, hard stop, and run summary."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1] / "web_dashboard" / "scripts"


@pytest.fixture()
def seed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CONGRESS_TRADES_BASE_URL", "https://example.com/trades")
    monkeypatch.syspath_prepend(str(_SCRIPTS))
    sys.modules.pop("seed_congress_trades", None)
    return importlib.import_module("seed_congress_trades")


def _wrap_flight_html(payload: str) -> str:
    """Wrap a Next.js flight payload in a realistic self.__next_f.push script tag."""
    encoded = json.dumps(payload)
    return f"<html><head></head><body><script>self.__next_f.push([1,{encoded}])</script></body></html>"


def test_extract_and_map_resolves_dollar_flight_refs_and_hex_ids(seed) -> None:
    payload = "\n".join(
        [
            '21:{"_issuerId":430570,"_politicianId":"J000309","_txId":20003805007,'
            '"chamber":"house","comment":"Subholding Of: Morgan Stanley - Rollover IRA",'
            '"issuer":"$22","owner":"spouse","politician":"$23","price":117.12,'
            '"pubDate":"2026-12-15T14:05:09Z","txDate":"2026-12-01","txType":"buy","value":25000}',
            '22:{"_issuerId":430570,"issuerName":"Apple Inc","issuerTicker":"AAPL:US"}',
            '23:{"_politicianId":"J000309","firstName":"Jonathan","lastName":"Jackson",'
            '"party":"democrat","_stateId":"il"}',
            # Hex row IDs (2a, 2b, 2c)
            '2a:{"_issuerId":999,"_politicianId":"P000197","_txId":20003805008,'
            '"chamber":"house","issuer":"$2b","owner":"self","politician":"$2c",'
            '"price":150.0,"pubDate":"2026-12-14T10:00:00Z","txDate":"2026-11-30","txType":"sell","value":60000}',
            '2b:{"_issuerId":999,"issuerName":"NVIDIA Corp","issuerTicker":"NVDA:US"}',
            '2c:{"_politicianId":"P000197","firstName":"Nancy","lastName":"Pelosi",'
            '"party":"democrat","_stateId":"ca"}',
        ]
    )
    html = _wrap_flight_html(payload)

    trades = seed.extract_trade_data_from_html(html)
    assert len(trades) == 2

    by_id = {t["_txId"]: t for t in trades}
    t1 = by_id[20003805007]
    assert isinstance(t1["issuer"], dict)
    assert t1["issuer"]["issuerTicker"] == "AAPL:US"
    assert isinstance(t1["politician"], dict)
    assert t1["politician"]["firstName"] == "Jonathan"

    m1 = seed.map_trade_to_schema(t1)
    assert m1 is not None
    assert m1["ticker"] == "AAPL"
    assert m1["politician"] == "Jonathan Jackson"
    assert m1["bioguide_id"] == "J000309"
    assert m1["chamber"] == "House"
    assert m1["party"] == "Democrat"
    assert m1["state"] == "IL"
    assert m1["type"] == "Purchase"
    assert m1["transaction_date"] == "2026-12-01"
    assert m1["disclosure_date"] == "2026-12-15"

    m2 = seed.map_trade_to_schema(by_id[20003805008])
    assert m2 is not None
    assert m2["ticker"] == "NVDA"
    assert m2["politician"] == "Nancy Pelosi"
    assert m2["bioguide_id"] == "P000197"
    assert m2["type"] == "Sale"


def test_extract_and_map_keeps_old_inline_format_working(seed) -> None:
    inline_trade = {
        "_txId": 99001122,
        "politician": {
            "firstName": "Nancy",
            "lastName": "Pelosi",
            "chamber": "House",
            "party": "Democrat",
            "_stateId": "CA",
        },
        "issuer": {
            "issuerName": "Microsoft Corp",
            "issuerTicker": "MSFT:US",
        },
        "txDate": "2026-11-15",
        "pubDate": "2026-12-01",
        "txType": "buy",
        "value": 100000,
        "owner": "spouse",
        "price": 420.5,
    }
    html = _wrap_flight_html(json.dumps({"data": [inline_trade]}))

    trades = seed.extract_trade_data_from_html(html)
    assert len(trades) == 1
    mapped = seed.map_trade_to_schema(trades[0])
    assert mapped is not None
    assert mapped["ticker"] == "MSFT"
    assert mapped["politician"] == "Nancy Pelosi"
    assert mapped["type"] == "Purchase"


def test_resolve_flight_refs_respects_depth_limit_and_cycles(seed) -> None:
    ref_map = {"1": {"next": "$2"}, "2": {"next": "$1"}}
    resolved = seed.resolve_flight_refs({"root": "$1"}, ref_map, max_depth=6)
    # Cycle terminates cleanly without RecursionError
    assert isinstance(resolved["root"], dict)


def test_check_page_mapping_health_thresholds(seed) -> None:
    # Fewer than 5 extracted: never raises even if 100% unmapped
    seed.check_page_mapping_health(page=1, extracted_count=4, unmapped_count=4)
    # Exactly 50% unmapped: does not raise (>50% required)
    seed.check_page_mapping_health(page=1, extracted_count=6, unmapped_count=3)
    # 40% unmapped: does not raise
    seed.check_page_mapping_health(page=1, extracted_count=5, unmapped_count=2)

    # >50% unmapped with >=5 extracted: raises ParserBrokenError
    with pytest.raises(seed.ParserBrokenError, match=r"parser broken: page 3, 11 of 12 trades unmappable"):
        seed.check_page_mapping_health(page=3, extracted_count=12, unmapped_count=11)

    with pytest.raises(seed.ParserBrokenError, match=r"parser broken: page 1, 3 of 5 trades unmappable"):
        seed.check_page_mapping_health(page=1, extracted_count=5, unmapped_count=3)


def _drive_seed(seed, monkeypatch, pages, *, months_back=1, start_page=1, max_pages=None):
    """Drive seed_congress_trades over synthetic pages: list of (html, trades) pairs."""
    fetched: list[int] = []
    queue = list(pages)
    state = {"last_trades": []}

    def fake_fetch(url: str):
        fetched.append(int(url.rsplit("page=", 1)[1]))
        html, trades = queue[0] if len(queue) == 1 else queue.pop(0)
        state["last_trades"] = trades
        return html

    monkeypatch.setattr(seed, "get_web_fetch_client", lambda: MagicMock(check_health=lambda: False))
    monkeypatch.setattr(seed, "fetch_page_direct", fake_fetch)
    monkeypatch.setattr(seed, "extract_trade_data_from_html", lambda _h: list(state["last_trades"]))
    monkeypatch.setattr(seed.time, "sleep", lambda _s: None)

    import supabase_client
    monkeypatch.setattr(supabase_client, "SupabaseClient", lambda **_k: MagicMock())

    return seed.seed_congress_trades(
        months_back=months_back, start_page=start_page, max_pages=max_pages
    ), fetched


NEXT = "<script>self.__next_f.push([1,'x'])</script>"


def test_seed_raises_parser_broken_when_page_mostly_unmappable(seed, monkeypatch) -> None:
    bad_trades = [{"_txId": i} for i in range(12)]
    monkeypatch.setattr(seed, "map_trade_to_schema", lambda tr: None if tr["_txId"] < 11 else {
        "transaction_date": "2026-12-10", "ticker": "AAPL", "politician": "Nancy Pelosi"
    })

    with pytest.raises(seed.ParserBrokenError, match=r"parser broken: page 1, 11 of 12 trades unmappable"):
        _drive_seed(seed, monkeypatch, [(NEXT, bad_trades)])


def test_empty_mapped_page_does_not_reset_cutoff_counter(seed, monkeypatch) -> None:
    # Page 1: old (counter=1)
    # Page 2: old (counter=2)
    # Page 3: 1 extracted trade, fails to map -> 0 mapped (must NOT reset counter!)
    # Page 4: old (counter=3 -> stop!)
    # Page 5: recent (must never be fetched)
    monkeypatch.setattr(
        seed,
        "map_trade_to_schema",
        lambda tr: None if tr.get("tx") is None else {"transaction_date": tr["tx"]},
    )
    pages = [
        (NEXT, [{"tx": "2024-01-01"}]),
        (NEXT, [{"tx": "2024-01-01"}]),
        (NEXT, [{"tx": None}]),
        (NEXT, [{"tx": "2024-01-01"}]),
        (NEXT, [{"tx": "2026-12-10"}]),
    ]
    ok, fetched = _drive_seed(seed, monkeypatch, pages, months_back=1)
    assert ok is True
    assert fetched == [1, 2, 3, 4]


def test_hard_stop_after_25_consecutive_pages_with_no_in_window_trade(seed, monkeypatch) -> None:
    # Every page has 1 unmapped trade (below the >=5 fail-loudly threshold), so newest_on_page is None
    # and page_in_window is 0. With months_back=1, the 25-page hard stop must end the loop.
    monkeypatch.setattr(seed, "map_trade_to_schema", lambda _tr: None)
    ok, fetched = _drive_seed(seed, monkeypatch, [(NEXT, [{"tx": None}])], months_back=1)
    assert ok is True
    assert len(fetched) == 25


def test_schedule_registration_is_daily_0430_la_disclosure_catchup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    from web_dashboard.scheduler.jobs import AVAILABLE_JOBS, register_default_jobs
    from web_dashboard.scheduler.jobs_congress import DISCLOSURE_CATCHUP_DAYS

    cfg = AVAILABLE_JOBS["scrape_congress_trades"]
    assert cfg["enabled_by_default"] is True
    assert cfg["cron_triggers"] == [
        {"hour": 4, "minute": 30, "timezone": "America/Los_Angeles"}
    ]
    # Manual historical scrapes can still pass a transaction-date window.
    assert cfg["parameters"]["months_back"]["default"] == 1
    assert cfg["parameters"]["disclosure_days_back"]["default"] == DISCLOSURE_CATCHUP_DAYS
    assert DISCLOSURE_CATCHUP_DAYS >= 90

    class _Sched:
        def __init__(self) -> None:
            self.jobs: dict[str, dict] = {}
            self.paused: list[str] = []

        def add_job(self, func, *args, **kwargs) -> None:
            self.jobs[kwargs.get("id") or repr(func)] = {"func": func, **kwargs}

        def pause_job(self, job_id: str) -> None:
            self.paused.append(job_id)

        def __getattr__(self, _name: str):
            return lambda *a, **k: None

    sched = _Sched()
    register_default_jobs(sched)
    assert "scrape_congress_trades" in sched.jobs
    assert "scrape_congress_trades" not in sched.paused
    job = sched.jobs["scrape_congress_trades"]
    # Daily run refills missed disclosures. months_back=1 on transaction_date
    # cannot: filings lag the trade, so an outage ages out of that window.
    assert job["kwargs"] == {
        "disclosure_days_back": DISCLOSURE_CATCHUP_DAYS,
        "apply": True,
    }
    assert "months_back" not in job["kwargs"]
    assert job["max_instances"] == 1
    assert job["coalesce"] is True
    trig = job["trigger"]
    assert str(next(f for f in trig.fields if f.name == "hour")) == "4"
    assert str(next(f for f in trig.fields if f.name == "minute")) == "30"
    assert str(trig.timezone) == "America/Los_Angeles"


def test_job_wrapper_records_params_and_summary_in_message(monkeypatch: pytest.MonkeyPatch) -> None:
    from web_dashboard.scheduler import jobs_congress

    summary_out = (
        "SUMMARY: pages=3, extracted=36, mapped=35, inserted=30, "
        "skipped_unmapped=1, skipped_no_politician=2, unmatched(2)=[Jane Doe, John Roe]\n"
    )

    class _FakeProc:
        def __init__(self) -> None:
            self._lines = [summary_out, ""]
            self.stdout = self

        def readline(self) -> str:
            return self._lines.pop(0) if self._lines else ""

        def close(self) -> None:
            pass

        def wait(self) -> int:
            return 0

    recorded: dict[str, str] = {}
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: _FakeProc())
    monkeypatch.setattr(jobs_congress, "_run_congress_session_backfill", lambda _p: None)
    monkeypatch.setattr(jobs_congress, "log_job_execution", lambda *a, **k: None)
    monkeypatch.setattr("utils.job_tracking.mark_job_started", lambda *a, **k: None)
    monkeypatch.setattr(
        "utils.job_tracking.mark_job_completed",
        lambda *a, **k: recorded.setdefault("message", k.get("message", "")),
    )

    jobs_congress.scrape_congress_trades_job(months_back=1, start_page=2, max_pages=5)

    msg = recorded["message"]
    assert "months_back=1" in msg
    assert "start_page=2" in msg
    assert "max_pages=5" in msg
    assert "pages=3" in msg
    assert "inserted=30" in msg
    assert "skipped_unmapped=1" in msg
    assert "skipped_no_politician=2" in msg
    assert "Jane Doe" in msg


def test_job_command_applies_disclosure_lookback(monkeypatch: pytest.MonkeyPatch) -> None:
    from web_dashboard.scheduler import jobs_congress

    cmds: list[list[str]] = []

    class _FakeProc:
        def __init__(self) -> None:
            self._lines = ["SUMMARY: pages=1, upserted=1\n", ""]
            self.stdout = self

        def readline(self) -> str:
            return self._lines.pop(0) if self._lines else ""

        def close(self) -> None:
            pass

        def wait(self) -> int:
            return 0

    def _popen(cmd, **_k):
        cmds.append(list(cmd))
        return _FakeProc()

    monkeypatch.setattr("subprocess.Popen", _popen)
    monkeypatch.setattr(jobs_congress, "_run_congress_session_backfill", lambda _p: None)
    monkeypatch.setattr(jobs_congress, "log_job_execution", lambda *a, **k: None)
    monkeypatch.setattr("utils.job_tracking.mark_job_started", lambda *a, **k: None)
    monkeypatch.setattr("utils.job_tracking.mark_job_completed", lambda *a, **k: None)

    jobs_congress.scrape_congress_trades_job(
        disclosure_days_back=jobs_congress.DISCLOSURE_CATCHUP_DAYS,
        apply=True,
    )

    cmd = cmds[0]
    assert "--disclosure-days-back" in cmd
    days_flag = cmd.index("--disclosure-days-back")
    assert cmd[days_flag + 1] == str(jobs_congress.DISCLOSURE_CATCHUP_DAYS)
    assert "--apply" in cmd
    assert "--months-back" not in cmd


_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "capitoltrades"


def test_parse_table_date_handles_relative_and_abbreviated_formats(seed) -> None:
    from datetime import date

    ref = date(2026, 12, 15)
    assert seed.parse_table_date("06:05 | Today", reference_date=ref) == "2026-12-15"
    assert seed.parse_table_date("06:01 | Yesterday", reference_date=ref) == "2026-12-14"
    assert seed.parse_table_date("11 Dec | 2026", reference_date=ref) == "2026-12-11"
    assert seed.parse_table_date("1 Nov | 2026", reference_date=ref) == "2026-11-01"


def test_html_table_fixtures_parse_5_rows_and_spot_check_fields(seed) -> None:
    from datetime import date

    ref = date(2026, 12, 15)
    html1 = (_FIXTURES / "ct_page1.html").read_text(encoding="utf-8")
    html2 = (_FIXTURES / "ct_page2.html").read_text(encoding="utf-8")

    # Even if a repeating flight script is also present, HTML table must be primary
    html1_with_widget = html1.replace(
        "</body>",
        '<script>self.__next_f.push([1,"{\\"_txId\\":1,\\"txDate\\":\\"2026-01-01\\"}"])</script></body>',
    )

    trades1 = seed.extract_trade_data_from_html(html1_with_widget, reference_date=ref)
    trades2 = seed.extract_trade_data_from_html(html2, reference_date=ref)

    assert len(trades1) == 5
    assert len(trades2) == 5

    ids1 = {t["_txId"] for t in trades1}
    ids2 = {t["_txId"] for t in trades2}
    assert len(ids1) == 5
    assert len(ids2) == 5
    assert ids1.isdisjoint(ids2)

    # Spot-check page 1, row 2: Jonathan Jackson / Citigroup Inc (C:US)
    row2 = trades1[1]
    assert row2["_txId"] == 20003805007
    m1 = seed.map_trade_to_schema(row2)
    assert m1 is not None
    assert m1["politician"] == "Jonathan Jackson"
    assert m1["bioguide_id"] == "J000309"
    assert m1["chamber"] == "House"
    assert m1["party"] == "Democrat"
    assert m1["state"] == "IL"
    assert m1["ticker"] == "C"
    assert m1["company_name"] == "Citigroup Inc"
    assert m1["type"] == "Sale"
    assert m1["owner"] == "Spouse"
    assert m1["amount"] == "$1,001 - $15,000"
    assert m1["price"] == 117.12
    # Uncalibrated callers now self-calibrate (fallback +1 day): flight txDate for 20003805007 is 2026-11-30.
    assert m1["transaction_date"] == "2026-11-30"
    assert m1["disclosure_date"] == "2026-12-15"

    # Spot-check page 2, row 1: Ro Khanna / Broadcom Inc (AVGO:US)
    m2 = seed.map_trade_to_schema(trades2[0])
    assert m2 is not None
    assert m2["politician"] == "Ro Khanna"
    assert m2["chamber"] == "House"
    assert m2["party"] == "Democrat"
    assert m2["state"] == "CA"
    assert m2["ticker"] == "AVGO"
    assert m2["company_name"] == "Broadcom Inc"
    assert m2["type"] == "Sale"
    assert m2["owner"] == "Child"
    assert m2["amount"] == "$15,001 - $50,000"
    assert m2["price"] == 319.48
    assert m2["transaction_date"] == "2026-11-09"  # table shows 8 Nov in PT; calibrated +1 day
    assert m2["disclosure_date"] == "2026-12-11"


def test_pagination_guard_trips_when_same_page_fed_twice(seed, monkeypatch) -> None:
    html1 = (_FIXTURES / "ct_page1.html").read_text(encoding="utf-8")
    monkeypatch.setattr(seed, "get_web_fetch_client", lambda: MagicMock(check_health=lambda: False))
    monkeypatch.setattr(seed, "fetch_page_direct", lambda _url: html1)
    monkeypatch.setattr(seed.time, "sleep", lambda _s: None)

    import supabase_client
    monkeypatch.setattr(supabase_client, "SupabaseClient", lambda **_k: MagicMock())

    with pytest.raises(seed.ParserBrokenError, match=r"pagination broken: page 2 repeats earlier trades"):
        seed.seed_congress_trades(months_back=1, max_pages=5)


def _make_overlap_html(rows_spec: list[tuple[int, str, str, str, str]]) -> str:
    """Build synthetic HTML with both a <table> and a Next.js flight payload for calibration tests.

    Each tuple in ``rows_spec`` is ``(tx_id, table_pub_cell, table_traded_cell, flight_tx_date, flight_pub_iso)``.
    """
    tr_parts = []
    flight_lines = []
    for idx, (tx_id, tbl_pub, tbl_trd, flt_tx, flt_pub) in enumerate(rows_spec, start=1):
        tr_parts.append(
            "<tr>"
            f'<td><a href="/politicians/J000309">Jonathan Jackson</a>'
            '<span class="q-field party">Democrat</span>'
            '<span class="q-field chamber">House</span>'
            '<span class="q-field us-state-compact">IL</span></td>'
            '<td><a href="/issuers/430570">Citigroup Inc</a>'
            '<span class="q-field issuer-ticker">C:US</span></td>'
            f"<td>{tbl_pub}</td>"
            f"<td>{tbl_trd}</td>"
            "<td>days 14</td>"
            "<td>Spouse</td>"
            "<td>sell</td>"
            "<td>1K\u201315K</td>"
            "<td>$117.12</td>"
            f'<td><a href="/trades/{tx_id}">Goto</a></td>'
            "</tr>"
        )
        row_obj = {
            "_txId": tx_id,
            "_politicianId": "J000309",
            "txDate": flt_tx,
            "pubDate": flt_pub,
            "txType": "sell",
            "issuer": {"issuerName": "Citigroup Inc", "issuerTicker": "C:US"},
            "politician": {"firstName": "Jonathan", "lastName": "Jackson"},
        }
        flight_lines.append(f"{idx}:{json.dumps(row_obj)}")

    table_html = "<table><tbody>" + "".join(tr_parts) + "</tbody></table>"
    script_html = f"<script>self.__next_f.push([1,{json.dumps(chr(10).join(flight_lines))}])</script>"
    return f"<!DOCTYPE html><html><body>{table_html}{script_html}</body></html>"


def test_date_calibration_matches_all_12_overlapping_rows_and_local_today(seed, caplog) -> None:
    from datetime import datetime, timezone

    # Modeled on the 12 overlapping widget/table rows from ct_page1.html (UTC-8 browser)
    specs = [
        (20003805007, "06:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:09Z"),
        (20003805008, "06:05 | Today", "16 Nov | 2026", "2026-11-17", "2026-12-15T14:05:09Z"),
        (20003805009, "06:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:09Z"),
        (20003805010, "06:05 | Today", "16 Nov | 2026", "2026-11-17", "2026-12-15T14:05:09Z"),
        (20003805011, "06:05 | Today", "1 Nov | 2026", "2026-11-02", "2026-12-15T14:05:09Z"),
        (20003805012, "06:05 | Today", "16 Nov | 2026", "2026-11-17", "2026-12-15T14:05:09Z"),
        (20003805013, "06:05 | Today", "2 Nov | 2026", "2026-11-03", "2026-12-15T14:05:10Z"),
        (20003805014, "06:05 | Today", "5 Nov | 2026", "2026-11-06", "2026-12-15T14:05:10Z"),
        (20003805015, "06:05 | Today", "13 Dec | 2026", "2026-12-14", "2026-12-15T14:05:12Z"),
        (20003805016, "06:05 | Today", "18 Nov | 2026", "2026-11-19", "2026-12-15T14:05:11Z"),
        (20003805017, "06:05 | Today", "22 Nov | 2026", "2026-11-23", "2026-12-15T14:05:11Z"),
        (20003805018, "06:05 | Today", "25 Nov | 2026", "2026-11-26", "2026-12-15T14:05:11Z"),
    ]
    html = _make_overlap_html(specs)
    fetch_time_utc = datetime(2026, 12, 16, 4, 10, tzinfo=timezone.utc)

    with caplog.at_level("INFO", logger=seed.logger.name):
        cal = seed.calibrate_table_dates(html, now_utc=fetch_time_utc)

    assert cal.tx_shift_days == 1
    assert cal.display_offset_hours == -8.0
    assert cal.overlap_count == 12
    assert cal.source == "calibrated"
    assert "date calibration: tx_shift=+1d, display offset=-8h from 12 rows" in caplog.text

    trades = seed.extract_trade_data_from_html(html, calibration=cal, now_utc=fetch_time_utc)
    assert len(trades) == 12
    expected_tx = {tx_id: flt_tx for tx_id, _, _, flt_tx, _ in specs}
    for tr in trades:
        assert tr["txDate"] == expected_tx[tr["_txId"]]
        assert tr["pubDate"] == "2026-12-15"


def test_date_calibration_raises_when_inconsistent(seed) -> None:
    # 3 rows with +1d shift, 2 rows with 0d shift -> 60% agreement (< 80%)
    tx_disagree = _make_overlap_html(
        [
            (1, "06:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:00Z"),
            (2, "06:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:00Z"),
            (3, "06:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:00Z"),
            (4, "06:05 | Today", "29 Nov | 2026", "2026-11-29", "2026-12-15T14:05:00Z"),
            (5, "06:05 | Today", "29 Nov | 2026", "2026-11-29", "2026-12-15T14:05:00Z"),
        ]
    )
    with pytest.raises(seed.ParserBrokenError, match=r"date calibration inconsistent"):
        seed.calibrate_table_dates(tx_disagree)

    # 3 rows with -8h offset, 2 rows with -5h offset -> 60% agreement (< 80%)
    tz_disagree = _make_overlap_html(
        [
            (1, "06:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:00Z"),
            (2, "06:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:00Z"),
            (3, "06:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:00Z"),
            (4, "09:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:00Z"),
            (5, "09:05 | Today", "29 Nov | 2026", "2026-11-30", "2026-12-15T14:05:00Z"),
        ]
    )
    with pytest.raises(seed.ParserBrokenError, match=r"date calibration inconsistent"):
        seed.calibrate_table_dates(tz_disagree)


def test_date_calibration_fallback_when_no_overlap(seed, caplog, monkeypatch) -> None:
    from datetime import datetime, timezone

    monkeypatch.delenv("CONGRESS_TRADES_DISPLAY_TZ", raising=False)
    html1 = (_FIXTURES / "ct_page1.html").read_text(encoding="utf-8")
    fetch_time_utc = datetime(2026, 12, 16, 4, 10, tzinfo=timezone.utc)

    with caplog.at_level("WARNING", logger=seed.logger.name):
        cal = seed.calibrate_table_dates(html1, now_utc=fetch_time_utc)

    assert cal.source == "fallback"
    assert cal.tx_shift_days == 1
    assert cal.display_offset_hours == -8.0
    assert cal.local_reference_date(fetch_time_utc).isoformat() == "2026-12-15"
    assert "no overlapping table/flight trades found" in caplog.text


def _make_tableless_from_fixture(include_flight_widget: bool = True) -> str:
    """Build a table-less page by removing <table> from a copy of ct_page2.html."""
    from bs4 import BeautifulSoup

    html2 = (_FIXTURES / "ct_page2.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(html2, "html.parser")
    for tbl in soup.find_all("table"):
        tbl.decompose()
    result = str(soup)
    if include_flight_widget:
        widget = (
            '<script>self.__next_f.push([1,'
            + json.dumps('1:{"_txId":999999,"txDate":"2026-12-15","txType":"buy",'
                         '"issuer":{"issuerName":"Apple","issuerTicker":"AAPL:US"},'
                         '"politician":{"firstName":"Nancy","lastName":"Pelosi"}}')
            + "])</script>"
        )
        result = result.replace("</body>", widget + "</body>")
    return result


def test_mostly_non_equity_bond_page_does_not_raise_and_counts_in_summary(
    seed, monkeypatch, capsys
) -> None:
    # 80 bond/treasury rows (no ticker) + 20 valid equity rows -> must NOT raise
    bond_trades = [
        {
            "_txId": 1000 + i,
            "issuer": {"issuerName": "US TREASURY NOTE"},
            "politician": {"firstName": "Diana", "lastName": "Harshbarger"},
            "txDate": "2026-12-01",
            "pubDate": "2026-12-10",
            "txType": "buy",
            "value": "$15,001 - $50,000",
        }
        for i in range(80)
    ]
    equity_trades = [
        {
            "_txId": 2000 + i,
            "issuer": {"issuerName": "Apple Inc", "issuerTicker": "AAPL:US"},
            "politician": {"firstName": "Nancy", "lastName": "Pelosi", "_stateId": "CA"},
            "txDate": "2026-12-01",
            "pubDate": "2026-12-10",
            "txType": "buy",
            "value": "$15,001 - $50,000",
        }
        for i in range(20)
    ]
    pages = [(NEXT, bond_trades + equity_trades), (NEXT, [])]
    ok, fetched = _drive_seed(seed, monkeypatch, pages, months_back=2)
    assert ok is True
    assert fetched == [1, 2]
    out = capsys.readouterr().out
    assert "skipped_non_equity=80" in out
    assert "skipped_unmapped=0" in out
    assert "mapped=20" in out


def test_tableless_page_recovers_via_25_row_subpages_and_skips_empty_subpage(
    seed, monkeypatch, caplog, capsys
) -> None:
    html1 = (_FIXTURES / "ct_page1.html").read_text(encoding="utf-8")
    html2 = (_FIXTURES / "ct_page2.html").read_text(encoding="utf-8")
    # Like production page 6 (2026-12-16): no table, but "/trades/" still appears in navigation.
    tableless = _make_tableless_from_fixture(include_flight_widget=True).replace(
        "<body", '<body><a href="/trades/">All trades</a><span', 1
    )
    assert "/trades/" in tableless and seed.is_tableless_page(tableless)

    # Create a distinct sub-page HTML with unique trade IDs for sub-page 6
    html2_sub6 = html2
    for offset, old_id in enumerate(
        ("20003804916", "20003804917", "20003804918", "20003804919", "20003804920")
    ):
        html2_sub6 = html2_sub6.replace(old_id, str(20009990001 + offset))

    seen_urls: list[str] = []

    def fake_fetch(url: str) -> str:
        seen_urls.append(url)
        if "pageSize=100&page=1" in url:
            return html1
        if "pageSize=100&page=2" in url:
            # Top-level page 2 is table-less (both first try and retry)
            return tableless
        if "pageSize=25&page=5" in url:
            return html2
        if "pageSize=25&page=6" in url:
            return html2_sub6
        if "pageSize=25&page=7" in url:
            # Sub-page 7 is also table-less -> must be skipped with WARNING
            return tableless
        if "pageSize=25&page=8" in url:
            return tableless
        return NEXT  # shouldn't be hit because max_pages=2

    monkeypatch.setattr(seed, "get_web_fetch_client", lambda: MagicMock(check_health=lambda: False))
    monkeypatch.setattr(seed, "fetch_page_direct", fake_fetch)
    monkeypatch.setattr(seed.time, "sleep", lambda _s: None)

    import supabase_client
    monkeypatch.setattr(supabase_client, "SupabaseClient", lambda **_k: MagicMock())

    with caplog.at_level("WARNING", logger=seed.logger.name):
        ok = seed.seed_congress_trades(months_back=2, page_size=100, max_pages=2)

    assert ok is True
    # Page 2 retried once at pageSize=100, then recovered via pageSize=25 pages 5..8
    assert seen_urls == [
        "https://example.com/trades?pageSize=100&page=1",
        "https://example.com/trades?pageSize=100&page=2",
        "https://example.com/trades?pageSize=100&page=2",
        "https://example.com/trades?pageSize=25&page=5",
        "https://example.com/trades?pageSize=25&page=6",
        "https://example.com/trades?pageSize=25&page=7",
        "https://example.com/trades?pageSize=25&page=8",
    ]
    assert "page 2 (25-row sub-page 7): no table, skipped" in caplog.text
    assert "page 2 (25-row sub-page 8): no table, skipped" in caplog.text
    out = capsys.readouterr().out
    assert "pages_skipped=2" in out


def test_three_consecutive_tableless_pages_raise(seed, monkeypatch) -> None:
    tableless = _make_tableless_from_fixture(include_flight_widget=True)

    monkeypatch.setattr(seed, "get_web_fetch_client", lambda: MagicMock(check_health=lambda: False))
    monkeypatch.setattr(seed, "fetch_page_direct", lambda _url: tableless)
    monkeypatch.setattr(seed.time, "sleep", lambda _s: None)

    import supabase_client
    monkeypatch.setattr(supabase_client, "SupabaseClient", lambda **_k: MagicMock())

    # Start at page 2 so flight widget fallback is disabled on every page
    with pytest.raises(seed.ParserBrokenError, match=r"3 consecutive pages without trade table"):
        seed.seed_congress_trades(months_back=2, page_size=100, start_page=2, max_pages=10)






def test_has_trade_rows_ignores_navigation_links(seed) -> None:
    nav_only = '<html><body><a href="/trades/">All trades</a><a href="/trades?page=7">7</a></body></html>'
    with_row = '<html><body><a href="/trades/20003805007">row</a></body></html>'
    assert seed.has_trade_rows(nav_only) is False
    assert seed.is_tableless_page(nav_only) is True
    assert seed.has_trade_rows(with_row) is True
    assert seed.is_tableless_page(with_row) is False


def test_parse_table_date_accepts_sept(seed) -> None:
    # Production page 15 (2026-12-16): every September traded date failed to parse.
    assert seed.parse_table_date("30 Sept | 2026") == "2026-09-30"
    assert seed.parse_table_date("8 Sept 2026") == "2026-09-08"
    assert seed.parse_table_date("6 Oct | 2026") == "2026-10-06"


def test_preload_politician_states_fills_the_cache(seed, monkeypatch) -> None:
    """It used to raise NameError, which dropped every trade scraped without a state."""
    import supabase_pagination

    monkeypatch.setattr(seed, "_POLITICIAN_STATE_CACHE", {})
    monkeypatch.setattr(seed, "_POLITICIAN_CACHE_LOADED", False)
    monkeypatch.setattr(seed, "get_supabase_client", lambda: object())
    monkeypatch.setattr(
        supabase_pagination,
        "fetch_all_rows",
        lambda *_args, **_kwargs: [{"name": "Jane Q Public", "state": "OR"}],
    )

    seed.preload_politician_states()

    assert seed._POLITICIAN_STATE_CACHE == {"Jane Q Public": "OR", "Jane Public": "OR"}
