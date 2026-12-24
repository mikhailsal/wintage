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
    """Keep keys or a mouse button down; ``off``, if given, lets them go after a failure."""
    end = off or up
    try:
        qmp.execute("input-send-event", down)
        yield
        end = up  # it may be done, with only the answer lost: do no more than that again
        qmp.execute("input-send-event", up)
    except BaseException:  # a key left down would spoil everything typed later
        _release(qmp, end)
        raise


def _release(qmp: QmpClient, up: Events) -> None:
    """Let keys or a button go after a failure, as well as it can be done."""
    if not qmp.unanswered:
        with contextlib.suppress(OSError, QmpError):
            qmp.execute("input-send-event", up)
            return
    # The connection is lost, or an answer may still be on its way: begin anew.
    with contextlib.suppress(OSError, QmpError):
        qmp.close()
        qmp.connect()
        qmp.execute("input-send-event", up)
