# sensebank

Sensebank adds reviewed everyday aliases to formal vocabularies: the words people actually type, such as "gsm" for a
mobile phone in Dutch, next to a scheme's official labels. The goal is SKOS in and SKOS out, with a person approving
every alias and every word keeping its source and license.

Status: the review loop works on decks, which are plain-text YAML word lists (see the [design](docs/design.md)).
[Commands](#commands) lists what is built so far. Word-game decks from Six Second Scribbles are the first demonstration. No
step calls a model.

## Install

You need [uv](https://docs.astral.sh/uv/). Run the latest version from GitHub without installing it:

```sh
uvx --from git+https://github.com/simonvanlierde/sensebank sensebank --help
```

To keep it installed, run `uv tool install git+https://github.com/simonvanlierde/sensebank`.

## Try it

The repository ships a small deck, `examples/household`: three household products in English, Dutch and French.
Clone it and check the deck:

```sh
git clone https://github.com/simonvanlierde/sensebank
cd sensebank
uvx --from git+https://github.com/simonvanlierde/sensebank sensebank check examples/household
```

The check exits 1 with two errors. In French, "portable" is an alias of both the mobile phone and the laptop, so an
answer of "portable" cannot tell the two apart.

The review loop fixes it in three steps. First, write the review prompt for a person or a local model:

```sh
uvx --from git+https://github.com/simonvanlierde/sensebank sensebank request examples/household fr --output fr-prompt.md
```

`examples/reply-fr.md` is a reply to that prompt. Merge it into a decision sheet:

```sh
uvx --from git+https://github.com/simonvanlierde/sensebank sensebank review-sheet examples/household examples/reply-fr.md --output decisions.csv
```

Open `decisions.csv` and write `accept` in the `decision` column. Then preview the change, with your ORCID iD as
the reviewer:

```sh
uvx --from git+https://github.com/simonvanlierde/sensebank sensebank apply examples/household decisions.csv --dry-run --reviewer orcid:<your ORCID iD>
```

Drop `--dry-run` to write the deck. `apply` refuses a stale row and any change that creates a new error, and then
exits 1.

## Commands

| Command | What it does |
| --- | --- |
| `info DECK` | list a deck's locales and groups |
| `check DECK` | run the group checks; exit 1 when there are errors |
| `request DECK LOCALE` | write the Markdown review prompt for one locale (no model is called) |
| `review-sheet DECK REPLY` | merge a reviewer's proposal CSV into the shared decision CSV |
| `decide DECK CANDIDATES REPLY` | turn a reply on outside candidates into a decided review sheet |
| `apply DECK DECISIONS` | apply a decision CSV; exit 1 when rows or words were refused |
| `log-stats DECK` | count a deck's logged verdicts and the agreement between raters |
| `import-skos SCHEME DECK` | import a SKOS scheme (Turtle or another RDF file) into a deck directory |
| `export-aliases DECK LOG OUTDIR` | write reviewed aliases as alias side files and their logs |
| `import-6ss SEED DECK` | import a Six Second Scribbles seed_data.yaml into a deck directory |
| `export-6ss DECK SEED` | write a deck directory as a seed_data.yaml |

Exit codes: 0 clean, 1 errors found or rows rejected, 2 usage error, 3 could not run. `sensebank <command> --help`
lists each command's options with an example.

Every command takes `--format json` and then prints exactly one object on stdout: `schema_version`, `command`, the
result and `errors`, a list of `{message, help}`. A failed run (exit 2 or 3) prints the object with only
`schema_version`, `command` and `errors`. [tests/output.schema.json](tests/output.schema.json) is the JSON Schema.
With `--format json`, `request` and `review-sheet` need `--output`. `apply` and `review-sheet` read `-` as stdin.

The [design](docs/design.md) has the deck format, every check and the rules of the review loop.

## Review a vocabulary deck

This path takes a SKOS scheme, such as r9lab-vocabulary's, to reviewed aliases in its alias side files. A person
or a model picks words from outside candidates, such as Wikidata labels.

```sh
sensebank import-skos r9lab-vocabulary.ttl deck/ --locale nl
sensebank request deck/ nl --candidates candidates-nl.csv -o nl.md
# the reviewer answers nl.md with a csv block that keeps some candidates: reply-nl.md
sensebank decide deck/ candidates-nl.csv reply-nl.md -o decisions.csv
sensebank apply deck/ decisions.csv --reviewer orcid:<your ORCID iD> --proposer wikidata --dry-run
sensebank apply deck/ decisions.csv --reviewer orcid:<your ORCID iD> --proposer wikidata
sensebank export-aliases deck/ deck/decisions/<date>-<reviewer>.jsonl ../r9lab-vocabulary/vocabulary/aliases/ --batch nl-1
```

1. `import-skos` makes one entry per concept and language, and `--locale nl` adds Dutch as the language to review.
   It sets the deck's `rules.normaliser` to `vocabulary`, so the checks compare words the way r9lab-vocabulary's
   label checks do: `niet-oplaadbare batterij` and `niet oplaadbare batterij` are one word. It also adds the
   `wikidata` source that `--proposer wikidata` names.
2. `candidates-nl.csv` has the reply columns plus `source_id`, the outside id each word came from, such as a
   Wikidata item: `id,field,proposed,source_id,note`. `sensebank request deck/ nl` lists the entry ids, such as
   `components:components-c0001:nl`. `request` exits 2 when a candidate names no `nl` entry of the deck.
3. `decide` turns what the reply kept into decisions, so nobody fills the sheet in by hand. A word in the reply
   that was not a candidate is named on stderr and left out. When a person decides each row instead, use
   `review-sheet deck/ reply-nl.md -o decisions.csv` and fill in the `decision` column.
4. `apply` judges each word on its own. It leaves out a word that breaks a group check, applies the rest of its row
   and exits 1. Each run that writes the deck also writes a decision log to `deck/decisions/` and prints its path.
5. `export-aliases` writes the accepted words into the alias layer their license allows, with a decision log per
   layer. It exits 2 when that batch's log already exists: a log is written once.

The [design](docs/design.md#skos-in-alias-side-files-out) has the formats and every rule.

## Contributing

Setup, checks and maintainer tasks are in [DEVELOPMENT.md](DEVELOPMENT.md). The process is in
[CONTRIBUTING.md](.github/CONTRIBUTING.md).

## License

[MIT](LICENSE). Third-party data and model weights keep their own licenses.
