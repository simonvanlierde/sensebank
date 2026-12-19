"""Answer matching, ported from the Six Second Scribbles scorer so group checks agree with the game."""

from __future__ import annotations

import functools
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


# Spacing dakuten and handakuten: NFKC turns them into a space plus the combining mark, which splits
# the word, so they become the combining marks first and compose with their kana.
SPACING_VOICING = str.maketrans({"\u309b": "\u3099", "\u309c": "\u309a"})
# Katakana ァ..ヶ and the iteration marks ヽヾ sit 0x60 above their hiragana.
KATAKANA_TO_HIRAGANA = {cp: cp - 0x60 for cp in (*range(0x30A1, 0x30F7), 0x30FD, 0x30FE)}


# NOTE: r9lab-vocabulary's `norm` (src/r9lab_vocabulary/norm.py), copied verbatim; change both together.
def vocabulary_normalize(text: str) -> str:
    """`text` in lower case, Latin letters without accents, katakana as hiragana, split into words.

    The contract:

    - Compatibility forms fold to their plain letter (full-width, half-width, ligatures such as ﬁ).
    - A combining mark is dropped only when its base letter is Latin, so `föhn` is `fohn` and `año`
      is `ano`. Every other script keeps its marks: Cyrillic `мой` is not `мои`, Greek `άλφα` keeps
      its tonos, Devanagari keeps virama and nukta, Thai keeps its tone marks, and the Japanese
      voicing marks stay, so `ガラス` is not `カラス`. A spacing ゛ or ゜ composes with its kana.
    - Latin letters with no decomposition (æ, œ, ø, ł, đ) stay: they are letters, not a letter
      plus an accent, so `coeur` does not find `cœur`.
    - Katakana is read as hiragana.
    - Each run of characters that are not letters, digits or marks is one space, none at either end.

    Plurals are not folded: a lookup does not know the language.
    """
    nfkc = unicodedata.normalize("NFKC", text.translate(SPACING_VOICING)).casefold()
    kept, latin_base = [], False
    for ch in unicodedata.normalize("NFKD", nfkc):
        if not unicodedata.combining(ch):
            latin_base = unicodedata.name(ch, "").startswith("LATIN ")
        elif latin_base:
            continue
        kept.append(ch)
    plain = unicodedata.normalize("NFC", "".join(kept)).translate(KATAKANA_TO_HIRAGANA)
    words = "".join(ch if ch.isalnum() or unicodedata.category(ch).startswith("M") else " " for ch in plain)
    return " ".join(words.split())


def fold(text: str, normaliser: Normaliser) -> str:
    """`text` as the deck's normaliser compares it."""
    return vocabulary_normalize(text) if normaliser == "vocabulary" else normalize(text)


def same_word(a: str, b: str, locale: str, normaliser: Normaliser) -> bool:
    """Whether a deck with `normaliser` counts `a` and `b` as one word; a vocabulary has no plural folding."""
    if normaliser == "vocabulary":
        return vocabulary_normalize(a) == vocabulary_normalize(b)
    return same_answer(a, b, locale)
