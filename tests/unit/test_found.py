"""Which of the finds on a graphics screen are text."""

from __future__ import annotations

import pytest

from wintage.found import Found, texts_among, without_scraps
from wintage.image import Region

HOLE = "\N{REPLACEMENT CHARACTER}"


def found(text: str) -> Found:
    starts = tuple(range(0, 6 * len(text), 6))
    return Found((0,), 100, tuple(text), starts, Region(0, 0, 6 * len(text), 11), (True, True))


@pytest.mark.parametrize(
    ("text", "stays"),
    [
        ("Н?т", True),  # the mouse pointer lies on a letter of a short label
        ("Ye?", True),
        ("З?крыть", True),
        ("Мой к?мпьютер и с?ть", True),
        ("п?о", False),
        ("O?6", False),
        ("X?B", False),
        ("а?рта?о?т", False),
    ],
)
def test_a_line_with_holes_is_text_if_words_are_left_of_it(text: str, stays: bool) -> None:  # noqa: FBT001
    line, item = found("Корзина"), found(text.replace("?", HOLE))
    assert without_scraps([line, item]) == ([line, item] if stays else [line])


def label(text: str, font: int, x: int = 1, *, clear: bool = True) -> Found:
    """Return a short text on a row of its own, as one font reads it."""
    starts = tuple(range(x, x + 6 * len(text), 6))
    region = Region(x, 30, 6 * len(text), 11)
    return Found((font,), 40, tuple(text), starts, region, (clear, clear))


def read(*items: Found) -> list[Found]:
    return texts_among([found("Корзина"), *items], lambda item: item)[1:]


def test_the_first_of_two_fonts_that_explain_the_same_is_meant() -> None:
    one, other = label("On", 0, 1), label("0n", 2, 0)
    assert read(one, other) == [one]
    assert read(other, one) == [other]
    assert read(one, other, label("Открыть", 2, 90))[:1] == [one]


def test_another_font_is_meant_where_the_first_makes_a_scrap_of_it() -> None:
    one, other = label("OK", 1, 0, clear=False), label("OK", 2, 1)
    assert read(one, other) == [other]
    assert read(one, other._replace(clear=(True, False))) == []


def test_another_font_is_meant_where_the_first_leaves_a_hole() -> None:
    one, other = label(f"В{HOLE}се", 0, 0), label("Все", 2, 1)
    assert read(one, other) == [other]
    framed = other._replace(clear=(False, False))  # a scrap: its font writes no word here
    assert read(one, framed) == [one]


def test_another_font_is_not_meant_if_it_explains_less_or_lies_over_another_text() -> None:
    one, other = label("OK", 1, 0, clear=False), label("OK", 2, 1)
    assert read(one, other._replace(ink=39)) == []
    assert read(one, other._replace(colour=b"ink")) == []
    wide = other._replace(region=Region(1, 30, 80, 11))
    beside = label("Да", 0, 14)
    assert read(one, beside, wide) == [beside]


def test_fonts_with_the_same_letters_in_the_same_places_are_joined() -> None:
    one, other = label("K", 0, clear=False), label("К", 2)
    (line,) = read(one, other)
    assert (line.fonts, line.options, line.clear) == ((0, 2), ("KК",), (True, True))
