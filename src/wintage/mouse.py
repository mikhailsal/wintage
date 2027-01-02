"""What the mouse does beside a move and a click: a drag, the wheel, keys held meanwhile."""

from __future__ import annotations

import contextlib
import time
from typing import TYPE_CHECKING

from wintage.cells import NO_DRAG, CellPointer, text_mode
from wintage.holding import COMBO_HOLD_S, held_down
from wintage.keys import button_events, call_off_events, key_events, wheel_events
from wintage.pointer import NotClickedError, Pointer, PressedError, check_inside
from wintage.qmp import QmpError
from wintage.uptake import Uptake, wait_seen

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.pointer import Place, Sleep
    from wintage.vm import Vm

BUTTON_HOLD_S = 0.1
DOUBLE_PAUSE_S = 0.08  # Windows takes two clicks within 0.5 s as a double one
DROP_S = 0.3  # what lies under the thing dragged has lit up
FAILURES = (NotClickedError, QmpError, OSError)  # of a look at the pointer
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


def pointer_places(vm: Vm) -> list[Place]:
    """Return all places where the pointer may be, the likeliest first; none as above."""
    return [] if text_mode(vm, vm.frame()) else Pointer(vm, time.sleep).places()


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

    ``at`` is where that must be: it is proven before the button goes down. After that the pointer
    is only looked at, never moved: a click must not become a drag. Nobody can look in a text mode,
    nor if no place is given: there the button goes down wherever the pointer is.
    """
    pointer = Pointer(vm, sleep)
    if at is not None and text_mode(vm, vm.frame()):
        at = None
    if at is not None:
        _back_to(pointer, at)
    due, pressed = 2 if double else 1, 0
    try:
        while pressed < due:
            if pressed:
                sleep(DOUBLE_PAUSE_S)
                _look(pointer, at)
            sleep(0)  # the last chance to give it up
            with held_down(
                vm.qmp, button_events(button, down=True), button_events(button, down=False)
            ):
                pressed += 1
                _hold(pointer, at, sleep)
    except FAILURES as error:
        if not pressed:
            raise
        raise PressedError(
            _pressed(error, " perhaps once only" if pressed < due else "")
        ) from error


def _back_to(pointer: Pointer, place: Place) -> None:
    """Bring it there once more, if it is not there any more."""
    if not pointer.is_at(place):
        pointer.move_to(place)


def _hold(pointer: Pointer, place: Place | None, sleep: Sleep) -> None:
    """Keep the button down for a while, and look if the pointer is still there."""
    if place is not None:
        pointer.wait_read()  # a busy guest takes the button late
    sleep(BUTTON_HOLD_S)
    _look(pointer, place)


def _look(pointer: Pointer, place: Place | None) -> None:
    if place is not None and pointer.is_gone(place):
        raise NotClickedError(f"a program has moved the pointer away from {place[0]},{place[1]}")


def _pressed(error: Exception, times: str = "") -> str:
    """Say what went wrong once the button was down, so that nobody just does it again."""
    return f"the button went down{times}, but {error}. Look what came of it before you repeat it"


def drag(
    vm: Vm, way: tuple[Place | None, Place], button: str, sleep: Sleep, held: tuple[str, ...]
) -> None:
    """Press a mouse button where the pointer is, and release it at another place.

    ``way`` is from where to where; None if it is to begin where the pointer is, wherever that be.
    Given up on the way, it is called off with ``esc``: nothing is dropped where it came to.
    ``held`` are the keys that are down meanwhile.
    """
    start, place = way
    if text_mode(vm, vm.frame()):  # nothing would tell where the pointer is on its way
        raise NotClickedError(NO_DRAG)
    pointer = Pointer(vm, sleep, search=False)
    if pointer.place() is None:
        raise NotClickedError("nothing tells where the pointer is")
    down, up = button_events(button, down=True), button_events(button, down=False)
    with pointer.limited(f"did not come to {place[0]},{place[1]}"):
        if start is not None:
            _back_to(pointer, start)
        sleep(0)
        with held_down(vm.qmp, down, up, call_off_events(button, held)):
            try:
                _hold(pointer, start, sleep)
                pointer.hold_at(place, DROP_S)
            except FAILURES as error:
                raise NotClickedError(f"the drag was called off: {_pressed(error)}") from error
