"""The README: its walk-through on the shipped example deck, step by step, and its command table."""

from __future__ import annotations

import argparse
import csv
import re
import shutil
from pathlib import Path
from typing import Any

from sensebank.cli import _parser, main
from sensebank.store import load_deck, save_deck

ROOT = Path(__file__).parent.parent
EXAMPLES = ROOT / "examples"


def test_readme_walkthrough(tmp_path: Path, capsys: Any, monkeypatch: Any) -> None:
    # A reader has no SENSEBANK_REVIEWER set, so each step names the reviewer, as the README does.
    monkeypatch.delenv("SENSEBANK_REVIEWER")
    deck = tmp_path / "household"
    shutil.copytree(EXAMPLES / "household", deck)
    assert main(["check", str(deck)]) == 1
    assert capsys.readouterr().out.count("answer_shared") == 2

    assert main(["request", str(deck), "fr", "--output", str(tmp_path / "fr-prompt.md")]) == 0
    sheet = tmp_path / "decisions.csv"
    assert main(["review-sheet", str(deck), str(EXAMPLES / "reply-fr.md"), "--output", str(sheet)]) == 0
    rows = list(csv.DictReader(sheet.read_text(encoding="utf-8").splitlines()))
    assert [r["severity"] for r in rows] == ["info"]
    for row in rows:
        row["decision"] = "accept"
    with sheet.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    reviewer = ["--reviewer", "orcid:0000-0002-1825-0097"]
    assert main(["apply", str(deck), str(sheet), "--dry-run", *reviewer]) == 0
    assert main(["apply", str(deck), str(sheet), *reviewer]) == 0
    capsys.readouterr()
    assert main(["check", str(deck)]) == 0


def test_a_written_deck_keeps_the_formatted_layout(tmp_path: Path) -> None:
    deck = tmp_path / "household"
    shutil.copytree(EXAMPLES / "household", deck)
    save_deck(load_deck(deck), deck)
    shipped = EXAMPLES / "household"
    for path in sorted(p for p in shipped.rglob("*.yaml") if p.name != "deck.yaml"):  # save adds deck defaults
        assert (deck / path.relative_to(shipped)).read_text(encoding="utf-8") == path.read_text(encoding="utf-8")


def test_the_command_table_lists_every_command_with_its_help() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    table = dict(re.findall(r"^\| `([a-z0-9-]+)[^`]*` \| (.+?) \|$", readme, flags=re.MULTILINE))
    sub = next(a for a in _parser()._actions if isinstance(a, argparse._SubParsersAction))  # noqa: SLF001
    assert table == {a.dest: a.help for a in sub._choices_actions}  # noqa: SLF001
