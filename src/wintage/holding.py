"""Keys and mouse buttons that are kept down, and let go whatever happens."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from wintage.qmp import QmpError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.qmp import QmpClient

    Events = dict[str, object]


@contextlib.contextmanager
def held_down(
    qmp: QmpClient, down: Events, up: Events, off: Events | None = None
) -> Iterator[None]:
    """Keep keys or a mouse button down; ``off``, if given, lets them go after a failure.

    What cannot be let go, for QEMU does not answer, is owed: whatever is held around it lets that
    go too. It ends there: later it could get into another window.
    """
    qmp.owed.clear()
    end = off or up
    try:
        qmp.execute("input-send-event", down)
        yield
        end = up  # it may be done, with only the answer lost: do no more than that again
        qmp.execute("input-send-event", up)
    except BaseException:  # a key left down would spoil everything typed later
        qmp.owed.append((end, up))
        _release(qmp)
        raise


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
    left = []
    for events, again in qmp.owed:
        try:
            if not qmp.unanswered:
                qmp.execute("input-send-event", events)
                continue
            left.append((events, again))
        except (OSError, QmpError):  # with only the answer lost, do no more than let go again
            left.append((again if qmp.unanswered else events, again))
    qmp.owed = left
    return not left
