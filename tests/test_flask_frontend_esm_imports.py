"""Guard: dashboard page modules must not import npm packages as bare specifiers.

tsc copies `import { Modal } from "flowbite"` into static/js/*.js unchanged.
Browsers then throw `Failed to resolve module specifier "flowbite"`, so
DOMContentLoaded never runs and pages hang on "Loading ...". Flowbite is already
on the page globally; use data-modal-target / data-modal-hide clicks instead.

Only the TypeScript sources are checked: the compiled JS is not in git.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_JS = ROOT / "web_dashboard" / "src" / "js"

# Matches `from "flowbite"` / `from 'chart.js'` but not `from './csrf.js'`.
_BARE_FROM = re.compile(r"""from\s+['"](?![./])([^'"]+)['"]""")


def test_dashboard_ts_has_no_bare_npm_imports() -> None:
    sources = [
        path
        for path in sorted(SRC_JS.glob("*.ts"))
        if not path.name.endswith((".d.ts", ".test.ts"))
    ]
    assert sources, f"No TypeScript sources found in {SRC_JS}"

    offenders: list[str] = []
    for path in sources:
        lines = path.read_text(encoding="utf-8").splitlines()
        for line_no, line in enumerate(lines, start=1):
            stripped = line.strip()
            # `import type` is erased by tsc, so it never reaches the browser.
            if stripped.startswith(("//", "*", "/*", "import type ")):
                continue
            if _BARE_FROM.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{line_no}: {stripped}")

    assert not offenders, (
        "Bare npm imports break browser ESM (page JS never runs).\n"
        + "\n".join(offenders)
    )
