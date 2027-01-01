"""What a click is sent to on painted screens, where a letter or a speck more changes the choice."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest
from letters import BLACK, GREY, HEIGHT, WHITE, Canvas, make_font
from test_clicking import FakeVm

from wintage.clicking import Click, aim
from wintage.fonts import Font, Glyph
from wintage.front import Front, Layer
from wintage.image import Region
from wintage.reading import Reader
from wintage.screentext import UNKNOWN

if TYPE_CHECKING:
    from wintage.pagelink import PageView
    from wintage.png import RgbImage
    from wintage.screentext import ScreenText
    from wintage.vm import Vm

FONT = make_font()
BOLD = Font(
    "Bold",
    HEIGHT,
    FONT.ascent,
    bold=True,
    glyphs=tuple(
        Glyph(
            glyph.chars,
            tuple(a | b for a, b in zip((*glyph.columns, 0), (0, *glyph.columns), strict=True)),
        )
        for glyph in FONT.glyphs
    ),
)
NAVY = (0, 0, 128)
ACTIVE = Region(0, 0, 160, 22)


class PaintedVm(FakeVm):
    """A machine that shows a painted screen, with the pointer on a label until it is moved."""

    def __init__(self, canvas: Canvas, pointer: Region | None = None) -> None:
        windows = Front(None, None, (Layer(ACTIVE, None, active=True),))
        super().__init__(windows=windows)
        self.canvas, self.pointer = canvas, pointer
        self.at = (pointer.x, pointer.y) if pointer else (-1, -1)

    def frame(self) -> RgbImage:
        shown = Canvas(self.canvas.width, self.canvas.height)
        shown.pixels[:] = self.canvas.pixels
        if self.pointer and self.at == (self.pointer.x, self.pointer.y):
            spot = self.pointer
            shown.box((spot.x, spot.y, spot.width, spot.height), GREY)
        return shown.image()

    def read_screen(self, frame: RgbImage, _page: PageView | None = None) -> ScreenText:
        return Reader([FONT, BOLD]).read(frame)


def target(vm: PaintedVm, pattern: str) -> tuple[int, int]:
    aim(cast("Vm", vm), Click(pattern), vm.frame(), lambda _seconds: None)
    return vm.at


@pytest.mark.parametrize("pattern", ["OK", "^OK$"])
def test_specks_before_a_label_do_not_send_the_click_to_another_window(pattern: str) -> None:
    canvas = Canvas()
    canvas.box((6, 1, 40, 16), NAVY)
    canvas.write((16, 3), "OK", FONT, WHITE)
    canvas.dot(8, 11, WHITE)
    canvas.dot(10, 11, WHITE)
    canvas.write((8, 25), "OK", FONT)
    assert target(PaintedVm(canvas), pattern) == (22, 13)


def test_a_label_partly_under_the_pointer_is_not_taken_for_the_one_in_another_window() -> None:
    canvas = Canvas()
    canvas.box((2, 1, 1, 15), BLACK)
    canvas.write((5, 3), "ДОСКА", FONT)
    canvas.write((52, 25), "ДОСКА", BOLD)
    vm = PaintedVm(canvas, Region(18, 6, 3, 9))
    assert [line.text for line in vm.read_screen(vm.frame()).lines] == [f"ДО{UNKNOWN}КА", "ДОСКА"]
    assert target(vm, "ДОСКА") == (20, 13)


def test_a_button_with_specks_before_it_wins_over_a_sentence_that_names_it() -> None:
    canvas = Canvas()
    canvas.write((8, 3), "HOP COD HOP", FONT)
    canvas.write((20, 25), "COD", FONT)
    canvas.dot(12, 33, BLACK)  # two specks, a space before it
    canvas.dot(14, 33, BLACK)
    assert target(PaintedVm(canvas), "COD") == (29, 35)
