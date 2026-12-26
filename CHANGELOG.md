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
- `--format json` on `import-6ss`, `export-6ss`, `request` and `review-sheet` (`path` and `counts`), `sensebank info` to list a deck's locales and groups, `-` for stdin on `review-sheet` and `apply`, and a committed output JSON Schema (`tests/output.schema.json`) that a test checks against real output.

### Changed

- A deck's `rules` take a `normaliser`: `game` (default) keeps the Six Second Scribbles scorer, `vocabulary` folds words as r9lab-vocabulary's label checks do, so hyphens and punctuation count as a space, accents on Latin letters fold (`café` is `cafe`), katakana reads as hiragana, and plurals and the marks of other scripts stay distinct. `import-skos` sets `vocabulary`, so `check`, `review-sheet` and `apply` refuse an alias the vocabulary's build would read as its label, and adds a `wikidata` source when any concept links to Wikidata, so `apply --proposer wikidata` works on the imported deck.
- **Breaking**: `apply --reviewer` is now an `orcid:` or `model:` id (default `SENSEBANK_REVIEWER`) and is required. An accepted word keeps the source and licence of its candidate (`--proposer`) instead of taking the review as its source; only words the reviewer wrote get the review source. The `request` header carries the full sha256 of the template.
- With `--format json`, errors are one object on stdout (`errors: [{message, help}]`) and stderr stays empty; every JSON object now has a `command` field, and `check` has an `errors` list like `apply`. `--version` reads the package metadata. The `wrote FILE` line of `import-6ss`, `export-6ss`, `request -o` and `review-sheet -o` moved from stderr to stdout. A usage error from argparse is also the JSON object when the arguments hold `--format json`.

### Fixed

- A model reviewer's `prompt_sha256` is the hash of the rendered request it was given, not of the template, so the Dutch and French requests of one deck no longer log the same hash.
- Group and alias checks no longer treat Japanese words that differ only by a dakuten or handakuten as the same answer (ガラス and カラス, ばす and はす), matching the Six Second Scribbles scorer. Other accents stay optional, so `café` still matches `cafe`.

### Removed

- **Breaking**: Python 3.12 and 3.13 are no longer supported. `requires-python` is now `>=3.14`, the version r9lab-vocabulary requires: the `vocabulary` normaliser reads Unicode tables that differ between Python minors (4,459 of 1,112,064 code points fold differently on 3.13 and 3.14), so a deck checked on another minor could disagree with the vocabulary's build. CI tests 3.14.

[Unreleased]: https://github.com/simonvanlierde/sensebank/commits/main
