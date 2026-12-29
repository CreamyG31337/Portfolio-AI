"""Tests for normalized politician name matching and bioguide_id preference."""

from __future__ import annotations

from unittest.mock import MagicMock

from web_dashboard.utils.politician_mapping import (
    lookup_politician_metadata,
    match_politician_by_normalized_name,
    normalize_politician_first_last,
)


def test_normalize_politician_first_last_handles_middle_initials_nicknames_and_suffixes() -> None:
    assert normalize_politician_first_last("Jonathan L. Jackson") == ("jonathan", "jackson")
    assert normalize_politician_first_last("Jonathan Jackson") == ("jonathan", "jackson")
    assert normalize_politician_first_last('Charles J. "Chuck" Fleischmann') == ("charles", "fleischmann")
    assert normalize_politician_first_last("William (Bill) Smith") == ("william", "smith")
    assert normalize_politician_first_last("Thomas H. Kean, Jr.") == ("thomas", "kean")
    assert normalize_politician_first_last("John McGuire III") == ("john", "mcguire")
    assert normalize_politician_first_last("Robert E. Jones Sr.") == ("robert", "jones")
    assert normalize_politician_first_last("Madonna") is None
    assert normalize_politician_first_last("") is None


def test_match_politician_by_normalized_name_unique_vs_ambiguous() -> None:
    db_rows = [
        {"id": 10, "name": "Jonathan L. Jackson", "party": "Democrat", "state": "IL", "chamber": "House"},
        {"id": 11, "name": 'Charles J. "Chuck" Fleischmann', "party": "Republican", "state": "TN", "chamber": "House"},
        {"id": 12, "name": "John A. Smith", "party": "Democrat", "state": "CA", "chamber": "House"},
        {"id": 13, "name": "John B. Smith", "party": "Republican", "state": "TX", "chamber": "Senate"},
    ]

    # Unique match with middle initial difference
    m = match_politician_by_normalized_name("Jonathan Jackson", db_rows)
    assert m is not None
    assert m["politician_id"] == 10
    assert m["name"] == "Jonathan L. Jackson"

    # Unique match with quoted nickname + middle initial
    m2 = match_politician_by_normalized_name("Charles Fleischmann", db_rows)
    assert m2 is not None
    assert m2["politician_id"] == 11

    # Ambiguous (2 DB rows normalize to john smith): must NOT guess
    assert match_politician_by_normalized_name("John Smith", db_rows) is None

    # No match
    assert match_politician_by_normalized_name("Jane Nonexistent", db_rows) is None


class _FakePoliticiansClient:
    """Minimal SupabaseClient stand-in supporting exact and full-table politicians queries."""

    def __init__(self, rows: list[dict]):
        self._rows = list(rows)
        self.insert_called = False
        self.supabase = self

    def table(self, name: str):
        assert name == "politicians"
        return _FakeTable(self)


class _FakeTable:
    def __init__(self, parent: _FakePoliticiansClient):
        self._parent = parent
        self._filters: list[tuple[str, str]] = []
        self._limit: int | None = None

    def select(self, _cols: str):
        return self

    def eq(self, col: str, val: str):
        self._filters.append((col, val))
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def order(self, *_args, **_kwargs):
        return self

    def range(self, *_args, **_kwargs):
        return self

    def insert(self, _payload):
        self._parent.insert_called = True
        raise AssertionError("lookup_politician_metadata must never create politician rows")

    def execute(self):
        matched = [
            r
            for r in self._parent._rows
            if all(r.get(col) == val for col, val in self._filters)
        ]
        if self._limit is not None:
            matched = matched[: self._limit]
        return MagicMock(data=matched)


def test_lookup_prefers_payload_bioguide_id_exact_match() -> None:
    client = _FakePoliticiansClient(
        [
            {
                "id": 77,
                "name": "Jonathan L. Jackson",
                "bioguide_id": "J000309",
                "party": "Democrat",
                "state": "IL",
                "chamber": "House",
            }
        ]
    )

    meta = lookup_politician_metadata(client, "Completely Different Spelling", bioguide_id="j000309")
    assert meta is not None
    assert meta["politician_id"] == 77
    assert meta["name"] == "Jonathan L. Jackson"
    assert client.insert_called is False


def test_lookup_falls_back_to_normalized_name_and_skips_ambiguous() -> None:
    client = _FakePoliticiansClient(
        [
            {
                "id": 77,
                "name": "Jonathan L. Jackson",
                "bioguide_id": "J000309",
                "party": "Democrat",
                "state": "IL",
                "chamber": "House",
            },
            {
                "id": 88,
                "name": "John A. Smith",
                "bioguide_id": "S000001",
                "party": "Democrat",
                "state": "CA",
                "chamber": "House",
            },
            {
                "id": 89,
                "name": "John B. Smith",
                "bioguide_id": "S000002",
                "party": "Republican",
                "state": "TX",
                "chamber": "Senate",
            },
        ]
    )

    # No bioguide provided -> exact name misses -> normalized fallback succeeds
    meta = lookup_politician_metadata(client, "Jonathan Jackson")
    assert meta is not None
    assert meta["politician_id"] == 77

    # Ambiguous name -> returns None and never inserts
    assert lookup_politician_metadata(client, "John Smith") is None
    assert client.insert_called is False


def test_lookup_matches_mcbath_as_named_by_the_fmp_feed() -> None:
    client = _FakePoliticiansClient(
        [
            {
                "id": 274,
                "name": "Lucy McBath",
                "bioguide_id": "M001208",
                "party": "Democratic",
                "state": "GA",
                "chamber": "House",
            }
        ]
    )

    meta = lookup_politician_metadata(client, "Lucia Kay Ms McBath")
    assert meta is not None
    assert meta["politician_id"] == 274
