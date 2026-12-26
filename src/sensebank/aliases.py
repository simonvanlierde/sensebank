"""Write reviewed aliases as alias side files and decision logs (the alias-layer contract, alias_contract/SOURCE).

Input is a deck's decision log, the lines `apply` writes (`decisions.py`): one verdict on one candidate per line,
`subject_id` the deck concept, `label_language` the deck locale, `source` the deck source whose licence picks the
layer and whose `url` is the `mapping_provider`, `source_id` the entry the word came from. A verdict on a label
(`skos:prefLabel`) becomes a `kind: pref` row, a preferred label in another language than the scheme's English;
one in English or from a CC BY-SA source has no place in the side files and is skipped. Verdicts on a proposed
drop (`comment` starting `proposed drop`) are skipped too: they measure agreement, not an alias to add. A verdict
on a row `apply` did not apply (`comment` starting `not applied`) is logged but changes no side file.

Every other verdict becomes one log line, rejected and unsure ones included, in
`<layer>/decisions/<date>-<batch>.jsonl`.
An accepted verdict adds an `accepted` row to `<layer>/<lang>.yaml` and an unsure one a `proposed` row; a reject
removes the candidate's row. Within one batch the last verdict on a candidate decides its row.
A source licensed CC BY-SA 4.0 goes only to the `kaikki` layer; a CC0 source to `wikidata` when its url is on
wikidata.org and to `curated` otherwise. Any other licence has no layer and is refused, and so is a Wiktionary or
kaikki.org word (by source url or `source_id`) headed for a CC0 layer: a mislabelled source cannot launder it.
"""

from __future__ import annotations

import itertools
import json
import re
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from jsonschema import Draft202012Validator

from sensebank import decisions
from sensebank.match import fold
from sensebank.store import dump_yaml

if TYPE_CHECKING:
    from jsonschema.protocols import Validator

    from sensebank.model import Deck, Source

CONTRACT = Path(__file__).parent / "alias_contract"
PREDICATES = {"alt": "skos:altLabel", "hidden": "skos:hiddenLabel", "pref": "skos:prefLabel"}
KINDS = {v: k for k, v in PREDICATES.items()}
SCHEME_LANG = "en"  # the scheme YAML holds the English labels; side files hold no English pref
NOT_APPLIED = "not applied"
PASSED_ON = (
    "author_id", "mapping_tool", "mapping_tool_version", "confidence", "prompt_sha256", "reviewer_label", "comment",
)  # fmt: skip
BATCH = re.compile(r"[a-z0-9][a-z0-9-]*")
WIKTIONARY = re.compile(r"(https?://([a-z.]+\.)?(wiktionary|kaikki)\.org/|(wikt|wiktionary|kaikki):)")


class AliasError(ValueError):
    """The verdicts or the existing side files break the contract; nothing was written."""


@cache
def validator(name: str) -> Validator:
    schema = json.loads((CONTRACT / f"{name}.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def read_alias_file(path: Path) -> dict[str, Any]:
    """A side file as the schema sees it: through JSON, so YAML dates become ISO strings."""
    return json.loads(json.dumps(yaml.safe_load(path.read_text(encoding="utf-8")), default=str))


def canonical_lang(tag: str) -> str:
    """BCP 47 canonical case: `en-gb` is `en-GB`, `sr-latn` is `sr-Latn`."""
    head, *rest = tag.split("-")
    return "-".join([head.lower(), *(p.title() if len(p) == 4 else p.upper() if len(p) == 2 else p for p in rest)])


def curie(iri: str) -> str:
    """`<scheme slug>:<local id>` from the last two IRI segments, as the side files name concepts."""
    head, _, local = iri.rstrip("/#").replace("#", "/").rpartition("/")
    return f"{head.rpartition('/')[2]}:{local}"


def layer_of(source: Source) -> str | None:
    if source.licence == "CC-BY-SA-4.0":
        return "kaikki"
    if source.licence == "CC0-1.0":
        return "wikidata" if re.match(r"https?://([a-z.]+\.)?wikidata\.org/", source.url) else "curated"
    return None


def read_verdicts(text: str) -> list[dict[str, Any]]:
    try:
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    except json.JSONDecodeError as err:
        msg = f"verdicts: line {err.lineno}: {err.msg}"
        raise AliasError(msg) from err
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            msg = f"verdicts line {n}: expected an object"
            raise AliasError(msg)
    return rows


def _log_line(
    deck: Deck, v: dict[str, Any], where: str, layers: dict[str, list[dict[str, Any]]]
) -> tuple[str, dict] | None:
    """The contract's log line for deck-log line `v` and its layer, None for a label or drop verdict.

    Raises AliasError on a line that is no deck-log line, or on anything the deck contradicts.
    """
    if errors := [e.message for e in decisions.validator().iter_errors(v)]:
        msg = f"{where}: {'; '.join(errors)}"
        raise AliasError(msg)
    if decisions.is_drop(v):
        return None
    pref = v["predicate_id"] == PREDICATES["pref"]
    concept = deck.concept(v["subject_id"])
    if concept is None or not concept.iri:
        msg = f"{where}: no concept {v['subject_id']!r} with an IRI in the deck (import it with import-skos)"
        raise AliasError(msg)
    source = deck.sources.get(v["source"])
    layer = layer_of(source) if source else None
    if source is None or layer is None:
        msg = f"{where}: source {v['source']!r} is not in the deck or its licence has no alias layer"
        raise AliasError(msg)
    lang = v["label_language"]
    if pref and (layer == "kaikki" or canonical_lang(lang).split("-")[0] == SCHEME_LANG):
        return None
    if layer != "kaikki" and any(WIKTIONARY.match(x) for x in (source.url, v["source_id"])):
        msg = f"{where}: a Wiktionary word is CC BY-SA 4.0 and goes only to the kaikki layer, not {layer}"
        raise AliasError(msg)
    label = v["object_label"]
    entry = concept.locales.get(lang)
    same = entry is not None and fold(label, deck.rules.normaliser) == fold(entry.label, deck.rules.normaliser)
    if not pref and same:
        msg = f"{where}: {label!r} is the entry's label, not an alias"
        raise AliasError(msg)
    applied = not v.get("comment", "").startswith(NOT_APPLIED)
    if applied and pref and v["reviewer_agreement"] == 1 and (entry is None or label != entry.label):
        msg = f"{where}: accepted {label!r} is not the label of {concept.id}/{lang}; apply the review first"
        raise AliasError(msg)
    if applied and not pref and v["reviewer_agreement"] == 1 and (entry is None or label not in entry.aliases):
        msg = f"{where}: accepted {label!r} is not an alias of {concept.id}/{lang}; apply the review first"
        raise AliasError(msg)
    scheme = deck.sources.get(entry.source) if entry else None
    line = {
        "record_id": "",  # set by the caller once the line's place in its log is known
        "subject_id": curie(concept.iri),
        "subject_label": concept.locales["en"].label if "en" in concept.locales else concept.gloss,
        "subject_source_version": scheme.snapshot if scheme else "",
        "predicate_id": v["predicate_id"],
        "object_type": "rdfs literal",
        "object_label": label,
        "label_language": canonical_lang(lang),
        "source_id": v["source_id"],
        "source_license": source.licence,
        "mapping_justification": v["mapping_justification"],
        "mapping_provider": source.url,
        **{k: v[k] for k in PASSED_ON if k in v},
        "reviewer_id": v["reviewer_id"],
        "reviewer_agreement": v["reviewer_agreement"],
        "review_date": v["review_date"],
    }
    line = {k: val for k, val in line.items() if val != ""}
    layers.setdefault(layer, []).append(line)
    return layer, line


def export_aliases(
    deck: Deck, verdicts: list[dict[str, Any]], out: Path, *, batch: str, date: str
) -> tuple[dict[Path, str], dict[str, int]]:
    """The files to write under `out` (side files merged with what is there, new logs) and counts.

    Validates every file against the vendored schemas first; raises AliasError and returns nothing on any problem.
    """
    if not BATCH.fullmatch(batch):
        msg = f"batch {batch!r} must match {BATCH.pattern}"
        raise AliasError(msg)
    layers: dict[str, list[dict[str, Any]]] = {}
    stem = f"{date}-{batch}"
    errors: list[str] = []
    counts = {"verdicts": len(verdicts), "accepted": 0, "proposed": 0, "rejected": 0, "labels_skipped": 0}
    for n, v in enumerate(verdicts, 1):
        if (found := _log_line(deck, v, f"verdicts line {n}", layers)) is None:
            skipped = "drops_skipped" if decisions.is_drop(v) else "labels_skipped"
            counts[skipped] = counts.get(skipped, 0) + 1
            continue
        layer, line = found
        line["record_id"] = f"{layer}/{stem}/{len(layers[layer])}"
        errors += [f"verdicts line {n}: {e.message}" for e in validator("alias-decision").iter_errors(line)]
    files: dict[Path, str] = {}
    sides: dict[Path, dict[str, Any]] = {}
    for layer, lines in sorted(layers.items()):
        log = out / layer / "decisions" / f"{stem}.jsonl"
        if log.exists():
            errors.append(f"{log} exists: a decision log is written once, pick another --batch")
        files[log] = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
        for line in lines:
            path = out / layer / f"{line['label_language']}.yaml"
            if path not in sides:
                new = {"layer": layer, "license": line["source_license"], "aliases": []}
                sides[path] = read_alias_file(path) if path.exists() else new
            _merge(sides[path], line, counts)
    for path, data in sides.items():
        errors += [f"{path}: {e.message}" for e in validator("alias-file").iter_errors(data)]
        # shortcut: only the leading comment block of an existing side file survives a rewrite
        files[path] = _header(path) + dump_yaml(data)
    if errors:
        raise AliasError("; ".join(errors))
    counts["files"] = len(files)
    return files, counts


def _header(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True) if path.exists() else []
    return "".join(itertools.takewhile(lambda line: line.startswith("#"), lines))


def _merge(data: dict[str, Any], line: dict[str, Any], counts: dict[str, int]) -> None:
    """Apply one verdict to a side file's rows: accept or keep proposed in place, or drop on reject."""
    if line.get("comment", "").startswith(NOT_APPLIED):
        counts["not_applied"] = counts.get("not_applied", 0) + 1
        return
    kind = KINDS[line["predicate_id"]]
    key = (line["subject_id"], line["object_label"], kind)
    rows = [r for r in data["aliases"] if (r["concept"], r["label"], r["kind"]) != key]
    if kind == "pref" and line["reviewer_agreement"] == 1:  # one preferred label per concept and language
        rows = [r for r in rows if (r["concept"], r["kind"]) != (line["subject_id"], "pref")]
    at = next((i for i, r in enumerate(data["aliases"]) if (r["concept"], r["label"], r["kind"]) == key), len(rows))
    agreement = line["reviewer_agreement"]
    counts[{1: "accepted", 0: "proposed", -1: "rejected"}.get(agreement, "rejected")] += 1
    if agreement in (0, 1):
        row = {
            "concept": line["subject_id"], "label": line["object_label"], "kind": kind,
            "lang": line["label_language"], "source": {"id": line["source_id"], "license": line["source_license"]},
            "status": "accepted" if agreement == 1 else "proposed",
        }  # fmt: skip
        if agreement == 1:
            row["reviewer"] = line["reviewer_id"]
        row["date"] = line["review_date"]
        if agreement == 1:
            row["record_id"] = line["record_id"]
        rows.insert(at, row)
    data["aliases"] = rows


def write(files: dict[Path, str]) -> None:
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
