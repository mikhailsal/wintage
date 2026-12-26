"""The memory of a running machine in a file, for a ready point."""

from __future__ import annotations

import contextlib
import shlex
import time
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.qmp import QmpError

if TYPE_CHECKING:
    from wintage.qmp import QmpClient

SAVE_MEMORY_TIMEOUT = 120.0
WRITER_TIMEOUT = 10.0  # s for the last piece of the memory to reach the disk


def save_memory(qmp: QmpClient, out: Path) -> None:
    """Pause the machine and write its memory; it runs on only if that fails."""
    try:
        qmp.execute("stop")
        out.unlink(missing_ok=True)
        _write(qmp, out)
    except BaseException:  # also Ctrl+C: a machine left paused looks hung
        go_on(qmp)
        raise


def go_on(qmp: QmpClient) -> None:
    """Let the machine run again.

    The connection is a new one: an interrupted one may still get the answer to an old command.
    """
    qmp.close()
    with contextlib.suppress(OSError, QmpError):
        qmp.connect()
        with contextlib.suppress(QmpError):  # nothing to cancel is no reason to stay paused
            qmp.execute("migrate_cancel")
        qmp.execute("cont")


def _write(qmp: QmpClient, out: Path) -> None:
    # QEMU does not look at how `cat` ended, and a full disk can cut off the last piece.
    # So the file gets its name only when `cat` has written all of it.
    part, done = shlex.quote(f"{out}.part"), shlex.quote(str(out))
    qmp.execute("migrate", {"uri": f"exec:cat > {part} && mv {part} {done}"})
    deadline = time.monotonic() + SAVE_MEMORY_TIMEOUT
    while (status := migration_status(qmp)) != "completed":
        if status in ("failed", "cancelled") or time.monotonic() > deadline:
            raise QmpError(f"saving the memory to {out}: {status}")
        time.sleep(0.05)
    deadline = time.monotonic() + WRITER_TIMEOUT  # `cat` and `mv` may end after QEMU is done
    while not out.is_file():
        if time.monotonic() < deadline:
            time.sleep(0.01)
            continue
        Path(f"{out}.part").unlink(missing_ok=True)
        raise QmpError(f"saving the memory to {out}: not all of it was written (disk full?)")


def migration_status(qmp: QmpClient) -> str:
    """Return how far QEMU is with it."""
    result = qmp.execute("query-migrate")
    return str(result.get("status")) if isinstance(result, dict) else "unknown"
