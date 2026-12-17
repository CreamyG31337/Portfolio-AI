"""Unit tests for etf_detected_changes writer, backfill script, and AI prompt formatting.

All DB clients are mocked; no real database connections are made.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from web_dashboard.etf_group_analysis import ETFGroupAnalysisService
from web_dashboard.scheduler import jobs_etf_watchtower as wt
from web_dashboard.scripts import backfill_etf_detected_changes as bf


def _mock_pc() -> tuple[MagicMock, MagicMock]:
    pc = MagicMock()
    conn = MagicMock()
    pc.get_connection.return_value.__enter__.return_value = conn
    return pc, conn


def _df(rows: dict[str, float]) -> pd.DataFrame:
    return pd.DataFrame(
        [{"ticker": ticker, "shares": shares} for ticker, shares in rows.items()]
    )


# --- save_detected_changes --------------------------------------------------


def test_save_detected_changes_deletes_then_upserts_rows() -> None:
    pc, conn = _mock_pc()
    cursor = conn.cursor.return_value
    base = {
        "AAPL": 100_000,
        "MSFT": 200_000,
        "NVDA": 150_000,
        "AMZN": 80_000,
        "META": 50_000,
        "OLDX": 40_000,
    }
    yesterday = _df(base)
    today_map = {k: v * 1.01 for k, v in base.items() if k != "OLDX"}
    today_map["NVDA"] = base["NVDA"] * 1.01 * 1.10
    today_map["NEWX"] = 25_000.0
    today = _df(today_map)

    changes = wt.calculate_diff(today, yesterday, "ARKK")
    assert len(changes) == 3

    with patch("psycopg2.extras.execute_values") as ev:
        written = wt.save_detected_changes(
            pc, "ARKK", datetime(2026, 12, 16, 5, 0, tzinfo=timezone.utc), changes
        )

    assert written == 3
    cursor.execute.assert_called_once()
    del_sql, del_params = cursor.execute.call_args.args
    assert "DELETE FROM etf_detected_changes" in del_sql
    assert del_params == ("2026-12-16", "ARKK")

    ev.assert_called_once()
    ev_cursor, ins_sql, records = ev.call_args.args
    assert ev_cursor is cursor
    assert "INSERT INTO etf_detected_changes" in ins_sql
    assert "ON CONFLICT (date, etf_ticker, holding_ticker) DO UPDATE SET" in ins_sql
    conn.commit.assert_called_once()

    by_ticker = {r[2]: r for r in records}
    assert set(by_ticker.keys()) == {"NVDA", "NEWX", "OLDX"}
    assert by_ticker["NVDA"][3] == "residual"
    assert by_ticker["NVDA"][4] == "BUY"
    assert by_ticker["NVDA"][12] is True
    assert by_ticker["NEWX"][3] == "new"
    assert by_ticker["NEWX"][4] == "BUY"
    assert by_ticker["OLDX"][3] == "removed"
    assert by_ticker["OLDX"][4] == "SELL"


def test_save_detected_changes_empty_deletes_stale_rows_without_insert() -> None:
    pc, conn = _mock_pc()
    cursor = conn.cursor.return_value

    with patch("psycopg2.extras.execute_values") as ev:
        written = wt.save_detected_changes(
            pc, "IWM", datetime(2026, 12, 16, tzinfo=timezone.utc), []
        )

    assert written == 0
    cursor.execute.assert_called_once()
    assert cursor.execute.call_args.args[1] == ("2026-12-16", "IWM")
    ev.assert_not_called()
    conn.commit.assert_called_once()


# --- backfill replay --------------------------------------------------------


def test_backfill_replay_skips_first_gaps_and_90pct_guard_and_matches_calculate_diff() -> None:
    base = {
        "AAPL": 100_000.0,
        "MSFT": 200_000.0,
        "NVDA": 150_000.0,
        "AMZN": 80_000.0,
        "META": 50_000.0,
        "GOOG": 120_000.0,
    }
    d1 = date(2026, 12, 1)
    d2 = date(2026, 12, 2)  # normal 1-day step with 1 real buy
    d3 = date(2026, 12, 10)  # 8-day gap -> skipped (> 5 days)
    d4 = date(2026, 12, 11)  # 1-day step where 100% of holdings replaced -> >90% guard

    snap_d1 = _df(base)
    d2_map = {k: v * 1.01 for k, v in base.items()}
    d2_map["NVDA"] = base["NVDA"] * 1.01 * 1.10
    snap_d2 = _df(d2_map)
    snap_d3 = _df(base)
    snap_d4 = _df(
        {
            "AAA": 10_000.0,
            "BBB": 20_000.0,
            "CCC": 30_000.0,
            "DDD": 40_000.0,
            "EEE": 50_000.0,
            "FFF": 60_000.0,
        }
    )

    result = bf.replay_etf_snapshots(
        "ARKK",
        {d1: snap_d1, d2: snap_d2, d3: snap_d3, d4: snap_d4},
    )

    assert result.skipped_first_snapshots == 1
    assert result.skipped_gaps == 1
    assert result.skipped_90pct_guard == 1
    assert set(result.detected_by_pair.keys()) == {("ARKK", d2)}
    assert result.total_rows == 1
    assert result.articles_count == 1

    expected = wt.calculate_diff(snap_d2, snap_d1, "ARKK")
    assert result.detected_by_pair[("ARKK", d2)] == expected


def test_backfill_dry_run_writes_nothing() -> None:
    fake_pc = MagicMock()
    fake_pc.execute_query.side_effect = [
        [{"etf_ticker": "ARKK"}],
        [
            {"date": date(2026, 12, 1), "holding_ticker": "AAPL", "shares_held": 10_000},
            {"date": date(2026, 12, 1), "holding_ticker": "MSFT", "shares_held": 10_000},
            {"date": date(2026, 12, 1), "holding_ticker": "NVDA", "shares_held": 10_000},
            {"date": date(2026, 12, 1), "holding_ticker": "AMZN", "shares_held": 10_000},
            {"date": date(2026, 12, 1), "holding_ticker": "META", "shares_held": 10_000},
            {"date": date(2026, 12, 2), "holding_ticker": "AAPL", "shares_held": 10_000},
            {"date": date(2026, 12, 2), "holding_ticker": "MSFT", "shares_held": 10_000},
            {"date": date(2026, 12, 2), "holding_ticker": "NVDA", "shares_held": 12_000},
            {"date": date(2026, 12, 2), "holding_ticker": "AMZN", "shares_held": 10_000},
            {"date": date(2026, 12, 2), "holding_ticker": "META", "shares_held": 10_000},
        ],
    ]

    fake_sb = MagicMock()
    # Two paginated fetches (pending, skipped) both return empty lists
    fake_sb.supabase.table.return_value.select.return_value.eq.return_value.eq.return_value.order.return_value.range.return_value.execute.return_value.data = []

    with (
        patch("postgres_client.PostgresClient", return_value=fake_pc),
        patch("supabase_client.SupabaseClient", return_value=fake_sb),
        patch.object(bf._wt, "save_detected_changes") as mock_save,
        patch.object(bf._wt, "log_significant_changes") as mock_log,
    ):
        rc = bf.main(["--dry-run"])

    assert rc == 0
    mock_save.assert_not_called()
    mock_log.assert_not_called()
    fake_sb.supabase.table.return_value.update.assert_not_called()
    fake_sb.supabase.table.return_value.delete.assert_not_called()


# --- purge-queue selection --------------------------------------------------


def test_purge_queue_selection_picks_only_absent_keys_and_handles_existing_skipped() -> None:
    pending_rows = [
        {"id": 1, "target_key": "ARKK_2026-12-15", "status": "pending"},
        {"id": 2, "target_key": "SMH_2026-12-15", "status": "pending"},
        {"id": 3, "target_key": "XBI_2026-12-15", "status": "pending"},
        {"id": 4, "target_key": "IWM_2026-12-14", "status": "pending"},
    ]
    existing_skipped_keys = {"XBI_2026-12-15"}
    valid_pairs = {("ARKK", date(2026, 12, 15))}

    to_skip, to_delete_dup, kept = bf.select_queue_rows_to_purge(
        pending_rows, existing_skipped_keys, valid_pairs
    )

    assert [r["id"] for r in kept] == [1]
    assert [r["id"] for r in to_skip] == [2, 4]
    assert [r["id"] for r in to_delete_dup] == [3]


# --- format_changes_for_llm & get_changes_for_date --------------------------


def test_format_changes_for_llm_active_and_index_funds() -> None:
    svc = ETFGroupAnalysisService(MagicMock(), MagicMock(), MagicMock())

    active_changes = [
        {
            "holding_ticker": "NVDA",
            "kind": "residual",
            "action": "BUY",
            "share_change": 12_000.0,
            "percent_change": 11.1,
            "residual_shares": 10_000.0,
            "residual_pct": 10.0,
            "flow_pct": 1.0,
            "is_active_fund": True,
        }
    ]
    active_out = svc.format_changes_for_llm(active_changes)
    assert "Fund flow today: +1.00% (all holdings scaled by this; rows show changes beyond it)" in active_out
    assert "Index fund:" not in active_out
    assert "| Ticker | Kind | Action | Shares Changed | % Change | Residual % |" in active_out
    assert "| NVDA | residual | BUY | 12,000 | 11.1% | +10.0% |" in active_out

    index_changes = [
        {
            "holding_ticker": "NEWX",
            "kind": "new",
            "action": "BUY",
            "share_change": 25_000.0,
            "percent_change": 100.0,
            "residual_shares": 25_000.0,
            "residual_pct": 100.0,
            "flow_pct": -0.5,
            "is_active_fund": False,
        }
    ]
    index_out = svc.format_changes_for_llm(index_changes)
    assert "Fund flow today: -0.50% (all holdings scaled by this; rows show changes beyond it)" in index_out
    assert "Index fund: rows show index additions and removals." in index_out
    assert "| NEWX | new | BUY | 25,000 | 100.0% | +100.0% |" in index_out


def test_get_changes_for_date_queries_etf_detected_changes() -> None:
    repo = MagicMock()
    repo.client.execute_query.return_value = [{"holding_ticker": "NVDA"}]
    svc = ETFGroupAnalysisService(MagicMock(), MagicMock(), repo)

    rows = svc.get_changes_for_date("ARKK", datetime(2026, 12, 16, tzinfo=timezone.utc))

    assert rows == [{"holding_ticker": "NVDA"}]
    sql = repo.client.execute_query.call_args.args[0]
    assert "FROM etf_detected_changes" in sql
    assert "etf_holdings_changes" not in sql


def test_detected_changes_write_failure_does_not_raise(monkeypatch):
    """A failed detected-changes write must not abort the ETF (its snapshot is saved after)."""
    from web_dashboard.scheduler import jobs_etf_watchtower as wt

    def boom(*args, **kwargs):
        raise RuntimeError('relation "etf_detected_changes" does not exist')

    monkeypatch.setattr(wt, "save_detected_changes", boom)
    assert wt._save_detected_changes_safely(object(), "ARKK", __import__("datetime").datetime(2026, 12, 16), []) is None
