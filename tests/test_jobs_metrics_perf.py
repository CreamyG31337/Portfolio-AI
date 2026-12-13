"""Perf-path tests for jobs_metrics / benchmark_ingest. Everything is mocked: no DB, no network."""

from __future__ import annotations

import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web_dashboard"))
sys.path.insert(0, str(ROOT))

import exchange_rates_utils  # noqa: E402,F401  (patch target must be importable)
from scheduler import benchmark_ingest as bi  # noqa: E402
from scheduler import jobs_metrics as jm  # noqa: E402

START = datetime(2026, 1, 1)
END = datetime(2026, 1, 10)
TARGET = date(2026, 12, 11)


# 1. Reconcile reuses the already-validated frame ----------------------------------------


def _bench_client() -> MagicMock:
    client = MagicMock()
    client.get_benchmark_data.return_value = [
        {"date": "2026-01-02", "close": 100.0},
        {"date": "2026-01-05", "close": 150.0},  # 50% off the Yahoo close -> mismatch
        {"date": "2026-01-06", "close": 102.0},
    ]
    return client


def _validated_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Date": pd.to_datetime(["2026-01-02 00:00", "2026-01-05 00:00", "2026-01-06 00:00"]),
            "Open": [1.0, 1.0, 1.0],
            "Close": [100.0, 101.0, 102.0],
        }
    )


def test_reconcile_with_validated_df_skips_download() -> None:
    fake_yf = MagicMock()
    with patch.dict(sys.modules, {"yfinance": fake_yf}), patch.object(
        bi, "log_benchmark_qc_event"
    ) as log_ev:
        bi.reconcile_benchmark_cache_to_yahoo(
            _bench_client(), "SPY", "S&P 500", START, END, validated_df=_validated_df()
        )

    fake_yf.download.assert_not_called()
    assert [ev["date"] for ev in (c.args[0] for c in log_ev.call_args_list)] == ["2026-01-05"]
    ev = log_ev.call_args.args[0]
    assert ev["action"] == "reconcile_mismatch"
    assert ev["yahoo_close"] == 101.0
    assert ev["db_close"] == 150.0


def test_reconcile_without_validated_df_downloads() -> None:
    raw = _validated_df().set_index("Date")
    fake_yf = MagicMock()
    fake_yf.download.return_value = raw
    with patch.dict(sys.modules, {"yfinance": fake_yf}), patch.object(
        bi, "log_benchmark_qc_event"
    ) as log_ev:
        bi.reconcile_benchmark_cache_to_yahoo(_bench_client(), "SPY", "S&P 500", START, END)

    fake_yf.download.assert_called_once()
    assert [c.args[0]["date"] for c in log_ev.call_args_list] == ["2026-01-05"]


def test_reconcile_with_empty_validated_df_falls_back_to_download() -> None:
    fake_yf = MagicMock()
    fake_yf.download.return_value = pd.DataFrame()
    with patch.dict(sys.modules, {"yfinance": fake_yf}), patch.object(
        bi, "log_benchmark_qc_event"
    ) as log_ev:
        bi.reconcile_benchmark_cache_to_yahoo(
            _bench_client(), "SPY", "S&P 500", START, END, validated_df=pd.DataFrame()
        )

    fake_yf.download.assert_called_once()
    log_ev.assert_not_called()


# 2/3. _process_performance_metrics_for_date ---------------------------------------------


def _metrics_client(existing_funds: set[str]) -> MagicMock:
    client = MagicMock()
    table = client.supabase.table.return_value
    in_calls: list[tuple[str, list[str]]] = []

    def in_(column, values):
        in_calls.append((column, list(values)))
        query = MagicMock()
        query.execute.return_value = MagicMock(
            data=[{"fund": f} for f in values if f in existing_funds]
        )
        return query

    table.select.return_value.eq.return_value.in_.side_effect = in_
    client.in_calls = in_calls
    return client


def _run(client, positions, rate=Decimal("1.4"), skip_existing=False):
    with patch("supabase_pagination.fetch_all_rows", return_value=positions), patch(
        "exchange_rates_utils.get_exchange_rate_for_date_from_db", return_value=rate
    ) as fx:
        result = jm._process_performance_metrics_for_date(
            client, TARGET, skip_existing=skip_existing
        )
    return result, fx


def _usd(fund: str, value: float) -> dict:
    return {
        "fund": fund,
        "currency": "USD",
        "total_value": value,
        "cost_basis": value / 2,
        "pnl": value / 2,
        "total_value_base": None,
    }


def _upserted(client) -> dict[str, dict]:
    upsert = client.supabase.table.return_value.upsert
    assert upsert.call_count == 1
    return {row["fund"]: row for row in upsert.call_args.args[0]}


def test_usd_rate_looked_up_once_for_many_positions() -> None:
    client = _metrics_client(set())
    positions = [_usd("A", 100.0), _usd("A", 200.0), _usd("B", 50.0)]
    (inserted, skipped, funds), fx = _run(client, positions)

    assert fx.call_count == 1
    assert (inserted, skipped, sorted(funds)) == (2, 0, ["A", "B"])
    rows = _upserted(client)
    # Decimal math unchanged: (100 + 200) * 1.4 and 50 * 1.4
    assert rows["A"]["total_value"] == float(Decimal("300.0") * Decimal("1.4"))
    assert rows["B"]["total_value"] == float(Decimal("50.0") * Decimal("1.4"))


def test_missing_rate_looked_up_once_and_not_applied() -> None:
    client = _metrics_client(set())
    (inserted, _, _), fx = _run(client, [_usd("A", 100.0), _usd("A", 200.0)], rate=None)

    assert fx.call_count == 1
    assert _upserted(client)["A"]["total_value"] == 300.0


def test_no_rate_lookup_when_base_values_present() -> None:
    client = _metrics_client(set())
    positions = [
        {
            "fund": "A",
            "currency": "USD",
            "total_value": 100.0,
            "cost_basis": 50.0,
            "pnl": 50.0,
            "total_value_base": 140.0,
            "cost_basis_base": 70.0,
            "pnl_base": 70.0,
        },
        {"fund": "A", "currency": "CAD", "total_value": 10.0, "cost_basis": 5.0, "pnl": 5.0},
    ]
    _, fx = _run(client, positions)

    fx.assert_not_called()
    assert _upserted(client)["A"]["total_value"] == 150.0


def test_skip_existing_uses_one_batched_query() -> None:
    client = _metrics_client({"A", "C"})
    positions = [_usd("A", 1.0), _usd("B", 2.0), _usd("C", 3.0), _usd("D", 4.0)]
    (inserted, skipped, funds), _ = _run(client, positions, skip_existing=True)

    assert len(client.in_calls) == 1
    column, values = client.in_calls[0]
    assert column == "fund"
    assert sorted(values) == ["A", "B", "C", "D"]
    table = client.supabase.table.return_value
    table.select.assert_called_once_with("fund")
    table.select.return_value.eq.assert_called_once_with("date", str(TARGET))
    assert (inserted, skipped) == (2, 2)
    assert sorted(_upserted(client)) == ["B", "D"]
    assert sorted(funds) == ["A", "B", "C", "D"]


def test_skip_existing_false_makes_no_existence_query() -> None:
    client = _metrics_client({"A"})
    (inserted, skipped, _), _ = _run(client, [_usd("A", 1.0)])

    assert client.in_calls == []
    client.supabase.table.return_value.select.assert_not_called()
    assert (inserted, skipped) == (1, 0)
