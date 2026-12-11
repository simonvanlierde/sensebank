"""The matcher against the answer pair fixture shared with Six Second Scribbles.

Both repositories keep `tests/fixtures/answer-normaliser-pairs.json` byte-identical and run their own
matcher over it, so a change to one matcher fails here or there until the other follows or the pair is
listed in `known_differences`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sensebank.match import same_answer

FIXTURE = json.loads((Path(__file__).parent / "fixtures/answer-normaliser-pairs.json").read_text(encoding="utf-8"))
KNOWN = {(d["locale"], d["a"], d["b"]): d["sensebank"] for d in FIXTURE["known_differences"]}


def _cases() -> list:
    cases = []
    for expected, group in ((True, "same"), (False, "different")):
        for locale, pairs in FIXTURE[group].items():
            for a, b, *_ in pairs:
                cases.append(
                    pytest.param(locale, a, b, KNOWN.get((locale, a, b), expected), id=f"{group}-{locale}-{a}-{b}")
                )
    return cases


@pytest.mark.parametrize(("locale", "a", "b", "expected"), _cases())
def test_same_answer_follows_the_shared_pairs(locale: str, a: str, b: str, *, expected: bool) -> None:
    """Each pair is the same answer, or not, as the fixture says, in either order."""
    assert same_answer(a, b, locale) is expected
    assert same_answer(b, a, locale) is expected
