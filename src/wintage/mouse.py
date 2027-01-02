"""What the mouse does beside a move and a click: a drag, the wheel, keys held meanwhile."""

from __future__ import annotations

import contextlib
import time
from typing import TYPE_CHECKING

from wintage.cells import CellPointer, text_mode
from wintage.holding import COMBO_HOLD_S, held_down
from wintage.keys import button_events, call_off_events, key_events, wheel_events
from wintage.pointer import NotClickedError, Pointer, check_inside
from wintage.uptake import Uptake, wait_seen

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.pointer import Place, Sleep
    from wintage.vm import Vm

BUTTON_HOLD_S = 0.1
DONE_S = 0.05  # the longest that was seen from a report read to what the guest made of it
DOUBLE_PAUSE_S = 0.08  # Windows takes two clicks within 0.5 s as a double one
DROP_S = 0.3  # what lies under the thing dragged has lit up
NOTCH_S = 0.1  # between two notches of the wheel, where the guest does not tell of them


def move_to(vm: Vm, place: Place, sleep: Sleep) -> float:
    """Bring the pointer to a place in pixels; in a text mode, to the cell that is there.

    Return how many seconds ago the last move was; 0 in a text mode: no tooltips come there.
    """
    frame = vm.frame()
    screen = text_mode(vm, frame)
    if screen is None:
        return Pointer(vm, sleep).move_to(place)
    check_inside(place, (frame.width, frame.height))
    columns, rows = screen.state.columns, screen.state.rows
    cell = place[0] * columns // frame.width, place[1] * rows // frame.height
    CellPointer(vm, sleep).move_to(cell)
    return 0.0


def pointer_place(vm: Vm) -> Place | None:
    """Return where the pointer is, in pixels; None if it is not known, as in a text mode."""
    return None if text_mode(vm, vm.frame()) else Pointer(vm, time.sleep).place()


def roll(vm: Vm, notches: int, sleep: Sleep) -> None:
    """Turn the wheel: down with a number above 0, up with one below.

    Windows makes one notch of those that come before the program in front has taken the first.
    """
    uptake = Uptake(vm, (), sleep)
    for notch in range(abs(notches)):
        sleep(0)
        if notch:
            uptake.aim()  # another window may have come to the front
        vm.qmp.execute("input-send-event", wheel_events(down=notches > 0))
        vm.wait_read(sleep)
        uptake.wait()
        if not uptake.tells:
            sleep(NOTCH_S)


@contextlib.contextmanager
def holding(vm: Vm, keys: tuple[str, ...], sleep: Sleep) -> Iterator[None]:
    """Keep ctrl or shift down while the mouse does something."""
    if not keys:
        yield
        return
    vm.wait_read(sleep)
    sleep(0)  # the last chance to give it up before a key goes down
    with held_down(vm.qmp, key_events(keys, down=True), key_events(keys[::-1], down=False)):
        wait_seen(vm, keys, sleep)
        sleep(COMBO_HOLD_S)
        yield
        sleep(COMBO_HOLD_S)  # the program looks at them when it gets to the button


def press_at(vm: Vm, button: str, sleep: Sleep, *, double: bool, at: Place | None) -> None:
    """Press a mouse button where the pointer is, once or twice, and release it.

    ``at`` is where that must be, in a graphics mode. A program may put the pointer elsewhere at any
    time: so it is looked at just before, and told if it was not there while the button was down.
    """
    pointer = Pointer(vm, sleep)
    if at is not None:
        _back_to(pointer, at)
    for pause in (0, DOUBLE_PAUSE_S) if double else (0,):
        sleep(pause)
        with held_down(vm.qmp, button_events(button, down=True), button_events(button, down=False)):
            _hold(pointer, at, sleep)
        if at is not None:
            _watch_up(pointer, at, sleep)
    if at is not None:
        _check(pointer, at, "the button went down")


def _back_to(pointer: Pointer, place: Place) -> None:
    """Bring it there once more, if it is not there any more."""
    if not pointer.is_at(place):
        pointer.move_to(place)


def _hold(pointer: Pointer, place: Place | None, sleep: Sleep) -> None:
    """Keep the button down for a while, and see that it went down where it should."""
    if place is not None:
        pointer.wait_read()  # a busy guest takes the button late, and things may have changed
    sleep(BUTTON_HOLD_S)
    if place is not None:
        pointer.watch(place)


def _watch_up(pointer: Pointer, place: Place, sleep: Sleep) -> None:
    pointer.wait_read()
    sleep(DONE_S)
    pointer.watch(place)


def _check(pointer: Pointer, place: Place, went: str) -> None:
    """Refuse if the pointer was elsewhere. In doubt it is moved for that, but never in a click."""
    if not pointer.stayed(place):
        raise NotClickedError(
            f"{went}, but the pointer has not stayed at {place[0]},{place[1]}: a "
            "program has put it elsewhere. Look what has come of it before you click again"
        )


def drag(
    vm: Vm, way: tuple[Place | None, Place], button: str, sleep: Sleep, held: tuple[str, ...]
) -> None:
    """Press a mouse button where the pointer is, and release it at another place.

    ``way`` is from where to where; None if it is to begin where the pointer is, wherever that be.
    Given up on the way, it is called off with ``esc``: nothing is dropped where it came to.
    ``held`` are the keys that are down meanwhile.
    """
    start, place = way
    pointer = Pointer(vm, sleep, search=False)
    if pointer.place() is None:
        raise NotClickedError("nothing tells where the pointer is")
    if start is not None:
        _back_to(pointer, start)
    sleep(0)
    down, up = button_events(button, down=True), button_events(button, down=False)
    with held_down(vm.qmp, down, up, call_off_events(button, held)):
        try:
            _hold(pointer, start, sleep)
            if start is not None:
                _check(pointer, start, "the button went down")
            pointer.hold_at(place, DROP_S)
        except NotClickedError as error:
            raise NotClickedError(f"the drag was called off: {error}") from error
    _watch_up(pointer, place, sleep)
    _check(pointer, place, "the button went up")
