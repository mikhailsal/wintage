"""What a pointer does to the screen just by being there: an item lights up under it.

A change after a click is measured against the screen as it is before the button goes down. A
program may light up what is under the pointer only when it gets to it, a part of a second after
the pointer has come. That must be drawn by then, or it passes for what the click did.

But not too long: Windows shows a tooltip 0.5 s after the pointer has stopped. A button that goes
down earlier calls it off; later, its coming or its going would be taken for the change.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.stillness import Stillness

if TYPE_CHECKING:
    from wintage.image import Region
    from wintage.pointer import Sleep
    from wintage.vm import Vm

LOOK_S = 0.07
LEAST = 2  # looks: a program that draws 3 times a second has had its turn by then
LOOKS = 6  # a screen that moves by itself is not waited for any longer


@dataclass
class Hover:
    """Waits until all is drawn that the pointer brings; only for who looks for a change then."""

    vm: Vm
    sleep: Sleep
    region: Region | None = None  # where a change will count
    moving: Region | None = None  # what changed meanwhile, with no click: it may go on

    def settle(self) -> None:
        """Look for a while after the pointer has come, and until one look is like the last.

        An early change does not make it longer, nor does a digit of the clock: a tooltip is on
        its way.
        """
        still = Stillness(self.vm.frame(), 0, self.region)
        for look in range(1, LOOKS + 1):
            self.sleep(LOOK_S)
            still.look(self.vm.frame(), look)
            box = still.moved(look)
            if look >= LEAST and (box is None or box.cursor_sized):
                break
        self.moving = still.moved(0)
