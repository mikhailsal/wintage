"""The mouse in a text mode, against a driver of DOS made up here."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

import pytest

from wintage.cells import CellPointer, on_pixels, text_mode
from wintage.image import Region
from wintage.mouse import move_to, pointer_place
from wintage.png import RgbImage
from wintage.pointer import NotClickedError
from wintage.textscreen import TextScreen, VideoState

if TYPE_CHECKING:
    from wintage.vm import Vm

BLUE = 0x17


@dataclass
class DosMouse:
    """A guest whose driver shows the pointer by exchanging the colours of its cell."""

    columns: int = 80
    rows: int = 25
    at: list[int] = field(default_factory=lambda: [321, 205])  # in units of the mouse
    lost: list[int] = field(default_factory=list)  # moves that never come, by their number
    shown: bool = True
    slept: float = 0.0
    slow: float = 0.0  # until then the guest takes no moves
    waiting: list[tuple[int, int]] = field(default_factory=list)
    repaints: bool = False  # the program changes other colours all the time
    graphics: bool = False
    moves: int = 0
    turns: tuple[int, int] = (0, 0)  # with no pointer, the program changes the colours of row 0
    doubles: int = 1000  # moves of so many units and more go twice as far
    late: int = 0  # so many looks after the pointer has come it goes on, 5 columns

    def __post_init__(self) -> None:
        self.step = 16 if self.columns == 40 else 8, 16

    def cell(self) -> tuple[int, int]:
        return self.at[0] // self.step[0], self.at[1] // self.step[1]

    def move_mouse(self, dx: int, dy: int) -> None:
        self.moves += 1
        if self.moves not in self.lost:
            fast = max(abs(dx), abs(dy)) >= self.doubles
            self.waiting.append((dx * 2, dy * 2) if fast else (dx, dy))

    def sleep(self, seconds: float) -> None:
        self.slept += seconds

    def text_screen(self) -> TextScreen | None:
        if self.graphics:
            return None
        while self.waiting and self.slept >= self.slow:
            ends = self.columns * self.step[0] - 1, self.rows * self.step[1] - 1
            by = self.waiting.pop(0)
            self.at = [
                max(0, min(end, at + way)) for end, at, way in zip(ends, self.at, by, strict=True)
            ]
        colours = [bytearray([BLUE] * self.columns) for _ in range(self.rows)]
        if self.repaints:
            colours[0][5] = colours[3][7] = 0x10 + int(self.slept * 100) % 7
        if self.late and self.cell() == (42, 12):
            self.late -= 1
            if not self.late:
                self.at[0] += 40
        if self.turns[0] and self.cell() != (0, 0):
            colours[0][: self.turns[1]] = bytes([BLUE ^ self.turns[0]] * self.turns[1])
        if self.shown:
            column, row = self.cell()
            colours[row][column] ^= 0x77
        state = VideoState(3, self.columns, self.rows, 0, 0, 0)
        return TextScreen(state, (" " * self.columns,) * self.rows, tuple(map(bytes, colours)))


def go(guest: DosMouse, cell: tuple[int, int]) -> tuple[int, int]:
    CellPointer(guest, guest.sleep).move_to(cell)
    return guest.cell()


@pytest.mark.parametrize("cell", [(0, 0), (1, 0), (0, 1), (42, 12), (79, 24)])
@pytest.mark.parametrize("columns", [80, 40])
def test_the_pointer_comes_to_a_cell(columns: int, cell: tuple[int, int]) -> None:
    cell = min(cell[0], columns - 1), cell[1]
    assert go(DosMouse(columns), cell) == cell


def test_it_stands_in_the_middle_of_the_cell() -> None:
    guest = DosMouse()
    go(guest, (10, 5))
    assert guest.at == [10 * 8 + 4, 5 * 16 + 8]


def test_moves_that_were_lost_are_made_up_for() -> None:
    guest = DosMouse()
    go(guest, (42, 12))
    assert guest.moves > 30
    again = DosMouse(lost=list(range(guest.moves - 8, guest.moves - 3)))
    assert go(again, (42, 12)) == (42, 12)


@pytest.mark.parametrize("cell", [(0, 0), (1, 0), (42, 12), (79, 24)])
@pytest.mark.parametrize("doubles", [8, 4, 2])
def test_a_driver_that_doubles_fast_moves_is_given_slower_ones(
    doubles: int, cell: tuple[int, int]
) -> None:
    assert go(DosMouse(doubles=doubles), cell) == cell


def test_a_guest_that_wakes_up_late_is_given_time() -> None:
    assert go(DosMouse(slow=1.5), (42, 12)) == (42, 12)


def test_a_program_that_changes_colours_meanwhile_does_not_matter() -> None:
    assert go(DosMouse(repaints=True), (42, 12)) == (42, 12)


@pytest.mark.parametrize("cell", [(0, 0), (42, 12)])
def test_a_program_with_no_mouse_is_told(cell: tuple[int, int]) -> None:
    with pytest.raises(NotClickedError, match=f"column {cell[0]}, row {cell[1]} of the text"):
        go(DosMouse(shown=False), cell)


@pytest.mark.parametrize("turns", [(0x10, 80), (0x77, 80), (0x10, 2)])
def test_a_program_that_repaints_is_not_taken_for_a_pointer(turns: tuple[int, int]) -> None:
    with pytest.raises(NotClickedError, match="no mouse pointer comes"):
        go(DosMouse(shown=False, turns=turns), (1, 0))


def test_a_move_that_comes_late_is_noticed() -> None:
    guest = DosMouse(late=3)
    assert go(guest, (42, 12)) == (42, 12)
    assert guest.late == 0  # it did come


def test_a_screen_that_has_left_the_text_mode_is_told() -> None:
    with pytest.raises(NotClickedError, match="has left the text mode"):
        go(DosMouse(graphics=True), (1, 1))


def test_the_rows_have_their_places_on_the_picture() -> None:
    screen = TextScreen(VideoState(3, 80, 25, 0, 0, 0), ("  File ", "", "C:\\>"), ())
    lines = on_pixels(screen, 720, 400).lines
    assert [(line.text, line.region) for line in lines] == [
        ("  File", Region(0, 0, 54, 16)),
        ("C:\\>", Region(0, 32, 36, 16)),
    ]
    assert [match.center for match in on_pixels(screen, 720, 400).find("File")] == [(36, 8)]


def picture(width: int, height: int) -> RgbImage:
    return RgbImage(width, height, bytes(width * height * 3))


class DosVm(DosMouse):
    def frame(self) -> RgbImage:
        return picture(720, 400)


def test_a_place_in_pixels_is_a_cell_in_a_text_mode() -> None:
    vm = DosVm()
    move_to(cast("Vm", vm), (719, 399), vm.sleep)
    assert vm.cell() == (79, 24)
    move_to(cast("Vm", vm), (45, 15), vm.sleep)
    assert vm.cell() == (5, 0)
    assert pointer_place(cast("Vm", vm)) is None
    with pytest.raises(NotClickedError, match="is outside the"):
        move_to(cast("Vm", vm), (720, 1), vm.sleep)


def test_an_old_record_of_a_text_mode_is_not_taken_for_one() -> None:
    guest = DosMouse()
    assert text_mode(guest, picture(720, 400)) is not None
    assert text_mode(guest, picture(1024, 768)) is None
    guest.graphics = True
    assert text_mode(guest, picture(720, 400)) is None
