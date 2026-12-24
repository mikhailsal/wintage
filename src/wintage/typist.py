"""Typing in the right keyboard layout: which one the guest has now, and how to change it.

Windows 95 and 98 keep a layout for each program, and tell it (see :mod:`wintage.win9x`). It is
changed with the keys a person uses, and each change is seen before the next letter is typed. The
layout stays as the last letter needed it: a person leaves it so too, and by then another window
may be in front.

DOS does not tell its layout, but its driver KEYB has a combination for each of the two. There the
text begins in the layout that is on, taken for the Latin one, and ends in the Latin one, also when
the typing is given up half-way. Without KEYB in the memory there are only Latin letters: so it is
in a boot menu, or in the first part of a Windows setup.

Only a machine with the Russian DOS code page has two layouts here. On the others the keys are
pressed as for a US keyboard, whatever the guest makes of them.
"""

from __future__ import annotations

import codecs
import contextlib
import time
from typing import TYPE_CHECKING, Protocol

from wintage.dosmemory import DOS_SPAN, has_resident
from wintage.keys import russian_letter
from wintage.layouts import RUSSIAN, SWITCHES, US, Layout, layout_of
from wintage.qmp import QmpError
from wintage.win9x import DOS_BOX, TextModeError, WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator, Sequence

    from wintage.front import Front
    from wintage.machine import Machine

    Sleep = Callable[[float], None]

NOT_TYPED = "NOT TYPED"  # how the message about it begins, in results and in the journal
RUSSIAN_CODEPAGE = "cp866"
DOS_DRIVER = "KEYB"
# Windows changes the layout within 0.3 s of the keys, but a busy host can hold a key up for 5 s.
# One that is only late must not be pressed again: the second would change the layout back.
CHANGE_S = 5.0
NOTHING_DONE = "; no text or key of the step reached the guest"  # how the message ends if it is so
OLD_NOTHING_DONE = "; nothing was typed or pressed"  # how it ended in older journals
TRIES = 2  # in case the first press did nothing
FRONT_S = 1.0  # while a window opens, none has the focus for a moment
LOOK_S = 0.05
STALL_S = 0.5  # while the guest reads no keys for so long, much may change in it


class NotTypedError(ValueError):
    """The guest has no layout for a letter, or it cannot be changed to it now."""


class HalfTypedError(NotTypedError):
    """The same, after some of the input was given."""


class Keyboard(Protocol):
    """What it takes to choose a layout (:class:`wintage.vm.Vm` has it)."""

    @property
    def machine(self) -> Machine:
        """Its definition."""
        ...

    def front(self) -> Front:
        """Return the active window and what has the focus."""
        ...

    def read_memory(self, address: int, size: int) -> bytes:
        """Return bytes of the physical memory."""
        ...

    def press(self, combo: str, sleep: Sleep | None = None) -> None:
        """Press a key combination."""
        ...

    def wait_read(self, sleep: Sleep) -> float:
        """Wait until the guest has read all keys; return the seconds, or raise NotTypedError."""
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

    def look_again(self) -> None:
        """After the guest has stood still, see that the same window listens, and its layout."""

    def finish(self) -> None:
        """See that the text came out, and leave the keyboard as the next one to type expects it."""

    def give_up(self) -> bool:
        """Leave the keyboard so after a failure too; tell whether it could be done."""
        return True


class _DosBoard(_Board):
    changes = True

    def __init__(self, guest: Keyboard, sleep: Sleep) -> None:
        super().__init__("")
        self._guest = guest
        self._sleep = sleep

    def change(self, layout: Layout) -> None:
        before, self.layout = self.layout, layout  # a press given up may have done it already
        try:
            self._guest.press(layout.dos, self._sleep)
        except HalfTypedError:  # keys went down: the guest may read them yet
            raise
        except NotTypedError:  # no key did
            self.layout = before
            raise

    def finish(self) -> None:
        if self.layout != US:
            try:  # not with a sleep that may end it: nothing tells of the layout later
                self._guest.press(US.dos, time.sleep)
            except NotTypedError as error:  # but the letters were
                raise HalfTypedError(
                    f"the {self.layout.name} layout may stay on: {error}"
                ) from error
            self.layout = US

    def give_up(self) -> bool:
        with contextlib.suppress(QmpError, OSError, NotTypedError):
            self.finish()
        return self.layout == US


class _WindowsBoard(_Board):
    changes = True

    def __init__(self, guest: Keyboard, sleep: Sleep, front: Front, code: int) -> None:
        super().__init__("")
        self._guest = guest
        self._sleep = sleep
        self._thread = front.thread
        self._window = front.handle  # a dialog may be of the same thread
        self.layout = layout_of(code)

    def change(self, layout: Layout) -> None:
        seen = [self.layout]
        for combo in SWITCHES * TRIES:
            while self._changed(combo, layout):
                if self.layout == layout:
                    return
                if self.layout in seen:  # once round all of them
                    there = ", ".join(one.name for one in seen)
                    raise NotTypedError(f"no {layout.name} layout: {combo} gives only {there}")
                seen.append(self.layout)
        raise NotTypedError(
            f"the {self.layout.name} layout stays on: neither {' nor '.join(SWITCHES)} changes it"
        )

    def _changed(self, combo: str, wanted: Layout) -> bool:
        """Press a combination; tell whether another layout is on then."""
        front = self._now()  # the letters so far, or the last combination, may have done something
        if front.layout != self.layout.code:
            self.layout = layout_of(front.layout or 0)  # the last combination was late, not lost
            return True
        if front.menu:
            raise NotTypedError(
                f"the {self.layout.name} layout is on, and a change to {wanted.name} would close "
                "the open menu: choose with the arrows, or press esc first"
            )
        self._guest.press(combo, self._sleep)
        try:
            turned = _look(self._guest, self._sleep, CHANGE_S, self._turned)
        except WindowsUnreadError as error:
            raise NotTypedError(f"no telling which layout is on after {combo}: {error}") from error
        if turned is None:
            return False
        self.layout = layout_of(turned.layout or 0)
        return True

    def _now(self) -> Front:
        try:
            front = _look(self._guest, self._sleep, FRONT_S, self._listens)
        except WindowsUnreadError as error:
            raise NotTypedError(f"no telling which layout is on: {error}") from error
        if front is None:
            raise NotTypedError("no window has the focus any more")
        return front

    def _listens(self, front: Front) -> bool:
        """Tell whether the window is there; it must be the same."""
        dialog = front.handle and self._window and front.handle != self._window
        if front.thread and (dialog or front.thread != self._thread):
            window = f"{front.active.title!r}" if front.active else "another window"
            raise NotTypedError(f"{window} came to the front meanwhile")
        return front.layout is not None

    def _turned(self, front: Front) -> bool:
        return self._listens(front) and front.layout != self.layout.code

    def look_again(self) -> None:
        self.layout = layout_of(self._now().layout or 0)

    def finish(self) -> None:
        """Look once more: a combination pressed twice may have been late, not lost."""
        with contextlib.suppress(WindowsUnreadError):
            front = self._guest.front()
            if front.layout is None or front.thread != self._thread:
                return  # the text itself may have opened another window
            if front.layout != self.layout.code:
                raise HalfTypedError(
                    f"the layout went from {self.layout.name} to {layout_of(front.layout).name} "
                    "while the text was typed: some of it may have come out in the wrong one"
                )


class _LatinBoard(_WindowsBoard):
    """Windows on a machine without Russian: its layout is left alone, but the window is watched."""

    changes = False

    def __init__(self, guest: Keyboard, sleep: Sleep, front: Front, why: str) -> None:
        super().__init__(guest, sleep, front, US.code)
        self._why = why

    def change(self, layout: Layout) -> None:
        _Board.change(self, layout)

    def look_again(self) -> None:
        self._now()

    def finish(self) -> None:
        """Nothing was changed."""


def _look(
    guest: Keyboard, sleep: Sleep, limit: float, done: Callable[[Front], bool]
) -> Front | None:
    """Look at Windows until something holds; None if it does not in time.

    A look may fail while Windows changes its lists. If the last one does, this is its error.
    """
    deadline = time.monotonic() + limit
    while True:
        unread: WindowsUnreadError | None = None
        try:
            front = guest.front()
            if done(front):
                return front
        except TextModeError:
            raise
        except WindowsUnreadError as error:
            unread = error
        if time.monotonic() >= deadline:
            if unread:
                raise unread
            return None
        sleep(LOOK_S)


def _board(guest: Keyboard, sleep: Sleep) -> _Board:
    """Find out who listens to the keyboard, and which layout is on there."""
    russian = _has_russian(guest.machine)
    latin = _Board(_only_latin(guest.machine))

    def tells(front: Front) -> bool:
        return front.layout is not None or _in_dos_box(front)

    try:
        front = _look(guest, sleep, FRONT_S, tells)
    except TextModeError:
        return _dos_board(guest, sleep) if russian else latin
    except WindowsUnreadError as error:
        return _Board(str(error)) if russian else latin
    if front is None:
        return _Board("Windows does not tell which layout is on") if russian else latin
    if front.layout is None:
        return _dos_board(guest, sleep) if russian else latin
    if not russian:
        return _LatinBoard(guest, sleep, front, _only_latin(guest.machine))
    return _WindowsBoard(guest, sleep, front, front.layout)


def _in_dos_box(front: Front) -> bool:
    return front.active is not None and front.active.kind == DOS_BOX


def _dos_board(guest: Keyboard, sleep: Sleep) -> _Board:
    if has_resident(guest.read_memory(0, DOS_SPAN), DOS_DRIVER):
        return _DosBoard(guest, sleep)
    return _Board(f"no keyboard driver {DOS_DRIVER} in the memory of DOS")


def _has_russian(machine: Machine) -> bool:
    return codecs.lookup(machine.codepage).name == RUSSIAN_CODEPAGE


def _only_latin(machine: Machine) -> str:
    return f"the machine's code page is {machine.codepage}"


def check_machine(guest: Keyboard, text: str, combos: Sequence[str]) -> None:
    """Refuse Russian letters on a machine that never has them, before any input is given."""
    wanted = [char for char in text if char not in US.keys]
    wanted += [combo for combo in combos if russian_letter(combo)]
    if wanted and not _has_russian(guest.machine):
        _change(_Board(_only_latin(guest.machine)), RUSSIAN, wanted[0])


def choose_layout(guest: Keyboard, text: str, combos: Sequence[str], sleep: Sleep) -> bool:
    """Bring the layout that an input begins with, in Windows; tell whether it was another one."""
    line = text.partition("\n")[0]  # after it another window may listen
    letter = next((char for char in line if US.keys.get(char) != RUSSIAN.keys.get(char)), None)
    if letter is None and (text or not combos or not russian_letter(combos[0])):
        return False
    if not _has_russian(guest.machine):
        return False
    board = _board(guest, sleep)
    fits = board.layout == RUSSIAN if letter is None else letter in board.layout.keys
    if fits or not isinstance(board, _WindowsBoard):
        return False
    _change(board, US if letter in US.keys else RUSSIAN, letter or combos[0])
    return True


def _change(
    board: _Board, layout: Layout, what: str, typed: int = 0, *, pressed: bool = False
) -> None:
    """Change the layout, or tell what could not be typed without it."""
    with _telling(what, typed, pressed=pressed):
        board.change(layout)


@contextlib.contextmanager
def _telling(what: str, typed: int, *, pressed: bool = False) -> Iterator[None]:
    """Add to an error what could not be typed, and how much was typed or pressed before."""
    try:
        yield
    except NotTypedError as error:
        before = f" (typed before it: {typed} characters)" if typed else ""
        half = typed or pressed or isinstance(error, HalfTypedError)
        kind = HalfTypedError if half else NotTypedError
        raise kind(f"{what!r}: {error}{before}") from error


def _give_up(board: _Board, error: BaseException) -> None:
    """Clean up after an error; if that fails and the error is about typing, tell it too."""
    if not board.give_up() and isinstance(error, NotTypedError):
        raise HalfTypedError(f"{error}; the {board.layout.name} layout may stay on") from error


def strokes(guest: Keyboard, text: str, sleep: Sleep) -> Generator[tuple[str, ...]]:
    """Return the keys of each character, and change the layout between them where it takes that.

    The window that listens to the first character of a line has to be there for all of the line, as
    far as Windows tells it: it is looked at again whenever the guest has stood still. What happens
    to a DOS window is not noticed.
    """
    typing = _Typing(guest, sleep)
    try:
        yield from typing.strokes(text)
    except BaseException as error:  # also when no more keys are asked for
        if typing.board:
            _give_up(typing.board, error)
        raise


class _Typing:
    """A text on its way to the guest."""

    def __init__(self, guest: Keyboard, sleep: Sleep) -> None:
        self._guest = guest
        self._sleep = sleep
        self.board: _Board | None = None
        self._depends = False  # whether a letter of this line is another one in another layout

    def strokes(self, text: str) -> Iterator[tuple[str, ...]]:
        russian = next((char for char in text if char not in US.keys), None)
        for count, char in enumerate(text):
            keys = self._keys(char, count, None if count else russian)
            if char == "\n":  # another window may come
                self._finish()
            yield keys
        self._finish()

    def _keys(self, char: str, count: int, russian: str | None) -> tuple[str, ...]:
        """Return the keys of a character once the guest has read all before, in the right layout.

        ``russian``: a letter that will come; it is refused before the first one is typed.
        """
        pressed = False
        while True:  # the layout, too, may change while the guest stands still
            with _telling(char, count, pressed=pressed):
                stood = self._guest.wait_read(self._sleep) >= STALL_S
                if stood and self.board:
                    self.board.look_again()
            board = self.board = self.board or _board(self._guest, self._sleep)
            if russian and not board.changes:
                _change(board, RUSSIAN, russian)
            keys = US.keys.get(char)
            if keys is not None and keys == RUSSIAN.keys.get(char):
                return keys
            self._depends = True
            if char in board.layout.keys:
                return board.layout.keys[char]
            _change(board, US if char in US.keys else RUSSIAN, char, count, pressed=pressed)
            pressed = True

    def _finish(self) -> None:
        board, self.board = self.board, None
        depends, self._depends = self._depends, False
        if board and depends:
            try:
                board.finish()
            except NotTypedError:  # it has done what it could
                raise
            except BaseException:
                board.give_up()
                raise


def press_letter(guest: Keyboard, combo: str, sleep: Sleep, press: Callable[[], None]) -> None:
    """Press a combination, first in the Russian layout if it names a Russian letter."""
    if not russian_letter(combo):
        press()
        return
    board = _board(guest, sleep)
    try:
        if board.layout != RUSSIAN:
            _change(board, RUSSIAN, combo)
        press()
    except BaseException as error:
        _give_up(board, error)
        raise
    board.finish()
