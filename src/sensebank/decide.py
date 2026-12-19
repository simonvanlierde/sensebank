"""Turn a reviewer's reply on outside candidates into a decided review sheet.

`request --candidates` shows each entry's candidates (a reply-format CSV with `source_id`), and the reviewer answers
by keeping some of them in its reply. Here every candidate becomes a proposal with the decision the reply implies:
a candidate label the reply keeps as the label is accepted, one it does not is rejected; the alias candidates are
accepted, rejected or edited down to the ones the reply keeps. When the reply picks an alias candidate as the label,
that candidate gets its own accepted label row and the candidate label it passed over is judged as an alias. A word
in the reply that is no candidate is not proposed: the reviewer cannot add words this way.
"""

from __future__ import annotations

import csv
import io
from typing import TYPE_CHECKING

from sensebank.findings import escape_cell
from sensebank.review import NONE, SEPARATOR, parse_value, review_sheet

if TYPE_CHECKING:
    from sensebank.model import Deck


def _words(field: str, text: str) -> list[str]:
    if text.strip() in {"", NONE}:
        return []
    value = parse_value(field, text)
    return [value] if isinstance(value, str) else value


def _candidates(rows: list[dict[str, str]]) -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for r in rows:
        entry = out.setdefault(r["id"], {"label": "", "aliases": [], "source_id": r["source_id"]})
        if r["field"] == "label":
            entry["label"] = str(parse_value("label", r["proposed"]))
        elif r["field"] == "aliases":
            entry["aliases"] = _words("aliases", r["proposed"])
    return out


def _alias_verdict(offered: list[str], kept: list[str], have: list[str]) -> tuple[str, str]:
    if kept == offered:
        return "accept", ""
    if not kept:
        return "reject", ""
    return "edit", SEPARATOR.join(have + kept)


def decide(
    deck: Deck, candidate_rows: list[dict[str, str]], reply_rows: list[dict[str, str]]
) -> tuple[str, dict[str, int], list[str]]:
    """The decided sheet, its counts, and the reply's words that are no candidate (`<entry id>: <word>`)."""
    candidates = _candidates(candidate_rows)
    reply: dict[str, dict[str, list[str]]] = {}
    for r in reply_rows:  # a repeated id and field: the last row counts
        reply.setdefault(r["id"], {})[r["field"]] = _words(r["field"], r["proposed"])
    proposals: list[dict[str, str]] = []
    verdicts: list[tuple[str, str]] = []
    strays: list[str] = []
    counts = {"entries": len(candidates), "entries_without_reply": 0, "labels_switched": 0}
    counts["reply_ids_not_candidates"] = len(set(reply) - set(candidates))

    def propose(
        ident: str, field: str, proposed: list[str], source_id: str, verdict: tuple[str, str], note: str = ""
    ) -> None:
        proposals.append({"id": ident, "field": field, "proposed": SEPARATOR.join(proposed) or NONE,
                          "source_id": source_id, "note": note})  # fmt: skip
        verdicts.append(verdict)

    for ident, c in candidates.items():
        label, aliases, qid = str(c["label"]), list(c["aliases"]), str(c["source_id"])  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
        if ident not in reply:
            counts["entries_without_reply"] += 1
        said = reply.get(ident, {})
        pool = [label, *aliases] if label else aliases
        strays += [f"{ident}: {w}" for w in said.get("label", []) + said.get("aliases", []) if w not in pool]
        picked = next((w for w in said.get("label", []) if w in pool), "")
        if label:
            propose(ident, "label", [label], qid, ("accept" if picked == label else "reject", ""))
        if picked and picked != label:
            counts["labels_switched"] += 1
            propose(ident, "label", [picked], qid, ("accept", ""), "the reply picked this candidate as the label")
        # A candidate label the reply passed over is still a candidate alias.
        offered = [w for w in ([label] if label and picked != label else []) + aliases if w != picked]
        if not offered:
            continue
        concept_id, _, locale = ident.partition(":")[2].partition(":")
        concept = deck.concept(concept_id)
        entry = concept.locales.get(locale) if concept else None
        have = [a for a in (entry.aliases if entry else []) if a not in offered]  # kept as they are
        verdict = _alias_verdict(offered, [w for w in offered if w in said.get("aliases", [])], have)
        propose(ident, "aliases", have + offered, qid, verdict)
    reader = csv.DictReader(io.StringIO(review_sheet(deck, proposals)))
    rows = list(reader)
    out = io.StringIO()
    writer = csv.DictWriter(out, reader.fieldnames or [], quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writeheader()
    for row, (decision, edited) in zip(rows, verdicts, strict=True):  # review_sheet keeps one row per proposal
        writer.writerow(row | {"decision": decision, "edited": escape_cell(edited)})
    counts["rows"] = len(rows)
    counts["not_candidates"] = len(strays)
    return out.getvalue(), counts, strays
