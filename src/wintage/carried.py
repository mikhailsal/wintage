"""Files of the user's computer while a command of theirs runs on another one (``--host``).

The command knows them by the user's own names, and so do its messages, the journal and the drafts
made of it. Only where a file is read or written is the copy taken that came along: ``here``.
Without ``--host`` nothing is carried, and every path is what it says.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path


@dataclass(frozen=True)
class Carried:
    """The user's current folder, and the copies of their files by their full names there."""

    folder: str
    copies: Mapping[str, Path]


_carried: ContextVar[Carried | None] = ContextVar("carried", default=None)


def full_name(folder: str, path: str | Path) -> str:
    """Return what a file is called from the root on; both computers make the same of it."""
    return os.path.normpath(os.path.join(folder, path))  # noqa: PTH118 - text, not a file of ours


@contextmanager
def carrying(carried: Carried) -> Iterator[None]:
    """Take the copies for the user's files until the end of the block."""
    token = _carried.set(carried)
    try:
        yield
    finally:
        _carried.reset(token)


def is_carrying() -> bool:
    """Tell whether the user sits at another computer."""
    return _carried.get() is not None


def here(path: Path) -> Path:
    """Return where a file that the user named is on this computer."""
    carried = _carried.get()
    return path if carried is None else carried.copies.get(full_name(carried.folder, path), path)


def absolute(path: Path) -> str:
    """Return the full name of a file on the user's computer."""
    carried = _carried.get()
    return str(path.absolute()) if carried is None else full_name(carried.folder, path)
