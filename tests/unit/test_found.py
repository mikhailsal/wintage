"""Which of the finds on a graphics screen are text."""

from __future__ import annotations

import pytest

from wintage.found import Found, without_scraps
from wintage.image import Region

HOLE = "\N{REPLACEMENT CHARACTER}"


def found(text: str, clear: tuple[bool, bool] = (True, True), y: int = 0) -> Found:
    starts = tuple(range(0, 6 * len(text), 6))
    return Found((0,), 100, tuple(text), starts, Region(0, y, 6 * len(text), 11), clear)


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


@pytest.mark.parametrize(
    ("text", "clear", "counts"),
    [
        ("eece", (False, True), False),  # out of "Greece", in a font that is not known
        ("li?on", (False, False), False),
        ("eece", (True, True), True),
        ("Пуск", (False, False), True),  # in a button with a picture, right at the frame
        ("файла", (False, True), True),
    ],
)
def test_four_letters_out_of_a_longer_word_do_not_show_that_a_font_is_in_use(
    text: str,
    clear: tuple[bool, bool],
    counts: bool,  # noqa: FBT001
) -> None:
    line, other = found(text.replace("?", HOLE), clear), found("то", (False, True), y=20)
    assert without_scraps([line, other]) == ([line, other] if counts else [])


def test_a_lone_stroke_with_a_dot_is_a_part_of_a_picture() -> None:
    word = found("Корзина")
    assert without_scraps([word, found("i", y=20), found("1", y=40)]) == [word, found("1", y=40)]
