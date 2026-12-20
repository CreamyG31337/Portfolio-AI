"""Honesty-report diagnostics on synthetic judge.py result folders."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research" / "backtest"))

import honesty_report as hr  # noqa: E402


TRADE_COLS = [
    "id",
    "market",
    "side",
    "units",
    "entry_time_utc",
    "entry_price",
    "exit_time_utc",
    "exit_price",
    "reason",
    "stop",
    "price_result_usd",
    "commission_usd",
    "financing_usd",
    "net_result_usd",
    "cut_by_leverage_cap",
    "tag",
]


def _trade(
    trade_id: int,
    entry: str,
    exit_: str,
    net: float,
    tag: str = "test",
) -> dict:
    return {
        "id": trade_id,
        "market": "AAA",
        "side": "long",
        "units": 1.0,
        "entry_time_utc": entry,
        "entry_price": 10.0,
        "exit_time_utc": exit_,
        "exit_price": 10.0 + net,
        "reason": "strategy",
        "stop": 9.0,
        "price_result_usd": net,
        "commission_usd": 0.0,
        "financing_usd": 0.0,
        "net_result_usd": net,
        "cut_by_leverage_cap": 0,
        "tag": tag,
    }


def _write_trades(folder: Path, rows: list[dict]) -> None:
    pd.DataFrame(rows, columns=TRADE_COLS).to_csv(folder / "trades.csv", index=False)


def _write_equity(folder: Path, rows: list[tuple[str, float]]) -> None:
    pd.DataFrame(rows, columns=["time_utc", "account_value"]).to_csv(
        folder / "equity_daily.csv", index=False
    )


def test_concentration_reports_top5_and_top5pct() -> None:
    nets = pd.Series([1.0] * 190 + [50.0] * 10)
    conc = hr.concentration(nets)
    assert conc["top5"]["dropped"] == 5
    assert conc["top5pct"]["dropped"] == 10


def test_concentration_flips_when_best_trades_carry_profit() -> None:
    nets = pd.Series([100.0, 80.0, 70.0, 60.0, 50.0, -10.0, -10.0, -10.0])
    conc = hr.concentration(nets)
    assert conc["total_usd"] > 0
    assert conc["top5"]["carried"] is True
    assert conc["top5"]["remaining_usd"] < 0


def test_trade_percents_use_entry_date_equity(tmp_path: Path) -> None:
    trades = pd.DataFrame(
        [
            _trade(1, "2011-01-03 22:00", "2011-01-10 22:00", -100.0),
            _trade(2, "2024-01-03 22:00", "2024-01-10 22:00", -200.0),
        ]
    )
    equity = pd.DataFrame(
        {
            "time": pd.to_datetime(["2011-01-03 22:00", "2024-01-03 22:00"]),
            "account_value": [10000.0, 20000.0],
        }
    )
    pct = hr.trade_percents(trades, equity)
    assert pct is not None
    assert abs(float(pct.iloc[0]) - (-0.01)) < 1e-12
    assert abs(float(pct.iloc[1]) - (-0.01)) < 1e-12
    dollar_on_flat = -200.0 / 10000.0
    assert abs(float(pct.iloc[1]) - dollar_on_flat) > 0.005


def test_shuffle_is_deterministic_with_fixed_seed() -> None:
    percents = pd.Series([0.02, -0.01, 0.03, -0.015, 0.01, -0.02]).to_numpy()
    a = hr.shuffle_drawdowns(percents, n_shuffles=50, seed=7)
    b = hr.shuffle_drawdowns(percents, n_shuffles=50, seed=7)
    c = hr.shuffle_drawdowns(percents, n_shuffles=50, seed=8)
    assert a == b
    assert a["median_max_drawdown"] != c["median_max_drawdown"] or a["p95_max_drawdown"] != c[
        "p95_max_drawdown"
    ]


def test_missing_equity_makes_shuffle_na(tmp_path: Path) -> None:
    _write_trades(
        tmp_path,
        [_trade(1, "2016-01-05 22:00", "2016-01-10 22:00", 10.0)],
    )
    report = hr.build_report(str(tmp_path), n_shuffles=10)
    assert report["shuffle"] == "n/a"
    assert report["sample"]["trades"] == 1


def test_losing_streak_recovery_counts_later_trades() -> None:
    trades = pd.DataFrame(
        [
            _trade(1, "2016-01-01 22:00", "2016-01-02 22:00", 50.0),
            _trade(2, "2016-01-03 22:00", "2016-01-04 22:00", -10.0),
            _trade(3, "2016-01-05 22:00", "2016-01-06 22:00", -10.0),
            _trade(4, "2016-01-07 22:00", "2016-01-08 22:00", -10.0),
            _trade(5, "2016-01-09 22:00", "2016-01-10 22:00", 20.0),
            _trade(6, "2016-01-11 22:00", "2016-01-12 22:00", 20.0),
        ]
    )
    percents = pd.Series([0.05, -0.01, -0.01, -0.01, 0.02, 0.02], index=trades.index)
    streak = hr.losing_streak(trades, percents)
    assert streak["length"] == 3
    assert streak["recovered"] is True
    assert streak["recovery_trades"] == 2


def test_missing_trades_csv_is_na(tmp_path: Path) -> None:
    report = hr.build_report(str(tmp_path))
    assert report["sample"] == "n/a"
    assert report["concentration"] == "n/a"
    assert report["shuffle"] == "n/a"


def test_park_trades_are_excluded(tmp_path: Path) -> None:
    _write_trades(
        tmp_path,
        [
            _trade(1, "2016-01-05 22:00", "2016-01-10 22:00", 10.0, tag="turtle"),
            _trade(2, "2016-01-06 22:00", "2016-01-11 22:00", 999.0, tag="park"),
        ],
    )
    loaded = hr.load_closed_trades(str(tmp_path))
    assert loaded is not None
    assert len(loaded) == 1
    assert float(loaded.iloc[0]["net_result_usd"]) == 10.0


def test_open_trades_are_excluded(tmp_path: Path) -> None:
    open_row = _trade(2, "2016-01-06 22:00", "2016-01-11 22:00", 5.0)
    open_row["exit_time_utc"] = ""
    open_row["reason"] = "open at the end"
    _write_trades(
        tmp_path,
        [_trade(1, "2016-01-05 22:00", "2016-01-10 22:00", 10.0), open_row],
    )
    loaded = hr.load_closed_trades(str(tmp_path))
    assert loaded is not None
    assert len(loaded) == 1


def test_build_report_writes_expected_keys(tmp_path: Path) -> None:
    _write_trades(
        tmp_path,
        [
            _trade(1, "2016-01-05 22:00", "2016-01-10 22:00", 100.0),
            _trade(2, "2016-01-11 22:00", "2016-01-12 22:00", -40.0),
        ],
    )
    _write_equity(
        tmp_path,
        [("2016-01-05 22:00", 10000.0), ("2016-01-11 22:00", 10100.0)],
    )
    (tmp_path / "summary.json").write_text(
        json.dumps(
            {
                "overall": {"end_value": 10060.0, "total_return": 0.006},
                "by_year": [
                    {
                        "year": 2016,
                        "end_value": 10060.0,
                        "cagr": 0.006,
                        "max_drawdown": 0.01,
                        "trades": 2,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    report = hr.build_report(str(tmp_path), n_shuffles=20, seed=7)
    assert report["sample"]["flag"] == "first look"
    assert report["profit_factor"] == 100.0 / 40.0
    assert report["shuffle"]["n_shuffles"] == 20
    assert report["concentration"]["top5"]["dropped"] == 2
