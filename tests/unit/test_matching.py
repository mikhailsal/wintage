"""Regular expressions on a screen's text: the same matches in both ways, and a time limit."""

from __future__ import annotations

import re
import time

import pytest

from wintage import matching
from wintage.matching import SlowPatternError, spans, spans_in

TEXT = "Диск C:\nC:\\>dir  /w\n" + "a" * 40 + "!"


@pytest.mark.parametrize(
    "pattern",
    [
        "Диск",
        "x|dir",
        "d.*w",
        "(?i)DISK|ДИСК",
        r"\w+:\\.*>",
        "(a|b)+!",
        "^",
        "a{3}b*",
        "(?i)диск",
        "a?b?",
    ],
)
def test_the_helper_finds_what_the_module_finds(pattern: str) -> None:
    found = re.finditer(pattern, TEXT, re.MULTILINE)
    assert list(spans(pattern, TEXT)) == [match.span() for match in found]


@pytest.mark.parametrize("group", ["", "()"])  # the second one is searched for by the helper
def test_a_line_has_its_own_beginning_and_end(group: str) -> None:
    text = "Мой компьютер\nlist\nlist.txt"
    assert list(spans(f"^list${group}", text)) == [(14, 18)]
    assert not list(spans(rf"\Alist{group}", text))
    assert list(spans(rf"txt\Z{group}", text)) == [(24, 27)]


@pytest.mark.parametrize(
    "pattern", ["(a+)+$", "(a|a)*$", "(?x)(a|aa) +$", "a?" * 40 + "a" * 41 + "$"]
)
def test_a_pattern_that_never_ends_is_given_up(
    pattern: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(matching, "MATCH_LIMIT_S", 0.3)
    began = time.monotonic()
    with pytest.raises(SlowPatternError, match="takes too long"):
        list(spans(pattern, TEXT))
    assert time.monotonic() - began < 5


def test_a_long_tail_after_a_repeat_is_not_quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(matching, "MATCH_LIMIT_S", 0.3)
    with pytest.raises(SlowPatternError):
        list(spans("(?s).*" + "." * 300 + "Z", "a" * 4000))


def test_a_match_is_told_before_the_search_gets_stuck() -> None:
    began = time.monotonic()
    assert next(spans("Диск|(a+)+$", TEXT)) == (0, 4)
    assert time.monotonic() - began < matching.MATCH_LIMIT_S


@pytest.mark.parametrize("pattern", ["(", "a+b*("])
def test_a_malformed_pattern_is_told_as_such(pattern: str) -> None:
    with pytest.raises(re.error):
        list(spans(pattern, TEXT))
    with pytest.raises(re.error):
        list(spans_in(pattern, []))


def test_a_long_pattern_is_told_slow_or_quick_at_once() -> None:
    began = time.monotonic()
    assert next(spans("x" * 20_000 + "|(Диск)", TEXT)) == (0, 4)
    assert time.monotonic() - began < matching.MATCH_LIMIT_S / 2


def test_a_helper_killed_before_it_has_read_the_text_is_a_slow_pattern(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(matching, "MATCH_LIMIT_S", 0.3)
    monkeypatch.setattr(matching, "_HELPER", "import time; time.sleep(60)")
    with pytest.raises(SlowPatternError):
        list(spans("(a)", "b" * 5_000_000))


@pytest.mark.parametrize("pattern", ["^b$", "^(b)$"])  # here, and in a process of its own
def test_several_texts_are_searched_each_on_its_own(pattern: str) -> None:
    assert list(spans_in(pattern, ["a", "b", "bb", "b"])) == [(1, 0, 1), (3, 0, 1)]
