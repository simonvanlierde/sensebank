"""Provenance through `apply` and the decision log: a candidate keeps its source, every verdict is a log line."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any

import pytest

from sensebank import decisions
from sensebank.aliases import read_alias_file
from sensebank.aliases import validator as aliases_validator
from sensebank.cli import main
from sensebank.findings import CSV_COLUMNS
from sensebank.model import Source
from sensebank.review import fingerprint, read_proposals, review_sheet, row_id
from sensebank.store import load_deck, save_deck

PERSON = "orcid:0000-0002-1825-0097"  # the ORCID example id, not a real reviewer
OTHER = "orcid:0000-0001-5109-3700"
MODEL = "model:example-model-7b"
SKOS = Path(__file__).parent / "fixtures" / "skos" / "scheme.ttl"
KAIKKI = Source("kaikki-test", "kaikki.org extract (fictional)", "CC-BY-SA-4.0", "2026-11-01", "https://kaikki.org/")


@pytest.fixture
def mined_dir(deck_dir: Path) -> Path:
    """The fixture deck plus a share-alike candidate source."""
    deck = load_deck(deck_dir)
    deck.sources[KAIKKI.id] = KAIKKI
    save_deck(deck, deck_dir)
    return deck_dir


def _row(deck_dir: Path, concept: str, field: str, decision: str, proposed: str, edited: str = "") -> dict[str, str]:
    entry = load_deck(deck_dir).concept(concept).locales["es"]  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    target = entry.label if field == "label" else "; ".join(entry.aliases) or "(none)"
    return dict.fromkeys(CSV_COLUMNS, "") | {
        "id": row_id("zoo", concept, "es", field), "locale": "es", "target": target,
        "fingerprint": fingerprint(concept, "es", entry, field),
        "decision": decision, "proposed": proposed, "edited": edited,
    }  # fmt: skip


def _apply(deck_dir: Path, rows: list[dict[str, str]], *extra: str, name: str = "d.csv") -> int:
    out = io.StringIO()
    writer = csv.DictWriter(out, CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path = deck_dir.parent / name
    path.write_text(out.getvalue(), encoding="utf-8")
    return main(["apply", str(deck_dir), str(path), "--date", "2026-11-15", *extra])


def _log(deck_dir: Path) -> list[dict[str, Any]]:
    [path] = sorted((deck_dir / "decisions").glob("*.jsonl"))
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_an_accepted_candidate_keeps_its_source_and_licence(mined_dir: Path) -> None:
    rows = [
        _row(mined_dir, "glorp", "aliases", "accept", "blobo; glibber"),
        _row(mined_dir, "zint", "aliases", "edit", "zinge", edited="zinge; zonk"),
    ]
    assert _apply(mined_dir, rows, "--proposer", "kaikki-test", "--reviewer", PERSON) == 0
    deck = load_deck(mined_dir)
    glibber = deck.provenance("glorp", "es", "glibber")
    assert (glibber.source.id, glibber.source.licence, glibber.review) == ("kaikki-test", "CC-BY-SA-4.0", "accepted")
    assert deck.provenance("zint", "es", "zinge").source.licence == "CC-BY-SA-4.0"
    zonk = deck.provenance("zint", "es", "zonk")  # written by the reviewer, so the review is its source
    assert zonk.source.id == "review-2026-11-15-orcid-0000-0002-1825-0097"


def test_without_an_edit_no_review_source_is_added(mined_dir: Path) -> None:
    assert _apply(mined_dir, [_row(mined_dir, "glorp", "aliases", "accept", "blobo; glibber")],
                  "--proposer", "kaikki-test", "--reviewer", PERSON) == 0  # fmt: skip
    assert not [s for s in load_deck(mined_dir).sources if s.startswith("review-")]


def test_an_unknown_proposer_is_a_usage_error(mined_dir: Path) -> None:
    assert _apply(mined_dir, [_row(mined_dir, "glorp", "aliases", "accept", "x1")], "--proposer", "nope") == 2


def test_apply_logs_every_verdict_in_the_contract_shape(mined_dir: Path) -> None:
    rows = [
        _row(mined_dir, "glorp", "aliases", "accept", "blobo; glibber"),
        _row(mined_dir, "zint", "aliases", "reject", "zonk"),
        _row(mined_dir, "zint", "label", "", "zintaa"),
    ]
    assert _apply(mined_dir, rows, "--proposer", "kaikki-test", "--reviewer", PERSON) == 0
    log = _log(mined_dir)
    assert [(x["subject_id"], x["predicate_id"], x["object_label"], x["reviewer_agreement"]) for x in log] == [
        ("glorp", "skos:altLabel", "glibber", 1),  # blobo was there already: not a candidate
        ("zint", "skos:altLabel", "zonk", -1),
        ("zint", "skos:prefLabel", "zintaa", 0),
    ]
    first = log[0]
    assert first["record_id"] == "2026-11-15-orcid-0000-0002-1825-0097/1"
    assert (first["source"], first["source_id"], first["source_license"], first["mapping_provider"]) == (
        "kaikki-test", "https://kaikki.org/", "CC-BY-SA-4.0", "https://kaikki.org/",
    )  # fmt: skip
    assert (first["reviewer_id"], first["label_language"], first["review_date"]) == (PERSON, "es", "2026-11-15")
    for line in log:
        assert list(decisions.validator().iter_errors(line)) == []


def test_a_reviewer_written_word_names_the_reviewer_as_author(mined_dir: Path) -> None:
    row = _row(mined_dir, "zint", "aliases", "edit", "zinge", edited="zonk")
    assert _apply(mined_dir, [row], "--proposer", "kaikki-test", "--reviewer", PERSON) == 0
    zinge, zonk = _log(mined_dir)
    assert (zinge["object_label"], zinge["reviewer_agreement"]) == ("zinge", -1)
    assert (zonk["object_label"], zonk["reviewer_agreement"], zonk["author_id"]) == ("zonk", 1, PERSON)
    assert zonk["mapping_justification"] == "semapv:ManualMappingCuration"


def test_a_model_reviewer_logs_its_id_and_the_prompt_hash(mined_dir: Path, capsys: Any) -> None:
    prompt = mined_dir.parent / "es.md"
    assert main(["request", str(mined_dir), "es", "-o", str(prompt)]) == 0
    capsys.readouterr()
    row = _row(mined_dir, "glorp", "aliases", "accept", "blobo; glibber")
    assert _apply(mined_dir, [row], "--proposer", "kaikki-test", "--reviewer", MODEL, "--prompt", str(prompt)) == 0
    [line] = _log(mined_dir)
    assert line["reviewer_id"] == MODEL
    assert line["prompt_sha256"] == hashlib.sha256(prompt.read_bytes()).hexdigest()


def test_the_prompt_hash_ignores_crlf_line_ends(mined_dir: Path, capsys: Any) -> None:
    """A request checked out with CRLF line ends logs the hash of the LF file `request` wrote."""
    prompt = mined_dir.parent / "es.md"
    assert main(["request", str(mined_dir), "es", "-o", str(prompt)]) == 0
    capsys.readouterr()
    lf = prompt.read_bytes()
    prompt.write_bytes(lf.replace(b"\n", b"\r\n"))
    row = _row(mined_dir, "glorp", "aliases", "accept", "blobo; glibber")
    assert _apply(mined_dir, [row], "--proposer", "kaikki-test", "--reviewer", MODEL, "--prompt", str(prompt)) == 0
    [line] = _log(mined_dir)
    assert line["prompt_sha256"] == hashlib.sha256(lf).hexdigest()


def test_the_prompt_hash_tells_two_requests_from_one_template(mined_dir: Path, capsys: Any) -> None:
    """Two locales rendered from one template are two prompts, so their logs carry two hashes."""
    prompts = {}
    for locale in ("es", "fr"):
        assert main(["request", str(mined_dir), locale, "-o", str(mined_dir.parent / f"{locale}.md")]) == 0
        prompts[locale] = (mined_dir.parent / f"{locale}.md").read_text(encoding="utf-8")
    capsys.readouterr()
    assert prompts["es"].splitlines()[0].split(";")[1] == prompts["fr"].splitlines()[0].split(";")[1]  # one template
    assert decisions.prompt_sha256(prompts["es"]) != decisions.prompt_sha256(prompts["fr"])
    assert decisions.prompt_sha256("no header\n") is None


def test_a_model_reviewer_needs_the_prompt(mined_dir: Path) -> None:
    row = _row(mined_dir, "glorp", "aliases", "accept", "x1")
    assert _apply(mined_dir, [row], "--proposer", "kaikki-test", "--reviewer", MODEL) == 2
    assert _apply(mined_dir, [row], "--reviewer", "Local Model") == 2  # not an orcid: or model: id


def test_a_dry_run_writes_no_log(mined_dir: Path) -> None:
    assert _apply(mined_dir, [_row(mined_dir, "glorp", "aliases", "accept", "x1")], "--dry-run") == 0
    assert not (mined_dir / "decisions").exists()


def test_a_second_rater_adds_a_log_and_agreement_is_computable(mined_dir: Path, capsys: Any) -> None:
    sheet = [
        _row(mined_dir, "glorp", "aliases", "", "blobo; glibber"),
        _row(mined_dir, "zint", "aliases", "", "zonk"),
    ]
    first = [sheet[0] | {"decision": "accept"}, sheet[1] | {"decision": "accept"}]
    second = [sheet[0] | {"decision": "accept"}, sheet[1] | {"decision": "reject"}]
    assert _apply(mined_dir, first, "--proposer", "kaikki-test", "--reviewer", PERSON) == 0
    log_dir = mined_dir / "decisions"
    kept = (log_dir / "2026-11-15-orcid-0000-0002-1825-0097.jsonl").read_bytes()
    # the second rater's sheet is the same request: both rows are now applied or stale, the verdicts still count
    _apply(mined_dir, second, "--proposer", "kaikki-test", "--reviewer", OTHER)
    # the first rater again on the same day gets a new file, never an overwrite
    _apply(mined_dir, first, "--proposer", "kaikki-test", "--reviewer", PERSON)
    assert sorted(p.name for p in log_dir.iterdir()) == [
        "2026-11-15-orcid-0000-0001-5109-3700.jsonl",
        "2026-11-15-orcid-0000-0002-1825-0097-2.jsonl",
        "2026-11-15-orcid-0000-0002-1825-0097.jsonl",
    ]
    assert (log_dir / "2026-11-15-orcid-0000-0002-1825-0097.jsonl").read_bytes() == kept
    capsys.readouterr()
    assert main(["log-stats", str(mined_dir), "--format", "json"]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["raters"] == {PERSON: 4, OTHER: 2}  # lines per rater
    [pair] = stats["pairs"]
    assert (pair["raters"], pair["items"], pair["agree"]) == (sorted([PERSON, OTHER]), 2, 1)


def test_agreement_counts_the_latest_verdict_per_rater() -> None:
    def line(rater: str, word: str, verdict: int) -> dict[str, Any]:
        return {"subject_id": "c", "predicate_id": "skos:altLabel", "label_language": "nl", "object_label": word,
                "reviewer_id": rater, "reviewer_agreement": verdict}  # fmt: skip

    lines = [line("a", "x", 1), line("a", "x", -1), line("b", "x", -1), line("b", "y", 1), line("a", "y", 1)]
    [pair] = decisions.stats(lines)["pairs"]
    assert (pair["items"], pair["agree"], pair["kappa"]) == (2, 2, 1.0)


def test_deck_side_relaxations_touch_only_the_vocabulary_tree_fields() -> None:
    strict = decisions.contract_schema()
    deck = decisions.validator().schema
    assert isinstance(deck, dict)
    changed = {k for k in deck["properties"] if strict["properties"].get(k) != deck["properties"][k]}
    assert changed == {"record_id", "subject_id", "source_license", "source"}
    assert deck["required"] == [*strict["required"], "source"]
    assert "skos:prefLabel" in deck["properties"]["predicate_id"]["enum"]
    rest = {"properties", "required", "if", "then"}  # if/then: the contract's licence rule on prefLabel
    assert {k: v for k, v in strict.items() if k not in rest} == {k: v for k, v in deck.items() if k not in rest}


def test_export_aliases_reads_the_apply_log(tmp_path: Path, capsys: Any) -> None:
    """One log format: what `apply` writes is what `export-aliases` reads."""
    deck_dir = tmp_path / "deck"
    assert main(["import-skos", str(SKOS), str(deck_dir)]) == 0
    deck = load_deck(deck_dir)
    deck.sources[KAIKKI.id] = KAIKKI
    save_deck(deck, deck_dir)
    entry = deck.concept("components-c0001").locales["nl"]  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    group = next(g.id for g in deck.groups if "components-c0001" in g.members)

    def row(field: str, **kw: str) -> dict[str, str]:
        target = entry.label if field == "label" else "; ".join(entry.aliases) or "(none)"
        return dict.fromkeys(CSV_COLUMNS, "") | {
            "id": row_id(group, "components-c0001", "nl", field), "target": target,
            "fingerprint": fingerprint("components-c0001", "nl", entry, field),
        } | kw  # fmt: skip

    rows = [
        row("aliases", decision="edit", proposed="accu; pil", edited="accu"),
        row("label", decision="reject", proposed="accubatterij"),
    ]
    assert _apply(deck_dir, rows, "--proposer", "kaikki-test", "--justification", "semapv:LexicalMatching") == 0
    [log] = (deck_dir / "decisions").glob("*.jsonl")
    out = tmp_path / "aliases"
    capsys.readouterr()
    assert main(["export-aliases", str(deck_dir), str(log), str(out), "--batch", "b1", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["labels_skipped"] == 1
    side = read_alias_file(out / "kaikki" / "nl.yaml")
    assert [(r["label"], r["status"], r["source"]["license"]) for r in side["aliases"]] == [
        ("accu", "accepted", "CC-BY-SA-4.0")
    ]
    exported = next((out / "kaikki" / "decisions").glob("*.jsonl")).read_text(encoding="utf-8").splitlines()
    lines = [json.loads(x) for x in exported]
    assert [(x["object_label"], x["reviewer_agreement"]) for x in lines] == [("accu", 1), ("pil", -1)]
    for line in lines:
        assert list(aliases_validator("alias-decision").iter_errors(line)) == []


def test_a_model_edit_stops_before_anything_is_written(mined_dir: Path, capsys: Any) -> None:
    prompt = mined_dir.parent / "es.md"
    assert main(["request", str(mined_dir), "es", "-o", str(prompt)]) == 0
    before = (mined_dir / "concepts.yaml").read_bytes()
    row = _row(mined_dir, "zint", "aliases", "edit", "zinge", edited="zonk")
    run = ("--proposer", "kaikki-test", "--reviewer", MODEL, "--prompt", str(prompt))
    assert _apply(mined_dir, [row], *run, "--dry-run") == 3  # caught before anything is judged as written
    assert _apply(mined_dir, [row], *run) == 3
    assert "a model reviewer cannot write words (zonk)" in capsys.readouterr().err
    assert (mined_dir / "concepts.yaml").read_bytes() == before
    assert not list((mined_dir / "decisions").glob("*"))


def test_a_row_that_only_removes_words_logs_a_verdict_on_each_drop(mined_dir: Path, capsys: Any) -> None:
    rows = [_row(mined_dir, "glorp", "aliases", "accept", "(none)")]  # drops blobo
    assert _apply(mined_dir, rows, "--proposer", "kaikki-test", "--reviewer", PERSON, name="a.csv") == 0
    [line] = _log(mined_dir)
    assert (line["object_label"], line["reviewer_agreement"], line["comment"]) == ("blobo", 1, decisions.DROP)
    assert list(decisions.validator().iter_errors(line)) == []
    # a second rater keeps the word: the drop is an item both judged, and they disagree
    stale = rows[0] | {"decision": "edit", "edited": "blobo"}
    _apply(mined_dir, [stale], "--proposer", "kaikki-test", "--reviewer", OTHER, name="b.csv")
    capsys.readouterr()
    assert main(["log-stats", str(mined_dir), "--format", "json"]) == 0
    [pair] = json.loads(capsys.readouterr().out)["pairs"]
    assert (pair["items"], pair["agree"]) == (1, 0)


def test_a_drop_and_an_add_of_the_same_word_are_separate_items() -> None:
    def line(rater: str, verdict: int, comment: str = "") -> dict[str, Any]:
        line = {"subject_id": "c", "predicate_id": "skos:altLabel", "label_language": "nl", "object_label": "x",
                "reviewer_id": rater, "reviewer_agreement": verdict}  # fmt: skip
        return line | ({"comment": comment} if comment else {})

    [pair] = decisions.stats([line("a", 1), line("b", 1), line("a", -1, decisions.DROP)])["pairs"]
    assert (pair["items"], pair["agree"]) == (1, 1)


def test_a_model_proposer_is_logged_as_the_tool_not_the_reviewer(mined_dir: Path) -> None:
    row = _row(mined_dir, "zint", "aliases", "edit", "zinge", edited="zinge; zonk")
    run = ("--proposer", "kaikki-test", "--proposer-model", MODEL, "--reviewer", PERSON)
    assert _apply(mined_dir, [row], *run) == 0
    zinge, zonk = _log(mined_dir)
    assert (zinge["mapping_tool"], zinge["mapping_provider"], "author_id" in zinge) == (MODEL, KAIKKI.url, False)
    assert (zonk["author_id"], "mapping_tool" in zonk) == (PERSON, False)  # the reviewer wrote zonk


@pytest.mark.parametrize(
    "args", [("--proposer-model", MODEL), ("--proposer", "kaikki-test", "--proposer-model", "qwen")]
)
def test_a_model_proposer_needs_a_source_and_a_model_id(mined_dir: Path, args: tuple[str, ...]) -> None:
    assert _apply(mined_dir, [_row(mined_dir, "glorp", "aliases", "accept", "x1")], "--reviewer", PERSON, *args) == 2


def _sourced(deck_dir: Path, source_id: str) -> list[dict[str, str]]:
    return [_row(deck_dir, "glorp", "aliases", "accept", "blobo; glibber; glob") | {"source_id": source_id}]


def _write_sheet(deck_dir: Path, rows: list[dict[str, str]]) -> Path:
    out = io.StringIO()
    writer = csv.DictWriter(out, [*CSV_COLUMNS, "source_id"], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path = deck_dir.parent / "sourced.csv"
    path.write_text(out.getvalue(), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("source_id", "expected"),
    [
        ("wd:Q1; wd:Q2; wd:Q3", {"glibber": "wd:Q2", "glob": "wd:Q3"}),  # one id per proposed word
        ("wd:Q9", {"glibber": "wd:Q9", "glob": "wd:Q9"}),  # one id for all
        ("wd:Q1; ; wd:Q3", {"glibber": KAIKKI.url, "glob": "wd:Q3"}),  # no id: the source's url
        ("", {"glibber": KAIKKI.url, "glob": KAIKKI.url}),
    ],
)
def test_a_sheet_source_id_names_each_words_entry(mined_dir: Path, source_id: str, expected: dict[str, str]) -> None:
    sheet = _write_sheet(mined_dir, _sourced(mined_dir, source_id))
    run = ["apply", str(mined_dir), str(sheet), "--date", "2026-11-15", "--proposer", "kaikki-test"]
    assert main([*run, "--reviewer", PERSON]) == 0
    assert {x["object_label"]: x["source_id"] for x in _log(mined_dir)} == expected


def test_a_source_id_count_that_fits_no_word_rejects_the_row(mined_dir: Path, capsys: Any) -> None:
    sheet = _write_sheet(mined_dir, _sourced(mined_dir, "wd:Q1; wd:Q2"))
    run = ["apply", str(mined_dir), str(sheet), "--date", "2026-11-15", "--proposer", "kaikki-test"]
    assert main([*run, "--reviewer", PERSON, "--format", "json"]) == 1
    [outcome] = json.loads(capsys.readouterr().out)["outcomes"]
    assert (outcome["status"], outcome["reason"]) == ("rejected", "invalid")


def test_a_reply_source_id_reaches_the_sheet(mined_dir: Path) -> None:
    reply = (
        '```csv\nid,field,proposed,source_id,note\nzoo:glorp:es,aliases,"blobo; glibber",wd:Q2,"from, Wikidata"\n```\n'
    )
    [proposal] = read_proposals(reply)
    assert (proposal["source_id"], proposal["note"]) == ("wd:Q2", "from, Wikidata")
    [row] = csv.DictReader(io.StringIO(review_sheet(load_deck(mined_dir), [proposal])))
    assert row["source_id"] == "wd:Q2"
    plain = review_sheet(load_deck(mined_dir), read_proposals("id,field,proposed,note\nzoo:glorp:es,aliases,x1,\n"))
    assert plain.splitlines()[0].count(",") == len(CSV_COLUMNS) - 1  # no ids: the shared columns only


def test_a_log_file_name_taken_meanwhile_moves_to_the_next_number(tmp_path: Path, monkeypatch: Any) -> None:
    line = {"subject_id": "glorp", "predicate_id": "skos:altLabel", "object_type": "rdfs literal",
            "object_label": "x", "label_language": "es", "source": "s", "source_id": "s", "source_license": "x",
            "mapping_justification": decisions.DEFAULT_JUSTIFICATION, "author_id": PERSON, "reviewer_id": PERSON,
            "reviewer_agreement": 1, "review_date": "2026-11-15"}  # fmt: skip
    first = decisions.write_log(tmp_path, "2026-11-15", PERSON, [line])
    monkeypatch.setattr(Path, "exists", lambda _self: False)  # another run took the name after any check
    second = decisions.write_log(tmp_path, "2026-11-15", PERSON, [line])
    stem = "2026-11-15-orcid-0000-0002-1825-0097"
    assert (first.stem, second.stem) == (stem, f"{stem}-2")
    assert json.loads(second.read_text(encoding="utf-8"))["record_id"].endswith("-2/1")


def test_export_aliases_skips_drop_verdicts(tmp_path: Path, capsys: Any) -> None:
    deck_dir = tmp_path / "deck"
    assert main(["import-skos", str(SKOS), str(deck_dir)]) == 0
    deck = load_deck(deck_dir)
    deck.sources[KAIKKI.id] = KAIKKI
    entry = deck.concept("components-c0001").locales["nl"]  # type: ignore[union-attr]  # ty: ignore[unresolved-attribute]
    entry.aliases = ["accu", "pil"]
    save_deck(deck, deck_dir)
    group = next(g.id for g in deck.groups if "components-c0001" in g.members)
    row = dict.fromkeys(CSV_COLUMNS, "") | {
        "id": row_id(group, "components-c0001", "nl", "aliases"), "target": "accu; pil", "decision": "accept",
        "proposed": "accu", "fingerprint": fingerprint("components-c0001", "nl", entry, "aliases"),
    }  # fmt: skip
    assert _apply(deck_dir, [row], "--proposer", "kaikki-test") == 0
    [log] = (deck_dir / "decisions").glob("*.jsonl")
    capsys.readouterr()
    out = tmp_path / "aliases"
    assert main(["export-aliases", str(deck_dir), str(log), str(out), "--batch", "b1", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["drops_skipped"] == 1
