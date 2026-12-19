# Design

## Scope

Concept entries: a stable local concept id, an English gloss, per-locale labels and accepted
answers, per-word provenance, review state and group membership. Groups carry rules.
Wikidata and Wiktionary supply candidates for a person to consider.

## Storage

A deck is a directory of plain-text YAML, so a change is a readable diff and the repository
is the history:

```text
deck.yaml          name, locales, sources (with licences), deck-wide rules, group order
concepts.yaml      every concept, in order
groups/<id>.yaml   one group: names, rules, shared-answer allowances, members
```

YAML over TOML because the Six Second Scribbles seed is YAML and TOML has no clean way to write
nested lists of tables with stable order. Order is data (the game deals prompts in file order), so
nothing is key-sorted: load then save is byte-stable, and `export-6ss` of an imported deck
reproduces the seed file byte for byte. One file per group because groups are what reviewers
read; concepts sit in one file because several groups share a concept (`zint` in `zoo` and
`kitchen`). Split `concepts.yaml` per concept if its diffs get noisy.

`.po` stays the interchange format for UI strings (see Veriglot); word lists are separate data.

## Schema

See `src/sensebank/model.py`.

- **Concept**: `id` (stable, `[a-z0-9_-]`), `gloss` (English), optional `wikidata {qid, review}`,
  optional `iri` (the concept's IRI in the SKOS scheme it was imported from), `locales`. A missing Wikidata link never blocks an entry, and a link identifies the concept; it
  does not define accepted answers.
- **Localized** (one concept in one locale): `label`, `aliases` (the other accepted answers),
  `source` (a key of `deck.yaml` `sources`), `review` (`unreviewed`, `accepted`, `rejected`) and
  optional `overrides`, a map from a word as written to its own `source` or `review`.
  `Deck.provenance(concept, locale, word)` resolves one word to its source (name, licence,
  snapshot) and review state.
- **Group**: `id`, `kind`, per-locale `names`, ordered `members` (concept ids), `meta` (consumer
  data: 6ss difficulty and default locale; Scattergories keeps its difficulty and playability here
  or in its own repository), `rules` and `shared_answers`.
- **Rules**: `unique_answers` (no answer accepted by two members), `alias_distinct` (no alias equal
  to its label or another alias). `shared_answers` lists `{locale, answer, concepts}` for an
  answer that truly names several members; an allowance that no collision needs is reported.
  Deck-wide: `cjk_locales`, `junk_tokens`, `names`, `shared_words`, and `symbols`, the punctuation a
  word may hold without a `stray_text` finding (`import-skos` lists those in the scheme's labels).

### Validation

`load_deck`, `save_deck` and `import-6ss` refuse a malformed deck with an error (exit 3) rather than
a finding. Text fields (ids, gloss, labels, aliases, sources, group names, source fields, rule lists)
must already be strings: YAML reads an unquoted `yes`, `0123` or empty value as a bool, int or null,
and these are refused, not converted. Group rule flags must be `true` or `false`. Unknown rule keys
are refused. Concept, group and member ids match `[a-z0-9][a-z0-9_-]*` (a group id is also a file
name, so `../x` is refused before any path is built); locales match `[A-Za-z]{2,3}(-[A-Za-z0-9]+)*`,
and every concept, group-name and shared-answer locale is one of `deck.yaml`'s `locales`. Group ids
and members are unique, and `groups/<id>.yaml` holds `id: <id>`. Text holding U+0085, U+2028,
U+2029 or another C1 control is refused, because YAML would read the saved text back changed.
An imported deck lists every locale any prompt has, in first-seen order.

`save_deck` validates first, writes each file to a temporary name and renames it into place with LF
line ends, and deletes a stale group file only after the new ones exist.

A Scattergories category list is a group whose members are category concepts, each with a label
per locale; its letters, difficulty and playability stay in that game.

## Licences

Every word names a source; a source records its licence and snapshot. Wiktionary text (CC BY-SA)
therefore stays attributable per word, and an export for a CC0 or MIT consumer can filter on
`Source.licence`. Wikidata links and labels are CC0. Imported Six Second Scribbles words carry
`six-second-scribbles seed_data.yaml @ <commit>`, licence MIT. The upstream licence of its machine
translations is not recorded there; treat them as unreviewed.

## Checks

`sensebank check` is deterministic and offline. A finding has the shared shape `id, locale, key,
kind, severity, source, target, context, message, proposed, fingerprint`. `key` names the part:
`label`, `alias`, `name` (a group name), `locale`, `member`, `concept` or `answer`.

Finding ids:

- Concept-level kinds: `<concept>:<locale>:<key>:<kind>:<h>`. These do not depend on which groups
  hold the concept, so reordering groups keeps every id.
- Group-level kinds (`answer_shared`, `unknown_member`, `stale_allowance`, and the text checks on a
  group name): `<group>:<concept>:<locale>:<key>:<kind>:<h>`.
- `-` stands for a part that does not apply (no locale, or no concept for a group name).
- `<h>` is the first 8 hex digits of the SHA-256 of the raw word, not the normalised one, so `cat`
  and `Cat` get different ids and no id holds `:` or a newline. When the same word repeats in one
  place (`zinger, zinger, zinger`), the n-th finding with an otherwise equal id hashes the word plus
  `n`. No finding is ever merged into another.

The fingerprint is a short hash of the entry's label and aliases when the finding was made, so a
later apply can detect stale text. Kinds: `answer_shared` (both sides reported; plural variants
match as the game scores them), `alias_equals_label`, `duplicate_alias`, `empty_label`,
`missing_locale`, `junk_text`, `ascii_in_cjk`, `untranslated_alias`, `stray_text`,
`unknown_member`, `orphan_concept`, and `stale_allowance` (a warning). `junk_text`, `ascii_in_cjk`
and `stray_text` also run over group names. A concept in several groups gets the alias checks when
any of its groups sets `alias_distinct`. A `stray_text` proposal drops the stray symbols and extra
spaces; `proposed` is left empty when the fix would not change the text.

Decision CSV columns match Veriglot's:
`id,locale,key,kind,severity,source,target,context,message,proposed,fingerprint,decision,edited,note`.
A spreadsheet runs a cell starting with `=`, `+`, `-`, `@`, tab or CR as a formula, so the text
columns (`source`, `target`, `proposed`, `edited`, `context`, `message`, `note`) get one leading `'`
when they start with any number of `'` and then one of those characters. Reading a decision CSV
back must strip exactly that one `'` from the same columns: `findings.unescape_cell` does it, and
the review loop below uses it for its own sheet.

## Review loop

No model call happens in Sensebank: a person or a later local-model step turns a prompt file into a
reply, and Sensebank only writes the prompt and applies decisions.

```text
request  ->  (reviewer reply)  ->  review-sheet  ->  (person decides)  ->  apply
```

- **`request DECK LOCALE [--group ID ...] [-o FILE] [--format text|json]`** writes one Markdown prompt: every group's
  concepts in English and the target language, the group rules, the allowed shared answers, and the
  reply contract. The template is a versioned file, `src/sensebank/prompts/review-request.md`, written for
  the word game; a deck that needs another prompt (a materials-and-products scheme, say) keeps its own
  `review-request.md` in the deck directory, with the same `$deck`, `$language`, `$none`, `$groups`,
  `$concepts` and `$example_id` placeholders. `import-skos` puts one there, `prompts/vocabulary-request.md`, which
  asks for a preferred label and aliases picked from outside candidates, with their `source_id`.
  `--candidates FILE` takes those candidates as a reply-format CSV (`id,field,proposed,source_id,note`) and
  shows them in a fourth column, `label: word [id]; aliases: word [id], ...`; an id that names no entry of the locale is an error. The first line of the output names the template (`deck` marks
  the deck's own) and its sha256 prefix. A concept with no entry in the locale still gets an id, with
  `(missing)` in the target column, so the reply can create it. The prompt asks for reasoning per group
  first and then one short CSV block, not strict JSON, which may lower a small model's judgement. With `--format json`, `-o` is required and stdout holds `{path, counts}`.
- **Reply (proposal) CSV**: `id,field,proposed,note`. `id` is `<group>:<concept>:<locale>` as printed
  in the prompt, `field` is `label` or `aliases`, and `proposed` is the new label or the complete new
  alias list separated by `;` (`(none)` removes every alias). A fenced `csv` block among prose is
  accepted. The reply is untrusted input and is parsed and validated in code. A reply headed
  `id,field,proposed,source_id,note` also names the entry each proposed word came from (a Wikidata QID,
  a Wiktionary page): one id per proposed word separated by `;` (empty where there is none), or one id
  for all. The built-in word-game prompt shows no candidates, so it does not ask for the column; the vocabulary
  prompt does.
- **`review-sheet DECK REPLY [-o FILE] [--format text|json]`** merges the reply into the shared decision CSV
  (`id,locale,key,kind,severity,source,target,context,message,proposed,fingerprint,decision,edited,note`).
  The model cannot supply `source`, `target` or `fingerprint`, and the deck can; that is why this step
  exists. When any proposal names a `source_id`, the sheet gets it as a trailing column, which the
  shared contract's readers ignore and `apply` logs. `REPLY` may be `-` for stdin; `--format json` needs `-o` and prints `{path, counts}`. Row id: `<group>:<concept>:<locale>:review_<field>`; `severity` is `info`, or `error` when
  the proposal would be rejected on apply, with the reason in `message`. Unknown ids stay in the sheet
  as error rows, so nothing vanishes. A row for a locale the concept lacks has `(missing)` as its target
  and a message starting `new entry`; its checks run with the entry created, an aliases row together with
  the label row for the same entry. A new entry needs a label row: an aliases row alone fails as
  `empty_label`. A row that fails alone but passes together with the reply's row for the other field of
  the same entry (a label and an alias that swap a word) is `info`, with the message
  `passes the group checks with its <field> row`, as `apply` applies the two together. `decision` is left empty: model agreement is not native
  correctness, so a person fills it in with `accept`, `reject` or `edit` (the new text in `edited`).
- **`decide DECK CANDIDATES REPLY [-o FILE] [--format text|json]`** writes a decided sheet for a request
  made with `--candidates`, where the reviewer chose among outside candidates. Every candidate becomes a
  `review-sheet` row (same columns and checks) with a decision: the candidate label is accepted when the reply
  keeps it as the label and rejected otherwise; the alias candidates are accepted, rejected, or edited down to
  the ones the reply keeps, and the entry's own aliases stay. A reply that picks an alias candidate as the
  label gets an accepted label row for it, and the candidate label it passed over is judged as an alias. A
  reply word that is no candidate is not proposed and is named on stderr, so the reviewer can only choose,
  never add. `--format json` needs `-o` and prints `{path, counts}` (entries, entries without a reply, labels
  switched, rows, words that were no candidate).
- **`info DECK [--format text|json]`** lists the deck's locales, concept count and groups (id, kind, member count).
- **`apply DECK DECISIONS [--dry-run] [--format text|json] [--reviewer ID] [--proposer SOURCE] [--proposer-model ID] [--justification TERM] [--prompt FILE] [--date D]`** judges rows
  in order (`DECISIONS` may be `-` for stdin) and writes `concepts.yaml` and `deck.yaml` once, only when a row applied. Every row gets an
  outcome: `reject` is skipped (declined); empty is skipped (undecided); another value is rejected
  (invalid decision); `accept` without `proposed` or `edit` without `edited` is rejected (invalid);
  an id that does not name a member of that group's locale entry is rejected (unknown); text already in
  place is skipped (already applied); a fingerprint that no longer matches the current field is
  rejected (stale); a change that creates an error finding is rejected (invalid, with the findings).
  A row written for a missing entry is stale once someone else creates that entry; an aliases row for a
  missing entry runs after the other rows, so the label row of the same review creates the entry first.
  These are Veriglot's semantics, implemented separately; extract shared code only after both
  implementations show common behaviour.
- **Fingerprint** is a hash of the one field a row changes. The fingerprints of a label row and an aliases row on one
  entry are independent; a second row on a field that an earlier row just changed is stale.
- **Check gate**: after a change the groups holding the concept are checked again and the deck is
  validated as `save_deck` would, so a dry run and a real run give the same outcome for every row. An
  error finding that was not there before rejects the row and leaves the deck as it was. Findings are
  compared by id; an `answer_shared` finding counts as new only when it names a clash partner the old
  finding did not, so removing one party of a three-way clash is accepted. Proposed words may hold no
  whitespace other than single spaces and no `;` (the alias separator). Errors the deck already had never block an unrelated fix. A
  swap between two entries (an answer moves from one card to another) must therefore list the entry
  that gives the answer up first; a rejected row is fixed by running the same sheet again.
- **Provenance**: each word an applied row adds gets a per-word override with review `accepted` and the
  source it came from: `--proposer`, a source already in `deck.yaml` with its licence and an http(s) url,
  so an accepted CC BY-SA candidate stays CC BY-SA. A word the reviewer wrote (`edit` text that was not
  proposed), and every word when there is no `--proposer`, gets the source `review-<date>-<reviewer>`
  (name `review <date> <reviewer>`, licence `unspecified`). The reviewer is in the decision log, not in the
  word's source. When a model proposed the candidates, `--proposer-model model:<id>` names it; it needs
  `--proposer`, because the log's `mapping_provider` must be a url: the source the model picked from, or
  the model card added to `deck.yaml` as a source when the words are the model's own. Words that leave the entry lose their override; a word whose source and review equal its
  entry's needs none.
- **Reviewer**: `--reviewer` (or `SENSEBANK_REVIEWER`) is `orcid:<ORCID>` for a person, `model:<id>` for a
  model. A person without an ORCID sets a placeholder `orcid:` id in `SENSEBANK_REVIEWER` and keeps it. A
  model reviewer needs `--proposer` and `--prompt`, the `request` file it was given: its header holds the
  template's sha256, which the log records. A model may `edit` only to keep some proposed words: it cannot
  write words of its own, as the log would name no author for them. Such a sheet stops with exit 3 and
  nothing written, on a dry run too.
- Each new alias of a row is judged on its own: a word that would create a group error is left out, listed
  in the outcome's `refused` with the reason in `detail`, and the rest of the row applies (exit 1). An aliases
  row alone whose every new alias is refused is rejected whole, so its drops do not apply alone; paired with
  a label row it still applies, so the swap goes through. The log marks a
  refused word the reviewer accepted `not applied: invalid`; a word the reviewer rejected gets no such note.
- A label row and an aliases row of the same concept and locale apply as one change, so a reply can swap
  the label with an alias, or promote an alias and drop it from the aliases, in either row order. When the
  two cannot apply together, each is judged alone, but an aliases row that drops the word its label row
  moves to the label is rejected when that label row does not apply: a swap applies whole or not at all.
  For the same reason a pair whose aliases row keeps the old label is rejected whole when that word is
  refused as an alias, since applying the label row would drop it from the entry.
- Rows apply in order, each judged against the text the earlier rows left. A second row on the same
  entry and field is therefore stale. To move an alias between two concepts, list the row that gives it
  up first, or run the same sheet twice; to change one field twice, use two runs.
- Every file `save_deck` writes (`deck.yaml`, `concepts.yaml`, `groups/*.yaml`) is re-read before
  writing; a change on disk since the load aborts with exit 3. An existing source with the same id but
  another name aborts too; the same reviewer and date reuse the source.
- CSV files are read as UTF-8 with or without a byte order mark. The reply parser takes fences at the
  start of a line only, the last block headed `id,field,proposed,note` (any case), and refuses a value
  that holds a code fence.
- Deck text in the prompt (names, glosses, answers) is collapsed to one line with `|`, code fences and
  `-->` neutralised, so a deck cannot close the header comment or open a block.
- Spreadsheet formulas: sheet cells that start with `=`, `+`, `-`, `@`, tab or carriage return get a
  leading `'`, which `apply` strips from `proposed` and `edited`.
- Exit codes: 0, 1 when any row was rejected, 2 usage error (unknown locale or group, bad CSV header,
  bad date), 3 could not run.

A person's accept is recorded as review `accepted`. That says the person took the proposal, not that a
native speaker verified it.

### Decision log

Every `apply` that is not a dry run writes one new file, `DECK/decisions/<date>-<reviewer slug>.jsonl`
(`-2`, `-3` and on for a second run of the same reviewer on the same day; a log is never edited). It
holds one line per candidate word and rater, accepted, rejected and undecided alike, also for rows
that were not applied (stale, invalid, already applied), with `comment: not applied: <reason>` on a
rejected row. A candidate is a proposed word the sheet's `target` did not already show; a word no deck
can hold (odd whitespace, `;`) is none. An aliases row also logs one line per word of `target` the
proposal leaves out, with `comment: proposed drop` (then `; not applied: <reason>` where it applies):
1 means the reviewer agrees the word goes, -1 keeps it (`reject`, or `edit` text that repeats it), 0
undecided. `log-stats` counts a drop and an add of the same word as separate items, and
`export-aliases` skips drop lines.

Lines follow the alias-decision contract shared with r9lab-vocabulary, vendored unchanged in
`src/sensebank/alias_contract/` (its `SOURCE` names the commit). Field names are SSSOM 1.1 slots:
`reviewer_agreement` is 1 accept, -1 reject, 0 undecided; `mapping_justification` is how the proposer
found the candidate (`--justification`, a SEMAPV term), or `semapv:ManualMappingCuration` for a word the
reviewer wrote; `source` is the key of the word's deck source and `source_license` its licence;
`mapping_provider` is that source's url; `source_id` is the word's entry from the sheet's `source_id`
column, else that url, and `source_id` and `author_id` are the reviewer's ORCID when the reviewer is the
source; `mapping_tool` is the `--proposer-model`, on every word but the reviewer's own;
`prompt_sha256` is set for a model reviewer. A deck's log relaxes
four fields tied to the vocabulary tree: `record_id` is `<log stem>/<line>`, `subject_id` the concept id,
`source_license` any licence, and a label row's verdict is `skos:prefLabel`; it adds the required
`source`. Each line is checked before anything is written. This log is the input of `export-aliases`.

A second rater decides on a copy of the same sheet and runs `apply` with their own `--reviewer`; their
verdicts become a new file, even where the first rater's changes make the rows already applied or stale.
`log-stats DECK [--format text|json]` counts lines per rater and, for each pair of raters, the candidates
both judged (a rater's latest line counts), how many verdicts agree, and Cohen's kappa over the three
verdicts (null when both raters used one verdict only).

## SKOS in, alias side files out

- **`import-skos SCHEME OUTDIR [--name NAME] [--locale LANG ...]`** reads a SKOS file (Turtle, or any RDF format rdflib
  guesses from the suffix) into a deck. Each live concept becomes a concept with its IRI kept as `iri`
  and the id `<scheme slug>-<local id>` (`components-c0001` for `.../components/c0001`). Each language
  with a `skos:prefLabel` becomes an entry: the prefLabel is its label and the `altLabel` and
  `hiddenLabel` in that language are its accepted aliases. Each concept scheme is a source with its
  title, licence (`dcterms:license` as an SPDX id where known) and `owl:versionInfo` as the snapshot;
  hidden labels carry the scheme's second source, `<source>-hidden`, as a per-word override, so the
  label kind survives the import. Concepts marked `owl:deprecated true` are skipped. Groups are the
  concept schemes, each with all its concepts (the scope in which r9lab-vocabulary allows one alias
  one concept), and the `skos:Collection`s. Counts of
  what was left out (deprecated concepts, labels without a language tag, aliases in a language with
  no prefLabel) are printed with the result.
- **`export-aliases DECK VERDICTS OUTDIR --batch SLUG [--date]`** writes reviewed aliases in the
  alias-layer format of r9lab-vocabulary's decision 0011: `OUTDIR/<layer>/<lang>.yaml` and one
  decision log per layer, `OUTDIR/<layer>/decisions/<date>-<SLUG>.jsonl`. `VERDICTS` is a deck
  decision log as `apply` writes it (see Decision log), or several concatenated. A label verdict is a
  `kind: pref` row, a preferred label in a language other than English (the scheme's own); an accepted
  one must be the entry's label and replaces the concept's earlier pref in that language. English labels
  and labels from a CC BY-SA source are skipped (`labels_skipped`). A verdict on a row `apply` did not apply is logged but changes no side file. Every other
  verdict is logged, rejected (`reviewer_agreement` -1) and unsure (0) ones too. An accept becomes an `accepted`
  row, an unsure verdict a `proposed` row, and a reject removes the candidate's row; the last verdict
  in a batch decides. An accepted word must already be an alias of its deck entry (run `apply` first).
  The source's licence picks the layer: CC BY-SA 4.0 goes only to `kaikki`, CC0 to `wikidata` (a
  wikidata.org source) or `curated`, and any other licence is refused, as is a Wiktionary or
  kaikki.org word (by source url or `source_id`) headed for a CC0 layer. Existing side files are
  merged (only their leading comment block is kept); a log that exists is never rewritten. Every file
  is checked against the vendored schemas before anything is written.
- The schemas and the shared fixture are copied unchanged from r9lab-vocabulary;
  `src/sensebank/alias_contract/SOURCE` names the commit and `tests/test_alias_contract.py` checks the
  copies. `tests/test_skos.py` runs r9lab-vocabulary's own alias loader on the exported files when
  `R9LAB_VOCABULARY` names a checkout of it.

## Simple web review

Start with a local review list: filter by locale and error kind, inspect source,
translation and context, edit wording, accept or reject, then save the decisions.
Provide keyboard access, visible focus, labelled controls and an unsaved-changes warning.

The review UI needs no accounts, hosted database or collaborative workflow initially.
Choose its frontend and transport when implementing it; the Python review and apply
modules must be usable without a browser. CSV is an alternative interface, not the
web UI's internal data model.

## Relationship to the sibling project

Veriglot reviews app UI catalogs. Sensebank reviews concept-based word lists and
group rules. They remain separate packages and repositories. Both may use the same
local model endpoint and reviewer decision columns. Establish the CSV contract with
real examples from both before treating it as stable.

Build Veriglot's first working review before implementing Sensebank. Extract a shared
package only after both implementations demonstrate common behavior. Model choice,
license, language coverage and memory requirements must be checked before use.

## Next

The local web review list (above) and reviewing `check` findings through the same sheet: `apply` takes
`review_*` rows only, and a `check` finding's fix is applied by hand for now.
