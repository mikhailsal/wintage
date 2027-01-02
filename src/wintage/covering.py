"""The mouse pointer over a text hides a letter of it, and the text is not found then."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from wintage.pointer import BusyGuestError, NotClickedError
from wintage.qmp import QmpError
from wintage.screentext import UNKNOWN, ScreenText

if TYPE_CHECKING:
    from wintage.png import RgbImage
    from wintage.pointer import Place, Sleep
    from wintage.screentext import TextLine
    from wintage.vm import Vm
    from wintage.waiting import AnyScreen, Screen

# What a pointer of Windows may cover, from its place: an arrow hangs down to the right, with an
# hourglass beside it; the one for text and the cross lie around it.
LEFT, UP, RIGHT, DOWN = 8, 10, 24, 24
GAP = 8  # pixels between a text and a pointer that was put beside it
DRAWN_S = 0.15  # the pointer is drawn at its new place


def texts_under(screen: AnyScreen | None, pointer: Place) -> list[TextLine]:
    """Return the lines of a graphics screen with a letter that a pointer there may hide."""
    if not isinstance(screen, ScreenText):
        return []
    x, y = pointer
    found = []
    for line in screen.lines:
        area = line.region
        ends = (*line.starts[1:], area.x + area.width)
        letters = zip(line.text, line.starts, ends, strict=True)
        if (area.y < y + DOWN and y - UP < area.y + area.height) and any(
            char == UNKNOWN and left < x + RIGHT and x - LEFT < right
            for char, left, right in letters
        ):
            found.append(line)
    return found


def covered(source: Screen, screen: AnyScreen | None) -> list[TextLine]:
    """Return the lines the pointer may hide a letter of, wherever it may lie now."""
    if not isinstance(screen, ScreenText) or UNKNOWN not in screen.text():
        return []  # nobody needs to ask for the pointer
    places = source.pointer_places()
    return [line for line in screen.lines if any(line in texts_under(screen, at) for at in places)]


def uncover(vm: Vm, frame: RgbImage, screen: AnyScreen, sleep: Sleep) -> RgbImage | None:
    """Put the pointer beside what it may hide, at the same height; return the screen then.

    It stays in the same item of a menu so: another one might open a menu of its own. It goes to
    the right, or to the left if only there it lies on no other text: what is to be clicked may be
    just that one, such as the next tab of a sheet. None if nobody knows where the pointer is, or
    if it does not go there; a guest too busy for it is told.
    """
    width, height = frame.width, frame.height
    places = [(x, y) for x, y in vm.pointer_places() if 0 <= x < width and 0 <= y < height]
    if not places:
        return None
    pointer = next((at for at in places if texts_under(screen, at)), places[0])
    under = [line.region for line in texts_under(screen, pointer)]
    # A short text may be hidden as a whole: so what the pointer may cover counts too.
    left = min(pointer[0] - LEFT, *(each.x for each in under), pointer[0])
    right = max(pointer[0] + RIGHT, *(each.x + each.width for each in under), pointer[0])
    sides = (right + GAP + LEFT, left - GAP - RIGHT)
    for x in sorted(sides, key=lambda x: _on_text(screen, (x, pointer[1]))):
        if 0 <= x < frame.width:
            try:
                vm.move_to((x, pointer[1]), sleep)
            except BusyGuestError:  # else a text that is there would be told as gone
                raise
            except NotClickedError:
                continue
            sleep(DRAWN_S)
            return vm.frame()
    return None


def _on_text(screen: AnyScreen, pointer: Place) -> bool:
    """Tell whether a pointer there would lie on a text."""
    if not isinstance(screen, ScreenText):
        return False
    x, y = pointer
    return any(
        area.x < x + RIGHT
        and x - LEFT < area.x + area.width
        and area.y < y + DOWN
        and y - UP < area.y + area.height
        for area in (line.region for line in screen.lines)
    )


def told_cover(source: Screen, screen: AnyScreen | None) -> str:
    """Say which line the pointer makes unreadable, for the message of a text that did not come."""
    with contextlib.suppress(QmpError, OSError):
        lines = " and ".join(repr(line.text) for line in covered(source, screen))
        return f"; the mouse pointer lies over {lines}: move it away" if lines else ""
    return ""
