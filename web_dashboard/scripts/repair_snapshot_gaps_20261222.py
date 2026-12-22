"""One-off repair of portfolio_positions gaps found in the 2026-12-22 audit.

Fixes only the rows listed in ``GAP_DAYS`` and mispriced TFSA ITA rows. It never deletes and
never rebuilds history (see docs/corporate_actions.md):

* inserts holdings missing from interrupted backfills (RRSP) and US holidays (TFSA);
* puts RRSP ITA / MNST on the post-split share basis for the few days that missed it;
* reprices TFSA ITA rows that hold a price about 1.4x the USD quote.

    python web_dashboard/scripts/repair_snapshot_gaps_20261222.py             # plan only
    python web_dashboard/scripts/repair_snapshot_gaps_20261222.py --rehearse  # on clones
    python web_dashboard/scripts/repair_snapshot_gaps_20261222.py --apply     # production
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "web_dashboard")]

from supabase_client import SupabaseClient  # noqa: E402
from supabase_pagination import fetch_all_rows  # noqa: E402

from utils.trade_reason import is_trade_sell  # noqa: E402

RRSP, TFSA = "RRSP Lance Webull", "TFSA"
GAP_DAYS = {
    RRSP: ["2026-03-25", "2026-03-26", "2026-03-27", "2026-03-30", "2026-04-06", "2026-04-07"],
    TFSA: ["2022-11-24", "2023-01-16", "2025-11-27", "2026-01-19", "2026-06-19", "2026-07-03"],
}
SPLIT_DAYS = {RRSP: ["2026-03-30", "2026-03-31", "2026-04-01", "2026-04-02"], TFSA: []}
FALLBACK_USD_CAD = 1.35  # what the price job used before exchange_rates starts
CHUNK = 200


def yahoo_symbol(ticker: str, currency: str) -> str:
    base, dot, suffix = ticker.upper().rpartition(".")
    if dot and suffix in ("TO", "V", "CN"):
        return f"{base.replace('.', '-')}.{suffix}"
    return ticker.upper().replace(".", "-") + (".TO" if currency == "CAD" else "")


def holdings_on(trades: list[dict], day: str) -> dict[str, dict[str, Any]]:
    """Shares, average cost, and opening currency per ticker, as the price job builds them."""
    held: dict[str, dict[str, Any]] = {}
    for t in trades:
        if t["date"][:10] > day:
            break
        h = held.setdefault(t["ticker"], {"shares": 0.0, "cost": 0.0, "currency": "USD"})
        shares, price = float(t["shares"] or 0), float(t["price"] or 0)
        if is_trade_sell(t):
            if h["shares"] > 0:
                keep = max(0.0, 1 - shares / h["shares"])
                h["shares"] *= keep
                h["cost"] *= keep
        else:
            if h["shares"] <= 0:
                h["currency"] = (t.get("currency") or "USD").upper()
            h["shares"] += shares
            h["cost"] += shares * price
    return {k: h for k, h in held.items() if h["shares"] > 1e-6}


def fetch_closes(symbols: set[str], start: str, end: str) -> dict[str, dict[str, float]]:
    import yfinance as yf

    last = date.fromisoformat(end) + timedelta(days=1)
    closes = yf.download(
        sorted(symbols), start=start, end=last.isoformat(), auto_adjust=False, progress=False
    )["Close"]
    closes.index = closes.index.strftime("%Y-%m-%d")
    return {s: closes[s].dropna().to_dict() for s in closes}


def make_row(fund: str, ticker: str, day: str, h: dict, price: float, rate: float) -> dict:
    price = round(price, 2)
    value, cost = h["shares"] * price, h["cost"]
    fx = rate if h["currency"] == "USD" else 1.0
    close = datetime.fromisoformat(f"{day}T16:00:00").replace(tzinfo=ZoneInfo("America/New_York"))
    return {
        "fund": fund,
        "ticker": ticker,
        "shares": round(h["shares"], 6),
        "price": price,
        "cost_basis": round(cost, 2),
        "pnl": round(value - cost, 2),
        "currency": h["currency"],
        "date": close.astimezone(timezone.utc).isoformat(),
        "base_currency": "CAD",
        "total_value_base": round(value * fx, 2),
        "cost_basis_base": round(cost * fx, 2),
        "pnl_base": round((value - cost) * fx, 2),
        "exchange_rate": round(fx, 6),
    }


def build_plan(client: Any, source: str, target: str) -> dict[str, Any]:
    trades = fetch_all_rows(
        client, "trade_log", "*", filters=[("fund", "eq", source)], order="date", order_secondary="id"
    )
    days = sorted({*GAP_DAYS[source], *SPLIT_DAYS[source]})
    existing: dict[str, dict[str, dict]] = defaultdict(dict)
    for day in days:
        start = (date.fromisoformat(day) - timedelta(days=6)).isoformat()
        stop = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        for r in fetch_all_rows(
            client, "portfolio_positions", "*",
            filters=[("fund", "eq", target), ("date", "gte", start), ("date", "lt", stop)],
            order="id",
        ):  # fmt: skip
            existing[r["date"][:10]][r["ticker"]] = r
    ita = [] if source != TFSA else fetch_all_rows(
        client, "portfolio_positions", "*",
        filters=[("fund", "eq", target), ("ticker", "eq", "ITA")], order="id",
    )  # fmt: skip
    rates = {
        r["timestamp"][:10]: float(r["rate"])
        for r in client.get_exchange_rates(datetime(2020, 1, 1), datetime(2027, 1, 1), "USD", "CAD")
    }

    def rate_on(day: str) -> float:
        known = [d for d in rates if d <= day]
        return rates[max(known)] if known else FALLBACK_USD_CAD

    needed = {day: holdings_on(trades, day) for day in days}
    symbols = {yahoo_symbol(t, h["currency"]) for held in needed.values() for t, h in held.items()}
    closes = fetch_closes(symbols | {"ITA"}, "2022-07-01", "2026-12-22")

    def close_on(symbol: str, day: str) -> float | None:
        oldest = (date.fromisoformat(day) - timedelta(days=6)).isoformat()
        recent = [d for d in closes.get(symbol, {}) if oldest <= d <= day]
        return closes[symbol][max(recent)] if recent else None

    inserts, updates, problems = [], [], []
    for day in days:
        for ticker, h in needed[day].items():
            row = existing[day].get(ticker)
            if row and abs(float(row["shares"]) / h["shares"] - 1) <= 0.01:
                continue
            # That day's close, or the last one before it when the market was closed.
            price = close_on(yahoo_symbol(ticker, h["currency"]), day)
            if price is None:  # delisted: carry the previous stored price
                before = [d for d in existing if d < day and ticker in existing[d]]
                price = float(existing[max(before)][ticker]["price"]) if before else None
            if price is None:
                problems.append(f"{day} {ticker}: no price")
                continue
            new = make_row(target, ticker, day, h, price, rate_on(day))
            if row:
                updates.append({**new, "id": row["id"], "_old": row})
            else:
                inserts.append(new)
                existing[day][ticker] = new
    for r in ita:
        close = close_on("ITA", r["date"][:10])
        if close is None:
            problems.append(f"{r['date'][:10]} ITA: no price")
            continue
        if float(r["price"]) / close > 1.2:
            h = {"shares": float(r["shares"]), "cost": float(r["cost_basis"]), "currency": "USD"}
            new = make_row(target, "ITA", r["date"][:10], h, close, float(r["exchange_rate"]))
            updates.append({**new, "id": r["id"], "date": r["date"], "_old": r})
    return {"inserts": inserts, "updates": updates, "problems": problems}


def report(client: Any, source: str, target: str, plan: dict[str, Any]) -> None:
    by_day: dict[str, int] = defaultdict(int)
    for r in plan["inserts"]:
        by_day[r["date"][:10]] += 1
    split = [u for u in plan["updates"] if u["ticker"] != "ITA" or source == RRSP]
    ita = [u for u in plan["updates"] if u not in split]
    print(f"\n{source} -> {target}: {len(plan['inserts'])} inserts {dict(by_day)}")
    print(f"  split-basis updates {len(split)}, ITA reprices {len(ita)}")
    if ita:
        change = [u["total_value_base"] - float(u["_old"]["total_value_base"]) for u in ita]
        print(f"  ITA value change per day, CAD: {min(change):.0f} to {max(change):.0f}")
    if split:
        worst = max(abs(u["total_value_base"] - float(u["_old"]["total_value_base"])) for u in split)
        print(f"  largest value change from a split-basis update: {worst:.2f} CAD")
    print(f"  problems: {plan['problems'] or 'none'}")


def write(client: Any, plan: dict[str, Any], backup: Path) -> None:
    backup.write_text(json.dumps([u["_old"] for u in plan["updates"]], default=str))
    print(f"  backup of {len(plan['updates'])} rows: {backup}")
    table = client.supabase.table
    ids: list[str] = []
    for i in range(0, len(plan["inserts"]), CHUNK):
        ids += [r["id"] for r in table("portfolio_positions").insert(plan["inserts"][i : i + CHUNK]).execute().data]
    backup.with_suffix(".inserted.json").write_text(json.dumps(ids))
    rows = [{k: v for k, v in u.items() if k != "_old"} for u in plan["updates"]]
    for i in range(0, len(rows), CHUNK):
        table("portfolio_positions").upsert(rows[i : i + CHUNK], on_conflict="id").execute()


def verify(client: Any, source: str, target: str) -> bool:
    """Every gap day complete, nothing left to do, and totals near the saved daily metrics."""
    again = build_plan(client, source, target)
    clean = not (again["inserts"] or again["updates"] or again["problems"])
    print(f"  second run finds nothing to do: {clean}")
    if not clean:
        left = [(r["date"][:10], r["ticker"], r["price"], r["shares"]) for r in again["inserts"] + again["updates"]]
        print(f"    still to do: {len(left)} {left[:12]} {again['problems']}")
    for day in sorted({*GAP_DAYS[source], *SPLIT_DAYS[source]}):
        stop = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        rows = fetch_all_rows(
            client, "portfolio_positions", "ticker,total_value_base",
            filters=[("fund", "eq", target), ("date", "gte", day), ("date", "lt", stop)], order="id",
        )  # fmt: skip
        saved = client.supabase.table("performance_metrics").select("total_value") \
            .eq("fund", source).eq("date", day).execute().data
        total = sum(float(r["total_value_base"]) for r in rows)
        note = f" saved metric {float(saved[0]['total_value']):,.0f} ({total / float(saved[0]['total_value']) - 1:+.2%})" if saved else ""
        print(f"    {day}: {len(rows)} rows, {total:,.0f} CAD{note}")
    return clean


def clone(client: Any, source: str, target: str) -> None:
    table = client.supabase.table
    if table("funds").select("id").eq("name", target).execute().data:
        raise SystemExit(f"{target} already exists; remove it first")
    fund = table("funds").select("description,currency,fund_type,base_currency,dividend_mode").eq("name", source).execute().data[0]
    table("funds").insert({**fund, "name": target, "is_production": False}).execute()
    windows = [
        ((date.fromisoformat(d) - timedelta(days=6)).isoformat(), (date.fromisoformat(d) + timedelta(days=4)).isoformat())
        for d in {*GAP_DAYS[source], *SPLIT_DAYS[source]}
    ]
    filters = [[("date", "gte", a), ("date", "lt", b)] for a, b in windows]
    if source == TFSA:
        filters.append([("ticker", "eq", "ITA")])
    rows = {}
    for extra in filters:
        for r in fetch_all_rows(client, "portfolio_positions", "*", filters=[("fund", "eq", source), *extra], order="id"):
            rows[r["id"]] = {k: v for k, v in r.items() if k not in ("id", "total_value")} | {"fund": target}
    copies = list(rows.values())
    for i in range(0, len(copies), CHUNK):
        table("portfolio_positions").insert(copies[i : i + CHUNK]).execute()
    print(f"cloned {len(copies)} rows of {source} into {target}")


def drop_clone(client: Any, target: str) -> None:
    if not target.startswith("TEST REPAIR "):
        raise ValueError(target)
    client.supabase.table("portfolio_positions").delete().eq("fund", target).execute()
    client.supabase.table("funds").delete().eq("name", target).eq("is_production", False).execute()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rehearse", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--backup-dir", type=Path, default=ROOT / "backups" / "snapshot_gaps_20261222")
    args = parser.parse_args()
    client = SupabaseClient(use_service_role=True)
    if args.rehearse or args.apply:
        args.backup_dir.mkdir(parents=True, exist_ok=True)
    for source in (RRSP, TFSA):
        target = f"TEST REPAIR {source}" if args.rehearse else source
        try:
            if args.rehearse:
                clone(client, source, target)
            plan = build_plan(client, source, target)
            report(client, source, target, plan)
            if args.rehearse or args.apply:
                if plan["problems"]:
                    raise SystemExit("Unresolved problems; nothing written")
                write(client, plan, args.backup_dir / f"{target.replace(' ', '_')}.json")
                verify(client, source, target)
        finally:
            if args.rehearse:
                drop_clone(client, target)
                print(f"  removed {target}")


if __name__ == "__main__":
    main()
