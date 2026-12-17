"""Unit tests for ETF watchtower flow-adjusted diff and article logging."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pandas as pd
import pytest

from web_dashboard.scheduler.jobs_etf_watchtower import (
    ACTIVE_ETFS,
    MIN_RESIDUAL_SHARES,
    calculate_diff,
    log_significant_changes,
)


def _df(rows: dict[str, float]) -> pd.DataFrame:
    return pd.DataFrame(
        [{"ticker": ticker, "shares": shares} for ticker, shares in rows.items()]
    )


def test_active_etfs_membership() -> None:
    """Only ARK's 6 actively managed ETFs are in ACTIVE_ETFS (IZRL and PRNT are index funds)."""
    assert ACTIVE_ETFS == {"ARKK", "ARKQ", "ARKW", "ARKG", "ARKF", "ARKX"}
    assert "IZRL" not in ACTIVE_ETFS
    assert "PRNT" not in ACTIVE_ETFS
    assert "IWM" not in ACTIVE_ETFS


def test_pure_flow_day_gives_no_changes() -> None:
    """Every holding scaling by 1.01 (1% inflow) produces zero significant changes."""
    yesterday = _df(
        {
            "AAPL": 100_000,
            "MSFT": 200_000,
            "NVDA": 150_000,
            "AMZN": 80_000,
            "META": 50_000,
            "GOOG": 120_000,
        }
    )
    today = _df({k: v * 1.01 for k, v in zip(yesterday["ticker"], yesterday["shares"])})

    changes = calculate_diff(today, yesterday, "ARKK")

    assert changes == []


def test_active_fund_flow_day_plus_one_real_buy() -> None:
    """Active fund: one holding +10% on top of a +1% flow is flagged as BUY with ~10% residual."""
    base = {
        "AAPL": 100_000,
        "MSFT": 200_000,
        "NVDA": 150_000,
        "AMZN": 80_000,
        "META": 50_000,
        "GOOG": 120_000,
    }
    yesterday = _df(base)
    today_map = {k: v * 1.01 for k, v in base.items()}
    today_map["NVDA"] = base["NVDA"] * 1.01 * 1.10
    today = _df(today_map)

    changes = calculate_diff(today, yesterday, "ARKK")

    assert len(changes) == 1
    row = changes[0]
    assert row["ticker"] == "NVDA"
    assert row["action"] == "BUY"
    assert row["flow_pct"] == pytest.approx(1.0, abs=1e-6)
    assert row["residual_pct"] == pytest.approx(10.0, abs=1e-6)
    assert row["residual_shares"] == pytest.approx(base["NVDA"] * 1.01 * 0.10, abs=1e-6)
    assert row["share_diff"] == pytest.approx(today_map["NVDA"] - base["NVDA"], abs=1e-6)
    assert row["percent_change"] == pytest.approx(11.1, abs=1e-6)


def test_active_fund_flow_day_plus_removed_and_added_holdings() -> None:
    """Flow plus one removed and one newly added holding returns exactly those two."""
    base = {
        "AAPL": 100_000,
        "MSFT": 200_000,
        "NVDA": 150_000,
        "AMZN": 80_000,
        "META": 50_000,
        "OLDX": 40_000,
    }
    yesterday = _df(base)
    today_map = {k: v * 1.02 for k, v in base.items() if k != "OLDX"}
    today_map["NEWX"] = 25_000.0
    today = _df(today_map)

    changes = calculate_diff(today, yesterday, "ARKK")

    by_ticker = {c["ticker"]: c for c in changes}
    assert set(by_ticker.keys()) == {"OLDX", "NEWX"}
    assert by_ticker["NEWX"]["action"] == "BUY"
    assert by_ticker["NEWX"]["residual_shares"] == pytest.approx(25_000.0)
    assert by_ticker["NEWX"]["residual_pct"] == pytest.approx(100.0)
    assert by_ticker["OLDX"]["action"] == "SELL"
    assert by_ticker["OLDX"]["residual_shares"] == pytest.approx(-40_000.0 * 1.02)
    assert by_ticker["OLDX"]["residual_pct"] == pytest.approx(-100.0)


def test_small_fund_fewer_than_five_overlap_uses_flow_one() -> None:
    """Fewer than 5 overlapping holdings defaults flow_ratio to 1.0 (flow_pct == 0.0)."""
    yesterday = _df(
        {
            "AAPL": 1000,
            "MSFT": 1000,
            "NVDA": 1000,
            "AMZN": 1000,
        }
    )
    today = _df(
        {
            "AAPL": 1020,
            "MSFT": 1020,
            "NVDA": 1020,
            "AMZN": 1020,
        }
    )

    changes = calculate_diff(today, yesterday, "ARKK")

    assert len(changes) == 4
    for row in changes:
        assert row["flow_pct"] == pytest.approx(0.0)
        assert row["residual_pct"] == pytest.approx(2.0)
        assert row["action"] == "BUY"


def test_tiny_position_rounding_guard() -> None:
    """Residuals smaller than MIN_RESIDUAL_SHARES are ignored even if residual_pct >= 0.5%."""
    base = {
        "AAPL": 10_000,
        "MSFT": 10_000,
        "NVDA": 10_000,
        "AMZN": 10_000,
        "META": 10_000,
        "TINY": 10,
    }
    yesterday = _df(base)
    today_map = dict(base)
    today_map["TINY"] = 10 + (MIN_RESIDUAL_SHARES - 1)  # +10% but only 1 share
    today = _df(today_map)

    changes = calculate_diff(today, yesterday, "ARKK")

    assert changes == []


def test_index_fund_reports_only_adds_and_removes() -> None:
    """Index fund (IWM): flow + 10% residual + 1 add + 1 remove returns only add and remove."""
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
    today_map["NVDA"] = base["NVDA"] * 1.01 * 1.10  # +10% residual, should be ignored for IWM
    today_map["NEWX"] = 25_000.0
    today = _df(today_map)

    changes = calculate_diff(today, yesterday, "IWM")

    by_ticker = {c["ticker"]: c for c in changes}
    assert set(by_ticker.keys()) == {"NEWX", "OLDX"}
    assert by_ticker["NEWX"]["action"] == "BUY"
    assert by_ticker["NEWX"]["flow_pct"] == pytest.approx(1.0, abs=1e-6)
    assert by_ticker["NEWX"]["residual_shares"] == pytest.approx(25_000.0)
    assert by_ticker["NEWX"]["residual_pct"] == pytest.approx(100.0)
    assert by_ticker["OLDX"]["action"] == "SELL"
    assert by_ticker["OLDX"]["flow_pct"] == pytest.approx(1.0, abs=1e-6)
    assert by_ticker["OLDX"]["residual_shares"] == pytest.approx(-40_000.0 * 1.01)
    assert by_ticker["OLDX"]["residual_pct"] == pytest.approx(-100.0)


def test_index_fund_pure_residual_day_gives_empty() -> None:
    """Index fund (IWM) with residual share drift but no adds/removes returns []."""
    base = {
        "AAPL": 100_000,
        "MSFT": 200_000,
        "NVDA": 150_000,
        "AMZN": 80_000,
        "META": 50_000,
        "GOOG": 120_000,
    }
    yesterday = _df(base)
    today_map = {k: v * 1.01 for k, v in base.items()}
    today_map["NVDA"] = base["NVDA"] * 1.15
    today_map["META"] = base["META"] * 0.85
    today = _df(today_map)

    changes = calculate_diff(today, yesterday, "IWM")

    assert changes == []


def test_log_significant_changes_active_fund_urls_and_formatting() -> None:
    """Active fund article URLs differ across dates, match on same date, and show residual %."""
    changes = [
        {
            "ticker": "NVDA",
            "action": "BUY",
            "share_diff": 12_000.0,
            "percent_change": 11.1,
            "flow_pct": 1.0,
            "residual_shares": 10_000.0,
            "residual_pct": 10.0,
        },
        {
            "ticker": "AAPL",
            "action": "BUY",
            "share_diff": 50_000.0,
            "percent_change": 1.5,
            "flow_pct": 1.0,
            "residual_shares": 2_000.0,
            "residual_pct": 0.5,
        },
        {
            "ticker": "META",
            "action": "SELL",
            "share_diff": -3_000.0,
            "percent_change": -6.0,
            "flow_pct": 1.0,
            "residual_shares": -3_500.0,
            "residual_pct": -6.9,
        },
    ]

    d1 = datetime(2026, 12, 15, 5, 0, tzinfo=timezone.utc)
    d2 = datetime(2026, 12, 16, 5, 0, tzinfo=timezone.utc)
    base_url = "https://assets.ark-funds.com/fund-documents/funds-etf-csv/ARK_INNOVATION_ETF_ARKK_HOLDINGS.csv"

    repo = MagicMock()
    log_significant_changes(repo, changes, "ARKK", source_url=base_url, snapshot_date=d1)
    log_significant_changes(repo, changes, "ARKK", source_url=base_url, snapshot_date=d1)
    log_significant_changes(repo, changes, "ARKK", source_url=base_url, snapshot_date=d2)

    assert repo.save_article.call_count == 3
    kw_d1_a = repo.save_article.call_args_list[0].kwargs
    kw_d1_b = repo.save_article.call_args_list[1].kwargs
    kw_d2 = repo.save_article.call_args_list[2].kwargs

    assert kw_d1_a["url"] == f"{base_url}#ARKK-2026-12-15"
    assert kw_d1_b["url"] == kw_d1_a["url"]
    assert kw_d2["url"] == f"{base_url}#ARKK-2026-12-16"
    assert kw_d1_a["url"] != kw_d2["url"]

    assert kw_d1_a["published_at"] == d1
    assert kw_d2["published_at"] == d2
    assert kw_d1_a["title"] == "ARKK Holdings Update 2026-12-15"
    assert kw_d2["title"] == "ARKK Holdings Update 2026-12-16"
    assert kw_d1_a["source"] == "ETF Watchtower"
    assert kw_d1_a["article_type"] == "ETF Change"

    content = kw_d1_a["content"]
    assert "Fund flow today: +1.00% shares across holdings" in content
    assert "**Top Buys (2 total)**:" in content
    assert "**Top Sells (1 total)**:" in content
    # Top Buys sorted by |residual_shares|: NVDA (10,000) must appear before AAPL (2,000)
    assert content.index("NVDA") < content.index("AAPL")
    assert "+10.0% residual" in content
    assert "-6.9% residual" in content


def test_log_significant_changes_index_fund_labels_and_no_residual_pct() -> None:
    """Index fund articles label sections Added/Removed to/from fund and omit residual %."""
    changes = [
        {
            "ticker": "NEWX",
            "action": "BUY",
            "share_diff": 25_000.0,
            "percent_change": 100.0,
            "flow_pct": 1.0,
            "residual_shares": 25_000.0,
            "residual_pct": 100.0,
        },
        {
            "ticker": "OLDX",
            "action": "SELL",
            "share_diff": -40_000.0,
            "percent_change": -100.0,
            "flow_pct": 1.0,
            "residual_shares": -40_400.0,
            "residual_pct": -100.0,
        },
    ]
    d = datetime(2026, 12, 16, 5, 0, tzinfo=timezone.utc)
    base_url = "https://www.ishares.com/us/products/239710/ishares-russell-2000-etf/latest-holdings.csv"

    repo = MagicMock()
    log_significant_changes(repo, changes, "IWM", source_url=base_url, snapshot_date=d)

    kw = repo.save_article.call_args.kwargs
    assert kw["url"] == f"{base_url}#IWM-2026-12-16"
    assert kw["title"] == "IWM Holdings Update 2026-12-16"
    assert kw["published_at"] == d

    content = kw["content"]
    assert "Fund flow today: +1.00% shares across holdings" in content
    assert "**Added to fund (1 total)**:" in content
    assert "**Removed from fund (1 total)**:" in content
    assert "Top Buys" not in content
    assert "Top Sells" not in content
    assert "- NEWX: +25,000 shares" in content
    assert "- OLDX: -40,000 shares" in content
    assert "residual" not in content
    assert "100.0%" not in content


def test_log_significant_changes_fallback_url() -> None:
    """When source_url is None, falls back to Google search URL with ETF-date fragment."""
    repo = MagicMock()
    d = datetime(2026, 12, 16, 5, 0, tzinfo=timezone.utc)
    changes = [
        {
            "ticker": "NVDA",
            "action": "BUY",
            "share_diff": 500.0,
            "percent_change": 5.0,
            "flow_pct": 0.0,
            "residual_shares": 500.0,
            "residual_pct": 5.0,
        }
    ]

    log_significant_changes(repo, changes, "ARKK", source_url=None, snapshot_date=d)

    kw = repo.save_article.call_args.kwargs
    assert kw["url"] == "https://www.google.com/search?q=ARKK+etf+holdings#ARKK-2026-12-16"
    assert kw["published_at"] == d
    assert kw["title"] == "ARKK Holdings Update 2026-12-16"
