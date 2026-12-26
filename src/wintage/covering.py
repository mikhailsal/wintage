"""The mouse pointer over a text hides a letter of it, and the text is not found then."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from wintage.pointer import NotClickedError
from wintage.qmp import QmpError
from wintage.screentext import UNKNOWN, ScreenText

if TYPE_CHECKING:
    from wintage.image import Region
    from wintage.png import RgbImage
    from wintage.pointer import Place, Sleep
    from wintage.vm import Vm
    from wintage.waiting import AnyScreen, Screen

# What a pointer of Windows may cover, from its place: an arrow hangs down to the right, with an
# hourglass beside it; the one for text and the cross lie around it.
LEFT, UP, RIGHT, DOWN = 8, 10, 24, 24
GAP = 8  # pixels between a text and a pointer that was put beside it
DRAWN_S = 0.15  # the pointer is drawn at its new place


def text_under(screen: AnyScreen | None, pointer: Place | None) -> tuple[str, Region] | None:
    """Return the line of a graphics screen that a pointer there makes unreadable, if any."""
    if not isinstance(screen, ScreenText) or pointer is None:
        return None
    x, y = pointer
    for line in screen.lines:
        at = line.region
        level = at.y < y + DOWN and y - UP < at.y + at.height
        if level and at.x < x + RIGHT and x - LEFT < at.x + at.width and UNKNOWN in line.text:
            return line.text, at
    return None


def uncover(vm: Vm, frame: RgbImage, screen: AnyScreen, sleep: Sleep) -> RgbImage | None:
    """Put the pointer beside what it may hide, at the same height; return the screen then.

    It stays in the same item of a menu so: another one might open a menu of its own. None if
    nobody knows where the pointer is, or if it does not go there.
    """
    pointer = vm.pointer_place()
    if pointer is None or not (0 <= pointer[0] < frame.width and 0 <= pointer[1] < frame.height):
        return None
    under = text_under(screen, pointer)
    left, right = pointer[0] - LEFT, pointer[0] + RIGHT  # a short text may be hidden as a whole
    if under is not None:
        left, right = min(left, under[1].x), max(right, under[1].x + under[1].width)
    for x in (right + GAP + LEFT, left - GAP - RIGHT):
        if 0 <= x < frame.width:
            with contextlib.suppress(NotClickedError):
                vm.move_to((x, pointer[1]), sleep)
                sleep(DRAWN_S)
                return vm.frame()
    return None


def told_cover(source: Screen, screen: AnyScreen | None) -> str:
    """Say which line the pointer makes unreadable, for the message of a text that did not come."""
    if not isinstance(screen, ScreenText) or UNKNOWN not in screen.text():
        return ""  # nobody needs to ask for the pointer
    with contextlib.suppress(QmpError, OSError):
        under = text_under(screen, source.pointer_place())
        if under is not None:
            return f"; the mouse pointer lies over {under[0]!r}: move it away"
    return ""
