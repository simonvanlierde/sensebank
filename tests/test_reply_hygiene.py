"""Model replies: a label repeated in its own alias list, and one concept proposed differently by two groups."""

from __future__ import annotations

import csv
import io
from collections import Counter
from typing import TYPE_CHECKING, Any

from sensebank.cli import main
from sensebank.review import read_proposals, review_sheet
from sensebank.store import load_deck

if TYPE_CHECKING:
    from pathlib import Path


def _rows(deck_dir: Path, reply: str, counts: Counter[str] | None = None) -> list[dict[str, str]]:
    text = review_sheet(load_deck(deck_dir), read_proposals("id,field,proposed,note\n" + reply), counts)
    return list(csv.DictReader(io.StringIO(text)))


def test_a_label_in_its_own_alias_list_is_dropped_with_a_note(deck_dir: Path) -> None:
    counts: Counter[str] = Counter()
    reply = (
        "zoo:glorp:es,aliases,Glorpa; blobo; glibber,added one\n"
        "kitchen:wumble:es,aliases,wumbla,\n"
        "zoo:zint:fr,label,zintou,\n"
        "zoo:zint:fr,aliases,zintou; zingere,\n"
    )
    kept, only_label, _, new_label = _rows(deck_dir, reply, counts)
    assert (kept["severity"], kept["proposed"], kept["note"]) == (
        "info", "blobo; glibber", "label dropped from aliases; added one",
    )  # fmt: skip
    assert (only_label["severity"], only_label["proposed"]) == ("info", "(none)")  # the label alone means no aliases
    assert (new_label["severity"], new_label["proposed"]) == ("info", "zingere")  # the label proposed in the reply
    assert counts["label_dropped"] == 3


def test_an_alias_promoted_to_label_stays_in_the_alias_list(deck_dir: Path) -> None:
    # The label row fails (the word is still an alias), so dropping it would lose a real alias on accept.
    reply = "zoo:glorp:es,label,blobo,\nzoo:glorp:es,aliases,blobo; glorpa,\n"
    _, aliases = _rows(deck_dir, reply)
    assert (aliases["proposed"], aliases["note"]) == ("blobo", "label dropped from aliases")


def test_one_concept_proposed_differently_by_two_groups_is_flagged_on_both_rows(deck_dir: Path) -> None:
    counts: Counter[str] = Counter()
    reply = "zoo:zint:es,aliases,zintos,\nkitchen:zint:es,aliases,zintas,\nzoo:glorp:es,aliases,blobo; glibber,\n"
    zoo, kitchen, alone = _rows(deck_dir, reply, counts)
    assert (zoo["severity"], kitchen["severity"], alone["severity"]) == ("warning", "warning", "info")
    assert zoo["message"].endswith("another proposal differs: kitchen proposes zintas")
    assert "zoo proposes zintos" in kitchen["message"]
    assert counts["conflicting"] == 2
    assert _rows(deck_dir, reply) == _rows(deck_dir, "\n".join(reversed(reply.splitlines())) + "\n")[::-1]


def test_the_same_proposal_from_two_groups_is_not_a_conflict(deck_dir: Path) -> None:
    rows = _rows(deck_dir, "zoo:zint:es,aliases,zintos,\nkitchen:zint:es,aliases,zintos,\n")
    assert [r["severity"] for r in rows] == ["info", "info"]


def test_review_sheet_cli_reports_the_counts(deck_dir: Path, tmp_path: Path, capsys: Any) -> None:
    reply = tmp_path / "reply.md"
    reply.write_text("id,field,proposed,note\nzoo:glorp:es,aliases,glorpa; blobo,\n", encoding="utf-8")
    assert main(["review-sheet", str(deck_dir), str(reply), "-o", str(tmp_path / "s.csv")]) == 0
    assert capsys.readouterr().out.strip().endswith("1 proposals, 1 label_dropped, 0 conflicting")


def test_a_repeated_row_is_named_once_and_a_repeat_with_another_value_conflicts(deck_dir: Path) -> None:
    reply = "zoo:zint:es,aliases,zintos,\nkitchen:zint:es,aliases,zintas,\nkitchen:zint:es,aliases,zintas,\n"
    zoo, *_ = _rows(deck_dir, reply)
    assert zoo["message"].endswith("differs: kitchen proposes zintas")
    first, second = _rows(deck_dir, "zoo:zint:es,aliases,zintos,\nzoo:zint:es,aliases,zintas,\n")
    assert (first["severity"], second["severity"]) == ("warning", "warning")
