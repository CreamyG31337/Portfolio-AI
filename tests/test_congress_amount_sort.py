"""Congress trades sorted by Amount follow the dollar value, not the text."""

from types import SimpleNamespace

import pytest

from web_dashboard.congress_amounts import page_by_amount

AMOUNTS = ["$1,001 - $15,000", "$1,000,001 - $5,000,000", None, "$15,001 - $50,000", "odd", "$1,001 - $15,000"]
ROWS = [{"id": i, "amount": a, "transaction_date": "2026-01-01"} for i, a in enumerate(AMOUNTS)]


class Query:
    def __init__(self, *_columns, count=None, head=False):
        self.rows, self.head = ROWS, head

    def eq(self, _column, value):
        self.rows = [r for r in self.rows if r["amount"] == value]
        return self

    def or_(self, _filter):
        self.rows = [r for r in self.rows if r["amount"] in (None, "odd")]
        return self

    def order(self, column, desc=False):
        if column == "id":
            self.rows = sorted(self.rows, key=lambda r: r["id"], reverse=desc)
        return self

    def range(self, start, end):
        self.rows = self.rows[start : end + 1]
        return self

    def execute(self):
        return SimpleNamespace(data=None if self.head else self.rows, count=len(self.rows))


def ids(descending, offset, limit):
    return [r["id"] for r in page_by_amount(Query, "*", descending=descending, offset=offset, limit=limit)]


@pytest.mark.parametrize(("descending", "expected"), [(True, [1, 3, 5, 0, 4, 2]), (False, [5, 0, 3, 1, 4, 2])])
def test_order_and_paging(descending, expected) -> None:
    assert ids(descending, 0, 100) == expected
    assert [i for o in range(0, 8, 2) for i in ids(descending, o, 2)] == expected
