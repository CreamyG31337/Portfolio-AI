#!/usr/bin/env python3
"""Apply database/schema/research/tables/etf_detected_changes.sql.

Creates the Research DB table ``etf_detected_changes`` and its
``(holding_ticker, date)`` index idempotently.

Usage:
    python web_dashboard/scripts/apply_etf_detected_changes_migration.py
    python web_dashboard/scripts/apply_etf_detected_changes_migration.py --apply
"""

from __future__ import annotations

import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
_WEB_DASHBOARD = _SCRIPT_DIR.parent
_REPO_ROOT = _WEB_DASHBOARD.parent
for p in (str(_WEB_DASHBOARD), str(_REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

DDL_FILE = _REPO_ROOT / "database" / "schema" / "research" / "tables" / "etf_detected_changes.sql"


def main() -> int:
    apply = "--apply" in sys.argv

    from postgres_client import PostgresClient

    pg = PostgresClient()

    def status() -> dict[str, bool]:
        tbl = pg.execute_query(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_name = 'etf_detected_changes'
            """
        )
        idx = pg.execute_query(
            """
            SELECT indexname
            FROM pg_indexes
            WHERE tablename = 'etf_detected_changes'
              AND indexname = 'idx_etf_detected_changes_holding_date'
            """
        )
        return {
            "table: etf_detected_changes": bool(tbl),
            "index: idx_etf_detected_changes_holding_date": bool(idx),
        }

    print("Schema status (Research DB):")
    for name, ok in status().items():
        print(f"  {name}: {'EXISTS' if ok else 'missing'}")

    if not apply:
        print("\nCheck-only mode. Re-run with --apply to execute the migration.")
        return 0

    sql_text = DDL_FILE.read_text(encoding="utf-8")
    print(f"\nApplying {DDL_FILE.name} ({len(sql_text)} bytes)...")
    pg.execute_update(sql_text)

    after = status()
    missing = [name for name, ok in after.items() if not ok]
    if missing:
        print(f"FAILED: still missing after apply: {missing}")
        return 1
    print("Migration applied; etf_detected_changes table + index present.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
