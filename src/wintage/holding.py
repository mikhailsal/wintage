"""Keys and mouse buttons that are kept down, and let go whatever happens."""

from __future__ import annotations

import contextlib
import time
from typing import TYPE_CHECKING

from wintage.keys import key_events
from wintage.qmp import QmpError
from wintage.typist import HalfTypedError, NotTypedError
from wintage.uptake import unread, wait_read

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.qmp import QmpClient
    from wintage.uptake import Sleep
    from wintage.vm import Vm

    Events = dict[str, object]

REPEAT_AFTER_S, REPEAT_S = 0.5, 0.1  # as a keyboard does
COMBO_HOLD_S = 0.6  # where the guest does not tell when it has taken a combination


@contextlib.contextmanager
def held_down(
    qmp: QmpClient, down: Events, up: Events, off: Events | None = None
) -> Iterator[None]:
    """Keep keys or a mouse button down; ``off``, if given, lets them go after a failure.

    What cannot be let go, for QEMU does not answer, is owed: whatever is held around it lets that
    go too. With the outermost it ends: later it could get into another window. For the same
    reason nothing is called off any more, only let go, once another thing goes down.
    """
    end = off or up
    qmp.holds += 1
    try:
        _put_down(qmp, down)
        yield
        end = up  # it may be done, with only the answer lost: do no more than that again
        qmp.execute("input-send-event", up)
    except BaseException:  # a key left down would spoil everything typed later
        qmp.owed.append([end, up])
        _release(qmp)
        raise
    finally:
        qmp.holds -= 1
        if not qmp.holds:
            qmp.owed.clear()


def _put_down(qmp: QmpClient, down: Events) -> None:
    """Press; what is owed is only let go from then on, unless this was refused or not sent."""
    pressed = True
    try:
        qmp.execute("input-send-event", down)
    except (OSError, QmpError):
        pressed = qmp.unanswered
        raise
    finally:
        if pressed:
            for debt in qmp.owed:
                debt[0] = debt[1]


def _release(qmp: QmpClient) -> None:
    """Let go of all that is owed after a failure, as well as it can be done."""
    if not qmp.unanswered and _pay(qmp):
        return
    # The connection is lost, or an answer may still be on its way: begin anew.
    with contextlib.suppress(OSError, QmpError):
        qmp.close()
        qmp.connect()
        _pay(qmp)


def _pay(qmp: QmpClient) -> bool:
    """Send what is owed, each on its own: one refusal does not keep the others back."""
    for debt in list(qmp.owed):
        if qmp.unanswered:
            return False
        events, again = debt
        debt[0] = again  # if this is broken off, it may be done: then do no more than let go
        try:
            qmp.execute("input-send-event", events)
        except (OSError, QmpError):
            if not qmp.unanswered:  # it was refused, or not sent
                debt[0] = events
        else:
            qmp.owed = [each for each in qmp.owed if each is not debt]
    return not qmp.owed


def keep_down(vm: Vm, keys: tuple[str, ...], seconds: float, sleep: Sleep) -> None:
    """Keep a combination down for so long, and send the last key again and again meanwhile.

    A game asks whether a key is down, an editor counts how often it comes. What the guest has not
    read yet is not added to: the keyboard drops what is too much, the end of the key as well.
    A combination stays for at least as long as Windows may take to look whether ctrl is down.
    """
    seconds = seconds if len(keys) == 1 else max(seconds, COMBO_HOLD_S)
    with held_down(vm.qmp, key_events(keys, down=True), key_events(keys[::-1], down=False)):
        end = time.monotonic() + seconds  # from when it is down: the answer may take a while
        sleep(min(seconds, REPEAT_AFTER_S))
        while (left := end - time.monotonic()) > 0:
            if not unread(vm):
                vm.qmp.execute("input-send-event", key_events(keys[-1:], down=True))
            sleep(min(left, REPEAT_S))
        try:
            wait_read(vm, sleep)
        except NotTypedError as error:
            raise HalfTypedError(f"{error} ({'-'.join(keys)} was held)") from error
