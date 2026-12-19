"""Answer matching, ported from the Six Second Scribbles scorer so group checks agree with the game."""

from __future__ import annotations

import functools
import re
import unicodedata
from typing import Literal, get_args

# How a deck decides that two words are one: `game` scores as Six Second Scribbles does, `vocabulary` as
# r9lab-vocabulary's label checks and reconciliation do, so a deck imported from a scheme refuses what its build would.
Normaliser = Literal["game", "vocabulary"]
NORMALISERS: tuple[str, ...] = get_args(Normaliser)

# Languages whose regular plural adds -s or -es; others form plurals differently, so a blind -s
# would join two unrelated words.
S_PLURAL_LANGUAGES = frozenset({"en", "es", "fr", "pt"})
# Japanese dakuten and handakuten: combining marks that make a different letter (ガラス is not カラス).
_JAPANESE_VOICING_MARKS = frozenset({"\u3099", "\u309a"})


def normalize(text: str) -> str:
    """Casefold, drop optional combining marks and strip, so `café` equals `cafe`.

    Keeps the Japanese dakuten and handakuten (U+3099, U+309A), which change the letter, so
    `ガラス` differs from `カラス`. NFC and NFD spellings of one word normalize alike.
    """
    decomposed = unicodedata.normalize("NFD", text.casefold())
    without_marks = "".join(ch for ch in decomposed if ch in _JAPANESE_VOICING_MARKS or not unicodedata.combining(ch))
    return unicodedata.normalize("NFC", without_marks).strip()


@functools.lru_cache(maxsize=4096)
def _variants(normalized: str, language: str) -> frozenset[str]:
    variants = {normalized}
    if language in S_PLURAL_LANGUAGES:
        if normalized.endswith("s"):
            variants.add(normalized[:-1])
            if normalized.endswith("es"):
                variants.add(normalized[:-2])
        else:
            variants.update((f"{normalized}s", f"{normalized}es"))
    if language == "en" and normalized.endswith("ing"):
        variants.add(normalized[:-3])
    variants.discard("")  # a word that is all suffix would leave "", which every such word shares
    return frozenset(variants)


def same_answer(a: str, b: str, locale: str) -> bool:
    """Whether the game scores `a` and `b` as the same answer in `locale`."""
    language = locale.split("-", maxsplit=1)[0].lower()
    return bool(_variants(normalize(a), language) & _variants(normalize(b), language))


def vocabulary_normalize(text: str) -> str:
    """NFKC, casefolded, each run of spaces and punctuation one space: r9lab-vocabulary's `norm`, kept identical.

    Unlike `normalize`, accents stay, so `café` and `cafe` are two words there.
    """
    return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", text).casefold()).strip()


def fold(text: str, normaliser: Normaliser) -> str:
    """`text` as the deck's normaliser compares it."""
    return vocabulary_normalize(text) if normaliser == "vocabulary" else normalize(text)


def same_word(a: str, b: str, locale: str, normaliser: Normaliser) -> bool:
    """Whether a deck with `normaliser` counts `a` and `b` as one word; a vocabulary has no plural folding."""
    if normaliser == "vocabulary":
        return vocabulary_normalize(a) == vocabulary_normalize(b)
    return same_answer(a, b, locale)
