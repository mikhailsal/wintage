"""Searching in what was read: twins in patterns, places of matches, the choice of alphabet."""

from __future__ import annotations

import re
import subprocess

import pytest

from wintage import matching
from wintage.image import Region
from wintage.matching import SlowPatternError
from wintage.screentext import UNKNOWN, ScreenText, TextLine, resolve, with_twins

TWINS = {"C": "С", "С": "C", "a": "а", "а": "a", "o": "о", "о": "o", "I": "l", "l": "I"}


@pytest.mark.parametrize(
    ("pattern", "text"),
    [
        ("Cдача", "Сдача"),
        ("Диск C:", "Диск С:"),
        ("^[C-D]o+$", "Cоo"),
        ("[^C]o", "Dо"),
        ("[]C]o", "]о"),
        (r"\bа{2}\b", "aa"),
        (r"(?P<all>а)(?P=all)", "aa"),
        ("(?i:PCI)", "pcl"),
        (r"\x43o", "Cо"),
        (r"\[a\]", "[а]"),
        (r"[\[]Ca\]", "[Са]"),  # an escaped bracket does not begin the class again
        ("[-a]o", "аo"),
        ("[a-]o", "аo"),
        ("[0-9a]o", "аo"),
        ("(?x)b | # one of [\n (?P<Co>a)", "а"),  # a comment is no part of the pattern
        ("(?x)[#]Co | x", "#Со"),
    ],
)
def test_a_letter_in_a_pattern_also_matches_its_lookalikes(pattern: str, text: str) -> None:
    assert re.search(with_twins(pattern, TWINS), text)


@pytest.mark.parametrize(("pattern", "text"), [("[^C]o", "Со"), ("Cдача", "Удача"), ("b", "в")])
def test_other_letters_do_not_match(pattern: str, text: str) -> None:
    assert not re.search(with_twins(pattern, TWINS), text)


def test_lookalikes_are_those_of_the_lines_own_font() -> None:
    place, starts = Region(0, 0, 20, 10), (0, 5, 10, 15)
    small = TextLine("PCIA", place, starts, TWINS)
    clear = TextLine("PCIA", place, starts)  # its "I" and "l" are different pictures
    assert [found.line for found in ScreenText((clear, small)).find("PClA")] == [small]
    assert not ScreenText((clear,)).contains("PClA")
    assert ScreenText((small,)).contains("PClA")


def test_all_fonts_are_searched_by_one_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each look at the screen would else start a process for every font."""
    helpers: list[object] = []
    popen = subprocess.Popen

    def counted(command: list[str], *, stdin: int, stdout: int) -> subprocess.Popen[bytes]:
        helpers.append(command)
        return popen(command, stdin=stdin, stdout=stdout)

    monkeypatch.setattr(subprocess, "Popen", counted)
    place, starts = Region(0, 0, 20, 10), (0, 5, 10, 15)
    screen = ScreenText(
        (TextLine("PCIA", place, starts), TextLine("PCIA", place, starts, dict(TWINS)))
    )
    assert list(screen.matching("(PClA)")) == ["PCIA"]
    assert list(screen.matching("(A\nPClA)")) == ["A\nPCIA"]  # over both fonts
    assert len(helpers) == 2
    assert [found.line for found in screen.find("(PClA)")] == [screen.lines[1]]
    assert len(helpers) == 3


def test_a_slow_pattern_is_named_as_it_was_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(matching, "MATCH_LIMIT_S", 0.3)
    screen = ScreenText((TextLine("a" * 40 + "!", Region(0, 0, 41, 10), tuple(range(41)), TWINS),))
    with pytest.raises(SlowPatternError, match=re.escape("'(a+)+$'")):
        screen.find("(a+)+$")


def test_lookalikes_of_one_font_do_not_count_in_a_line_of_another() -> None:
    place, starts = Region(0, 0, 20, 10), (0, 5, 10, 15)
    clear = TextLine("PCIA", place, starts)
    other = TextLine("EXIT", place, starts, TWINS)
    for lines in ((clear, other), (other, clear)):
        assert not ScreenText(lines).contains("PClA")
        assert ScreenText(lines).contains("PCIA")
        assert ScreenText(lines).contains("EXlT")
    assert ScreenText((clear, other)).contains("PCIA\nEXlT")  # a match across two fonts
    assert not ScreenText(()).contains("PCIA")
    assert ScreenText(()).contains("^$")


def test_a_lookalike_that_means_something_in_a_pattern() -> None:
    for twin in "\\]^-|[":
        for pattern in ("[-A]", "[A]", "A", "[^A]"):
            found = re.search(with_twins(pattern, {"A": twin}), twin)
            assert bool(found) == (pattern != "[^A]")


def test_any_case_counts_the_lookalikes_of_both_cases() -> None:
    twins = {"К": "K", "K": "К", "о": "o", "o": "о", "О": "O", "O": "О"}  # small "к" has none
    assert re.search(with_twins("(?i)ок", twins), "OK")
    assert not re.search(with_twins("ок", twins), "OK")


def test_a_match_points_at_its_own_part_of_the_line() -> None:
    line = TextLine("< Back  Next >", Region(100, 50, 70, 10), tuple(range(100, 170, 5)))
    screen = ScreenText((TextLine("Title", Region(0, 0, 25, 10), (0, 5, 10, 15, 20)), line))
    (match,) = screen.find("Next")
    assert (match.text, match.region, match.center) == ("Next", Region(140, 50, 20, 10), (150, 55))
    (end,) = screen.find("Next >$")
    assert end.region == Region(140, 50, 30, 10)
    assert [found.region for found in screen.find("$")] == [Region(0, 0, 25, 10), line.region]
    assert screen.find("next") == []
    assert len(screen.find("q*")) == 2  # no characters: each line once
    assert [found.text for found in screen.find("[Nx]")] == ["N", "x"]
    assert screen.contains("Title\n< Back")
    assert screen.listing() == "0,0,25,10\tTitle\n100,50,70,10\t< Back  Next >"


@pytest.mark.parametrize(
    ("options", "text"),
    [
        (["CС", "Д"], "СД"),  # the word's other letters decide
        (["CС", "D"], "CD"),
        (["CС", "OО"], "CO"),  # nothing decides: Latin
        (["Д", "Ж", " ", "CС", ":"], "ДЖ С:"),  # a lone letter follows the line
        (["Д", "Ж", " ", "SЅ", "-", "D", "OО"], "ДЖ S-DO"),  # but not into Macedonian
        (["1", "OО0"], "10"),
        (["Il", "D"], "ID"),
        (["Il", "d"], "ld"),
        (["1", " ", "2"], "1 2"),
        ([], ""),
        (["Д", UNKNOWN, "CС"], f"Д{UNKNOWN}С"),
    ],
)
def test_a_picture_becomes_the_letter_that_fits_its_word(options: list[str], text: str) -> None:
    assert resolve(options) == text


def test_every_text_that_matches_is_told() -> None:
    place, starts = Region(0, 0, 70, 10), tuple(range(0, 70, 10))
    lines = tuple(TextLine(words, place, starts) for words in ("Error 5", "it runs", "Error 7"))
    assert set(ScreenText(lines).matching(r"Error \d")) == {"Error 5", "Error 7"}
    assert set(ScreenText(()).matching("Error")) == set()
