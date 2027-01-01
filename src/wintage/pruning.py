"""Whose a folder is, so that `wintage prune` finds what killed programs left behind.

QEMU is a daemon: it outlives a pytest that was killed. So a program that will delete a folder at
its end (the fixture ``wintage_run``, a ``with throwaway(...)``, ``wintage fonts``) holds a lock on
a file in it. The kernel lets the lock go when the program dies, however it dies, and only then.
A folder with no such file, like a run started by ``wintage up``, is never taken for a left one.
"""

from __future__ import annotations

import fcntl
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

OWNER = "owner.lock"


@contextmanager
def owned(folder: Path) -> Iterator[None]:
    """Own a folder until the end of the ``with`` block, or of this process."""
    new = folder / f"{OWNER}.new"
    with new.open("x") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        new.rename(folder / OWNER)  # so nobody finds it before it is locked
        yield


def is_owned(folder: Path) -> bool:
    """Tell whether the program that will delete a folder still runs."""
    return (folder / OWNER).exists() and not is_left(folder)


def is_left(folder: Path) -> bool:
    """Tell whether the program that owned a folder is gone."""
    try:
        with (folder / OWNER).open("r+") as lock:  # NFS locks only what can be written
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (FileNotFoundError, NotADirectoryError, BlockingIOError):
        return False  # nobody's, or somebody's
    return True
