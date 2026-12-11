"""The vendored alias-layer contract: copies unchanged, and the shared fixture valid against its schemas."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from sensebank.aliases import CONTRACT, read_alias_file, validator

ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "alias-contract" / "aliases"
SOURCE = (CONTRACT / "SOURCE").read_text(encoding="utf-8").splitlines()
PINNED = [line.split("  ") for line in SOURCE if re.match(r"[0-9a-f]{64}  ", line)]


def test_source_pins_every_vendored_file() -> None:
    vendored = {p.relative_to(ROOT).as_posix() for p in [*CONTRACT.glob("*.json"), *FIXTURE.rglob("*.*")]}
    assert {path for _, path in PINNED} == vendored


@pytest.mark.parametrize(("digest", "path"), PINNED, ids=[p for _, p in PINNED])
def test_vendored_file_is_byte_identical(digest: str, path: str) -> None:
    assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("path", sorted(FIXTURE.glob("*/*.yaml")), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_fixture_alias_file_is_valid(path: Path) -> None:
    assert list(validator("alias-file").iter_errors(read_alias_file(path))) == []


@pytest.mark.parametrize("path", sorted(FIXTURE.glob("*/decisions/*.jsonl")), ids=lambda p: p.parent.parent.name)
def test_fixture_decision_log_is_valid(path: Path) -> None:
    for line in path.read_text(encoding="utf-8").splitlines():
        assert list(validator("alias-decision").iter_errors(json.loads(line))) == []
