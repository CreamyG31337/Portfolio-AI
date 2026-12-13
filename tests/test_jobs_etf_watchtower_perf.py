"""Performance-path tests for the ETF Watchtower job.

All DB clients and HTTP downloads are mocked; nothing touches production.
"""

from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

from web_dashboard.scheduler import jobs_etf_watchtower as wt

MODULE = "web_dashboard.scheduler.jobs_etf_watchtower"


# --- save_holdings_snapshot -------------------------------------------------

def _mock_pc():
    pc = MagicMock()
    conn = MagicMock()
    pc.get_connection.return_value.__enter__.return_value = conn
    return pc, conn


def test_save_holdings_snapshot_uses_execute_values_not_executemany():
    pc, conn = _mock_pc()
    holdings = pd.DataFrame({
        "ticker": ["AAPL", "MSFT", "NVDA"],
        "name": ["Apple", "Microsoft", "Nvidia"],
        "shares": [100, 200, 0],
        "weight_percent": [5.0, 4.0, 3.0],
    })

    with patch("psycopg2.extras.execute_values") as ev:
        wt.save_holdings_snapshot(pc, "SPY", holdings, datetime(2026, 12, 12, tzinfo=UTC))

    ev.assert_called_once()
    cursor, sql, records = ev.call_args.args
    assert cursor is conn.cursor.return_value
    assert ev.call_args.kwargs["page_size"] == 500
    assert "VALUES %s" in sql
    assert "ON CONFLICT (date, etf_ticker, holding_ticker) DO UPDATE SET" in sql
    assert "holding_name = EXCLUDED.holding_name" in sql
    assert "shares_held = EXCLUDED.shares_held" in sql
    assert "weight_percent = EXCLUDED.weight_percent" in sql
    conn.cursor.return_value.executemany.assert_not_called()
    conn.commit.assert_called_once()

    by_ticker = {r[2]: r for r in records}
    assert by_ticker["AAPL"] == ("2026-12-12", "SPY", "AAPL", "Apple", 100.0, 5.0)
    # zero shares are stored as NULL, as before
    assert by_ticker["NVDA"][4] is None


def test_save_holdings_snapshot_never_sends_duplicate_conflict_keys():
    pc, _ = _mock_pc()
    # " AAPL" and "AAPL" collapse to one key after stripping/aggregation
    holdings = pd.DataFrame({
        "ticker": ["AAPL", " AAPL", "MSFT", "AAPL"],
        "name": ["Apple", "Apple B", "Microsoft", "Apple C"],
        "shares": [100, 50, 200, 25],
        "weight_percent": [1.0, 0.5, 4.0, 0.25],
    })

    with patch("psycopg2.extras.execute_values") as ev:
        wt.save_holdings_snapshot(pc, "SPY", holdings, datetime(2026, 12, 12))

    records = ev.call_args.args[2]
    keys = [(r[0], r[1], r[2]) for r in records]
    assert len(keys) == len(set(keys)) == 2
    aapl = next(r for r in records if r[2] == "AAPL")
    assert aapl[4] == 175.0  # duplicates aggregated, not dropped


def test_save_holdings_snapshot_dedup_keeps_last_record(monkeypatch):
    """Even if aggregation ever let a duplicate key through, the last one wins."""
    pc, _ = _mock_pc()
    holdings = pd.DataFrame({
        "ticker": ["AAPL", "AAPL"], "name": ["x", "y"],
        "shares": [1, 2], "weight_percent": [1.0, 2.0],
    })
    # Bypass aggregation so duplicates reach the record list
    def fake_groupby(self, *a, **k):
        g = MagicMock()
        g.agg.return_value = self[["ticker", "name", "shares", "weight_percent"]].reset_index(drop=True)
        return g

    monkeypatch.setattr(pd.DataFrame, "groupby", fake_groupby)
    with patch("psycopg2.extras.execute_values") as ev:
        wt.save_holdings_snapshot(pc, "SPY", holdings, datetime(2026, 12, 12))
    monkeypatch.undo()

    records = ev.call_args.args[2]
    assert len(records) == 1
    assert records[0][3] == "y" and records[0][4] == 2.0


# --- fetch_vaneck_holdings ---------------------------------------------------

def _vaneck_raw_frame():
    """A VanEck-shaped sheet as read with header=None (object dtype)."""
    rows = [
        ["Daily Holdings (%) 12/12/2026", None, None, None, None, None],
        [None, None, None, None, None, None],
        ["Number", "Ticker ", "Holding Name", "Shares", "Market Value", "% of Net Assets"],
        [1, "NVDA US", "NVIDIA Corp", "1,234,567", 1000.0, "12.34%"],
        [2, "TSM US", "Taiwan Semi", 500000, 900.0, 9.5],
        [None, None, None, None, None, None],
        [3, "AMD US", "Advanced Micro", 250000.0, 800.0, "5.1"],
        [None, "Other/Cash", None, None, None, None],
    ]
    return pd.DataFrame(rows, dtype=object)


def _mock_response(content=b"PK\x03\x04fake"):
    resp = MagicMock()
    resp.content = content
    resp.headers = {"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    resp.raise_for_status.return_value = None
    return resp


def test_fetch_vaneck_reads_excel_only_once():
    with patch(f"{MODULE}.requests.get", return_value=_mock_response()), \
         patch(f"{MODULE}.save_raw_etf_file"), \
         patch(f"{MODULE}.pd.read_excel", return_value=_vaneck_raw_frame()) as read_excel:
        df = wt.fetch_vaneck_holdings("SMH", "https://example.invalid/holdings")

    assert read_excel.call_count == 1
    assert read_excel.call_args.kwargs.get("header") is None
    assert df is not None
    for col in ("ticker", "name", "shares", "weight_percent"):
        assert col in df.columns
    assert "Number" in df.columns  # untouched headers survive (stripped)

    rows = df.set_index("ticker")
    assert {"NVDA", "TSM", "AMD"} <= set(rows.index)
    assert rows.loc["NVDA", "shares"] == 1234567
    assert rows.loc["NVDA", "weight_percent"] == pytest.approx(12.34)
    assert rows.loc["TSM", "shares"] == 500000
    assert rows.loc["TSM", "weight_percent"] == pytest.approx(9.5)
    assert rows.loc["AMD", "shares"] == 250000
    assert rows.loc["AMD", "weight_percent"] == pytest.approx(5.1)
    assert df["shares"].dtype.kind == "f" or df["shares"].dtype.kind == "i"


def test_fetch_vaneck_matches_old_two_pass_parse_on_real_xlsx():
    """Same output as the old read-twice implementation, on a real XLSX file."""
    pytest.importorskip("openpyxl")
    buf = BytesIO()
    _vaneck_raw_frame().to_excel(buf, header=False, index=False)
    content = buf.getvalue()

    with patch(f"{MODULE}.requests.get", return_value=_mock_response(content)), \
         patch(f"{MODULE}.save_raw_etf_file"):
        new = wt.fetch_vaneck_holdings("SMH", "https://example.invalid/holdings")

    # Old behaviour: second full parse with header=<row>
    old = pd.read_excel(BytesIO(content), header=2)
    old.columns = old.columns.astype(str).str.strip()
    old = old.rename(columns={"Ticker": "ticker", "Holding Name": "name",
                              "% of Net Assets": "weight_percent", "Shares": "shares"})
    old = old[old["ticker"].notna()]
    old["ticker"] = [wt.normalize_holding_ticker(x) for x in old["ticker"].tolist()]
    old = old[np.array([wt.is_stock_ticker(x) for x in old["ticker"].tolist()], dtype=bool)]
    old["shares"] = pd.to_numeric(old["shares"].astype(str).str.replace(",", "").str.replace("$", ""),
                                  errors="coerce").fillna(0)
    old["weight_percent"] = pd.to_numeric(old["weight_percent"].astype(str).str.replace("%", "").str.strip(),
                                          errors="coerce").fillna(0)

    cols = ["ticker", "name", "shares", "weight_percent"]
    pd.testing.assert_frame_equal(
        new[cols].reset_index(drop=True).astype({"shares": float, "weight_percent": float}),
        old[cols].reset_index(drop=True).astype({"shares": float, "weight_percent": float}),
        check_dtype=False,
    )


# --- upsert_securities_metadata / cross-ETF merge ---------------------------

def test_upsert_securities_metadata_chunks_at_500():
    db = MagicMock()
    table = db.supabase.table.return_value
    df = pd.DataFrame({"ticker": [f"T{i}" for i in range(1200)], "name": ["n"] * 1200})

    wt.upsert_securities_metadata(db, df, "iShares")

    sizes = [len(c.args[0]) for c in table.upsert.call_args_list]
    assert sizes == [500, 500, 200]
    assert table.upsert.return_value.execute.call_count == 3
    all_tickers = [r["ticker"] for c in table.upsert.call_args_list for r in c.args[0]]
    assert len(all_tickers) == len(set(all_tickers)) == 1200


def test_merge_securities_metadata_dedupes_and_fills_nulls_across_etfs():
    a = pd.DataFrame({"ticker": ["AAPL", "NVDA"], "name": [None, "Nvidia"],
                      "shares": [1, 2], "sector": ["Tech", None]})
    b = pd.DataFrame({"ticker": ["AAPL", "MSFT"], "name": ["Apple", "Microsoft"],
                      "sector": [None, "Tech"]})
    b2 = pd.DataFrame({"ticker": ["NVDA"], "name": ["NVIDIA Corp"], "sector": ["Semis"]})

    merged = wt.merge_securities_metadata([a, None, pd.DataFrame(), b, b2]).set_index("ticker")

    assert sorted(merged.index) == ["AAPL", "MSFT", "NVDA"]
    assert merged.loc["AAPL", "name"] == "Apple"       # filled from a later ETF
    assert merged.loc["AAPL", "sector"] == "Tech"      # kept from an earlier ETF
    assert merged.loc["NVDA", "name"] == "Nvidia"      # first non-null wins
    assert merged.loc["NVDA", "sector"] == "Semis"
    assert "shares" not in merged.columns


def test_job_upserts_securities_once_for_all_etfs():
    configs = {
        "AAA": {"provider": "iShares", "url": "u1"},
        "BBB": {"provider": "ARK", "url": "u2"},
    }
    h1 = pd.DataFrame({"ticker": ["AAPL", "NVDA"], "name": ["Apple", "Nvidia"],
                       "shares": [1.0, 2.0], "weight_percent": [1.0, 1.0]})
    h2 = pd.DataFrame({"ticker": ["AAPL", "MSFT"], "name": ["Apple", "Microsoft"],
                       "shares": [3.0, 4.0], "weight_percent": [1.0, 1.0]})

    with patch.dict(wt.ETF_CONFIGS, configs, clear=True), \
         patch("robots_utils.is_robots_enforced", return_value=False), \
         patch(f"{MODULE}.SupabaseClient"), patch(f"{MODULE}.PostgresClient"), \
         patch(f"{MODULE}.ResearchRepository"), \
         patch(f"{MODULE}.fetch_ishares_holdings", return_value=h1), \
         patch(f"{MODULE}.fetch_ark_holdings", return_value=h2), \
         patch(f"{MODULE}.get_previous_holdings", return_value=pd.DataFrame()), \
         patch(f"{MODULE}.save_holdings_snapshot") as save, \
         patch(f"{MODULE}.upsert_etf_metadata"), \
         patch(f"{MODULE}.upsert_securities_metadata") as ups, \
         patch("utils.job_tracking.mark_job_started"), \
         patch("utils.job_tracking.mark_job_completed"), \
         patch("utils.job_tracking.mark_job_failed"), \
         patch("scheduler.scheduler_core.log_job_execution", create=True):
        wt.etf_watchtower_job()

    assert save.call_count == 2
    ups.assert_called_once()
    df = ups.call_args.args[1]
    assert sorted(df["ticker"]) == ["AAPL", "MSFT", "NVDA"]
