"""The mouse in a text mode: a program of DOS shows it as one cell with its colours exchanged.

DOS has no place in the memory to look at that would be the same for every driver. But the screen
is there, and the pointer on it: the driver exchanges the colours of the cell it is on, and puts
them back when it goes. So the pointer is taken to the corner of the screen, where it is for sure,
then to its cell, and each time the two cells that have changed tell where it is.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from wintage.image import Region
from wintage.pointer import PACKET_S, SLAM, NotClickedError
from wintage.screentext import ScreenText, TextLine
from wintage.textscreen import NARROW_COLUMNS

if TYPE_CHECKING:
    from wintage.png import RgbImage
    from wintage.pointer import Place, Sleep
    from wintage.textscreen import TextScreen

COLUMN, ROW = 8, 16  # units of the mouse from one cell to the next, as every driver begins with
NO_DRAG = "the screen is in a text mode: nothing can be dragged there"
UNIT = 8  # units of one move at first: a driver may speed a faster mouse up
COLOURS = 0x77  # the driver turns these bits of the colours over; the brightness may be lost
STANDS_S = 0.2  # a move that comes late has come by then
MOVED = 2  # cells change when the pointer goes from one to another
ROUNDS = 8  # legs on the way to a cell
CORNER_S = (0.1, 0.4, 1.5)  # to get into the corner; more for a guest slowed down by others
LOOK_S = 0.03
LOOKS = 20  # after so many without a change, the guest did not follow


class Guest(Protocol):
    """What it takes to drive the pointer (:class:`wintage.vm.Vm` has it)."""

    def text_screen(self) -> TextScreen | None:
        """Return the text screen; None in a graphics mode."""
        ...

    def move_mouse(self, dx: int, dy: int) -> None:
        """Move the mouse by so many of its units."""
        ...


def text_mode(guest: Guest, frame: RgbImage) -> TextScreen | None:
    """Return the text screen if this frame shows one: Windows does not tell the BIOS of its own."""
    screen = guest.text_screen()
    drawn = screen is not None and screen.state.draws(frame.width, frame.height)
    return screen if drawn else None


def on_pixels(screen: TextScreen, width: int, height: int) -> ScreenText:
    """Return the rows of a text mode with their places on a picture of so many pixels."""
    wide, high = width // screen.state.columns, height // screen.state.rows
    lines = []
    for row, line in enumerate(screen.lines):
        if text := line.rstrip():
            region = Region(0, row * high, len(text) * wide, high)
            lines.append(TextLine(text, region, tuple(range(0, region.width, wide))))
    return ScreenText(tuple(lines))


@dataclass(frozen=True)
class CellPointer:
    """The mouse pointer of a program in a text mode. ``sleep`` may raise to give up."""

    guest: Guest
    sleep: Sleep

    def move_to(self, cell: Place) -> None:
        """Bring the pointer to a cell, column and row from 0, or raise NotClickedError."""
        if not any(self._come(cell, pause) for pause in CORNER_S):
            raise NotClickedError(
                f"no mouse pointer comes to column {cell[0]}, row {cell[1]} of the text screen: "
                "the program has no mouse, or shows it in its own way"
            )

    def _come(self, cell: Place, pause: float) -> bool:
        """Go to the corner and from there to the cell; tell whether the pointer is seen there."""
        look = self._look()
        size = look.state.columns, look.state.rows
        step = (COLUMN * 2 if size[0] <= NARROW_COLUMNS else COLUMN), ROW
        self._travel(-size[0] * step[0] - SLAM, -size[1] * step[1] - SLAM, SLAM)
        self.sleep(pause)
        # From the corner of the cell to its middle: a lost unit or two will not matter then.
        self._travel(step[0] // 2, step[1] // 2, 1)
        self.sleep(pause)
        here, look = (0, 0), self._look()
        goals = [(1, 0), cell] if cell == here else [cell]  # it must be seen to move
        for goal in goals:
            for turn in range(ROUNDS):
                if here == goal:
                    break
                way = (goal[0] - here[0]) * step[0], (goal[1] - here[1]) * step[1]
                self._travel(*way, max(1, UNIT >> turn))  # slower, if it went past the goal
                now = self._settled(look)
                there = _follow(look, now, here)
                if there is None:
                    return False
                here, look = there, now
        if here != cell:
            return False
        self.sleep(STANDS_S + pause)
        column, row = cell
        return self._look().attributes[row][column] == look.attributes[row][column]

    def _travel(self, dx: int, dy: int, unit: int) -> None:
        while dx or dy:
            x, y = (max(-unit, min(unit, way)) for way in (dx, dy))
            self.guest.move_mouse(x, y)
            self.sleep(PACKET_S)
            dx, dy = dx - x, dy - y

    def _look(self) -> TextScreen:
        screen = self.guest.text_screen()
        if screen is None:
            raise NotClickedError("the screen has left the text mode")
        return screen

    def _settled(self, before: TextScreen) -> TextScreen:
        """Look until the colours have changed and stand still, or for a while."""
        last = before
        for _ in range(LOOKS):
            self.sleep(LOOK_S)
            now = self._look()
            if now.attributes == last.attributes != before.attributes:
                return now
            last = now
        return last


def _follow(before: TextScreen, now: TextScreen, here: Place) -> Place | None:
    """Return the cell the pointer went to from ``here``; None if that cannot be told.

    The cell it left and the one it came to have their colours turned over, and no other has: a
    program that repaints a part of the screen is not taken for a pointer.
    """
    turned = {
        (column, row)
        for row, (olds, news) in enumerate(zip(before.attributes, now.attributes, strict=False))
        for column, (old, new) in enumerate(zip(olds, news, strict=False))
        if (old ^ new) & COLOURS == COLOURS
    }
    if len(turned) != MOVED or here not in turned:
        return None
    return next(cell for cell in turned if cell != here)
