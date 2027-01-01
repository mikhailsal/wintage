"""What a pointer does to the screen just by being there: an item lights up under it.

A change after a click is measured against the screen as it is before the button goes down. A
program may light up what is under the pointer only when it gets to it, a part of a second after
the pointer has come. That must be drawn by then, or it passes for what the click did.

But not too long: Windows shows a tooltip half a second after the pointer has stopped. A button
that goes down earlier calls it off; later, its coming or its going would be taken for the change.

All this goes by the clock of the host. The guest's own may lag behind it on a busy computer: then
the tooltip comes later still, but so may the light, and that one nobody can promise to see.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING

from wintage.covering import DRAWN_S
from wintage.stillness import Stillness

if TYPE_CHECKING:
    from wintage.image import Region
    from wintage.png import RgbImage
    from wintage.pointer import Sleep
    from wintage.vm import Vm

LOOK_S = 0.07
# Seconds after the last move of the pointer:
LIT_S = 0.36  # by then a program that draws 3 times a second has had its turn
LAST_S = 0.48  # the last look is over, and the button goes down
TIP_S = 0.52  # a tooltip may be there; on Windows 98 most come after 0.6 to 0.9 s


@dataclass
class Hover:
    """Waits until all is drawn that the pointer brings; only for who looks for a change then."""

    vm: Vm
    sleep: Sleep
    region: Region | None = None  # where a change will count
    came: float = 0.0  # when the last move of the pointer was
    moving: Region | None = None  # what still changed at the last look, with no click

    def settle(self, rested: float) -> RgbImage:
        """Look for a while, now that the pointer has come; return the last look.

        ``rested`` is how long ago its last move was: it takes time to see that it has come.

        It is over when nothing has changed since the look before, or when one more would end too
        late: a look takes its time too, on a busy computer many times as long. A digit of the
        clock does not make it longer.
        """
        self.came = monotonic() - rested
        self.sleep(DRAWN_S)
        cost, still = 0.0, None
        while True:
            at = monotonic()
            frame = self.vm.frame()
            now = monotonic()
            cost = max(cost, now - at)
            still = still or Stillness(frame, at, self.region)
            still.look(frame, at)
            box = still.moved(at)
            left = self.came + LAST_S - cost - now
            quiet = box is None or box.cursor_sized
            if left <= 0 or (quiet and at >= self.came + LIT_S):
                self.moving = box
                return frame
            self.sleep(min(LOOK_S, left))

    def doubt(self) -> str:
        """Say, just before the button goes down, what else than the click may make a change."""
        doubts = [f"{self.moving} changed before the click too"] if self.moving else []
        late = monotonic() - self.came
        if late > TIP_S:
            doubts.append(
                f"the button went down {late:.1f} s after the pointer had come: "
                "a tooltip may have come or gone"
            )
        return "; ".join(doubts)
