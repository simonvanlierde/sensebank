"""The decision CSV contract shared with Veriglot; see docs/decision-csv.md."""

from __future__ import annotations

import hashlib
from pathlib import Path

from sensebank.apply import read_decisions
from sensebank.findings import CSV_COLUMNS, read_rows, write_rows

FIXTURE = Path(__file__).parent / "fixtures" / "decision-csv.csv"
# Veriglot commits the same bytes at the same path; change both files and both hashes together.
FIXTURE_SHA256 = "faa0a09fcde03aa49b7748e332dab70a0c0dbac6e36367320152c19f216f416e"


def _text() -> str:
    raw = FIXTURE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == FIXTURE_SHA256
    return raw.decode("utf-8-sig")


def test_decision_csv_fixture_reads_as_the_contract_says() -> None:
    rows = {d.id: d for d in read_decisions(_text())}
    assert rows["nl:quote:length"].edited == 'Zeg "hallo",\r\nen ga'
    assert rows["nl:sum:formula"].proposed == "+1"
    assert rows["nl:apostrophe:formula"].proposed == "''+x"
    assert rows["nl:apostrophe:formula"].edited == "'s-Hertogenbosch"
    assert rows["ja:glass:label"].edited == "  ruimte  "
    assert rows["nl:empty:missing"].decision == ""
    assert rows["-nl:dash:x"].decision == "=accept"
    notes = {r["id"]: r["note"] for r in read_rows(_text())}
    assert notes["nl:sum:formula"] == "@note"
    assert notes["ja:glass:label"] == "e\u0301 stays decomposed"


def test_decision_csv_fixture_round_trips_byte_for_byte() -> None:
    text = _text()
    assert write_rows(read_rows(text)) == text


def test_a_trailing_column_is_escaped_and_read_back() -> None:
    row = dict.fromkeys(CSV_COLUMNS, "") | {"id": "x", "source_id": "=Q1"}
    text = write_rows([row], [*CSV_COLUMNS, "source_id"])
    assert text.splitlines()[0].endswith('"note","source_id"')
    assert '"\'=Q1"' in text
    assert read_rows(text)[0]["source_id"] == "=Q1"
