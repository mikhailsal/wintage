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

"Longer" is counted by the guest's clock: ours goes on while the guest stands still.
"""

from __future__ import annotations

import contextlib
import re
import time
from typing import TYPE_CHECKING, Protocol

from wintage.health import BIOS_TICKS, TICKS_PER_DAY
from wintage.keys import BIOS_SHIFT_FLAGS, seen_down
from wintage.typist import NotTypedError
from wintage.win9x import Guest, WindowsUnreadError, find_inbox

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.win9x import Inbox

    Sleep = Callable[[float], None]

READ_S = 10.0  # the longest that a guest was seen not to read its keyboard was 4 s
SEEN_S = 2.0  # some guests keep no BIOS flags
TAKEN_S = 10.0  # a program may be busy or hang
SETTLED_TICKS = 3  # of the guest's clock, 55 ms each
LOOK_S = 0.02  # each look takes time from the guest
AGAIN_S = 0.5  # to find the program in front takes 0.1 s
CLOCK = 1 << 32  # the time of an event, in ms, begins anew there

_STATUS = "i /1bx 0x64"  # the keyboard controller's; to read it changes nothing
_UNREAD = 0x01
_VALUE = re.compile(r"=\s*0x([0-9a-fA-F]+)")
_FOR_WINDOWS = {"ctrl", "alt", "delete"}  # no program gets this one


class Keyboard(Guest, Protocol):
    """What it takes to follow the keys (:class:`wintage.vm.Vm` has it)."""

    def read_memory(self, address: int, size: int) -> bytes:
        """Return bytes of the physical memory."""
        ...

    def monitor(self, command: str) -> str:
        """Return the answer to a command of QEMU's monitor."""
        ...


def wait_read(guest: Keyboard, sleep: Sleep) -> None:
    """Wait until the guest has read all keys sent so far; NotTypedError if it does not."""
    deadline = time.monotonic() + READ_S
    while _unread(guest):
        if time.monotonic() >= deadline:
            raise NotTypedError(
                f"the machine has not read its keyboard for {READ_S:g} s: busy or hung"
            )
        sleep(LOOK_S)


def _unread(guest: Keyboard) -> bool:
    value = _VALUE.search(guest.monitor(_STATUS))
    return value is not None and bool(int(value[1], 16) & _UNREAD)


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
        self._last = 0  # when the last event that was taken had come, by the guest's clock
        self._inboxes: list[Inbox] = []
        inbox = None if set(keys) >= _FOR_WINDOWS else find_inbox(guest)
        if inbox is not None and self._emptied(inbox):
            self._inboxes.append(inbox)

    @property
    def tells(self) -> bool:
        """Whether the guest tells of keys that were taken."""
        return bool(self._inboxes)

    def _emptied(self, inbox: Inbox) -> bool:
        """Wait until the program has taken what came before: that must not pass for these keys."""
        deadline = time.monotonic() + TAKEN_S
        with contextlib.suppress(WindowsUnreadError):
            while time.monotonic() < deadline:
                waiting, self._last = inbox.look(self._guest)
                if not waiting:
                    return True
                self._sleep(LOOK_S)
        return False

    def wait(self) -> None:
        """Wait until a program has taken the key that went down; if none does, it tells no more."""
        start = again = time.monotonic()
        while self._inboxes:
            if any(self._took(inbox) for inbox in self._inboxes):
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
        inbox = find_inbox(self._guest)
        if inbox is not None and inbox not in self._inboxes:
            self._inboxes.append(inbox)

    def _took(self, inbox: Inbox) -> bool:
        """Tell whether a program has taken all it got, and something since the last key."""
        try:
            waiting, taken = inbox.look(self._guest)
        except WindowsUnreadError:  # the program has ended
            return False
        if waiting or not 0 < (taken - self._last) % CLOCK < CLOCK // 2:
            return False
        self._last = taken
        return True

    def settle(self) -> None:
        """Give Windows the time to look which keys are down."""
        deadline = time.monotonic() + TAKEN_S
        start = self._ticks()
        while (self._ticks() - start) % TICKS_PER_DAY < SETTLED_TICKS:
            if time.monotonic() >= deadline:
                return
            self._sleep(LOOK_S)

    def _ticks(self) -> int:
        return int.from_bytes(self._guest.read_memory(BIOS_TICKS, 4), "little")
