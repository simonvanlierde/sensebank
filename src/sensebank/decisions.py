"""The decision log: one JSON Lines file per `apply` run, one line per candidate word and rater.

Lines follow the alias-decision contract that sensebank shares with r9lab-vocabulary (`alias_contract/`, copied
unchanged; see its `SOURCE`). Four fields there are tied to that repo's vocabulary tree, so a deck's log relaxes
exactly those: `record_id` has no layer prefix, `subject_id` is the deck's concept id, and `source_license` is any
licence a deck source names, so a label row's verdict is logged as `skos:prefLabel` whatever its source's licence
(`export-aliases` keeps a CC BY-SA label out of the side files). One field is added and
required: `source`, the key of the word's source in `deck.yaml`. Everything else, the reviewer id forms, the
verdicts, the justification terms and the closed field set, is checked as the contract says.

`export-aliases` reads these lines and writes the contract's own logs and side files (`aliases.py`).
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import Counter
from functools import cache
from itertools import combinations, count
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sensebank.model import SLUG, DeckError

if TYPE_CHECKING:
    from collections.abc import Iterable

    from jsonschema.protocols import Validator

CONTRACT = Path(__file__).parent / "alias_contract"
LOG_DIR = "decisions"  # inside the deck directory
DEFAULT_JUSTIFICATION = "semapv:UnspecifiedMatching"
AUTHORED = "semapv:ManualMappingCuration"  # a word the reviewer wrote in `edited`
PREDICATES = {"label": "skos:prefLabel", "aliases": "skos:altLabel"}
DROP = "proposed drop"  # `comment` of a verdict on a word the proposer wants removed: 1 agrees it goes
MODEL = re.compile(r"model:[A-Za-z0-9._-]+")


@cache
def contract_schema() -> dict[str, Any]:
    return json.loads((CONTRACT / "alias-decision.schema.json").read_text(encoding="utf-8"))


@cache
def validator() -> Validator:
    """The contract with the deck-side relaxations named in the module docstring."""
    schema = copy.deepcopy(contract_schema())
    props = schema["properties"]
    props["record_id"]["pattern"] = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}-[a-z0-9-]+/[1-9][0-9]*$"
    props["subject_id"] = {"description": "The deck's concept id.", "type": "string", "pattern": f"^{SLUG.pattern}$"}
    props["source_license"] = {"description": "Licence of the word's deck source.", "type": "string", "minLength": 1}
    del schema["if"], schema["then"]  # the contract's no-CC-BY-SA-prefLabel rule; a deck label may come from any source
    props["source"] = {
        "description": "Deck side: the word's source key in deck.yaml.",
        "type": "string",
        "minLength": 1,
    }
    schema["required"] = [*schema["required"], "source"]
    from jsonschema import Draft202012Validator  # noqa: PLC0415 # loads only for the commands that log

    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


REVIEWER = re.compile(contract_schema()["properties"]["reviewer_id"]["pattern"])
JUSTIFICATION = re.compile(contract_schema()["properties"]["mapping_justification"]["pattern"])
PROMPT = re.compile(r"sha256:([0-9a-f]{64});")


def slug(reviewer: str) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in reviewer.lower()).strip("-")


def prompt_sha256(request_text: str) -> str | None:
    """The sha256 of the whole rendered `request` prompt (UTF-8), None when it has no `request` header.

    The header's own hash names only the template, which every locale and group share.
    """
    if not PROMPT.search(request_text.split("\n", 1)[0]):
        return None
    return hashlib.sha256(request_text.encode("utf-8")).hexdigest()


def verdicts(decision: str, proposed: list[str], edited: list[str]) -> list[tuple[str, int, bool]]:
    """(word, verdict, written by the reviewer) for each candidate word of one row; [] for a decision that is none.

    `edit` keeps a proposed word it repeats (1) and rejects the rest (-1); a word only in `edited` is the reviewer's.
    """
    match decision.strip().lower():
        case "accept":
            return [(w, 1, False) for w in proposed]
        case "reject":
            return [(w, -1, False) for w in proposed]
        case "":
            return [(w, 0, False) for w in proposed]
        case "edit":
            return [(w, 1 if w in edited else -1, False) for w in proposed] + [
                (w, 1, True) for w in edited if w not in proposed
            ]
        case _:
            return []


def drop_verdicts(decision: str, dropped: list[str], edited: list[str]) -> list[tuple[str, int]]:
    """(word, verdict) for each word the proposal removes: 1 the reviewer agrees it goes, -1 keeps it, 0 undecided."""
    match decision.strip().lower():
        case "accept":
            return [(w, 1) for w in dropped]
        case "reject":
            return [(w, -1) for w in dropped]
        case "":
            return [(w, 0) for w in dropped]
        case "edit":
            return [(w, -1 if w in edited else 1) for w in dropped]
        case _:
            return []


def is_drop(line: dict[str, Any]) -> bool:
    return str(line.get("comment", "")).startswith(DROP)


def write_log(directory: Path, date: str, reviewer: str, lines: list[dict[str, Any]]) -> Path:
    """Number, validate and write `lines` to a new file; an earlier run's file is never touched."""
    folder = directory / LOG_DIR
    base = f"{date}-{slug(reviewer)}"

    def numbered(stem: str) -> list[dict[str, Any]]:
        return [{"record_id": f"{stem}/{i}", **line} for i, line in enumerate(lines, 1)]

    for line in numbered(base):
        if errors := [e.message for e in validator().iter_errors(line)]:
            msg = f"decision log line {line['record_id']} breaks the contract: {'; '.join(errors)}"
            raise DeckError(msg)
    folder.mkdir(exist_ok=True)
    for n in count(1):  # exclusive create: a run that takes a name first, even meanwhile, keeps it
        stem = base if n == 1 else f"{base}-{n}"
        path = folder / f"{stem}.jsonl"
        try:
            with path.open("x", encoding="utf-8", newline="\n") as out:
                out.writelines(json.dumps(line, ensure_ascii=False) + "\n" for line in numbered(stem))
        except FileExistsError:
            continue
        return path
    raise AssertionError  # unreachable: count() never ends


def read_logs(directory: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for path in sorted((directory / LOG_DIR).glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _kappa(a: list[int], b: list[int]) -> float | None:
    """Cohen's kappa over the three verdicts; None when chance agreement is total (both used one verdict only)."""
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    ca, cb = Counter(a), Counter(b)
    chance = sum(ca[v] * cb[v] for v in ca) / n / n
    return None if chance == 1 else round((observed - chance) / (1 - chance), 4)


def stats(lines: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Lines per rater and verdict, and per pair of raters the candidates both judged, agreement and kappa.

    A candidate is a word on one concept, language and predicate, to add or to drop; a rater's later line on it
    replaces an earlier one.
    """
    lines = list(lines)
    latest: dict[tuple[object, ...], dict[str, int]] = {}
    for x in lines:
        item = (x["subject_id"], x["label_language"], x["predicate_id"], x["object_label"], is_drop(x))
        latest.setdefault(item, {})[x["reviewer_id"]] = x["reviewer_agreement"]
    raters = Counter(x["reviewer_id"] for x in lines)
    pairs = []
    for a, b in combinations(sorted(raters), 2):
        shared = [(v[a], v[b]) for v in latest.values() if a in v and b in v]
        if shared:
            va, vb = [s[0] for s in shared], [s[1] for s in shared]
            pairs.append({
                "raters": [a, b], "items": len(shared), "agree": sum(x == y for x, y in shared),
                "kappa": _kappa(va, vb),
            })  # fmt: skip
    return {
        "lines": len(lines),
        "raters": dict(raters),
        "verdicts": {str(k): n for k, n in sorted(Counter(x["reviewer_agreement"] for x in lines).items())},
        "pairs": pairs,
    }
