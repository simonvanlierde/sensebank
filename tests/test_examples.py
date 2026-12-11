"""The README walk-through on the shipped example deck, step by step."""

from __future__ import annotations

import csv
import shutil
from pathlib import Path
from typing import Any

from sensebank.cli import main
from sensebank.store import load_deck, save_deck

EXAMPLES = Path(__file__).parent.parent / "examples"


def test_readme_walkthrough(tmp_path: Path, capsys: Any) -> None:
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

    assert main(["apply", str(deck), str(sheet), "--dry-run"]) == 0
    assert main(["apply", str(deck), str(sheet), "--reviewer", "orcid:0000-0002-1825-0097"]) == 0
    capsys.readouterr()
    assert main(["check", str(deck)]) == 0


def test_a_written_deck_keeps_the_formatted_layout(tmp_path: Path) -> None:
    deck = tmp_path / "household"
    shutil.copytree(EXAMPLES / "household", deck)
    save_deck(load_deck(deck), deck)
    shipped = EXAMPLES / "household"
    for path in sorted(p for p in shipped.rglob("*.yaml") if p.name != "deck.yaml"):  # save adds deck defaults
        assert (deck / path.relative_to(shipped)).read_text(encoding="utf-8") == path.read_text(encoding="utf-8")
