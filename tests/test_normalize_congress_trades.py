"""Tests for normalize_congress_trades.py pure functions and committee lookup by ID."""

from __future__ import annotations

import types

from web_dashboard.scripts.normalize_congress_trades import (
    classify_row,
    is_garbage_ticker,
    plan_normalizations,
)


def _row(
    row_id: int,
    *,
    politician_id: int = 10,
    ticker: str = "AAPL",
    transaction_date: str = "2026-01-27",
    amount: str = "$1,001 - $15,000",
    trade_type: str = "Sale",
    owner: str = "Self",
    quality_status: str = "ok",
) -> dict:
    return {
        "id": row_id,
        "politician_id": politician_id,
        "ticker": ticker,
        "transaction_date": transaction_date,
        "amount": amount,
        "type": trade_type,
        "owner": owner,
        "quality_status": quality_status,
    }


def test_is_garbage_ticker_flags_digits_dollar_and_empty() -> None:
    assert is_garbage_ticker("8376923Z")[0] is True
    assert is_garbage_ticker("$BTCUSD")[0] is True
    assert is_garbage_ticker("   ")[0] is True
    assert is_garbage_ticker("AAPL") == (False, None)
    assert is_garbage_ticker("BRK/B") == (False, None)
    assert is_garbage_ticker("BRK.B") == (False, None)


def test_classify_row_detects_ticker_amount_and_garbage() -> None:
    changes, types_ = classify_row(_row(1, ticker="BRK/B", amount="$1,001-$15,000"))
    assert changes == {"ticker": "BRK.B", "amount": "$1,001 - $15,000"}
    assert types_ == ["ticker", "amount"]

    changes, types_ = classify_row(_row(2, ticker="$BTCUSD"))
    assert changes["quality_status"] == "garbage"
    assert types_ == ["garbage"]

    # Already-quarantined rows are not re-flagged.
    changes, types_ = classify_row(_row(3, ticker="$BTCUSD", quality_status="garbage"))
    assert changes == {}
    assert types_ == []

    # Clean row produces no changes.
    changes, types_ = classify_row(_row(4))
    assert changes == {}
    assert types_ == []


def test_plan_normalizations_detects_and_skips_collisions() -> None:
    rows = [
        # Real-world collision pattern: Tina Smith BRK.B vs BRK/B on same trade
        _row(172891, politician_id=55, ticker="BRK.B"),
        _row(173737, politician_id=55, ticker="BRK/B"),
        # Amount collision after spacing normalization
        _row(200, politician_id=12, ticker="MSFT", amount="$1,001 - $15,000"),
        _row(201, politician_id=12, ticker="MSFT", amount="$1,001-$15,000"),
        # Safe updates
        _row(300, politician_id=77, ticker="BF-B", amount="$15,001-$50,000"),
        _row(301, politician_id=77, ticker="8376923Z"),
    ]
    plan = plan_normalizations(rows)

    assert plan["counts"]["collision_groups"] == 2
    assert plan["collision_ids"] == {172891, 173737, 200, 201}
    assert plan["counts"]["collision_rows_skipped"] == 4
    assert [u["id"] for u in plan["updates"]] == [300, 301]
    assert plan["counts"]["ticker"] == 1
    assert plan["counts"]["amount"] == 1
    assert plan["counts"]["garbage"] == 1


def test_committee_lookup_uses_politician_id_and_exact_name_fallback(monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "test-model")
    from web_dashboard.scripts import analyze_congress_trades_batch as mod

    mod._politician_cache.clear()
    calls: list[tuple[str, str, object]] = []

    class _FakeQuery:
        def __init__(self, table_name: str) -> None:
            self.table_name = table_name

        def select(self, *_a):
            return self

        def eq(self, col: str, val: object):
            calls.append((self.table_name, f"eq:{col}", val))
            return self

        def ilike(self, col: str, val: object):
            calls.append((self.table_name, f"ilike:{col}", val))
            return self

        def limit(self, *_a):
            return self

        def execute(self):
            if self.table_name == "securities":
                return types.SimpleNamespace(data=[])
            if self.table_name == "politicians":
                return types.SimpleNamespace(data=[{"id": 999, "name": "John Smith"}])
            if self.table_name == "committee_assignments":
                return types.SimpleNamespace(
                    data=[
                        {
                            "committee_id": 1,
                            "rank": 1,
                            "title": "Member",
                            "committees": {
                                "name": "Senate Banking",
                                "target_sectors": ["Financials"],
                            },
                        }
                    ]
                )
            return types.SimpleNamespace(data=[])

    fake_client = types.SimpleNamespace(
        supabase=types.SimpleNamespace(table=lambda name: _FakeQuery(name))
    )

    # 1. With politician_id: must NOT query politicians table at all.
    ctx = mod.get_trade_context(
        fake_client,
        {"ticker": "AAPL", "politician": "Smith", "politician_id": 42},
        use_cache=False,
    )
    assert "Senate Banking" in ctx["committees"]
    assert not any(tbl == "politicians" for tbl, _, _ in calls)
    assert ("committee_assignments", "eq:politician_id", 42) in calls

    # 2. Without politician_id: exact case-insensitive match (no % wildcards).
    calls.clear()
    ctx2 = mod.get_trade_context(
        fake_client,
        {"ticker": "AAPL", "politician": "John Smith"},
        use_cache=False,
    )
    assert "Senate Banking" in ctx2["committees"]
    assert ("politicians", "ilike:name", "John Smith") in calls
    assert not any(
        tbl == "politicians" and isinstance(val, str) and "%" in val
        for tbl, _, val in calls
    )
