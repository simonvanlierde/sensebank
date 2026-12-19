"""SKOS import and alias-layer export: the deck a scheme gives, and side files that keep the contract."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from rdflib import SKOS, Graph

from sensebank.aliases import AliasError, export_aliases, read_alias_file, validator, write
from sensebank.check import check_deck
from sensebank.cli import main
from sensebank.skos import import_skos
from sensebank.store import load_deck, save_deck

FIXTURE = Path(__file__).parent / "fixtures" / "skos" / "scheme.ttl"
R9LAB = os.environ.get("R9LAB_VOCABULARY", "")  # a r9lab-vocabulary checkout whose loader reads the side files


def _deck(tmp_path: Path) -> Path:
    deck, _ = import_skos(Graph().parse(FIXTURE), "fixture")
    save_deck(deck, tmp_path / "deck")
    return tmp_path / "deck"


def test_import_keeps_labels_kinds_iris_and_skips_deprecated(tmp_path: Path) -> None:
    deck, skipped = import_skos(Graph().parse(FIXTURE), "fixture")
    assert skipped == {"deprecated": 1, "labels_without_preflabel": 1, "untagged_labels": 1}
    assert [c.id for c in deck.concepts] == [
        "components-c0001",
        "components-c0002",
        "components-c0003",
        "materials-m0009",
    ]
    assert deck.locales == ["en", "fr", "nl"]
    li = deck.concept("components-c0002")
    assert li is not None
    assert li.iri == "https://w3id.org/r9lab/vocabulary/components/c0002"
    entry = li.locales["en"]
    assert (entry.label, entry.aliases, entry.review) == (
        "lithium-ion battery",
        ["Li-ion battery", "LIB"],
        "accepted",
    )
    assert deck.provenance(li.id, "en", "Li-ion battery").source.id == "skos-components"
    hidden = deck.provenance(li.id, "en", "LIB").source
    assert (hidden.id, hidden.licence, hidden.snapshot) == ("skos-components-hidden", "CC0-1.0", "0.1.0")
    battery = deck.concept("components-c0001")
    assert battery is not None
    assert battery.wikidata is not None
    assert battery.wikidata.qid == "Q267298"
    assert battery.locales["nl"].label == "batterij"
    assert {g.id: (g.kind, g.members) for g in deck.groups} == {
        "components": ("scheme", ["components-c0001", "components-c0002", "components-c0003"]),
        "materials": ("scheme", ["materials-m0009"]),
        "materials-collection": ("collection", ["materials-m0009"]),
    }
    save_deck(deck, tmp_path / "deck")
    assert load_deck(tmp_path / "deck") == deck


def test_import_gives_the_deck_the_vocabulary_normaliser_and_the_wikidata_proposer(tmp_path: Path) -> None:
    """A concept links to Wikidata, so `apply --proposer wikidata` works on the imported deck as it is."""
    assert main(["import-skos", str(FIXTURE), str(tmp_path / "deck")]) == 0
    head = yaml.safe_load((tmp_path / "deck" / "deck.yaml").read_text(encoding="utf-8"))
    assert head["rules"]["normaliser"] == "vocabulary"
    assert head["sources"]["wikidata"] == {"name": "Wikidata", "licence": "CC0-1.0", "url": "https://www.wikidata.org/"}


def test_import_without_wikidata_links_adds_no_wikidata_source() -> None:
    g = Graph().parse(FIXTURE)
    g.remove((None, SKOS.exactMatch, None))
    deck, _ = import_skos(g, "fixture")
    assert "wikidata" not in deck.sources
    assert deck.rules.normaliser == "vocabulary"


def test_an_imported_deck_refuses_an_alias_the_vocabulary_reads_as_its_label() -> None:
    """`lithium ion-battery` is the label to r9lab-vocabulary's build, so the deck check reports it too."""
    deck, _ = import_skos(Graph().parse(FIXTURE), "fixture")
    entry = deck.concept("components-c0002").locales["en"]  # ty: ignore[unresolved-attribute]
    entry.aliases.append("Lithium ion-battery")
    found = [f.target for f in check_deck(deck) if f.kind == "alias_equals_label"]
    assert found == ["Lithium ion-battery"]


LICENCES = {"wikidata": "CC0-1.0", "kaikki": "CC-BY-SA-4.0", "reviewer": "CC0-1.0"}
PROVIDERS = {"wikidata": "https://www.wikidata.org/", "kaikki": "https://kaikki.org/"}
SHORT = {"concept": "subject_id", "lang": "label_language", "label": "object_label"}


def _verdict(**kw: Any) -> dict[str, Any]:
    """A deck decision-log line as `apply` writes it; `concept`, `lang`, `label` and `kind` are short for its fields."""
    base = {
        "record_id": "2026-12-11-review/1", "subject_id": "components-c0001", "predicate_id": "skos:altLabel",
        "object_type": "rdfs literal", "object_label": "accu", "label_language": "nl", "source": "wikidata",
        "source_id": "wd:Q267298", "mapping_justification": "semapv:MappingChaining",
        "reviewer_id": "model:example-reviewer", "reviewer_agreement": 1, "review_date": "2026-12-11",
    }  # fmt: skip
    if "kind" in kw:
        kw["predicate_id"] = {"alt": "skos:altLabel", "hidden": "skos:hiddenLabel"}[kw.pop("kind")]
    line = base | {SHORT.get(k, k): v for k, v in kw.items()}
    if line["source"] != "reviewer":  # the reviewer's own words name an author instead
        line["mapping_provider"] = PROVIDERS.get(line["source"], "https://example.org/")
    return line | {"source_license": LICENCES.get(line["source"], "CC0-1.0")}


def _reviewed(tmp_path: Path) -> tuple[Path, list[dict[str, Any]]]:
    """The fixture deck after a tiny synthetic review: three accepted words applied, plus a reject and an unsure."""
    deck_dir = _deck(tmp_path)
    (tmp_path / "deck" / "deck.yaml").write_text(
        (tmp_path / "deck" / "deck.yaml")
        .read_text(encoding="utf-8")
        .replace(
            "sources:\n",
            "sources:\n  kaikki: {name: Wiktionary via kaikki.org, licence: CC-BY-SA-4.0, url: 'https://kaikki.org/'}\n"
            "  reviewer: {name: a reviewer, licence: CC0-1.0}\n",
        ),
        encoding="utf-8",
    )
    concepts = tmp_path / "deck" / "concepts.yaml"
    text = concepts.read_text(encoding="utf-8")
    text = text.replace("label: batterij\n      aliases: []", "label: batterij\n      aliases: [accu, accumulator]")
    text = text.replace(
        "label: copper\n      aliases:\n      - Cu", "label: copper\n      aliases:\n      - Cu\n      - koper"
    )
    concepts.write_text(text, encoding="utf-8")
    verdicts = [
        _verdict(),
        _verdict(label="accumulator", source="kaikki", source_id="https://en.wiktionary.org/wiki/accumulator",
                 mapping_justification="semapv:LexicalMatching", reviewer_id="orcid:0000-0002-1825-0097"),
        _verdict(label="pil", source="kaikki", source_id="https://en.wiktionary.org/wiki/pil",
                 mapping_justification="semapv:LexicalMatching", reviewer_agreement=-1, comment="a primary cell"),
        _verdict(label="cel", reviewer_agreement=0, prompt_sha256="0" * 64),
        _verdict(concept="materials-m0009", lang="en", label="koper", kind="hidden", source="reviewer",
                 source_id="orcid:0000-0002-1825-0097", mapping_justification="semapv:ManualMappingCuration",
                 author_id="orcid:0000-0002-1825-0097", reviewer_id="orcid:0000-0002-1825-0097"),
    ]  # fmt: skip
    return deck_dir, verdicts


def test_export_writes_layers_and_logs_that_match_the_contract(tmp_path: Path) -> None:
    deck_dir, verdicts = _reviewed(tmp_path)
    out = tmp_path / "aliases"
    files, counts = export_aliases(load_deck(deck_dir), verdicts, out, batch="b1", date="2026-12-11")
    write(files)
    assert counts == {"verdicts": 5, "accepted": 3, "proposed": 1, "rejected": 1, "labels_skipped": 0, "files": 6}
    assert sorted(p.relative_to(out).as_posix() for p in files) == [
        "curated/decisions/2026-12-11-b1.jsonl", "curated/en.yaml",
        "kaikki/decisions/2026-12-11-b1.jsonl", "kaikki/nl.yaml",
        "wikidata/decisions/2026-12-11-b1.jsonl", "wikidata/nl.yaml",
    ]  # fmt: skip
    for path in out.glob("*/*.yaml"):
        assert list(validator("alias-file").iter_errors(read_alias_file(path))) == []
    logs = {
        p.parent.parent.name: [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
        for p in out.glob("*/decisions/*.jsonl")
    }
    for lines in logs.values():
        for line in lines:
            assert list(validator("alias-decision").iter_errors(line)) == []
    # The share-alike word, accepted or rejected, never leaves the kaikki layer.
    assert [(x["object_label"], x["reviewer_agreement"]) for x in logs["kaikki"]] == [("accumulator", 1), ("pil", -1)]
    assert [(x["object_label"], x["reviewer_agreement"]) for x in logs["wikidata"]] == [("accu", 1), ("cel", 0)]
    kaikki = read_alias_file(out / "kaikki" / "nl.yaml")
    assert (kaikki["license"], [r["label"] for r in kaikki["aliases"]]) == ("CC-BY-SA-4.0", ["accumulator"])
    wikidata = read_alias_file(out / "wikidata" / "nl.yaml")["aliases"]
    assert [(r["label"], r["status"], r.get("record_id")) for r in wikidata] == [
        ("accu", "accepted", "wikidata/2026-12-11-b1/1"),
        ("cel", "proposed", None),
    ]
    first = logs["wikidata"][0]
    assert (first["subject_id"], first["subject_source_version"], first["mapping_provider"]) == (
        "components:c0001",
        "0.1.0",
        "https://www.wikidata.org/",
    )
    curated = read_alias_file(out / "curated" / "en.yaml")["aliases"]
    assert [(r["concept"], r["label"], r["kind"]) for r in curated] == [("materials:m0009", "koper", "hidden")]


def test_a_later_batch_decides_proposed_rows_and_never_rewrites_a_log(tmp_path: Path) -> None:
    deck_dir, verdicts = _reviewed(tmp_path)
    out = tmp_path / "aliases"
    deck = load_deck(deck_dir)
    write(export_aliases(deck, verdicts, out, batch="b1", date="2026-12-11")[0])
    with pytest.raises(AliasError, match="written once"):
        export_aliases(deck, verdicts[:1], out, batch="b1", date="2026-12-11")
    side = out / "wikidata" / "nl.yaml"
    side.write_text("# reviewed in batch b1\n" + side.read_text(encoding="utf-8"), encoding="utf-8")
    write(export_aliases(deck, [_verdict(label="cel", reviewer_agreement=-1)], out, batch="b2", date="2026-12-11")[0])
    assert [r["label"] for r in read_alias_file(side)["aliases"]] == ["accu"]
    assert side.read_text(encoding="utf-8").startswith("# reviewed in batch b1\nlayer: wikidata\n")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"label": "batterij"}, "is the entry's label"),
        ({"label": "not applied"}, "apply the review first"),
        ({"source": "skos-nowhere"}, "no alias layer"),
        ({"source_id": "https://en.wiktionary.org/wiki/accu"}, "only to the kaikki layer"),
        (
            {"source": "reviewer", "source_id": "kaikki:accu", "author_id": "orcid:0000-0002-1825-0097"},
            "only to the kaikki layer",
        ),
        ({"concept": "nope"}, "no concept"),
        ({"reviewer_id": "a person"}, "does not match"),
        ({"extra": 1}, "'extra' was unexpected"),
    ],
)
def test_export_refuses_what_the_deck_or_contract_contradicts(tmp_path: Path, change: dict, message: str) -> None:
    deck_dir, _ = _reviewed(tmp_path)
    with pytest.raises(AliasError, match=message):
        export_aliases(load_deck(deck_dir), [_verdict(**change)], tmp_path / "out", batch="b1", date="2026-12-11")
    assert not (tmp_path / "out").exists()


def test_cli_round_trip_and_r9lab_loader(tmp_path: Path, capsys: Any) -> None:
    """import-skos, a review, export-aliases; then r9lab-vocabulary's own loader reads the files, when it is here."""
    assert main(["import-skos", str(FIXTURE), str(tmp_path / "deck")]) == 0
    deck_dir, verdicts = _reviewed(tmp_path)  # writes the same deck again, then the review
    log = tmp_path / "verdicts.jsonl"
    log.write_text("".join(json.dumps(v) + "\n" for v in verdicts), encoding="utf-8")
    out = tmp_path / "aliases"
    args = ["export-aliases", str(deck_dir), str(log), str(out), "--batch", "b1", "--date", "2026-12-11"]
    assert main(args) == 0
    assert "6 files" in capsys.readouterr().out
    assert main(args) == 2  # the logs exist now
    if not R9LAB:
        pytest.skip("set R9LAB_VOCABULARY to a r9lab-vocabulary checkout to run its alias loader")
    script = (
        "import sys; from pathlib import Path; from r9lab_vocabulary import aliases, scheme\n"
        "rows, errors = aliases.load(Path(sys.argv[1]), scheme.load(Path('vocabulary')))\n"
        "print(len(rows)); print(*errors, sep='\\n'); sys.exit(bool(errors))\n"
    )
    run = subprocess.run(
        ["uv", "run", "--directory", R9LAB, "python", "-c", script, str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.split()[0] == "4"


def test_cli_start_up_leaves_rdflib_and_jsonschema_unloaded() -> None:
    code = "import sys, sensebank.cli; print(sorted({'rdflib', 'jsonschema'} & set(sys.modules)))"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "[]"


def test_json_output_matches_the_schema(tmp_path: Path, capsys: Any) -> None:
    schema = json.loads((Path(__file__).parent / "output.schema.json").read_text(encoding="utf-8"))
    assert main(["import-skos", str(FIXTURE), str(tmp_path / "deck"), "--format", "json"]) == 0
    out = json.loads(capsys.readouterr().out)
    validator_ = Draft202012Validator(schema)
    assert list(validator_.iter_errors(out)) == []
    assert out["counts"] == {
        "concepts": 4,
        "groups": 3,
        "deprecated": 1,
        "labels_without_preflabel": 1,
        "untagged_labels": 1,
    }
    log = tmp_path / "v.jsonl"
    log.write_text(json.dumps(_verdict(label="not applied", source="skos-components")) + "\n", encoding="utf-8")
    args = ["export-aliases", str(tmp_path / "deck"), str(log), str(tmp_path / "out"), "--batch", "b"]
    assert main([*args, "--format", "json"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert list(validator_.iter_errors(out)) == []
    assert "apply the review first" in out["errors"][0]["message"]


def test_symbols_in_the_scheme_labels_are_not_stray_text() -> None:
    ttl = """@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
<https://example.org/materials/m1> a skos:Concept ; skos:prefLabel "acrylic (PMMA)"@en ;
    skos:altLabel "PC/ABS"@en, "acrylic;"@en ."""
    deck, _ = import_skos(Graph().parse(data=ttl, format="turtle"), "t")
    assert deck.rules.symbols == ["(", ")"]
    assert [(f.kind, f.target) for f in check_deck(deck)] == [("stray_text", "PC/ABS"), ("stray_text", "acrylic;")]


def test_label_verdicts_become_pref_rows_in_a_cc0_layer_only(tmp_path: Path) -> None:
    """An nl label verdict is a `kind: pref` row; a share-alike or English label stays out of the side files."""
    deck_dir, _ = _reviewed(tmp_path)
    out = tmp_path / "aliases"
    verdicts = [
        _verdict(label="batterij", predicate_id="skos:prefLabel"),
        _verdict(label="accupak", predicate_id="skos:prefLabel", reviewer_agreement=-1),
        _verdict(label="batterij", predicate_id="skos:prefLabel", source="kaikki", source_id="kaikki:batterij"),
        _verdict(concept="materials-m0009", lang="en", label="copper", predicate_id="skos:prefLabel"),
    ]
    files, counts = export_aliases(load_deck(deck_dir), verdicts, out, batch="b1", date="2026-12-11")
    write(files)
    assert (counts["accepted"], counts["rejected"], counts["labels_skipped"]) == (1, 1, 2)
    rows = read_alias_file(out / "wikidata" / "nl.yaml")["aliases"]
    assert [(r["label"], r["kind"], r["status"]) for r in rows] == [("batterij", "pref", "accepted")]
    log = [json.loads(x) for x in (out / "wikidata" / "decisions" / "2026-12-11-b1.jsonl").read_text().splitlines()]
    assert [(x["object_label"], x["predicate_id"], x["reviewer_agreement"]) for x in log] == [
        ("batterij", "skos:prefLabel", 1),
        ("accupak", "skos:prefLabel", -1),
    ]
    assert not (out / "kaikki").exists()
    with pytest.raises(AliasError, match="is not the label of"):
        export_aliases(
            load_deck(deck_dir), [_verdict(label="accupak", predicate_id="skos:prefLabel")], out, batch="b2",
            date="2026-12-11",
        )  # fmt: skip


def test_a_vocabulary_deck_gets_its_own_prompt_and_shows_outside_candidates(tmp_path: Path, capsys: Any) -> None:
    deck_dir = tmp_path / "deck"
    assert main(["import-skos", str(FIXTURE), str(deck_dir), "--locale", "fr", "--locale", "nl"]) == 0
    assert load_deck(deck_dir).locales == ["en", "fr", "nl"]
    assert (deck_dir / "review-request.md").read_text(encoding="utf-8").startswith("# Vocabulary review: $deck")
    group = next(g.id for g in load_deck(deck_dir).groups if "components-c0002" in g.members)
    ident = f"{group}:components-c0002:fr"
    (tmp_path / "wd.csv").write_text(
        f"id,field,proposed,source_id,note\n{ident},label,batterie,wd:Q2,\n{ident},aliases,accu; pile,wd:Q2,\n",
        encoding="utf-8",
    )
    capsys.readouterr()
    assert main(["request", str(deck_dir), "fr", "--candidates", str(tmp_path / "wd.csv")]) == 0
    text = capsys.readouterr().out
    assert "template deck review-request.md" in text.splitlines()[0]
    assert "| id | English | French | Candidates |" in text
    assert f"| {ident} |" in text
    assert "label: batterie [wd:Q2]; aliases: accu [wd:Q2], pile [wd:Q2] |" in text
    assert "$" not in text


def test_an_accepted_pref_replaces_the_earlier_pref_of_its_concept(tmp_path: Path) -> None:
    deck_dir, _ = _reviewed(tmp_path)
    out = tmp_path / "aliases"
    pref = _verdict(label="batterij", predicate_id="skos:prefLabel")
    write(export_aliases(load_deck(deck_dir), [pref], out, batch="b1", date="2026-12-11")[0])
    side = out / "wikidata" / "nl.yaml"
    side.write_text(side.read_text(encoding="utf-8").replace("label: batterij", "label: accupak"), encoding="utf-8")
    write(export_aliases(load_deck(deck_dir), [pref], out, batch="b2", date="2026-12-11")[0])
    rows = read_alias_file(side)["aliases"]
    assert [(r["label"], r["kind"]) for r in rows if r["kind"] == "pref"] == [("batterij", "pref")]


def test_request_refuses_candidates_for_no_entry_and_import_a_bad_locale(tmp_path: Path) -> None:
    deck_dir = tmp_path / "deck"
    with pytest.raises(SystemExit) as exit_:
        main(["import-skos", str(FIXTURE), str(deck_dir), "--locale", "NL"])
    assert exit_.value.code == 2
    assert main(["import-skos", str(FIXTURE), str(deck_dir), "--locale", "fr"]) == 0
    wrong = "components:components-c0002:nl"  # an nl id offered to the fr request
    (tmp_path / "wd.csv").write_text(f"id,field,proposed,source_id,note\n{wrong},label,batterij,wd:Q2,\n", "utf-8")
    assert main(["request", str(deck_dir), "fr", "--candidates", str(tmp_path / "wd.csv")]) == 2
