"""Regular expressions on a screen's text: the same matches in both ways, and a time limit."""

from __future__ import annotations

import re
import time

import pytest

from wintage import matching
from wintage.matching import SlowPatternError, spans

TEXT = "Диск C:\nC:\\>dir  /w\n" + "a" * 40 + "!"


@pytest.mark.parametrize(
    "pattern", ["Диск", "x|dir", "d.*w", "(?i)DISK|ДИСК", r"\w+:\\.*>", "(a|b)+!", "^", "a{3}b*"]
)
def test_the_helper_finds_what_the_module_finds(pattern: str) -> None:
    assert spans(pattern, TEXT) == [match.span() for match in re.finditer(pattern, TEXT)]


@pytest.mark.parametrize("pattern", ["(a+)+$", "(a|a)*$"])
def test_a_pattern_that_never_ends_is_given_up(
    pattern: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(matching, "MATCH_LIMIT_S", 0.3)
    began = time.monotonic()
    with pytest.raises(SlowPatternError, match="takes too long"):
        spans(pattern, TEXT)
    assert time.monotonic() - began < 5
