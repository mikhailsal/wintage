"""Typing in the right keyboard layout: which one the guest has now, and how to change it.

Windows 95 and 98 keep a layout for each program, and tell it (see :mod:`wintage.win9x`). It is
changed with the keys a person uses, and each change is seen before the next letter is typed. The
layout stays as the last letter needed it: a person leaves it so too, and by then another window
may be in front.

DOS does not tell its layout, but its driver has a combination for each of the two. There the text
begins in the layout that is on, taken for the Latin one, and ends in the Latin one.

Only a machine with the Russian DOS code page has two layouts here. On the others the keys are
pressed as for a US keyboard, whatever the guest makes of them.
"""

from __future__ import annotations

import codecs
import time
from typing import TYPE_CHECKING, Protocol

from wintage.keys import russian_letter
from wintage.layouts import RUSSIAN, SWITCHES, US, Layout, layout_of
from wintage.win9x import DOS_BOX, TextModeError, WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from wintage.front import Front
    from wintage.machine import Machine

    Sleep = Callable[[float], None]

NOT_TYPED = "NOT TYPED"  # how the message about it begins, in results and in the journal
RUSSIAN_CODEPAGE = "cp866"
CHANGE_S = 1.5  # Windows changes the layout within 0.3 s of the keys
TRIES = 2  # it loses some that come just after a window has opened
FRONT_S = 1.0  # while a window opens, none has the focus for a moment
LOOK_S = 0.05


class NotTypedError(ValueError):
    """The guest has no layout for a letter, or it cannot be changed to it now."""


class Keyboard(Protocol):
    """What it takes to choose a layout (:class:`wintage.vm.Vm` has it)."""

    @property
    def machine(self) -> Machine:
        """Its definition."""
        ...

    def front(self) -> Front:
        """Return the active window and what has the focus."""
        ...

    def press(self, combo: str, sleep: Sleep | None = None) -> None:
        """Press a key combination."""
        ...


class _Board:
    """The layouts of a guest that says nothing about them: Latin, for all we know."""

    changes = False  # whether there is a way to another layout

    def __init__(self, why: str) -> None:
        self.layout = US
        self._why = why

    def change(self, layout: Layout) -> None:
        """Change to a layout and see that it is on."""
        raise NotTypedError(f"the {layout.name} layout cannot be chosen: {self._why}")

    def finish(self) -> None:
        """Leave the keyboard as the next one to type expects it."""


class _DosBoard(_Board):
    changes = True

    def __init__(self, guest: Keyboard, sleep: Sleep) -> None:
        super().__init__("")
        self._guest = guest
        self._sleep = sleep

    def change(self, layout: Layout) -> None:
        self._guest.press(layout.dos, self._sleep)
        self.layout = layout

    def finish(self) -> None:
        if self.layout != US:
            self.change(US)


class _WindowsBoard(_Board):
    changes = True

    def __init__(self, guest: Keyboard, sleep: Sleep, front: Front, code: int) -> None:
        super().__init__("")
        self._guest = guest
        self._sleep = sleep
        self._front = front
        self.layout = layout_of(code)

    def change(self, layout: Layout) -> None:
        if self._front.menu:
            raise NotTypedError(
                f"the {self.layout.name} layout is on, and a change to {layout.name} would close "
                "the open menu: choose with the arrows, or press esc first"
            )
        seen = [self.layout]
        for combo in SWITCHES * TRIES:
            while self._changed(combo):
                if self.layout == layout:
                    return
                if self.layout in seen:  # once round all of them
                    there = ", ".join(one.name for one in seen)
                    raise NotTypedError(f"no {layout.name} layout: {combo} gives only {there}")
                seen.append(self.layout)
        raise NotTypedError(
            f"the {self.layout.name} layout stays on: neither {' nor '.join(SWITCHES)} changes it"
        )

    def _changed(self, combo: str) -> bool:
        self._guest.press(combo, self._sleep)
        deadline = time.monotonic() + CHANGE_S
        while True:
            front = self._guest.front()
            if front.layout not in (None, self.layout.code):
                self._front, self.layout = front, layout_of(front.layout or 0)
                return True
            if time.monotonic() >= deadline:
                return False
            self._sleep(LOOK_S)


def _board(guest: Keyboard, sleep: Sleep) -> _Board:
    """Find out who listens to the keyboard, and which layout is on there."""
    if codecs.lookup(guest.machine.codepage).name != RUSSIAN_CODEPAGE:
        return _Board(f"the machine's code page is {guest.machine.codepage}")
    deadline = time.monotonic() + FRONT_S
    while True:
        try:
            front = guest.front()
        except TextModeError:
            return _DosBoard(guest, sleep)
        except WindowsUnreadError as error:
            return _Board(str(error))
        if front.active is not None and front.active.kind == DOS_BOX:
            return _DosBoard(guest, sleep)
        if front.layout is not None:
            return _WindowsBoard(guest, sleep, front, front.layout)
        if time.monotonic() >= deadline:
            return _Board("Windows does not tell which layout is on")
        sleep(LOOK_S)


def _change(board: _Board, layout: Layout, what: str, typed: int = 0) -> None:
    """Change the layout, or tell what could not be typed without it."""
    try:
        board.change(layout)
    except NotTypedError as error:
        before = f" (typed before it: {typed} characters)" if typed else ""
        raise NotTypedError(f"{what!r}: {error}{before}") from error


def strokes(guest: Keyboard, text: str, sleep: Sleep) -> Iterator[tuple[str, ...]]:
    """Return the keys of each character, and change the layout between them where it takes that.

    What is the same in all layouts, such as digits, is typed without a look at the guest.
    """
    board: _Board | None = None
    russian = next((char for char in text if char not in US.keys), None)
    if russian is not None:
        board = _board(guest, sleep)
        if not board.changes:  # before the first letter is typed
            _change(board, RUSSIAN, russian)
    for count, char in enumerate(text):
        keys = US.keys.get(char)
        if keys is None or keys != RUSSIAN.keys.get(char):
            board = board or _board(guest, sleep)
            if char not in board.layout.keys:
                _change(board, US if char in US.keys else RUSSIAN, char, count)
            keys = board.layout.keys[char]
        if char == "\n" and board:  # another window may come
            board.finish()
            board = None
        yield keys
    if board:
        board.finish()


def press_letter(guest: Keyboard, combo: str, sleep: Sleep, press: Callable[[], None]) -> None:
    """Press a combination, first in the Russian layout if it names a Russian letter."""
    if not russian_letter(combo):
        press()
        return
    board = _board(guest, sleep)
    if board.layout != RUSSIAN:
        _change(board, RUSSIAN, combo)
    press()
    board.finish()
