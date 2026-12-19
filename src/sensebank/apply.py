"""Apply reviewer decisions to a deck, accounting for every row.

Mirrors Veriglot's apply semantics (see docs/design.md); the code is separate on purpose.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Literal

from sensebank import decisions
from sensebank.findings import envelope, unescape_cell
from sensebank.model import DeckError, Override, Source
from sensebank.review import (
    MISSING,
    UsageError,
    field_text,
    fingerprint,
    parse_row_id,
    parse_value,
    try_change,
    word_problems,
)
from sensebank.store import CONCEPTS_FILE, DECK_FILE, GROUPS_DIR, load_deck, save_deck

if TYPE_CHECKING:
    from pathlib import Path

    from sensebank.model import Deck
    from sensebank.review import Ref

Status = Literal["applied", "rejected", "skipped"]
REQUIRED = ("id", "fingerprint", "decision")


@dataclass(frozen=True)
class DecisionRow:
    """One reviewer decision as read from the CSV; other columns are ignored."""

    id: str
    fingerprint: str
    decision: str
    proposed: str = ""
    edited: str = ""
    target: str = ""  # the field as the sheet saw it; words already there are not candidates
    source_id: str = ""  # optional trailing column: the entry of each proposed word, or one for all, "; "-separated


@dataclass(frozen=True)
class Outcome:
    """What happened to one row. `reason` is empty when applied."""

    id: str
    status: Status
    reason: str  # declined, undecided, already applied, invalid decision, unknown, stale or invalid
    detail: str = ""
    text: str = ""
    refused: tuple[str, ...] = ()  # words of an applied row left out of the field; `detail` says why


def read_decisions(text: str) -> list[DecisionRow]:
    reader = csv.DictReader(io.StringIO(text))
    if missing := [c for c in REQUIRED if c not in (reader.fieldnames or ())]:
        msg = f"decisions CSV lacks column(s) {', '.join(missing)}"
        raise UsageError(msg)
    return [
        DecisionRow(
            r["id"],
            r["fingerprint"],
            r["decision"] or "",
            unescape_cell(r.get("proposed") or ""),
            unescape_cell(r.get("edited") or ""),
            unescape_cell(r.get("target") or ""),
            unescape_cell(r.get("source_id") or ""),
        )
        for r in reader
    ]


@dataclass(frozen=True)
class _Pending:
    """A row that passed every check but the group checks: what it would set."""

    index: int
    row: DecisionRow
    ref: Ref
    value: str | list[str]
    text: str


def _check(  # noqa: C901, PLR0911 - one return per outcome keeps the order of checks readable
    deck: Deck, index: int, row: DecisionRow, created: set[tuple[str, str]]
) -> Outcome | _Pending:
    """Judge one row without changing the deck: its outcome when it cannot apply, else what it would set."""

    def rejected(reason: str, detail: str, text: str = "") -> Outcome:
        return Outcome(row.id, "rejected", reason, detail, text)

    decision = row.decision.strip().lower()
    if decision == "reject":
        return Outcome(row.id, "skipped", "declined")
    if not decision:
        return Outcome(row.id, "skipped", "undecided")
    if decision not in {"accept", "edit"}:
        return rejected("invalid decision", f"decision {row.decision!r} is not accept, edit, reject or empty")
    text = row.proposed if decision == "accept" else row.edited
    if not text.strip():
        return rejected(
            "invalid", f"{decision} needs text in the {'proposed' if decision == 'accept' else 'edited'} column"
        )
    if source_ids(row) is None:
        return rejected("invalid", "source_id needs one id, or one per proposed word separated by '; '", text)
    ref = parse_row_id(row.id)
    group = next((g for g in deck.groups if ref and g.id == ref.group), None)
    concept = deck.concept(ref.concept) if ref else None
    if (
        ref is None or group is None or concept is None or ref.locale not in deck.locales
        or concept.id not in group.members
    ):  # fmt: skip
        return rejected("unknown", f"no review entry {row.id!r} in this deck", text)
    entry = concept.locales.get(ref.locale)  # None: the row creates the entry
    value = parse_value(ref.field, text)
    if ref.field == "label" and not value:
        return rejected("invalid", "label is empty", text)
    if entry and value == (entry.label if ref.field == "label" else entry.aliases):
        return Outcome(row.id, "skipped", "already applied", text=text)
    seen = None if (concept.id, ref.locale) in created else entry  # as the review saw it
    if fingerprint(concept.id, ref.locale, seen, ref.field) != row.fingerprint:
        return rejected("stale", "the entry changed after the review", text)
    return _Pending(index, row, ref, value, text)


def _change(
    deck: Deck, parts: list[_Pending], source: Source
) -> tuple[list[str], dict[str, list[str]], tuple[str, list[str]] | None]:
    """Set the fields of `parts`, one row or a label and an aliases row of one entry, as one change.

    When that fails, the aliases new to the entry are tried one at a time and a refused one is left out, so one
    word no longer costs the rest of its row; an aliases row alone whose every new alias is refused fails whole,
    and so does a pair whose aliases row keeps the old label that the alias checks refuse.
    Returns the problems (the deck is unchanged when there are any), the refused words with theirs, and the
    entry's label and aliases before the change (None when nothing changed). Problems with refused words mean the
    pair must not be tried row by row either.
    """
    ref = parts[0].ref
    concept = deck.concept(ref.concept)
    assert concept is not None  # noqa: S101 - _check found it
    entry = concept.locales.get(ref.locale)
    old = (entry.label, list(entry.aliases)) if entry else ("", [])
    wants = {p.ref.field: p.value for p in parts}

    def attempt(fields: dict[str, str | list[str]], *, keep: bool) -> list[str]:
        (field, value), *rest = fields.items()
        return try_change(deck, concept.id, ref.locale, field, value, keep=keep, source=source, also=dict(rest))

    if not (problems := attempt(wants, keep=True)):
        return [], {}, old
    aliases = wants.get("aliases")
    if not isinstance(aliases, list) or attempt(wants | {"aliases": [w for w in aliases if w in old[1]]}, keep=False):
        return problems, {}, None
    kept, refused = set(old[1]), {}
    new = [w for w in aliases if w not in old[1]]
    for word in new:
        if why := attempt(wants | {"aliases": [w for w in aliases if w in kept or w == word]}, keep=False):
            refused[word] = why
        else:
            kept.add(word)
    if wants.keys() == {"aliases"} and new and len(refused) == len(new):  # its drops alone were not accepted
        return problems, {}, None
    if len(wants) > 1 and old[0] in refused:  # without it the old label would leave the entry: whole or not at all
        why = "; ".join(refused[old[0]])
        return [f"keeps the old label {old[0]!r} as an alias, which is refused: {why}"], refused, None
    final = [w for w in aliases if w in kept]
    if problems := attempt(wants | {"aliases": final}, keep=True):  # passed above, so only a bug lands here
        return problems, {}, None
    return [], refused, old


def _strands(deck: Deck, part: _Pending, label: DecisionRow) -> Outcome | None:
    """Reject an aliases row that drops the word its label row moves to the label when that label row did not apply."""
    text = label.proposed if label.decision.strip().lower() == "accept" else label.edited
    word = str(parse_value("label", text)) if text.strip() else ""
    concept = deck.concept(part.ref.concept)
    entry = concept.locales.get(part.ref.locale) if concept else None
    if not word or entry is None or word not in entry.aliases or word in part.value:
        return None
    detail = f"drops {word!r}, which its label row moves to the label, and that row did not apply"
    return Outcome(part.row.id, "rejected", "invalid", detail, part.text)


def _settle(
    deck: Deck, parts: list[_Pending], source: Source, review: Source, created: set[tuple[str, str]]
) -> list[tuple[int, Outcome]]:
    """Apply `parts` together; a pair that cannot apply together is tried row by row."""
    ref = parts[0].ref
    concept = deck.concept(ref.concept)
    assert concept is not None  # noqa: S101 - _check found it
    missing = ref.locale not in concept.locales
    problems, refused, old = _change(deck, parts, source)
    if old is None and len(parts) > 1 and not refused:
        return _settle_apart(deck, parts, source, review, created)
    if old is None:
        return [(p.index, Outcome(p.row.id, "rejected", "invalid", "; ".join(problems), p.text)) for p in parts]
    if missing:
        created.add((concept.id, ref.locale))
    entry = concept.locales[ref.locale]
    proposed = {w for p in parts for w in _words(p.ref.field, p.row.proposed)}
    old_label, old_aliases = old
    for word in {old_label, *old_aliases} - set(entry.words):  # a word that left takes its override along
        entry.overrides.pop(word, None)
    for word in set(entry.words) - {old_label, *old_aliases}:
        origin = source if word in proposed else review
        deck.sources.setdefault(origin.id, origin)
        if origin.id == entry.source and entry.review == "accepted":
            entry.overrides.pop(word, None)
        else:
            entry.overrides[word] = Override(source=origin.id, review="accepted")
    detail = "; ".join(why for words in refused.values() for why in words)

    def outcome(p: _Pending) -> Outcome:
        if p.ref.field == "label":
            return Outcome(p.row.id, "applied", "", text=field_text(entry, "label"))
        if refused and entry.aliases == old_aliases:  # its partner applied, but nothing of this row did
            return Outcome(p.row.id, "rejected", "invalid", detail, p.text)
        return Outcome(p.row.id, "applied", "", detail, field_text(entry, "aliases"), tuple(refused))

    return [(p.index, outcome(p)) for p in parts]


def _settle_apart(
    deck: Deck, parts: list[_Pending], source: Source, review: Source, created: set[tuple[str, str]]
) -> list[tuple[int, Outcome]]:
    """Apply a pair that cannot apply together row by row, the label first; a swap applies whole or not at all."""
    label, aliases = sorted(parts, key=lambda p: p.ref.field != "label")
    done = _settle(deck, [label], source, review, created)
    if done[0][1].status == "rejected" and (stop := _strands(deck, aliases, label.row)):
        return [*done, (aliases.index, stop)]
    return done + _settle(deck, [aliases], source, review, created)


def _creates_aliases(deck: Deck, row: DecisionRow) -> bool:
    ref = parse_row_id(row.id)
    concept = deck.concept(ref.concept) if ref else None
    return bool(ref and concept and ref.field == "aliases" and ref.locale not in concept.locales)


def _words(field: str, text: str) -> list[str]:
    value = parse_value(field, text)
    return [value] if isinstance(value, str) else value


def candidates(row: DecisionRow) -> list[str]:
    """The proposed words the sheet did not already show in the field."""
    ref = parse_row_id(row.id)
    if ref is None:
        return []
    before = [] if row.target in {"", MISSING} else _words(ref.field, row.target)
    # A word no deck can hold (odd whitespace, `;`) is no candidate; its row is rejected as invalid.
    return [w for w in _words(ref.field, row.proposed) if w and w not in before and not word_problems(w)]


def dropped(row: DecisionRow) -> list[str]:
    """The aliases the sheet showed that the proposal leaves out: a verdict on each is logged too."""
    ref = parse_row_id(row.id)
    if ref is None or ref.field != "aliases" or row.target in {"", MISSING}:
        return []
    kept = _words(ref.field, row.proposed)
    return [w for w in _words(ref.field, row.target) if w not in kept]


def source_ids(row: DecisionRow) -> dict[str, str] | None:
    """Proposed word to the entry it came from, per the sheet's `source_id`; None when the count fits no word."""
    ref = parse_row_id(row.id)
    if not row.source_id.strip() or ref is None:
        return {}
    ids = [i.strip() for i in row.source_id.split(";")]
    words = _words(ref.field, row.proposed)
    if len(ids) == 1:
        return dict.fromkeys(words, ids[0])
    if len(ids) != len(words):
        return None
    return {w: i for w, i in zip(words, ids, strict=True) if i}


def _partner(
    deck: Deck,
    found: _Pending,
    order: list[tuple[int, DecisionRow]],
    outcomes: dict[int, Outcome],
    created: set[tuple[str, str]],
) -> tuple[list[_Pending], DecisionRow | None]:
    """`found` with its partner, and the entry's rejected label row when `found` is left alone.

    The partner is the entry's first decided row not judged yet for the other field, so a label and an alias can swap
    a word; a partner that cannot apply gets its outcome in `outcomes`.
    """
    failed_label = None
    for j, other in order:
        ref = parse_row_id(other.id)
        if j == found.index or ref is None or other.decision.strip().lower() not in {"accept", "edit"}:
            continue
        if (ref.concept, ref.locale) != (found.ref.concept, found.ref.locale) or ref.field == found.ref.field:
            continue
        partner = outcomes.get(j) or _check(deck, j, other, created)
        if isinstance(partner, Outcome):
            if partner.status == "rejected" and ref.field == "label":
                failed_label = other
            if j in outcomes:  # judged before: look on for one not judged yet
                continue
            outcomes[j] = partner
            return [found], failed_label
        return [found, partner], None
    return [found], failed_label


def apply_decisions(deck: Deck, rows: list[DecisionRow], source: Source, review: Source | None = None) -> list[Outcome]:
    """Apply rows to `deck` (in memory); outcomes come in sheet order. Each row sees the text left by earlier rows.

    A word that breaks a group check is left out and the rest of its row applies (`Outcome.refused`). A label row
    and an aliases row of one entry apply as one change, so a word can move between the label and the aliases.

    An aliases row for an entry that does not exist yet waits until the end, so its label row creates the entry
    first, whatever order the sheet has. A new word keeps `source`, where the candidates came from, unless the
    reviewer wrote it (`edit` text that was not proposed): then `review` is its source.
    """
    review = review or source
    outcomes: dict[int, Outcome] = {}
    created: set[tuple[str, str]] = set()
    order = sorted(enumerate(rows), key=lambda ir: _creates_aliases(deck, ir[1]))
    for i, row in order:
        if i in outcomes:  # judged as the partner of an earlier row
            continue
        found = _check(deck, i, row, created)
        if isinstance(found, Outcome):
            outcomes[i] = found
            continue
        parts, failed_label = _partner(deck, found, order, outcomes, created)
        if failed_label and (stop := _strands(deck, found, failed_label)):  # a swap applies whole or not at all
            outcomes[i] = stop
            continue
        outcomes.update(_settle(deck, parts, source, review, created))
    return [outcomes[i] for i in range(len(rows))]


def _entry_id(origin: Source, review: Source, reviewer: str) -> str:
    """What the contract's `source_id` can name for a word from `origin`: its url, or the reviewer who wrote it."""
    if origin.url:
        return origin.url
    return reviewer if origin is review else origin.id


def log_lines(
    deck: Deck, rows: list[DecisionRow], outcomes: list[Outcome], *, source: Source, review: Source,
    reviewer: str, date: str, justification: str, prompt: str | None, model: str | None = None,
) -> list[dict[str, object]]:  # fmt: skip
    """One decision-log line per candidate or dropped word and row, without record ids, in sheet order.

    `model` is the model that proposed the candidates (`mapping_tool`); words the reviewer wrote are the reviewer's.
    """
    lines: list[dict[str, object]] = []
    for row, outcome in zip(rows, outcomes, strict=True):
        ref = parse_row_id(row.id)
        if ref is None:
            continue
        concept = deck.concept(ref.concept)
        edited = _words(ref.field, row.edited) if row.edited.strip() else []
        unapplied = outcome.status == "rejected" and outcome.reason != "invalid decision"
        # Only a word the reviewer accepted can fail to apply; a word they turned down was never going in.
        ids = source_ids(row) or {}
        judged = [(w, v, a, False) for w, v, a in decisions.verdicts(row.decision, candidates(row), edited)]
        judged += [(w, v, False, True) for w, v in decisions.drop_verdicts(row.decision, dropped(row), edited)]
        for word, verdict, authored, drop in judged:
            origin = review if authored or source is review else source
            line: dict[str, object] = {
                "subject_id": ref.concept, "predicate_id": decisions.PREDICATES[ref.field],
                "object_type": "rdfs literal", "object_label": word, "label_language": ref.locale, "source": origin.id,
                "source_id": (not authored and not drop and ids.get(word)) or _entry_id(origin, review, reviewer),
                "source_license": origin.licence,
                "mapping_justification": decisions.AUTHORED if authored else justification,
            }  # fmt: skip
            if concept is not None:
                line["subject_label"] = concept.gloss
            if origin is review and reviewer.startswith("orcid:"):
                line["author_id"] = reviewer
            if origin.url.startswith(("http://", "https://")):
                line["mapping_provider"] = origin.url
            if model and origin is not review:
                line["mapping_tool"] = model
            line |= {"reviewer_id": reviewer, "reviewer_agreement": verdict, "review_date": date}
            if prompt:
                line["prompt_sha256"] = prompt
            missed = verdict == 1 and (unapplied or word in outcome.refused)
            notes = [decisions.DROP] * drop + [f"not applied: {outcome.reason or 'invalid'}"] * missed
            if notes:
                line["comment"] = "; ".join(notes)
            lines.append(line)
    return lines


def _snapshot(directory: Path) -> dict[str, bytes]:
    """Every file `save_deck` writes, and the group listing it prunes by."""
    names = [
        DECK_FILE,
        CONCEPTS_FILE,
        *sorted(p.relative_to(directory).as_posix() for p in (directory / GROUPS_DIR).glob("*.yaml")),
    ]
    return {n: (directory / n).read_bytes() for n in names}


def _check_run(reviewer: str, justification: str, prompt: str | None) -> bool:
    """Refuse a reviewer id or justification the log cannot hold; True for a model reviewer."""
    if not decisions.REVIEWER.fullmatch(reviewer):
        msg = f"reviewer {reviewer!r} must be orcid:<ORCID> for a person or model:<id> for a model"
        raise UsageError(msg, "set --reviewer or SENSEBANK_REVIEWER")
    if not decisions.JUSTIFICATION.fullmatch(justification):
        msg = f"--justification {justification!r} is not a SEMAPV matching term"
        raise UsageError(msg)
    if reviewer.startswith("model:") and prompt is None:
        msg = "a model reviewer needs --prompt, the request file it was given, for the prompt hash"
        raise UsageError(msg)
    return reviewer.startswith("model:")


def _candidate_source(
    deck: Deck, proposer: str | None, review: Source, *, model: bool, proposer_model: str | None
) -> Source:
    """The deck source named by `proposer`, else the review; refused when the log could name no provider."""
    if proposer_model is not None and not decisions.MODEL.fullmatch(proposer_model):
        msg = f"--proposer-model {proposer_model!r} must be model:<id>"
        raise UsageError(msg)
    if proposer is None and proposer_model is not None:
        msg = "--proposer-model needs --proposer: the log names that source's url as the mapping provider"
        raise UsageError(msg, "add the model card (https url, licence) as a deck source if the model is the source")
    if proposer is None:
        if model:
            msg = "a model reviewer needs --proposer: the log cannot name it as the author of the candidates"
            raise UsageError(msg)
        return review
    if proposer not in deck.sources:
        msg = f"--proposer {proposer!r} is not a source of this deck ({', '.join(deck.sources)})"
        raise UsageError(msg, "add the source, with its licence and url, to deck.yaml first")
    source = deck.sources[proposer]
    if not source.url.startswith(("http://", "https://")):
        msg = f"source {proposer!r} needs an http(s) url: the decision log names it as the mapping provider"
        raise UsageError(msg)
    return source


def apply_file(
    directory: Path, rows: list[DecisionRow], *, reviewer: str, date: str, dry_run: bool, proposer: str | None = None,
    justification: str = decisions.DEFAULT_JUSTIFICATION, prompt: str | None = None, proposer_model: str | None = None,
) -> tuple[list[Outcome], bool, Path | None]:  # fmt: skip
    """Load, apply, log every verdict and save once if anything changed.

    `reviewer` is an `orcid:` or `model:` id; a model reviewer needs `prompt`, the request it was given. `proposer`
    names the deck source the candidates came from; without it the reviewer stands as their source. `proposer_model`
    (`model:<id>`, needs `proposer`) is the model that picked them, logged as `mapping_tool`. Returns the
    outcomes, whether deck files were written, and the log written (None on a dry run or with no verdicts).
    """
    model = _check_run(reviewer, justification, prompt)
    try:
        snapshot = _snapshot(directory)
    except OSError as err:
        msg = f"cannot read deck {directory}: {err}"
        raise DeckError(msg) from err
    deck = load_deck(directory)
    review = Source(f"review-{date}-{decisions.slug(reviewer)}", f"review {date} {reviewer}", "unspecified", date)
    if (known := deck.sources.get(review.id)) and known.name != review.name:
        msg = f"source id {review.id!r} already names {known.name!r}; pick another --reviewer or --date"
        raise DeckError(msg)
    source = _candidate_source(deck, proposer, review, model=model, proposer_model=proposer_model)
    sha = None
    if prompt is not None and (sha := decisions.prompt_sha256(prompt)) is None:
        msg = "the --prompt file has no `sensebank request` header with a sha256"
        raise UsageError(msg)
    outcomes = apply_decisions(deck, rows, source, review)
    lines = log_lines(deck, rows, outcomes, source=source, review=review, reviewer=reviewer, date=date,
                      justification=justification, prompt=sha if model else None, model=proposer_model)  # fmt: skip
    if model and (
        authored := sorted({str(x["object_label"]) for x in lines if x["mapping_justification"] == decisions.AUTHORED})
    ):
        msg = f"a model reviewer cannot write words ({', '.join(authored)}): the log would name no author for them"
        raise DeckError(msg)
    changed = any(o.status == "applied" for o in outcomes)
    if dry_run:
        return outcomes, False, None
    if changed and _snapshot(directory) != snapshot:
        msg = f"{directory} changed on disk while the decisions were checked; nothing written"
        raise DeckError(msg)
    # The log goes first: its verdicts hold whether or not the deck save then succeeds.
    log = decisions.write_log(directory, date, reviewer, lines) if lines else None
    if changed:
        save_deck(deck, directory)
    return outcomes, changed, log


def to_json(outcomes: list[Outcome], *, dry_run: bool, written: bool, log: Path | None = None) -> str:
    return envelope("apply", {
        "dry_run": dry_run,
        "written": written,
        "log": log.as_posix() if log else None,
        "summary": {"applied": 0, "rejected": 0, "skipped": 0} | dict(Counter(o.status for o in outcomes)),
        "outcomes": [asdict(o) for o in outcomes],
    })  # fmt: skip


def to_text(outcomes: list[Outcome], *, dry_run: bool, written: bool, log: Path | None = None) -> str:
    verb = "would apply" if dry_run else "applied"
    lines = []
    for o in outcomes:
        label = verb if o.status == "applied" else f"{o.status}: {o.reason}"
        shown = f" -> {o.text}" if o.status == "applied" else ""
        if o.refused:
            shown += f"  (refused {', '.join(o.refused)})"
        if o.detail:
            shown += f"  ({o.detail})"
        lines.append(f"{label}  {o.id}{shown}")
    counts = Counter(o.status for o in outcomes)
    tail = ("written" if written else "nothing written") + (f"; log {log.as_posix()}" if log else "")
    lines.append(f"{counts['applied']} {verb}, {counts['rejected']} rejected, {counts['skipped']} skipped ({tail})")
    return "\n".join(lines) + "\n"
