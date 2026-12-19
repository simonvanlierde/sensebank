"""Read a SKOS scheme into a deck: one entry per live concept and language.

`skos:prefLabel@lang` is the entry's label, and `skos:altLabel` and `skos:hiddenLabel` in that language are its
accepted aliases. Every concept scheme becomes a source carrying its version (`owl:versionInfo`) and licence; hidden
labels carry a second source of the scheme, `<source>-hidden`, as a per-word override, so the label kind survives.
The concept IRI is kept on the concept as its stable id. Concepts marked `owl:deprecated true` are left out.
The deck compares words with the `vocabulary` normaliser, as the scheme's own label checks do. When any concept links
to Wikidata, the deck gets a `wikidata` source, the proposer `apply --proposer wikidata` names for candidates fetched
by those links.

Groups are the concept schemes, each holding all its concepts, and the `skos:Collection`s.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import TYPE_CHECKING

from rdflib import DCTERMS, OWL, RDF, SKOS, XSD, Literal, URIRef

from sensebank.check import STRAY
from sensebank.model import QID, SLUG, Concept, Deck, DeckError, Group, Localized, Override, Source, Wikidata

if TYPE_CHECKING:
    from rdflib import Graph
    from rdflib.term import Node

LICENCES = {
    "creativecommons.org/publicdomain/zero/1.0": "CC0-1.0",
    "creativecommons.org/licenses/by/4.0": "CC-BY-4.0",
    "creativecommons.org/licenses/by-sa/4.0": "CC-BY-SA-4.0",
}
WIKIDATA = re.compile(r"https?://www\.wikidata\.org/(?:entity|wiki)/(Q[1-9]\d*)")
TAIL = re.compile(r"([^/#]+)[/#]([^/#]+)[/#]?$")  # the last two IRI segments: scheme slug and local id
HIDDEN = "-hidden"
TRUE = Literal("true", datatype=XSD.boolean)


def deck_id(iri: Node) -> str:
    """`<scheme slug>-<local id>` from the last two IRI segments (`.../components/c0001` is `components-c0001`)."""
    m = TAIL.search(str(iri))
    slug = "-".join(m.groups()).lower() if m else ""
    if not SLUG.fullmatch(slug):
        msg = f"cannot make a deck id from {iri}: {slug!r} must match {SLUG.pattern}"
        raise DeckError(msg)
    return slug


def _licence(g: Graph, scheme: Node) -> str:
    value = g.value(scheme, DCTERMS.license)
    if value is None:
        return "unspecified"
    key = str(value).split("://", 1)[-1].rstrip("/")
    return LICENCES.get(key, str(value))


def _text(g: Graph, node: Node, prop: URIRef, lang: str = "en") -> str:
    values = [o for o in g.objects(node, prop) if isinstance(o, Literal)]
    return str(next((o for o in values if o.language == lang), values[0] if values else ""))


def _source(g: Graph, scheme: Node | None) -> Source:
    if scheme is None:
        return Source("skos", "SKOS concepts outside any scheme", "unspecified")
    sid = "skos-" + str(scheme).rstrip("/#").rpartition("/")[2].lower()
    version = g.value(scheme, OWL.versionInfo)
    return Source(
        sid, _text(g, scheme, DCTERMS.title) or str(scheme), _licence(g, scheme),
        snapshot=str(version or ""), url=str(scheme),
    )  # fmt: skip


def _labels(g: Graph, node: Node, prop: URIRef) -> dict[str, list[str]]:
    """Language to sorted texts; labels with no language tag are left out (counted by the caller)."""
    out: dict[str, list[str]] = {}
    for o in g.objects(node, prop):
        if isinstance(o, Literal) and o.language:
            out.setdefault(o.language, []).append(str(o))
    return {lang: sorted(set(texts)) for lang, texts in out.items()}


def _concept(g: Graph, node: Node, source: Source, hidden: Source, skipped: Counter[str]) -> Concept:
    prefs, alts, hiddens = (_labels(g, node, p) for p in (SKOS.prefLabel, SKOS.altLabel, SKOS.hiddenLabel))
    skipped["untagged_labels"] += sum(
        1 for p in (SKOS.prefLabel, SKOS.altLabel, SKOS.hiddenLabel) for o in g.objects(node, p)
        if isinstance(o, Literal) and not o.language
    )  # fmt: skip
    locales: dict[str, Localized] = {}
    for lang in sorted({*prefs, *alts, *hiddens}):
        if lang not in prefs:  # an entry needs a label, so these aliases have nowhere to go
            skipped["labels_without_preflabel"] += len(alts.get(lang, [])) + len(hiddens.get(lang, []))
            continue
        if len(prefs[lang]) > 1:
            msg = f"{node}: {len(prefs[lang])} prefLabels in {lang}"
            raise DeckError(msg)
        label = prefs[lang][0]
        hide = [w for w in hiddens.get(lang, []) if w != label]
        alias = [w for w in alts.get(lang, []) if w != label and w not in hide]
        locales[lang] = Localized(
            label, [*alias, *hide], source.id, "accepted", {w: Override(source=hidden.id) for w in hide}
        )
    if not locales:
        msg = f"{node}: no prefLabel with a language tag"
        raise DeckError(msg)
    qid = next((m.group(1) for o in g.objects(node, SKOS.exactMatch) if (m := WIKIDATA.fullmatch(str(o)))), None)
    gloss = _text(g, node, SKOS.definition) or locales.get("en", next(iter(locales.values()))).label
    wikidata = Wikidata(qid, "accepted") if qid and QID.fullmatch(qid) else None
    return Concept(deck_id(node), gloss, locales, wikidata, str(node))


def import_skos(g: Graph, name: str) -> tuple[Deck, dict[str, int]]:
    """The deck for every live concept in `g`, and the counts of what was left out."""
    skipped: Counter[str] = Counter()
    live: set[Node] = set()
    for node in set(g.subjects(RDF.type, SKOS.Concept)):
        if (node, OWL.deprecated, TRUE) in g:
            skipped["deprecated"] += 1
        else:
            live.add(node)
    deck = Deck(name, [])
    for node in sorted(live, key=str):
        scheme = g.value(node, SKOS.inScheme) or g.value(node, SKOS.topConceptOf)
        source = _source(g, scheme)
        hidden = Source(
            source.id + HIDDEN, source.name + " (hidden labels)", source.licence, source.snapshot, source.url
        )
        concept = _concept(g, node, source, hidden, skipped)
        if deck.concept(concept.id):
            msg = f"{node}: deck id {concept.id!r} is also another concept's"
            raise DeckError(msg)
        deck.concepts.append(concept)
        for entry in concept.locales.values():
            deck.sources.setdefault(source.id, source)
            if entry.overrides:
                deck.sources.setdefault(hidden.id, hidden)
    if any(c.wikidata for c in deck.concepts):
        deck.sources["wikidata"] = Source("wikidata", "Wikidata", "CC0-1.0", url="https://www.wikidata.org/")
    deck.locales = sorted({lang for c in deck.concepts for lang in c.locales})
    deck.rules.normaliser = "vocabulary"
    # The scheme's own labels are reviewed text: `polycarbonate/ABS blend` and `acrylic (PMMA)` are not typos.
    deck.rules.symbols = sorted({ch for c in deck.concepts for e in c.locales.values() for ch in e.label} & STRAY)
    deck.groups = _groups(g, live, deck)
    return deck, {k: v for k, v in sorted(skipped.items()) if v}


def _groups(g: Graph, live: set[Node], deck: Deck) -> list[Group]:
    """One group per concept scheme, holding all its concepts, plus one per `skos:Collection`.

    A scheme is the scope of r9lab-vocabulary's rule that one alias names one concept, so the deck's
    `unique_answers` check catches a clash before export.
    """
    by_iri = {c.iri: c for c in deck.concepts}
    groups: dict[str, Group] = {}
    for concept in deck.concepts:
        source = deck.sources[next(iter(concept.locales.values())).source]
        gid = source.id.removeprefix("skos-") or source.id
        names = {"en": source.name} if "en" in deck.locales else {}
        groups.setdefault(gid, Group(gid, "scheme", names)).members.append(concept.id)
    for coll in sorted(set(g.subjects(RDF.type, SKOS.Collection)), key=str):
        members = [by_iri[str(m)].id for m in sorted(g.objects(coll, SKOS.member), key=str) if m in live]
        if members:
            names = {lang: texts[0] for lang, texts in _labels(g, coll, SKOS.prefLabel).items() if lang in deck.locales}
            groups[deck_id(coll)] = Group(deck_id(coll), "collection", names, members)
    return sorted(groups.values(), key=lambda grp: grp.id)
