"""`decide`: a reviewer's reply on outside candidates becomes a decided review sheet that `apply` takes."""

from __future__ import annotations

import csv
import io
import json
from typing import TYPE_CHECKING, Any

import jsonschema

from sensebank.cli import main
from sensebank.store import load_deck
from tests.test_cli import SCHEMA

if TYPE_CHECKING:
    from pathlib import Path

CANDIDATES = (
    "id,field,proposed,source_id,note\n"
    "zoo:zint:fr,label,zintou,wd:Q1,\n"
    "zoo:zint:fr,aliases,zinzin; zintel; zanzo,wd:Q1,\n"
    "zoo:glorp:fr,label,glorpou,wd:Q2,\n"
)
# The reply picks the alias candidate "zinzin" as zint's label, keeps the passed-over label and one alias, and adds
# a word that was never offered; it says nothing about glorp.
REPLY = (
    "Reasoning first.\n\n```csv\nid,field,proposed,source_id,note\n"
    "zoo:zint:fr,label,zinzin,wd:Q1,\nzoo:zint:fr,aliases,zintou; zintel; inventé,wd:Q1,\n```\n"
)


def _decide(deck_dir: Path, capsys: Any, *extra: str) -> tuple[int, list[dict[str, str]], str]:
    (deck_dir.parent / "c.csv").write_text(CANDIDATES, encoding="utf-8")
    (deck_dir.parent / "r.md").write_text(REPLY, encoding="utf-8")
    out = deck_dir.parent / "decided.csv"
    code = main(["decide", str(deck_dir), str(deck_dir.parent / "c.csv"), str(deck_dir.parent / "r.md"),
                 "-o", str(out), *extra])  # fmt: skip
    rows = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8")))) if out.exists() else []
    return code, rows, capsys.readouterr().err


def test_a_reply_decides_every_candidate(deck_dir: Path, capsys: Any) -> None:
    code, rows, err = _decide(deck_dir, capsys)
    assert code == 0
    assert [(r["id"], r["proposed"], r["decision"], r["edited"]) for r in rows] == [
        ("zoo:zint:fr:review_label", "zintou", "reject", ""),
        ("zoo:zint:fr:review_label", "zinzin", "accept", ""),
        # the deck's own alias stays; of the candidates the reply kept zintou and zintel
        ("zoo:zint:fr:review_aliases", "zingere; zintou; zintel; zanzo", "edit", "zingere; zintou; zintel"),
        ("zoo:glorp:fr:review_label", "glorpou", "reject", ""),
        ("zoo:glorp:fr:review_aliases", "glorpou", "reject", ""),  # no reply: the label is no alias either
    ]
    assert {r["source_id"] for r in rows} == {"wd:Q1", "wd:Q2"}
    assert err == "warning: zoo:zint:fr: inventé is no candidate; not proposed\n"


def test_the_decided_sheet_applies(deck_dir: Path, capsys: Any) -> None:
    _decide(deck_dir, capsys)
    run = ["apply", str(deck_dir), str(deck_dir.parent / "decided.csv"), "--date", "2026-12-19"]
    assert main(run) == 0
    entry = load_deck(deck_dir).concept("zint").locales["fr"]  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    assert (entry.label, entry.aliases) == ("zinzin", ["zingere", "zintou", "zintel"])


def test_json_reports_the_file_and_counts(deck_dir: Path, capsys: Any) -> None:
    code, _, _ = _decide(deck_dir, capsys, "--format", "json")
    assert code == 0
    capsys.readouterr()
    code = main(["decide", str(deck_dir), str(deck_dir.parent / "c.csv"), str(deck_dir.parent / "r.md"),
                 "-o", str(deck_dir.parent / "d2.csv"), "--format", "json"])  # fmt: skip
    out = json.loads(capsys.readouterr().out)
    jsonschema.validate(out, SCHEMA)
    assert out["counts"] == {"entries": 2, "entries_without_reply": 1, "labels_switched": 1,
                             "reply_ids_not_candidates": 0, "rows": 5, "not_candidates": 1}  # fmt: skip


def test_a_reply_without_a_csv_block_is_a_usage_error(deck_dir: Path, capsys: Any) -> None:
    (deck_dir.parent / "c.csv").write_text(CANDIDATES, encoding="utf-8")
    (deck_dir.parent / "r.md").write_text("I could not decide.\n", encoding="utf-8")
    assert main(["decide", str(deck_dir), str(deck_dir.parent / "c.csv"), str(deck_dir.parent / "r.md")]) == 2
    assert capsys.readouterr().err.startswith(f"error: {deck_dir.parent / 'r.md'}: no CSV block")


def test_candidates_and_reply_cannot_both_be_stdin(deck_dir: Path, capsys: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(REPLY.encode())))
    assert main(["decide", str(deck_dir), "-", "-"]) == 2
    assert "stdin" in capsys.readouterr().err


def test_reply_words_are_escaped_on_the_terminal(deck_dir: Path, capsys: Any) -> None:
    (deck_dir.parent / "c.csv").write_text(CANDIDATES, encoding="utf-8")
    (deck_dir.parent / "r.md").write_text(
        "id,field,proposed,note\nzoo:zint:fr,label,evil" + chr(0x202E) + "name,\n", "utf-8"
    )
    assert main(["decide", str(deck_dir), str(deck_dir.parent / "c.csv"), str(deck_dir.parent / "r.md")]) == 0
    assert "evil\\u202ename" in capsys.readouterr().err


def test_candidates_without_source_ids_are_a_usage_error(deck_dir: Path, capsys: Any) -> None:
    # The reply passed as the candidates, a slip a sheet would not show: no candidate names its entry.
    (deck_dir.parent / "c.csv").write_text(CANDIDATES.replace(",wd:Q1,", ",,").replace(",wd:Q2,", ",,"), "utf-8")
    (deck_dir.parent / "r.md").write_text(REPLY, encoding="utf-8")
    assert main(["decide", str(deck_dir), str(deck_dir.parent / "c.csv"), str(deck_dir.parent / "r.md")]) == 2
    assert "no source_id" in capsys.readouterr().err
