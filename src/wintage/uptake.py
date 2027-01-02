"""Whether the guest has taken the keys it was given.

A key passes three places, and on a busy computer it may wait in each of them for seconds:

- the keyboard's own buffer in QEMU holds 16 bytes, four or five letters. What comes while it is
  full is dropped without a word, so nothing is sent before the guest has read what is there;
- Windows notes shift, ctrl and alt at once, in the BIOS flags too;
- the program in front takes a key out of its queue when it gets round to it. Only then does Windows
  look whether ctrl or alt is down, and it looks at the keyboard as it is at that moment, not as it
  was when the key came. So a combination has to stay down until the program has taken it, and a
  little longer: the look comes after the taking. The keys go down one by one, each when the last
  has been taken: between two that come together the queue may be empty for a while, as if all were
  done.

An empty queue does not mean that a key was taken: it may not be there yet. Nor does the time of the
last event tell it: a timer moves that too, such as the one of a blinking cursor. So both count only
once the guest has read the keyboard and had the time to bring the key to the queue.

All this time is counted by the guest's clock: ours goes on while the guest stands still.
"""

from __future__ import annotations

import contextlib
import re
import struct
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from wintage.health import BIOS_TICKS, TICKS_PER_DAY
from wintage.keys import BIOS_SHIFT_FLAGS, seen_down
from wintage.qmp import QmpError
from wintage.typist import NotTypedError
from wintage.win9x import DOS_BOX, Guest, WindowsUnreadError, read, read_known

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.front import Front
    from wintage.win9x import Lists, Memory, Tops

    Sleep = Callable[[float], None]

READ_S = 10.0  # the longest that a guest was seen not to read its keyboard was 4 s
SEEN_S = 2.0  # some guests keep no BIOS flags
TAKEN_S = 10.0  # a program may be busy or hang
SETTLED_TICKS = 3  # of the guest's clock, 55 ms each
COME_TICKS = 2  # from the keyboard to the queue
LOOK_S = 0.02  # each look takes time from the guest
AGAIN_S = 0.5  # to find the program in front takes 0.1 s
CLOCK = 1 << 32  # the time of an event, in ms, begins anew there
# In the data of a queue of messages:
QUEUE_WAITING = 6  # how many keys and mouse events wait for the program to take them
QUEUE_TAKEN = 0x3C  # when the last event that it took had come, in ms

_STATUS = "i /1bx 0x64"  # the keyboard controller's; to read it changes nothing
_UNREAD = 0x01
_VALUE = re.compile(r"=\s*0x([0-9a-fA-F]+)")
_FOR_WINDOWS = {"ctrl", "alt", "delete"}  # no program gets this one


class Monitored(Protocol):
    """What it takes to see whether the guest has read its keyboard and mouse."""

    def monitor(self, command: str) -> str:
        """Return the answer to a command of QEMU's monitor."""
        ...


class Keyboard(Guest, Monitored, Protocol):
    """What it takes to follow the keys (:class:`wintage.vm.Vm` has it)."""

    def read_memory(self, address: int, size: int) -> bytes:
        """Return bytes of the physical memory."""
        ...

    def front(self) -> Front:
        """Return the active window; look for the lists of windows if they are not known."""
        ...


@dataclass(frozen=True)
class Inbox:
    """The keys and mouse events that Windows keeps for a program until it takes them."""

    at: int  # linear address

    def look(self, memory: Memory) -> tuple[int, int]:
        """Return how many wait, and the time of the last one taken."""
        raw = read(memory, self.at, QUEUE_TAKEN + 4)
        (waiting,) = struct.unpack_from("<H", raw, QUEUE_WAITING)
        (taken,) = struct.unpack_from("<I", raw, QUEUE_TAKEN)
        return waiting, taken


def find_inbox(guest: Guest) -> Inbox | None:
    """Find the inbox of the program that listens to the keyboard; None if it is a DOS one, or none.

    A WindowsUnreadError tells that the lists are not where they were last seen. They are not
    looked for here: that takes seconds, too long while a key is down.
    """
    return read_known(guest, _inbox)


def _inbox(lists: Lists, tops: Tops) -> Inbox | None:
    active, focus = lists.in_front(tops)
    if not (focus or active):
        return None
    record = lists.record(focus or active)
    if lists.kind(record) == DOS_BOX:
        return None
    return Inbox(lists.places.heap + lists.data(record.queue))


def wait_read(guest: Keyboard, sleep: Sleep) -> float:
    """Wait until the guest has read all keys sent so far; NotTypedError if it does not.

    What the mouse sent goes through the same controller, and is waited for too.

    Return how many seconds that took.
    """
    start = time.monotonic()
    while unread(guest):
        if time.monotonic() >= start + READ_S:
            raise NotTypedError(
                f"the machine has not read its keyboard for {READ_S:g} s: busy or hung"
            )
        sleep(LOOK_S)
    return time.monotonic() - start


def unread(guest: Monitored) -> bool:
    """Tell whether something that the keyboard or the mouse has sent still waits there."""
    answer = guest.monitor(_STATUS)
    value = _VALUE.search(answer)
    if value is None:
        raise QmpError(f"{_STATUS}: unexpected answer {answer!r}")
    return bool(int(value[1], 16) & _UNREAD)


def wait_seen(guest: Keyboard, keys: tuple[str, ...], sleep: Sleep) -> None:
    """Wait until the guest knows that shift, ctrl and alt are down, if it ever tells."""
    deadline = time.monotonic() + SEEN_S
    while time.monotonic() < deadline:
        if seen_down(keys, guest.read_memory(BIOS_SHIFT_FLAGS, 1)[0]):
            return
        sleep(LOOK_S)


class Uptake:
    """Follows the keys of a combination into the program in front, one by one."""

    def __init__(self, guest: Keyboard, keys: tuple[str, ...], sleep: Sleep) -> None:
        """Look at what the program has taken so far: do it before the first key goes down."""
        self._guest = guest
        self._sleep = sleep
        self._inboxes: dict[Inbox, int] = {}  # when the last event taken from each had come
        inbox = None if set(keys) >= _FOR_WINDOWS else self._find()
        if inbox is not None:
            self._wait_empty(inbox)

    @property
    def tells(self) -> bool:
        """Whether the guest tells of keys that were taken."""
        return bool(self._inboxes)

    def _find(self) -> Inbox | None:
        with contextlib.suppress(WindowsUnreadError):
            return find_inbox(self._guest)
        with contextlib.suppress(WindowsUnreadError):
            self._guest.front()  # it finds the lists, but takes seconds: not with a key down
            return find_inbox(self._guest)
        return None

    def _wait_empty(self, inbox: Inbox) -> None:
        """Wait until the program has taken what came before: that must not pass for these keys."""
        deadline = time.monotonic() + TAKEN_S
        with contextlib.suppress(WindowsUnreadError):
            while time.monotonic() < deadline:
                waiting, taken = inbox.look(self._guest)
                if not waiting:
                    self._inboxes[inbox] = taken
                    return
                self._sleep(LOOK_S)

    def aim(self) -> None:
        """See which program is in front now: do it before each further key goes down.

        What another one took does not tell of that key: a timer may have woken it.
        """
        if self._inboxes:
            self._inboxes.clear()
            with contextlib.suppress(WindowsUnreadError):
                inbox = find_inbox(self._guest)
                if inbox is not None:
                    self._wait_empty(inbox)

    def wait(self) -> None:
        """Wait until a program has taken the key that went down; if none does, it tells no more."""
        start = again = time.monotonic()
        read: int | None = None  # when the guest had read the key, by its clock
        while self._inboxes:
            if read is None and not unread(self._guest):
                read = self._ticks()
            come = read is not None and self._since(read) >= COME_TICKS
            if come and any(self._took(inbox) for inbox in self._inboxes):
                return
            now = time.monotonic()
            if now >= start + TAKEN_S:
                self._inboxes.clear()
            elif now >= again + AGAIN_S:
                self._look_again()
                again = time.monotonic()
            self._sleep(LOOK_S)

    def _look_again(self) -> None:
        """Another window may have come to the front: then the key went to its program."""
        with contextlib.suppress(WindowsUnreadError):
            inbox = find_inbox(self._guest)
            if inbox is not None and inbox not in self._inboxes:
                self._inboxes[inbox] = inbox.look(self._guest)[1]

    def _took(self, inbox: Inbox) -> bool:
        """Tell whether a program has taken all it got, and something since the last key."""
        try:
            waiting, taken = inbox.look(self._guest)
        except WindowsUnreadError:  # the program has ended
            return False
        if waiting or not 0 < (taken - self._inboxes[inbox]) % CLOCK < CLOCK // 2:
            return False
        self._inboxes[inbox] = taken
        return True

    def settle(self) -> None:
        """Give Windows the time to look which keys are down."""
        deadline = time.monotonic() + TAKEN_S
        start = self._ticks()
        while self._since(start) < SETTLED_TICKS and time.monotonic() < deadline:
            self._sleep(LOOK_S)

    def _ticks(self) -> int:
        return int.from_bytes(self._guest.read_memory(BIOS_TICKS, 4), "little")

    def _since(self, ticks: int) -> int:
        return (self._ticks() - ticks) % TICKS_PER_DAY
