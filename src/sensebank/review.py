"""Review entries: ids, fingerprints and the check gate that `review-sheet` and `apply` share.

A review entry is one concept in one locale as seen from one group, and a proposal changes one of
its fields (`label` or `aliases`). Entry ids are `<group>:<concept>:<locale>`; a decision row's id
adds the kind, `review_label` or `review_aliases`.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from sensebank.check import _fp, check_deck
from sensebank.findings import CSV_COLUMNS, TEXT_COLUMNS, escape_cell
from sensebank.match import normalize
from sensebank.model import DeckError, Localized, Source, validate_deck

if TYPE_CHECKING:
    from sensebank.model import Deck

FIELDS = ("label", "aliases")
KIND_PREFIX = "review_"
NONE = "(none)"  # an empty proposed cell is invalid, so this spells "remove every alias"
SEPARATOR = "; "
MISSING = "(missing)"  # the target of a row whose entry does not exist yet
PENDING = Source("review-pending", "review not yet applied", "unspecified")
PROPOSAL_COLUMNS = ("id", "field", "proposed", "note")


class UsageError(ValueError):
    """The caller's input is wrong (exit 2), as opposed to a deck that cannot be read (exit 3)."""

    def __init__(self, message: str, help_: str | None = None) -> None:
        super().__init__(message)
        self.help = help_


@dataclass(frozen=True)
class Ref:
    """A parsed decision id."""

    group: str
    concept: str
    locale: str
    field: str


def entry_id(group: str, concept: str, locale: str) -> str:
    return f"{group}:{concept}:{locale}"


def row_id(group: str, concept: str, locale: str, field: str) -> str:
    return f"{entry_id(group, concept, locale)}:{KIND_PREFIX}{field}"


def parse_row_id(value: str) -> Ref | None:
    parts = value.split(":")
    if len(parts) != 4 or not parts[3].startswith(KIND_PREFIX) or parts[3][len(KIND_PREFIX) :] not in FIELDS:
        return None
    return Ref(parts[0], parts[1], parts[2], parts[3][len(KIND_PREFIX) :])


def fingerprint(concept: str, locale: str, entry: Localized | None, field: str) -> str:
    """Hash of the one field a row would change, so a label row and an aliases row on one entry stay independent.

    A missing entry hashes apart from every real entry, so a row written for it is stale once anyone else creates
    the entry; `apply` treats an entry its own label row created as still missing for that entry's aliases row.
    """
    if entry is None:
        return _fp(concept, locale, field, None)
    return _fp(concept, locale, field, entry.label if field == "label" else entry.aliases)


def field_text(entry: Localized, field: str) -> str:
    if field == "label":
        return entry.label
    return SEPARATOR.join(entry.aliases) or NONE


def parse_value(field: str, text: str) -> str | list[str]:
    """The label, or the complete alias list, a cell stands for. Order kept, repeats dropped."""
    if field == "label":
        return text.strip()
    if text.strip() == NONE:
        return []
    return list(dict.fromkeys(a.strip() for a in text.split(";") if a.strip()))


def set_field(entry: Localized, field: str, value: str | list[str]) -> None:
    if field == "label":
        entry.label = str(value)
    else:
        entry.aliases = list(value)


def scope(deck: Deck, concept_id: str) -> Deck:
    """The groups holding the concept, with their concepts: the only place a change to it can create an error.

    Concept objects are shared, so a change made through the scope is a change to the deck.
    """
    groups = [g for g in deck.groups if concept_id in g.members]
    wanted = {m for g in groups for m in g.members} | {concept_id}
    return replace(deck, groups=groups, concepts=[c for c in deck.concepts if c.id in wanted])


CLASH_MARK = "also accepted by: "


def error_keys(deck: Deck) -> dict[str, frozenset[str]]:
    """Error findings by id, each with the entries an `answer_shared` finding says it clashes with."""
    return {
        f.id: frozenset(f.context.partition(CLASH_MARK)[2].split(", ")) if f.kind == "answer_shared" else frozenset()
        for f in check_deck(deck)
        if f.severity == "error"
    }


def new_errors(deck: Deck, before: dict[str, frozenset[str]]) -> list[str]:
    """Messages of error findings that are new: an unknown id, or a clash set that is not within the old one.

    Compared by id, not by text: dropping one party of a three-way clash shrinks the others' context.
    """
    out = []
    for f in check_deck(deck):
        if f.severity != "error":
            continue
        clashes = (
            frozenset(f.context.partition(CLASH_MARK)[2].split(", ")) if f.kind == "answer_shared" else frozenset()
        )
        if f.id not in before or not clashes <= before[f.id]:
            out.append(f"{f.id}: {f.message}")
    return out


def word_problems(value: str | list[str]) -> list[str]:
    """Why proposed words cannot be written: odd whitespace, or the `;` that separates aliases in a cell."""
    problems = []
    for word in [value] if isinstance(value, str) else value:
        if " ".join(word.split()) != word:
            problems.append(f"{word!r} holds whitespace other than single spaces")
        if ";" in word:
            problems.append(f"{word!r} holds ';', which separates aliases")
    return problems


def try_change(
    deck: Deck,
    concept_id: str,
    locale: str,
    field: str,
    value: str | list[str],
    *,
    keep: bool,
    source: Source = PENDING,
) -> list[str]:
    """Set one field and return why it is not allowed. The change stays only when allowed and `keep`.

    A locale the concept lacks gets a new entry from `source`, reviewed, which is removed again unless kept.
    """
    concept = deck.concept(concept_id)
    if concept is None or locale not in deck.locales:
        return [f"no entry {concept_id}/{locale}"]
    if problems := word_problems(value):
        return problems
    view = replace(scope(deck, concept_id), sources={source.id: source} | deck.sources)
    before = error_keys(view)
    created = locale not in concept.locales
    if created:
        concept.locales[locale] = Localized("", source=source.id, review="accepted")
    entry = concept.locales[locale]
    old = (entry.label, list(entry.aliases))
    set_field(entry, field, value)
    try:
        validate_deck(view)
    except DeckError as err:
        problems = [str(err)]
    else:
        problems = new_errors(view, before)
    if (problems or not keep) and created:
        del concept.locales[locale]
    elif problems or not keep:
        entry.label, entry.aliases = old
    elif created:  # keep deck locale order, so a saved deck does not depend on review order
        concept.locales = {loc: concept.locales[loc] for loc in deck.locales if loc in concept.locales}
    return problems


_FENCE = re.compile(r"```([A-Za-z]*)[ \t]*$")


def _blocks(text: str) -> list[str]:
    """Bodies of the fenced blocks, fences at column 0 only (so a fence inside a value is not one)."""
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if current is None and _FENCE.fullmatch(line):
            current = []
        elif current is not None and line.rstrip() == "```":
            blocks.append(current)
            current = None
        elif current is not None:
            current.append(line)
    return ["\n".join(b) for b in blocks]


_ROW_ID = re.compile(r"[^:,\s]+:[^:,\s]+:[^:,\s]+")


def _proposal_block(candidates: list[str]) -> str | None:
    """CSV rows without the header from the last proposal block; "" for an empty block (no changes); else None."""
    chosen = None
    empty = False
    for block in candidates:
        body = block.lstrip("\ufeff")
        empty = empty or not body.strip()
        first = next(csv.reader(io.StringIO(body)), [])
        if [h.strip().lower() for h in first] == list(PROPOSAL_COLUMNS):
            chosen = body.split("\n", 1)[1] if "\n" in body else ""
        elif first and _ROW_ID.fullmatch(first[0].strip()):
            chosen = body
    return "" if chosen is None and empty else chosen


def read_proposals(text: str) -> list[dict[str, str]]:
    """Rows of the reviewer's reply: the last fenced block headed `id,field,proposed,note`, else the whole text.

    Models drift from strict CSV, so a block whose first row is already a proposal id counts as headed, a quoted
    word that opens a note is read leniently, an unquoted comma in the note stays in the note, and an empty block
    means no proposals. An unbalanced quote is still refused: it means a value was cut off.
    """
    chosen = _proposal_block(_blocks(text) or [text])
    if chosen is None:
        msg = f"no CSV block with the header {','.join(PROPOSAL_COLUMNS)}"
        raise UsageError(msg)
    try:
        rows = list(csv.reader(io.StringIO(chosen), strict=True))
    except csv.Error as err:
        if chosen.count('"') % 2:
            msg = f"proposal CSV is malformed: {err}"
            raise UsageError(msg) from err
        rows = list(csv.reader(io.StringIO(chosen)))
    out = []
    for fields in rows:
        if not any(f.strip() for f in fields):
            continue
        head, rest = fields[:3], fields[3:]
        values = [f.strip() for f in head] + [""] * (3 - len(head)) + [",".join(rest).strip()]
        if any("```" in v for v in values):
            msg = "a proposal value contains a code fence; fix the reply"
            raise UsageError(msg)
        row = dict(zip(PROPOSAL_COLUMNS, values, strict=True))
        out.append(row | {"field": row["field"].lower()})
    return out


LABEL_DROPPED = "label dropped from aliases"


def _drop_label_aliases(deck: Deck, proposals: list[dict[str, str]], counts: Counter[str]) -> list[dict[str, str]]:
    """Proposals with the entry's label taken out of each proposed alias list, noted on the row.

    Models list the label among the aliases; the label alone then means "no other aliases". The label compared
    against is the one proposed in the same reply, else the entry's own. A proposed label that is already one of
    the entry's aliases fails its own row (`alias_equals_label`), so it is not dropped: that would lose the alias.
    """
    new_labels = {p["id"]: p["proposed"] for p in proposals if p["field"] == "label"}
    out = []
    for p in proposals:
        _, _, rest = p["id"].partition(":")
        concept_id, _, locale = rest.partition(":")
        concept = deck.concept(concept_id)
        entry = concept.locales.get(locale) if concept else None
        proposed = new_labels.get(p["id"])
        if proposed and not (entry and normalize(proposed) in {normalize(a) for a in entry.aliases}):
            label = proposed
        else:
            label = entry.label if entry else ""
        if p["field"] == "aliases" and label and p["proposed"].strip() != NONE:
            aliases = parse_value("aliases", p["proposed"])
            kept = [a for a in aliases if normalize(a) != normalize(label)]
            if len(kept) < len(aliases):
                counts["label_dropped"] += 1
                note = "; ".join(n for n in (LABEL_DROPPED, p["note"]) if n)
                p = p | {"proposed": SEPARATOR.join(kept) or NONE, "note": note}  # noqa: PLW2901
        out.append(p)
    return out


def _conflicts(proposals: list[dict[str, str]]) -> dict[tuple[str, str, str], str]:
    """What other rows propose for the same concept, locale and field, when it differs, by (id, field, proposed).

    `apply` takes the first such row and finds the others stale, so the reviewer has to pick one.
    """
    by_target: dict[tuple[str, str], list[int]] = {}
    for i, p in enumerate(proposals):
        _, _, rest = p["id"].partition(":")
        by_target.setdefault((rest, p["field"]), []).append(i)
    out = {}
    for rows in by_target.values():
        values = {i: parse_value(proposals[i]["field"], proposals[i]["proposed"]) for i in rows}
        for i in rows:
            others = sorted(
                {
                    f"{proposals[j]['id'].partition(':')[0]} proposes {proposals[j]['proposed']}"
                    for j in rows
                    if values[j] != values[i]
                }
            )
            if others:
                out[proposals[i]["id"], proposals[i]["field"], proposals[i]["proposed"]] = "; ".join(others)
    return out


def review_sheet(deck: Deck, proposals: list[dict[str, str]], counts: Counter[str] | None = None) -> str:
    """Merge model proposals into the shared decision CSV; every proposal becomes one row.

    `counts` gets `label_dropped` (alias lists that repeated the label) and `conflicting` (rows another row
    proposes a different value for; marked as warnings).
    """
    counts = Counter() if counts is None else counts
    counts.update(label_dropped=0, conflicting=0)
    proposals = _drop_label_aliases(deck, proposals, counts)
    conflicts = _conflicts(proposals)
    new_labels = {p["id"]: str(parse_value("label", p["proposed"])) for p in proposals if p["field"] == "label"}
    members = {g.id: set(g.members) for g in deck.groups}
    out = io.StringIO()
    writer = csv.DictWriter(out, CSV_COLUMNS, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writeheader()
    for p in proposals:
        group, _, rest = p["id"].partition(":")
        concept_id, _, locale = rest.partition(":")
        field = p["field"]
        concept = deck.concept(concept_id)
        entry = concept.locales.get(locale) if concept else None
        ok = field in FIELDS and locale in deck.locales and concept_id in members.get(group, set())
        row = dict.fromkeys(CSV_COLUMNS, "") | {
            "locale": locale,
            "key": field,
            "proposed": p["proposed"],
            "note": p["note"],
        }
        kind = f"{KIND_PREFIX}{field}"
        if not ok or concept is None:
            found = {"id": f"{p['id']}:{kind}", "kind": kind, "severity": "error", "message": "unknown entry or field"}
        else:
            english = concept.locales.get("en")
            # A new entry's aliases are checked against the label proposed for it in the same reply.
            label = new_labels.get(p["id"]) if entry is None and field == "aliases" else None
            if not p["proposed"]:
                problems = ["proposed is empty"]
            elif label and not try_change(deck, concept_id, locale, "label", label, keep=True):
                problems = try_change(deck, concept_id, locale, field, parse_value(field, p["proposed"]), keep=False)
                del concept.locales[locale]
            else:
                problems = try_change(deck, concept_id, locale, field, parse_value(field, p["proposed"]), keep=False)
            message = "; ".join(problems) or "passes the group checks"
            severity = "error" if problems else "info"
            if (other := conflicts.get((p["id"], p["field"], p["proposed"]))) is not None:
                counts["conflicting"] += 1
                message = f"{message}; another proposal differs: {other}"
                severity = "error" if problems else "warning"
            found = {
                "id": row_id(group, concept_id, locale, field), "kind": kind,
                "severity": severity,
                "source": english.label if english else concept.gloss,
                "target": field_text(entry, field) if entry else MISSING,
                "context": f"group {group}",
                "message": message if entry else f"new entry; {message}",
                "fingerprint": fingerprint(concept_id, locale, entry, field),
            }  # fmt: skip
        writer.writerow({k: escape_cell(v) if k in TEXT_COLUMNS else v for k, v in (row | found).items()})
    return out.getvalue()
