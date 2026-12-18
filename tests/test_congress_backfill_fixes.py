"""Congress backfill: the scraper must not stop at the first late filing, and the
post-scrape session backfill must be importable."""

from __future__ import annotations

import importlib
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1] / "web_dashboard" / "scripts"


@pytest.fixture()
def seed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CONGRESS_TRADES_BASE_URL", "https://example.com/trades")
    monkeypatch.syspath_prepend(str(_SCRIPTS))
    sys.modules.pop("seed_congress_trades", None)
    return importlib.import_module("seed_congress_trades")


NEXT = "<script>self.__next_f.push([1,'x'])</script>"
SHELL_429 = "<html><body>Too Many Requests</body></html>"


def _run(seed, monkeypatch, pages, *, months_back=11, start_page=1):
    """Drive the real page loop over fake pages: (html, [tx dates]) per fetch."""
    from unittest.mock import MagicMock

    fetched: list[int] = []
    queue = list(pages)

    def fake_fetch(url: str):
        fetched.append(int(url.rsplit("page=", 1)[1]))
        html, _ = queue[0] if len(queue) == 1 else queue.pop(0)
        fake_fetch.current = queue[0] if len(queue) == 1 else None
        fake_fetch.last = (html, _)
        return html

    def fake_extract(html: str):
        dates = fake_fetch.last[1]
        return [{"tx": d} for d in dates]

    monkeypatch.setattr(seed, "get_web_fetch_client", lambda: MagicMock(check_health=lambda: False))
    monkeypatch.setattr(seed, "fetch_page_direct", fake_fetch)
    monkeypatch.setattr(seed, "extract_trade_data_from_html", fake_extract)
    monkeypatch.setattr(seed, "map_trade_to_schema", lambda tr: {"transaction_date": tr["tx"]})
    monkeypatch.setattr(seed.time, "sleep", lambda _s: None)
    import supabase_client

    monkeypatch.setattr(supabase_client, "SupabaseClient", lambda **_k: MagicMock())
    ok = seed.seed_congress_trades(months_back=months_back, start_page=start_page)
    return ok, fetched


def test_429_shell_is_retried_not_treated_as_end_of_data(seed, monkeypatch) -> None:
    recent = ["2026-10-01"]
    pages = [(NEXT, recent), (SHELL_429, []), (SHELL_429, []), (NEXT, recent), (NEXT, [])]
    ok, fetched = _run(seed, monkeypatch, pages)
    assert ok is True
    assert fetched == [1, 2, 2, 2, 3]  # page 2 retried until it came back


def test_persistent_block_fails_the_run(seed, monkeypatch) -> None:
    ok, fetched = _run(seed, monkeypatch, [(NEXT, ["2026-10-01"]), (SHELL_429, [])])
    assert ok is False
    assert fetched == [1, 2, 2, 2, 2]  # 1 try + 3 backoff retries, then give up


def test_one_old_page_does_not_stop_but_three_do(seed, monkeypatch) -> None:
    new, old = ["2026-10-01"], ["2024-10-29"]
    pages = [(NEXT, new), (NEXT, old), (NEXT, new), (NEXT, old), (NEXT, old), (NEXT, old), (NEXT, new)]
    ok, fetched = _run(seed, monkeypatch, pages)
    assert ok is True
    assert fetched == [1, 2, 3, 4, 5, 6]


def test_late_filing_on_a_page_does_not_end_the_backfill(seed) -> None:
    cutoff = datetime(2025, 12, 8)
    # A recent page whose oldest trade is a 2024 late filing: keep going.
    assert seed.reached_cutoff(date(2026, 10, 30), cutoff) is False
    # Only a page that is entirely before the cutoff stops it.
    assert seed.reached_cutoff(date(2025, 11, 30), cutoff) is True
    assert seed.reached_cutoff(None, cutoff) is False
    assert seed.reached_cutoff(date(2001, 1, 1), None) is False


def test_disclosure_window_bounds_and_dry_run_default(seed) -> None:
    start, end = seed.disclosure_window_bounds(
        disclosure_days_back=90, today=date(2026, 12, 18)
    )
    assert start == date(2026, 9, 19)
    assert end is None
    # An explicit start wins over days_back.
    start, end = seed.disclosure_window_bounds(
        disclosure_from=date(2026, 11, 1),
        disclosure_days_back=90,
        today=date(2026, 12, 18),
    )
    assert (start, end) == (date(2026, 11, 1), None)
    assert seed.in_disclosure_window(date(2026, 11, 1), start, None) is True
    assert seed.in_disclosure_window(date(2026, 10, 31), start, None) is False
    assert seed.in_disclosure_window(None, start, None) is False

    assert seed.resolve_dry_run(dry_run_flag=False, apply_flag=False, window_requested=True) is True
    assert seed.resolve_dry_run(dry_run_flag=False, apply_flag=True, window_requested=True) is False
    assert seed.resolve_dry_run(
        dry_run_flag=False, apply_flag=False, window_requested=False
    ) is False
    with pytest.raises(ValueError, match="only one of"):
        seed.resolve_dry_run(dry_run_flag=True, apply_flag=True, window_requested=True)


def _drive_mapped(seed, monkeypatch, pages, **kwargs):
    """Drive the page loop. ``pages`` is a list of raw trade dicts (one page each)."""
    from unittest.mock import MagicMock

    fetched: list[int] = []
    upserts: list[tuple] = []
    queue = list(pages)

    def fake_fetch(url: str):
        fetched.append(int(url.rsplit("page=", 1)[1]))
        return NEXT

    def fake_extract(_html: str):
        return list(queue[0] if len(queue) == 1 else queue.pop(0))

    def fake_map(tr):
        if tr.get("tx") is None:
            return None
        return {
            "transaction_date": tr["tx"],
            "disclosure_date": tr["disc"],
            "ticker": "AAPL",
            "politician": "Nancy Pelosi",
            "amount": "$1,001 - $15,000",
            "type": "Purchase",
            "owner": "Self",
        }

    client = MagicMock()

    def _upsert(payload, on_conflict=None):
        upserts.append((payload, on_conflict))
        return MagicMock()

    client.supabase.table.return_value.upsert.side_effect = _upsert
    monkeypatch.setattr(seed, "get_web_fetch_client", lambda: MagicMock(check_health=lambda: False))
    monkeypatch.setattr(seed, "fetch_page_direct", fake_fetch)
    monkeypatch.setattr(seed, "extract_trade_data_from_html", fake_extract)
    monkeypatch.setattr(seed, "map_trade_to_schema", fake_map)
    monkeypatch.setattr(seed.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        "web_dashboard.utils.politician_mapping.lookup_politician_metadata",
        lambda *_a, **_k: {
            "politician_id": 7,
            "party": "D",
            "state": "CA",
            "chamber": "House",
        },
    )
    import supabase_client

    monkeypatch.setattr(supabase_client, "SupabaseClient", lambda **_k: client)
    ok = seed.seed_congress_trades(**kwargs)
    kept = [
        row
        for payload, _conflict in upserts
        if isinstance(payload, list)
        for row in payload
        if isinstance(row, dict) and row.get("politician_id") == 7
    ]
    return ok, fetched, kept, upserts


def test_months_back_drops_old_transactions_even_when_just_disclosed(seed, monkeypatch) -> None:
    """The transaction-date window is why an outage does not catch up."""
    pages = [
        [{"_txId": i, "tx": "2020-01-01", "disc": "2026-11-15"}] for i in range(1, 5)
    ]
    ok, fetched, kept, _upserts = _drive_mapped(seed, monkeypatch, pages, months_back=1)
    assert ok is True
    assert fetched == [1, 2, 3]
    assert kept == []


def test_disclosure_window_keeps_late_filings_and_stops_on_disclosure_date(
    seed, monkeypatch
) -> None:
    # months_back=1 would drop every row (transaction dates are 2020) and stop
    # on transaction date. The disclosure window must override that.
    pages = [
        [{"_txId": 1, "tx": "2020-01-01", "disc": "2026-12-10"}],
        [{"_txId": 2, "tx": "2020-06-01", "disc": "2026-11-15"}],
        [{"_txId": 3, "tx": "2020-01-01", "disc": "2026-10-15"}],
        [{"_txId": 4, "tx": "2020-01-01", "disc": "2026-10-14"}],
        [{"_txId": 5, "tx": "2020-01-01", "disc": "2026-10-13"}],
        [{"_txId": 6, "tx": "2026-11-01", "disc": "2026-11-20"}],
    ]
    ok, fetched, kept, upserts = _drive_mapped(
        seed,
        monkeypatch,
        pages,
        months_back=1,
        disclosure_from=date(2026, 11, 1),
        disclosure_to=date(2026, 12, 31),
        dry_run=False,
    )
    assert ok is True
    assert fetched == [1, 2, 3, 4, 5]
    discs = sorted(row["disclosure_date"] for row in kept)
    assert discs == ["2026-11-15", "2026-12-10"]
    assert all(row["transaction_date"].startswith("2020-") for row in kept)
    conflicts = [c for payload, c in upserts if isinstance(payload, list) and payload and payload[0].get("politician_id") == 7]
    assert conflicts
    assert set(conflicts) == {"politician_id,ticker,transaction_date,amount,type,owner"}


def test_disclosure_window_dry_run_does_not_upsert(seed, monkeypatch, capsys) -> None:
    pages = [[{"_txId": 1, "tx": "2020-01-01", "disc": "2026-11-15"}]]
    ok, fetched, kept, upserts = _drive_mapped(
        seed,
        monkeypatch,
        pages,
        disclosure_from=date(2026, 11, 1),
        max_pages=1,
        dry_run=True,
    )
    assert ok is True
    assert fetched == [1]
    assert kept == []
    assert upserts == []
    out = capsys.readouterr().out
    assert "DRY RUN would upsert 1 trades" in out
    assert "skipped database upserts" in out


def test_session_backfill_imports_grouping_from_web_dashboard() -> None:
    src = (_SCRIPTS / "backfill_congress_sessions.py").read_text()
    assert "\nfrom utils.grouping import" not in src  # root `utils` shadows web_dashboard/utils
    from web_dashboard.utils.grouping import get_politician_sessions

    assert callable(get_politician_sessions)
