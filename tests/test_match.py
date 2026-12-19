"""Answer matching agrees with the Six Second Scribbles scorer."""
# spell-checker: ignore dakuten handakuten

from __future__ import annotations

import json
import os
import subprocess
import unicodedata
from typing import Literal

import pytest

from sensebank.match import fold, normalize, same_answer, same_word, vocabulary_normalize


@pytest.mark.parametrize(
    ("guess", "target"), [("ガラス", "カラス"), ("ばす", "はす"), ("ぱん", "はん"), ("ぱん", "ばん")]
)
@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_japanese_voicing_changes_the_answer(guess: str, target: str, form: Literal["NFC", "NFD"]) -> None:
    """Dakuten and handakuten are part of the letter, so voiced and unvoiced kana differ."""
    guess, target = unicodedata.normalize(form, guess), unicodedata.normalize(form, target)
    assert not same_answer(guess, target, "ja")
    assert not same_answer(target, guess, "ja")


@pytest.mark.parametrize(("answer", "locale"), [("ガラス", "ja"), ("ばす", "ja"), ("ぱん", "ja"), ("café", "fr")])
def test_canonical_forms_are_the_same_answer(answer: str, locale: str) -> None:
    """NFC and NFD spell one answer, and every other combining mark stays optional."""
    assert same_answer(unicodedata.normalize("NFD", answer), unicodedata.normalize("NFC", answer), locale)
    assert normalize(unicodedata.normalize("NFD", answer)) == normalize(answer)
    assert same_answer("cafe", "Café", "fr")
    assert same_answer("cafés", "cafe", "fr-FR")


# Pairs a vocabulary deck and r9lab-vocabulary's `norm` must read alike: True when the two are one word.
VOCABULARY_PAIRS = [
    ("niet-oplaadbare batterij", "niet oplaadbare batterij", True),
    ("Li-ion battery", "li ion battery", True),
    ("polycarbonate/ABS blend", "polycarbonate ABS blend", True),
    ("acrylic (PMMA)", "acrylic PMMA", True),
    ("printed_circuit board", "printed circuit board", True),
    ("O'Neill", "o neill", True),
    ("  kabel ", "Kabel", True),
    ("\ufb01bre", "fibre", True),  # NFKC unfolds the ligature
    ("Straße", "STRASSE", True),
    ("e-waste", "ewaste", False),
    ("café", "cafe", True),  # accents on Latin letters fold
    ("battery", "batteries", False),
    ("pile", "piles", False),
    ("ガラス", "カラス", False),
    ("cafe\u0301", "café", True),  # NFKC composes the accent before folding
    ("a\u00a0b", "a b", True),  # a no-break space is a space
    ("x\u200by", "x y", True),  # a zero-width space is not a word character, so it splits
    ("\u2460", "1", True),
    ("パン", "ハン", False),
    ("мой", "мои", False),
    ("ไม้", "ไม", False),
    ("cables", "cable", False),
    ("glas", "gla", False),
    ("coeur", "cœur", False),  # œ has no decomposition, so it is a letter of its own
]
# What r9lab-vocabulary's `norm` returns for each input, script by script.
VOCABULARY_FORMS = [
    ("PC/ABS", "pc abs"),
    ("Acrylic, PMMA", "acrylic pmma"),
    ("ＰＣ", "pc"),  # noqa: RUF001 full-width letters on purpose
    ("Föhn", "fohn"),
    ("électronique", "electronique"),
    ("Café", "cafe"),
    ("café", "cafe"),
    ("año", "ano"),
    ("Œuvre", "œuvre"),
    ("Мой", "мой"),
    ("мои", "мои"),
    ("Άλφα", "άλφα"),
    ("क्षेत्र", "क्षेत्र"),
    ("ज़मीन", "ज़मीन"),
    ("ไม้", "ไม้"),
    ("ไม", "ไม"),
    ("ネコ", "ねこ"),
    ("ｶﾗｽ", "からす"),
    ("ガラス", "がらす"),
    ("パン", "ぱん"),
    ("ハ゜ン", "ぱん"),
    ("ハﾟン", "ぱん"),
    ("カ゛ラス", "がらす"),
]
R9LAB = os.environ.get("R9LAB_VOCABULARY", "")  # a r9lab-vocabulary checkout with `r9lab_vocabulary.norm`


@pytest.mark.parametrize(("a", "b", "same"), VOCABULARY_PAIRS)
def test_a_vocabulary_deck_folds_words_as_the_vocabulary_does(a: str, b: str, *, same: bool) -> None:
    assert (fold(a, "vocabulary") == fold(b, "vocabulary")) is same
    assert same_word(a, b, "fr", "vocabulary") is same


@pytest.mark.parametrize(("text", "form"), VOCABULARY_FORMS)
def test_a_vocabulary_deck_reads_each_script_as_the_vocabulary_does(text: str, form: str) -> None:
    assert fold(text, "vocabulary") == form
    assert fold(form, "vocabulary") == form  # folding twice changes nothing


@pytest.mark.parametrize(
    ("a", "b", "locale", "same"),
    [
        ("niet-oplaadbare batterij", "niet oplaadbare batterij", "nl", False),
        ("café", "cafe", "fr", True),
        ("cafés", "cafe", "fr", True),
        ("ガラス", "カラス", "ja", False),
    ],
)
def test_a_word_game_deck_keeps_the_game_scorer(a: str, b: str, locale: str, *, same: bool) -> None:
    assert same_word(a, b, locale, "game") is same is same_answer(a, b, locale)


def test_the_pairs_agree_with_r9lab_vocabulary() -> None:
    if not R9LAB:
        pytest.skip("set R9LAB_VOCABULARY to a r9lab-vocabulary checkout to compare with its norm")
    script = (
        "import json, sys; from r9lab_vocabulary.norm import norm\n"
        "print(json.dumps([norm(text) for text in json.loads(sys.argv[1])]))\n"
    )
    texts = [text for a, b, _ in VOCABULARY_PAIRS for text in (a, b)] + [text for text, _ in VOCABULARY_FORMS]
    run = subprocess.run(
        ["uv", "run", "--directory", R9LAB, "python", "-c", script, json.dumps(texts)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == [vocabulary_normalize(text) for text in texts]
