"""Findings and their report formats. The CSV columns are shared with Veriglot's reviewer decisions.

The decision CSV contract (columns, quoting, escaping) is in docs/decision-csv.md. `write_rows` and
`read_rows` are its only writer and reader here.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

SCHEMA_VERSION = 1
CSV_COLUMNS = [
    "id",
    "locale",
    "key",
    "kind",
    "severity",
    "source",
    "target",
    "context",
    "message",
    "proposed",
    "fingerprint",
    "decision",
    "edited",
    "note",
]
DECISIONS = ("accept", "reject", "edit", "")
# Every column but these three is escaped, a writer's own trailing columns too; see docs/decision-csv.md.
UNESCAPED_COLUMNS = frozenset({"locale", "severity", "fingerprint"})
_FORMULA = re.compile(r"'*[=+\-@\t\r]")


def escape_cell(value: str) -> str:
    """Prefix `'` so a spreadsheet shows the text instead of running it as a formula."""
    return f"'{value}" if _FORMULA.match(value) else value


def unescape_cell(value: str) -> str:
    """Undo `escape_cell`; also strips the `'` a reviewer types before `=` in a spreadsheet."""
    return value[1:] if value.startswith("'") and _FORMULA.match(value) else value


@dataclass
class Finding:
    """One problem in one entry. `id` is stable across runs; `fingerprint` changes when the entry does."""

    id: str
    locale: str
    key: str  # which part: label, alias, locale, member, concept
    kind: str
    severity: str  # error or warning
    source: str  # English gloss
    target: str  # the offending text
    context: str  # group and the other entries involved
    message: str
    proposed: str  # replacement for target; empty means remove it
    fingerprint: str  # short hash of the entry snapshot when the finding was made


def write_rows(rows: Iterable[Mapping[str, str]], columns: list[str] = CSV_COLUMNS) -> str:
    """The decision CSV for `rows` (dicts keyed by `columns`), escaped as docs/decision-csv.md says.

    `columns` may add columns after `note`; the contract's readers ignore them.
    """
    out = io.StringIO()
    # Quote every cell so a spreadsheet keeps leading and trailing spaces.
    writer = csv.DictWriter(out, columns, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writeheader()
    writer.writerows({k: v if k in UNESCAPED_COLUMNS else escape_cell(v) for k, v in row.items()} for row in rows)
    return out.getvalue()


def read_rows(text: str) -> list[dict[str, str]]:
    """Undo `write_rows`: one dict per row, with the escaped columns unescaped."""
    reader = csv.DictReader(io.StringIO(text, newline=""))
    return [
        {k: (v or "") if k in UNESCAPED_COLUMNS else unescape_cell(v or "") for k, v in row.items() if k is not None}
        for row in reader
    ]


def to_csv(findings: list[Finding]) -> str:
    return write_rows({**asdict(f), "decision": "", "edited": "", "note": ""} for f in findings)


def summary(findings: list[Finding]) -> dict[str, int]:
    return dict(Counter(f.severity for f in findings))


def envelope(
    command: str, body: dict[str, Any] | None = None, errors: list[str] | None = None, help_: str | None = None
) -> str:
    """The one JSON object every `--format json` run prints: schema_version, command, the work done, errors."""
    out = {
        "schema_version": SCHEMA_VERSION,
        "command": command,
        **(body or {}),
        "errors": [{"message": m, "help": help_} for m in errors or []],
    }
    return json.dumps(out, ensure_ascii=False, indent=2) + "\n"


def to_json(findings: list[Finding]) -> str:
    """One object: findings plus counts per severity and kind."""
    return envelope("check", {
        "summary": {"error": 0, "warning": 0, **summary(findings)},
        "kinds": dict(sorted(Counter(f.kind for f in findings).items())),
        "findings": [asdict(f) for f in findings],
    })  # fmt: skip


def to_text(findings: list[Finding]) -> str:
    lines = [f"{f.severity}: {f.id}\n  {f.message}\n  context: {f.context}" for f in findings]
    counts = Counter(f.severity for f in findings)
    lines.append(f"{counts['error']} errors, {counts['warning']} warnings")
    return "\n".join(lines) + "\n"
