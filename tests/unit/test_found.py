"""Which of the finds on a graphics screen are text."""

from __future__ import annotations

import pytest

from wintage.found import Found, without_scraps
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
