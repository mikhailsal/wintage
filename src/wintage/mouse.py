"""What the mouse does beside a move and a click: a drag, the wheel, keys held meanwhile."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from wintage.holding import held_down
from wintage.keys import button_events, call_off_events, key_events, wheel_events
from wintage.pointer import NotClickedError, Pointer
from wintage.uptake import wait_seen

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.pointer import Place, Sleep
    from wintage.vm import Vm

COMBO_HOLD_S = 0.6  # where the guest does not tell when it has taken a combination
BUTTON_HOLD_S = 0.1
DROP_S = 0.3  # what lies under the thing dragged has lit up
NOTCH_S = 0.05  # between two notches of the wheel


def roll(vm: Vm, notches: int, sleep: Sleep) -> None:
    """Turn the wheel: down with a number above 0, up with one below."""
    for _ in range(abs(notches)):
        sleep(0)
        vm.qmp.execute("input-send-event", wheel_events(down=notches > 0))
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


def drag(vm: Vm, place: Place, button: str, sleep: Sleep, held: tuple[str, ...]) -> None:
    """Press a mouse button where the pointer is, and release it at another place.

    Given up on the way, it is called off with ``esc``: nothing is dropped where it came to.
    ``held`` are the keys that are down meanwhile.
    """
    pointer = Pointer(vm, sleep, search=False)
    if pointer.place() is None:
        raise NotClickedError("nothing tells where the pointer is")
    sleep(0)
    down, up = button_events(button, down=True), button_events(button, down=False)
    with held_down(vm.qmp, down, up, call_off_events(button, held)):
        sleep(BUTTON_HOLD_S)
        try:
            pointer.hold_at(place, DROP_S)
        except NotClickedError as error:
            raise NotClickedError(f"the drag was called off: {error}") from error
