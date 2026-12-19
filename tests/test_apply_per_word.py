"""`apply` judges each word of a row, and applies a label row and an aliases row of one entry together."""

from __future__ import annotations

import csv
import io
import json
from typing import TYPE_CHECKING, Any

import pytest

from sensebank import decisions
from sensebank.review import read_proposals, review_sheet
from sensebank.store import load_deck
from tests.test_apply import _outcomes, _row, _run

if TYPE_CHECKING:
    from pathlib import Path


def _entry(deck_dir: Path, concept: str) -> tuple[str, list[str]]:
    entry = load_deck(deck_dir).concept(concept).locales["es"]  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    return entry.label, entry.aliases


def _notes(deck_dir: Path) -> dict[str, str]:
    return {str(x["object_label"]): str(x.get("comment", "")) for x in decisions.read_logs(deck_dir)}


def test_a_refused_word_keeps_the_rest_of_its_row(deck_dir: Path, capsys: Any) -> None:
    # "blobo" is glorp's alias in the same group, so zint cannot take it; "zingo" is fine on its own.
    assert _run(deck_dir, [_row(deck_dir, "zint", "aliases", proposed="blobo; zingo")])[0] == 1
    [o] = _outcomes(capsys)
    assert (o["status"], o["text"], o["refused"]) == ("applied", "zingo", ["blobo"])
    assert "answer_shared" in o["detail"]
    assert _entry(deck_dir, "zint") == ("zinta", ["zingo"])
    assert _notes(deck_dir) == {"blobo": "not applied: invalid", "zingo": ""}


def test_a_row_whose_every_new_word_is_refused_is_still_rejected(deck_dir: Path, capsys: Any) -> None:
    assert _run(deck_dir, [_row(deck_dir, "zint", "aliases", proposed="blobo")])[0] == 1
    [o] = _outcomes(capsys)
    assert (o["status"], o["reason"], o["refused"]) == ("rejected", "invalid", [])


def test_a_word_the_reviewer_rejected_is_not_marked_unapplied(deck_dir: Path, capsys: Any) -> None:
    row = _row(deck_dir, "zint", "aliases", "edit", proposed="blobo; zorp", edited="blobo")
    assert _run(deck_dir, [row])[0] == 1
    capsys.readouterr()
    assert _notes(deck_dir) == {"blobo": "not applied: invalid", "zorp": ""}


def test_a_label_and_alias_that_swap_a_word_apply_as_a_pair(deck_dir: Path, capsys: Any) -> None:
    rows = [
        _row(deck_dir, "glorp", "label", proposed="blobo"),
        _row(deck_dir, "glorp", "aliases", proposed="glorpa"),
    ]
    assert _run(deck_dir, rows)[0] == 0
    assert [(o["status"], o["text"]) for o in _outcomes(capsys)] == [("applied", "blobo"), ("applied", "glorpa")]
    assert _entry(deck_dir, "glorp") == ("blobo", ["glorpa"])


def test_an_alias_promoted_to_label_and_dropped_applies_in_sheet_order(deck_dir: Path, capsys: Any) -> None:
    rows = [
        _row(deck_dir, "glorp", "label", proposed="blobo"),
        _row(deck_dir, "glorp", "aliases", proposed="(none)"),
    ]
    assert _run(deck_dir, rows)[0] == 0
    assert [o["status"] for o in _outcomes(capsys)] == ["applied", "applied"]
    assert _entry(deck_dir, "glorp") == ("blobo", [])


def test_a_pair_keeps_its_good_words_when_one_alias_is_refused(deck_dir: Path, capsys: Any) -> None:
    # zint takes glorp's alias "blobo" as its label and moves "zinta" to its aliases, plus glorp's "blobo" as alias.
    rows = [
        _row(deck_dir, "glorp", "label", proposed="blobo"),
        _row(deck_dir, "glorp", "aliases", proposed="glorpa; zinta"),
    ]
    assert _run(deck_dir, rows)[0] == 1
    out = _outcomes(capsys)
    assert [(o["status"], o["refused"]) for o in out] == [("applied", []), ("applied", ["zinta"])]
    assert _entry(deck_dir, "glorp") == ("blobo", ["glorpa"])


def test_json_outcomes_name_refused_words(deck_dir: Path, capsys: Any) -> None:
    _run(deck_dir, [_row(deck_dir, "glorp", "aliases", proposed="glibber")], "--dry-run")
    assert json.loads(capsys.readouterr().out)["outcomes"][0]["refused"] == []


def test_a_pair_applies_its_swap_when_every_new_alias_is_refused(deck_dir: Path, capsys: Any) -> None:
    # The swap moves "blobo" to the label and drops it from the aliases; the one new alias, "zinta", is refused.
    rows = [
        _row(deck_dir, "glorp", "label", proposed="blobo"),
        _row(deck_dir, "glorp", "aliases", proposed="zinta"),
    ]
    assert _run(deck_dir, rows)[0] == 1
    assert [(o["status"], o["refused"]) for o in _outcomes(capsys)] == [("applied", []), ("applied", ["zinta"])]
    assert _entry(deck_dir, "glorp") == ("blobo", [])


@pytest.mark.parametrize("first", ["label", "aliases"])
def test_a_swap_whose_label_row_fails_keeps_the_promoted_word(deck_dir: Path, capsys: Any, first: str) -> None:
    # The aliases row drops "blobo" because the label row moves it to the label; that row is stale, so it stays put.
    label = _row(deck_dir, "glorp", "label", proposed="blobo") | {"fingerprint": "stale"}
    aliases = _row(deck_dir, "glorp", "aliases", proposed="glorpa; glibber")
    assert _run(deck_dir, [label, aliases] if first == "label" else [aliases, label])[0] == 1
    assert {o["status"] for o in _outcomes(capsys)} == {"rejected"}
    assert _entry(deck_dir, "glorp") == ("glorpa", ["blobo"])


def test_review_sheet_checks_a_swap_as_a_pair(deck_dir: Path) -> None:
    reply = (
        "id,field,proposed,note\nzoo:glorp:es,label,blobo,\nzoo:glorp:es,aliases,glorpa,\nzoo:zint:es,aliases,blobo,\n"
    )
    rows = list(csv.DictReader(io.StringIO(review_sheet(load_deck(deck_dir), read_proposals(reply)))))
    assert [r["severity"] for r in rows] == ["info", "info", "error"]  # zint cannot take glorp's alias


def test_a_swap_whose_old_label_is_refused_as_an_alias_is_rejected_whole(deck_dir: Path, capsys: Any) -> None:
    # fr "wumble" equals the English label, which a label may but an alias may not; demoted, it would leave the entry.
    rows = [
        _row(deck_dir, "wumble", "label", proposed="wumblo", group="kitchen", locale="fr"),
        _row(deck_dir, "wumble", "aliases", proposed="wumble; wumbelle", group="kitchen", locale="fr"),
    ]
    assert _run(deck_dir, rows)[0] == 1
    out = _outcomes(capsys)
    assert [(o["status"], o["reason"]) for o in out] == [("rejected", "invalid")] * 2
    assert all("'wumble'" in o["detail"] for o in out)
    entry = load_deck(deck_dir).concept("wumble").locales["fr"]  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    assert (entry.label, entry.aliases) == ("wumble", [])
