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

Open `decisions.csv` and write `accept` in the `decision` column. Then preview the change:

```sh
uvx --from git+https://github.com/simonvanlierde/sensebank sensebank apply examples/household decisions.csv --dry-run
```

Drop `--dry-run` and add `--reviewer orcid:<your ORCID iD>` to write the deck. `apply` refuses a stale row and any change that
creates a new error, and then exits 1.

## Commands

| Command | What it does |
| --- | --- |
| `info DECK` | list the deck's locales and groups |
| `check DECK` | run the group checks; exit 1 on errors |
| `request DECK LOCALE` | write the review prompt for one locale |
| `review-sheet DECK REPLY` | merge a reply into the shared decision CSV |
| `apply DECK DECISIONS` | apply the decisions a person made; exit 1 when rows were rejected |
| `import-6ss SEED DECK` | import a Six Second Scribbles `seed_data.yaml` into a deck |
| `export-6ss DECK SEED` | write a deck back as a `seed_data.yaml`, byte for byte |

Exit codes: 0 clean, 1 errors found or rows rejected, 2 usage error, 3 could not run. `sensebank <command> --help`
lists each command's options with an example.

Every command takes `--format json` and then prints exactly one object on stdout: `schema_version`, `command`, the
result and `errors`, a list of `{message, help}`. A failed run (exit 2 or 3) prints the object with only
`schema_version`, `command` and `errors`. [tests/output.schema.json](tests/output.schema.json) is the JSON Schema.
With `--format json`, `request` and `review-sheet` need `--output`. `apply` and `review-sheet` read `-` as stdin.

The [design](docs/design.md) has the deck format, every check and the rules of the review loop.

## Contributing

Setup, checks and maintainer tasks are in [DEVELOPMENT.md](DEVELOPMENT.md). The process is in
[CONTRIBUTING.md](.github/CONTRIBUTING.md).

## License

[MIT](LICENSE). Third-party data and model weights keep their own licenses.
