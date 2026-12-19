# Vocabulary review: $deck, $language

The concepts below are classes of materials, components and products in a reference vocabulary
for repair, reuse and recycling. People search for them by name, so each concept needs the
**preferred label** a $language speaker would use for it, and **aliases**: other names people
really use for the same thing. Below is every group with all its concepts, in English and in
$language. Where the Candidates column lists words, they come from an outside source with the
entry each came from in brackets. Review the $language.

- Read each word in the sense the **English concept** gives it. A "cell" among battery parts is
  an electrochemical cell, never a prison cell or a spreadsheet cell.
- Use only words from the Candidates column, copied exactly. Do not write words of your own,
  and do not translate. When no candidate fits, propose nothing for that concept.
- The preferred label is the common name a non-specialist would understand, not a trade name,
  a chemical formula or a rare technical term. Pick at most one candidate as the label.
- Keep an alias when it names the same class as the concept: a synonym, a common short form or
  abbreviation, a spelling variant. Drop a candidate that names something broader, narrower or
  related (a material of the product, a brand, one model), or that is in another language.
- No word may be the label or alias of two concepts in the same group. An alias must differ
  from its concept's label.
- You are a second opinion, not an authority: when unsure, leave the candidate out.

## How to answer

Go through the groups in order. For each one, write a few lines on what you keep and drop and
why, then "checked". After the last group, give one CSV block:

```csv
id,field,proposed,source_id,note
$example_id,label,chosen label,wd:Q1,"most common name"
$example_id,aliases,alias one; alias two,wd:Q1; wd:Q1,"dropped X: broader"
```

- `id` is copied from the first column of the tables below.
- `field` is `label` or `aliases`.
- For `label`, `proposed` is the one candidate you pick. For `aliases`, it is the **complete
  list** you keep, separated by "; ". Write $none to keep no alias.
- `source_id` is the bracketed entry of each word you propose, in the same order, separated by
  "; ".
- One row per field. Only concepts with candidates get rows. Keep the note short. Return nothing
  else in the CSV block.

There are $groups groups and $concepts concepts.
