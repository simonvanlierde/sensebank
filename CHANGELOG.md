# Changelog

All notable changes are recorded here, following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Deck storage as YAML (concepts, groups, per-word provenance and licences), Six Second Scribbles import and export, and deterministic group checks with CSV, JSON and text findings (`sensebank import-6ss`, `export-6ss`, `check`). Finding ids are stable across group order and never collide; CSV cells a spreadsheet would run as formulas are escaped.
- Deck validation on load, save and import: text fields must be strings (no `yes` becoming `True`), ids and locales must match their patterns, group ids cannot leave the deck directory, and text with line-separator or C1 control characters is refused. Saves are atomic per file with LF line ends.
- Python development scaffold and [review design](docs/design.md), including the planned CSV and local web review interfaces.
- Review loop: `sensebank request` writes a versioned Markdown review prompt per locale, `review-sheet` merges the reply into the shared decision CSV, and `apply` applies accepted and edited rows with stale, unknown and group-check rejection, a full per-row report, `--dry-run`, and per-word review provenance.
- A locale a concept lacks can be reviewed into existence: `request` lists the entry with an id, `review-sheet` marks its rows as new and checks them with the entry created, and `apply` creates it (label row first) through the same group checks, with the review as its source.
- A deck can keep its own review prompt as `review-request.md` in its directory; `request` uses it instead of the built-in word-game prompt and names it in the header.
- `sensebank import-skos` reads a SKOS scheme into a deck (prefLabel as label, altLabel and hiddenLabel as accepted aliases with their source, the concept IRI kept, deprecated concepts skipped), and `export-aliases` writes reviewed aliases as alias side files and SSSOM-style decision logs per licence layer, rejected and unsure verdicts included. `import-skos --locale` adds a language to review into and gives the deck a vocabulary review prompt; `request --candidates` shows outside candidates with their source ids beside each entry. A reviewed Dutch or French label is exported as a `kind: pref` row, so the vocabulary can build it as a language-tagged `skos:prefLabel`. The alias-layer schemas and fixture are vendored from r9lab-vocabulary and every exported file is validated against them.
- `apply` writes a decision log, `DECK/decisions/<date>-<reviewer>.jsonl`, one new file per run: one line per candidate word and rater, rejected and undecided ones included, and per word a proposal drops (`comment: proposed drop`), in the SSSOM-based alias-decision contract shared with r9lab-vocabulary (schema vendored in `src/sensebank/alias_contract/`). `--proposer` names the deck source the candidates came from, `--proposer-model` the model that picked them (logged as `mapping_tool`), a trailing `source_id` sheet column (from a reply headed `id,field,proposed,source_id,note`) the entry of each word, `--justification` how they were found, and `--prompt` the request a model reviewer was given, whose hash the log keeps. `sensebank log-stats` counts verdicts per rater and the agreement and Cohen's kappa between raters.
- `examples/household`, a three-concept deck with a reply file, so the README walk-through runs on a fresh clone; a test runs it.
- `--format json` on `import-6ss`, `export-6ss`, `request` and `review-sheet` (`path` and `counts`), `sensebank info` to list a deck's locales and groups, `-` for stdin on `review-sheet` and `apply`, and a committed output JSON Schema (`tests/output.schema.json`) that a test checks against real output.
- `sensebank decide` turns a reviewer's reply on outside candidates (`request --candidates`) into a decided review sheet: each candidate is accepted, rejected or edited by what the reply kept, a label the reply picks from the alias candidates gets its own row, and reply words that are no candidate are named on stderr and not proposed.

### Changed

- **Breaking**: `apply --reviewer` is now an `orcid:` or `model:` id (default `SENSEBANK_REVIEWER`) and is required. An accepted word keeps the source and licence of its candidate (`--proposer`) instead of taking the review as its source; only words the reviewer wrote get the review source. The `request` header carries the full sha256 of the template.
- With `--format json`, errors are one object on stdout (`errors: [{message, help}]`) and stderr stays empty; every JSON object now has a `command` field, and `check` has an `errors` list like `apply`. `--version` reads the package metadata. The `wrote FILE` line of `import-6ss`, `export-6ss`, `request -o` and `review-sheet -o` moved from stderr to stdout. A usage error from argparse is also the JSON object when the arguments hold `--format json`.
- `apply` decides per word: an alias that breaks a group check is left out of its row (`refused` in each outcome, exit 1) instead of costing the whole row, and a label row and an aliases row of one entry apply as one change, so a label can swap with an alias; a swap applies whole or not at all. A word the reviewer rejected is no longer logged as `not applied`.
- `review-sheet` checks a label row and an aliases row of one entry together when a row fails alone, so a label and an alias that swap a word are no longer both marked as errors.
- The README describes the project as reviewed everyday aliases for formal vocabularies, with install and a first command on the shipped example. Its command table lists every command with its help text (a test compares them), and "Review a vocabulary deck" walks from `import-skos` to `export-aliases`.

### Fixed

- Group and alias checks no longer treat Japanese words that differ only by a dakuten or handakuten as the same answer (ガラス and カラス, ばす and はす), matching the Six Second Scribbles scorer. Other accents stay optional, so `café` still matches `cafe`.

### Removed

- **Breaking**: Python 3.12 is no longer supported. `requires-python` is now `>=3.13`, following SPEC 0, and CI tests 3.13 and 3.14.

[Unreleased]: https://github.com/simonvanlierde/sensebank/commits/main
