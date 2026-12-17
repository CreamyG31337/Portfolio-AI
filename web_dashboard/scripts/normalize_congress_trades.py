#!/usr/bin/env python3
"""One-time cleanup/normalization for ``congress_trades``.

Dry-run by default: scans all rows, reports planned ticker/amount/garbage
updates and any post-normalization unique-key collisions without writing.
Pass ``--execute`` to apply non-colliding updates in batches.

Allowed ``quality_status`` values (``congress_trades_quality_status_check``):
``'ok'``, ``'garbage'``, ``'corrected'``.
Rows already marked ``'garbage'`` or ``'corrected'`` keep their status (the
``trg_congress_trades_preserve_quality`` trigger also guards them).

Usage:
    python web_dashboard/scripts/normalize_congress_trades.py
    python web_dashboard/scripts/normalize_congress_trades.py --execute
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_WEB_DASHBOARD = _PROJECT_ROOT / "web_dashboard"
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
if str(_WEB_DASHBOARD) not in sys.path:
    sys.path.append(str(_WEB_DASHBOARD))

from web_dashboard.utils.congress_trade_normalize import (  # noqa: E402
    CONGRESS_TRADE_UPSERT_ON_CONFLICT,
    normalize_amount,
    normalize_ticker,
)

ALLOWED_QUALITY_STATUSES = frozenset({"ok", "garbage", "corrected"})
PRESERVED_QUALITY_STATUSES = frozenset({"garbage", "corrected"})
CONFLICT_COLUMNS = tuple(CONGRESS_TRADE_UPSERT_ON_CONFLICT.split(","))
SELECT_COLUMNS = (
    "id,politician_id,ticker,transaction_date,amount,type,owner,quality_status"
)
DEFAULT_BATCH_SIZE = 100
MAX_EXAMPLES_PER_TYPE = 10


def is_garbage_ticker(ticker: Any) -> tuple[bool, str | None]:
    """Return ``(True, reason)`` when a ticker is not a plausible US equity symbol.

    Flags empty values, symbols containing ``$`` (e.g. ``$BTCUSD``), and symbols
    containing digits (e.g. ``8376923Z``).
    """
    text = normalize_ticker(ticker)
    if not text:
        return True, "Empty ticker"
    if "$" in text:
        return True, "Ticker contains '$' (non-equity symbol)"
    if any(ch.isdigit() for ch in text):
        return True, "Ticker contains digits (non-equity symbol)"
    return False, None


def classify_row(row: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Compute column updates and change-type tags for a single ``congress_trades`` row.

    Returns ``(changes, change_types)`` where ``change_types`` is a subset of
    ``["ticker", "amount", "garbage"]``. Does not check unique-key collisions.
    """
    changes: dict[str, Any] = {}
    change_types: list[str] = []

    raw_ticker = row.get("ticker")
    new_ticker = normalize_ticker(raw_ticker)
    if raw_ticker is not None and new_ticker != str(raw_ticker):
        changes["ticker"] = new_ticker
        change_types.append("ticker")

    raw_amount = row.get("amount")
    if raw_amount is not None:
        new_amount = normalize_amount(raw_amount)
        if new_amount != str(raw_amount):
            changes["amount"] = new_amount
            change_types.append("amount")

    current_quality = str(row.get("quality_status") or "ok")
    garbage, reason = is_garbage_ticker(new_ticker)
    if garbage and current_quality not in PRESERVED_QUALITY_STATUSES:
        changes["quality_status"] = "garbage"
        changes["quality_reason"] = reason
        change_types.append("garbage")

    return changes, change_types


def _post_normalization_key(
    row: Mapping[str, Any],
    changes: Mapping[str, Any],
) -> tuple[Any, ...]:
    """Build the post-update unique-key tuple matching ``CONGRESS_TRADE_UPSERT_ON_CONFLICT``."""
    values: list[Any] = []
    for col in CONFLICT_COLUMNS:
        val = changes[col] if col in changes else row.get(col)
        if col == "politician_id" and val is not None:
            val = int(val)
        elif col == "transaction_date" and val is not None:
            val = str(val).strip()
        values.append(val)
    return tuple(values)


def plan_normalizations(
    rows: Sequence[Mapping[str, Any]],
    *,
    max_examples: int = MAX_EXAMPLES_PER_TYPE,
) -> dict[str, Any]:
    """Classify every row and detect post-normalization unique-key collisions.

    Any group of 2+ rows sharing the same post-normalization unique key is
    recorded under ``collisions`` and excluded from ``updates`` so an operator
    can merge duplicates manually without violating the DB constraint.
    """
    classified: list[tuple[Mapping[str, Any], dict[str, Any], list[str]]] = []
    by_key: dict[tuple[Any, ...], list[Mapping[str, Any]]] = defaultdict(list)

    for row in rows:
        changes, change_types = classify_row(row)
        classified.append((row, changes, change_types))
        key = _post_normalization_key(row, changes)
        # Standard Postgres unique indexes treat NULL as distinct.
        if all(part is not None for part in key):
            by_key[key].append(row)

    collisions: list[dict[str, Any]] = []
    collision_ids: set[Any] = set()
    for key in sorted(by_key.keys(), key=lambda k: tuple(str(x) for x in k)):
        group = by_key[key]
        if len(group) > 1:
            ordered = sorted(group, key=lambda r: (r.get("id") is None, r.get("id")))
            collisions.append({"key": key, "rows": [dict(r) for r in ordered]})
            for r in ordered:
                if r.get("id") is not None:
                    collision_ids.add(r["id"])

    updates: list[dict[str, Any]] = []
    counts = {
        "total_rows": len(rows),
        "ticker": 0,
        "amount": 0,
        "garbage": 0,
        "total_updates": 0,
        "collision_groups": len(collisions),
        "collision_rows_skipped": len(collision_ids),
    }
    examples: dict[str, list[dict[str, Any]]] = {
        "ticker": [],
        "amount": [],
        "garbage": [],
    }

    for row, changes, change_types in classified:
        if not changes:
            continue
        row_id = row.get("id")
        if row_id in collision_ids:
            continue
        entry = {
            "id": row_id,
            "changes": changes,
            "change_types": change_types,
            "before": {
                "ticker": row.get("ticker"),
                "amount": row.get("amount"),
                "quality_status": row.get("quality_status"),
            },
            "after": {
                "ticker": changes.get("ticker", row.get("ticker")),
                "amount": changes.get("amount", row.get("amount")),
                "quality_status": changes.get("quality_status", row.get("quality_status")),
            },
        }
        updates.append(entry)
        counts["total_updates"] += 1
        for ctype in change_types:
            counts[ctype] += 1
            if len(examples[ctype]) < max_examples:
                examples[ctype].append(entry)

    return {
        "updates": updates,
        "collisions": collisions,
        "collision_ids": collision_ids,
        "counts": counts,
        "examples": examples,
    }


def print_plan(plan: Mapping[str, Any]) -> None:
    """Print summary counts, sample changes, and every collision group."""
    counts = plan["counts"]
    print("=" * 72)
    print("CONGRESS TRADES NORMALIZATION PLAN")
    print("=" * 72)
    print(f"Total rows scanned:       {counts['total_rows']}")
    print(f"Rows to update:           {counts['total_updates']}")
    print(f"  - ticker changes:       {counts['ticker']}")
    print(f"  - amount changes:       {counts['amount']}")
    print(f"  - garbage flags:        {counts['garbage']}")
    print(f"Collision groups:         {counts['collision_groups']}")
    print(f"Collision rows skipped:   {counts['collision_rows_skipped']}")

    for ctype in ("ticker", "amount", "garbage"):
        samples = plan["examples"][ctype]
        if not samples:
            continue
        print(f"\nExamples — {ctype} (showing {len(samples)} of {counts[ctype]}):")
        for item in samples:
            before = item["before"]
            after = item["after"]
            if ctype == "ticker":
                print(f"  id={item['id']}: {before['ticker']!r} -> {after['ticker']!r}")
            elif ctype == "amount":
                print(f"  id={item['id']}: {before['amount']!r} -> {after['amount']!r}")
            else:
                reason = item["changes"].get("quality_reason", "")
                print(
                    f"  id={item['id']}: ticker={after['ticker']!r} "
                    f"quality_status={before['quality_status']!r} -> 'garbage' ({reason})"
                )

    collisions = plan["collisions"]
    if collisions:
        print(f"\nCOLLISIONS (skipped — merge manually before re-running): {len(collisions)}")
        for group in collisions:
            print(f"  Key: {group['key']}")
            for row in group["rows"]:
                print(
                    f"    id={row.get('id')} politician_id={row.get('politician_id')} "
                    f"ticker={row.get('ticker')!r} date={row.get('transaction_date')} "
                    f"amount={row.get('amount')!r} type={row.get('type')!r} "
                    f"owner={row.get('owner')!r} quality={row.get('quality_status')!r}"
                )


def apply_updates(
    client: Any,
    updates: Sequence[Mapping[str, Any]],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> int:
    """Apply planned updates grouped by identical payload in ``batch_size`` chunks."""
    grouped: dict[tuple[tuple[str, Any], ...], list[Any]] = defaultdict(list)
    payload_by_sig: dict[tuple[tuple[str, Any], ...], dict[str, Any]] = {}
    for item in updates:
        changes = dict(item["changes"])
        sig = tuple(sorted(changes.items()))
        grouped[sig].append(item["id"])
        payload_by_sig[sig] = changes

    updated = 0
    for sig, ids in grouped.items():
        payload = payload_by_sig[sig]
        for i in range(0, len(ids), batch_size):
            chunk = ids[i : i + batch_size]
            (
                client.supabase.table("congress_trades")
                .update(payload)
                .in_("id", chunk)
                .execute()
            )
            updated += len(chunk)
    return updated


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Normalize congress_trades tickers/amounts and flag garbage tickers."
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Apply updates to Supabase. Without this flag, runs as a dry run.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"Rows per batched update (default: {DEFAULT_BATCH_SIZE}).",
    )
    args = parser.parse_args(argv)

    from dotenv import load_dotenv

    env_path = _WEB_DASHBOARD / ".env"
    if env_path.exists():
        load_dotenv(env_path)
    else:
        load_dotenv()

    from supabase_client import SupabaseClient
    from supabase_pagination import fetch_all_rows

    client = SupabaseClient(use_service_role=True)
    rows = fetch_all_rows(
        client,
        "congress_trades",
        SELECT_COLUMNS,
        order="id",
        max_rows=500_000,
    )
    plan = plan_normalizations(rows)
    print_plan(plan)

    if not args.execute:
        print("\nDRY RUN — no rows modified. Re-run with --execute to apply updates.")
        return 0

    updated = apply_updates(client, plan["updates"], batch_size=max(1, args.batch_size))
    print(f"\nDONE — updated {updated} row(s).")
    if plan["collisions"]:
        print(
            f"NOTE — skipped {plan['counts']['collision_rows_skipped']} row(s) "
            f"across {plan['counts']['collision_groups']} collision group(s)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
