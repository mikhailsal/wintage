"""What a pointer does to the screen just by being there: an item lights up under it.

A change after a click is measured against the screen as it is before the button goes down. A
program may light up what is under the pointer only when it gets to it, a part of a second after
the pointer has come. That must be drawn by then, or it passes for what the click did.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.stillness import Stillness

if TYPE_CHECKING:
    from wintage.image import Region
    from wintage.pointer import Sleep
    from wintage.vm import Vm

LOOK_S = 0.1
QUIET = 3  # looks without a change: a program that draws 3 times a second has had its turn
LOOKS = 10  # a screen that moves by itself is not waited for any longer


@dataclass
class Hover:
    """Waits until all is drawn that the pointer brings; only for who looks for a change then."""

    vm: Vm
    sleep: Sleep
    region: Region | None = None  # where a change will count
    moving: Region | None = None  # what has not come to rest: it moves with no click

    def settle(self) -> None:
        """Wait for a short stillness after the pointer has come."""
        still = Stillness(self.vm.frame(), 0, self.region)
        for look in range(1, LOOKS + 1):
            self.sleep(LOOK_S)
            still.look(self.vm.frame(), look)
            if look - still.since >= QUIET:
                self.moving = None
                return
        self.moving = still.moved(LOOKS // 2)  # without the hover itself, which came first
