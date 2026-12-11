"""Answer matching, ported from the Six Second Scribbles scorer so group checks agree with the game."""

from __future__ import annotations

import functools
import unicodedata

# Languages whose regular plural adds -s or -es; others form plurals differently, so a blind -s
# would join two unrelated words.
S_PLURAL_LANGUAGES = frozenset({"en", "es", "fr", "pt"})
# Japanese dakuten and handakuten: combining marks that make a different letter (ガラス is not カラス).
_JAPANESE_VOICING_MARKS = frozenset({"\u3099", "\u309a"})
# Katakana ァ..ヶ and the iteration marks ヽヾ sit 0x60 above their hiragana.
_KATAKANA_TO_HIRAGANA = {cp: cp - 0x60 for cp in (*range(0x30A1, 0x30F7), 0x30FD, 0x30FE)}


def normalize(text: str) -> str:
    """Casefold, drop optional combining marks, fold width and kana, and strip, so `café` equals `cafe`.

    Keeps the Japanese dakuten and handakuten (U+3099, U+309A), which change the letter, so
    `ガラス` differs from `カラス`. NFC and NFD spellings of one word normalize alike. Compatibility
    forms fold to their plain letter (full-width Latin letters, half-width `ｶﾗｽ`, the ligature `ĳ`), and
    katakana folds to hiragana, so `ネコ` equals `ねこ`.
    """
    # NFKD on both sides of casefold: U+2102 (double-struck C) only gains its case after NFKD.
    decomposed = unicodedata.normalize("NFKD", unicodedata.normalize("NFKD", text).casefold())
    without_marks = "".join(ch for ch in decomposed if ch in _JAPANESE_VOICING_MARKS or not unicodedata.combining(ch))
    without_marks = without_marks.translate(_KATAKANA_TO_HIRAGANA)
    # Strip after dropping marks: a stray mark would otherwise shield a space next to it.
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
