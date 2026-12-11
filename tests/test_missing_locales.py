"""A locale a concept lacks can be requested, reviewed and applied into existence, through the same group checks."""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
from typing import TYPE_CHECKING, Any

import pytest

from sensebank.check import check_deck
from sensebank.cli import main
from sensebank.request import request
from sensebank.review import UsageError, read_proposals, review_sheet
from sensebank.store import load_deck, save_deck

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def gap_dir(deck_dir: Path) -> Path:
    """The fixture deck with glorp's French entry removed."""
    deck = load_deck(deck_dir)
    del deck.concept("glorp").locales["fr"]  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    save_deck(deck, deck_dir)
    return deck_dir


def _sheet(deck_dir: Path, reply: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(review_sheet(load_deck(deck_dir), read_proposals(reply)))))


def _accept_all(deck_dir: Path, reply: str, capsys: Any) -> tuple[int, list[dict[str, str]]]:
    rows = _sheet(deck_dir, reply)
    out = io.StringIO()
    writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows([r | {"decision": "accept"} for r in rows])
    path = deck_dir.parent / "decisions.csv"
    path.write_text(out.getvalue(), encoding="utf-8")
    capsys.readouterr()
    code = main(["apply", str(deck_dir), str(path), "--format", "json", "--date", "2026-12-11"])
    return code, json.loads(capsys.readouterr().out)["outcomes"]


def test_request_gives_a_missing_entry_an_id(gap_dir: Path) -> None:
    assert "| zoo:glorp:fr | glorp (also: blob; gloop) | (missing) |" in request(load_deck(gap_dir), "fr", [])


def test_review_sheet_marks_rows_for_a_missing_entry_as_new(gap_dir: Path) -> None:
    label, aliases = _sheet(
        gap_dir, "id,field,proposed,note\nzoo:glorp:fr,label,glorpe,\nzoo:glorp:fr,aliases,blobe,\n"
    )
    for row in (label, aliases):
        assert (row["severity"], row["target"], row["message"]) == (
            "info",
            "(missing)",
            "new entry; passes the group checks",
        )
        assert len(row["fingerprint"]) == 8


@pytest.mark.parametrize(
    ("reply", "problem"),
    [
        ("zoo:glorp:fr,label,zinte,\n", "answer_shared"),  # zint's French label, same group
        ("zoo:glorp:fr,label,glorpe,\nzoo:glorp:fr,aliases,glorpe,\n", "alias_equals_label"),
        ("zoo:glorp:fr,aliases,blobe,\n", "empty_label"),  # an entry cannot start without a label
    ],
)
def test_a_new_entry_goes_through_the_group_checks(gap_dir: Path, capsys: Any, reply: str, problem: str) -> None:
    reply = "id,field,proposed,note\n" + reply
    assert problem in _sheet(gap_dir, reply)[-1]["message"]
    before = (gap_dir / "concepts.yaml").read_bytes()
    code, outcomes = _accept_all(gap_dir, reply, capsys)
    assert code == 1
    assert outcomes[-1]["status"] == "rejected"
    if len(outcomes) == 1:
        assert (gap_dir / "concepts.yaml").read_bytes() == before


def test_apply_creates_the_entry_with_review_provenance(gap_dir: Path, capsys: Any) -> None:
    reply = "id,field,proposed,note\nzoo:glorp:fr,label,glorpe,\nzoo:glorp:fr,aliases,blobe; gloupe,\n"
    code, outcomes = _accept_all(gap_dir, reply, capsys)
    assert (code, [o["status"] for o in outcomes]) == (0, ["applied", "applied"])
    deck = load_deck(gap_dir)
    glorp = deck.concept("glorp")
    assert glorp is not None
    assert list(glorp.locales) == deck.locales  # the new entry sits in deck locale order
    entry = glorp.locales["fr"]
    assert (entry.label, entry.aliases) == ("glorpe", ["blobe", "gloupe"])
    prov = deck.provenance("glorp", "fr", "gloupe")
    assert (prov.source.id, prov.review) == ("review-2026-12-11-orcid-0000-0002-1825-0097", "accepted")
    assert not [f for f in check_deck(deck) if f.kind == "missing_locale"]
    # rerun: both rows are already applied, nothing changes
    code, outcomes = _accept_all(gap_dir, reply, capsys)
    assert code == 0


def test_an_entry_created_after_the_review_makes_the_row_stale(gap_dir: Path, capsys: Any) -> None:
    rows = _sheet(gap_dir, "id,field,proposed,note\nzoo:glorp:fr,label,glorpe,\n")
    deck = load_deck(gap_dir)
    deck.concept("glorp").locales["fr"] = load_deck(gap_dir).concept("zint").locales["fr"]  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    deck.concept("glorp").locales["fr"].label = "glorpo"  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    save_deck(deck, gap_dir)
    path = gap_dir.parent / "d.csv"
    out = io.StringIO()
    writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows([r | {"decision": "accept"} for r in rows])
    path.write_text(out.getvalue(), encoding="utf-8")
    capsys.readouterr()
    assert main(["apply", str(gap_dir), str(path), "--format", "json"]) == 1
    [o] = json.loads(capsys.readouterr().out)["outcomes"]
    assert (o["status"], o["reason"]) == ("rejected", "stale")


def test_a_deck_template_replaces_the_built_in_prompt(deck_dir: Path, tmp_path: Path) -> None:
    template = b"# $deck: materials and products, in $language\n\nExample: $example_id; $none; $groups; $concepts\n"
    (deck_dir / "review-request.md").write_bytes(template)
    out = tmp_path / "fr.md"
    assert main(["request", str(deck_dir), "fr", "-o", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert f"sha256:{hashlib.sha256(template).hexdigest()}" in text.splitlines()[0]
    assert "materials and products, in French" in text
    assert "word game" not in text


def test_a_deck_template_with_an_unknown_placeholder_is_a_usage_error(deck_dir: Path) -> None:
    with pytest.raises(UsageError, match="placeholder"):
        request(load_deck(deck_dir), "fr", [], template=b"$deck $nonsense\n")


def test_a_hand_made_entry_turns_both_rows_of_an_old_review_stale(gap_dir: Path, capsys: Any) -> None:
    rows = _sheet(gap_dir, "id,field,proposed,note\nzoo:glorp:fr,label,glorpe,\nzoo:glorp:fr,aliases,blobe,\n")
    deck = load_deck(gap_dir)
    deck.concept("glorp").locales["fr"] = copy.deepcopy(deck.concept("zint").locales["fr"])  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    deck.concept("glorp").locales["fr"].label, deck.concept("glorp").locales["fr"].aliases = "glorpo", []  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    save_deck(deck, gap_dir)
    before = (gap_dir / "concepts.yaml").read_bytes()
    path = gap_dir.parent / "d.csv"
    out = io.StringIO()
    writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows([r | {"decision": "accept"} for r in rows])
    path.write_text(out.getvalue(), encoding="utf-8")
    capsys.readouterr()
    assert main(["apply", str(gap_dir), str(path), "--format", "json"]) == 1
    outcomes = json.loads(capsys.readouterr().out)["outcomes"]
    assert [(o["status"], o["reason"]) for o in outcomes] == [("rejected", "stale")] * 2
    assert (gap_dir / "concepts.yaml").read_bytes() == before


def test_a_new_entry_applies_whatever_the_order_of_its_rows(gap_dir: Path, capsys: Any) -> None:
    reply = "id,field,proposed,note\nzoo:glorp:fr,aliases,blobe,\nzoo:glorp:fr,label,glorpe,\n"
    assert [r["severity"] for r in _sheet(gap_dir, reply)] == ["info", "info"]
    code, outcomes = _accept_all(gap_dir, reply, capsys)
    assert (code, [o["status"] for o in outcomes]) == (0, ["applied", "applied"])
    entry = load_deck(gap_dir).concept("glorp").locales["fr"]  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    assert (entry.label, entry.aliases) == ("glorpe", ["blobe"])
