"""What is in front on the guest's screen: the active window, the focus, the keyboard layout.

This is the answer; :mod:`wintage.win9x` finds it in the memory of Windows 95 and 98.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import partial

from wintage.image import Region
from wintage.layouts import layout_of
from wintage.screentext import ScreenText

TITLE_MAX = 255  # letters of a title to print
_BREAKS = re.compile(r"[\x00-\x1f]+")  # the caption of a button may have several lines


@dataclass(frozen=True)
class Window:
    """A window, or a control in one: a button and a list are windows too."""

    kind: str  # the name of its class: Notepad, Button, Edit, SysListView32, dialog, ...
    title: str
    region: Region | None  # the part on the screen; None if there is none (minimised)
    enabled: bool = True

    def describe(self) -> str:
        """Return the window in words: its title, its place, its kind."""
        where = "not on the screen" if self.region is None else str(self.region)
        cut = "..." if len(self.title) > TITLE_MAX else ""
        named = f"{self.title[:TITLE_MAX] + cut!r} " if self.title else ""
        return f"{named}{where} ({self.kind}{'' if self.enabled else ', disabled'})"

    def row(self) -> str:
        """Return its place, kind and title with tabs between: one line."""
        return f"{self.region or '-'}\t{self.kind}\t{self.caption}"

    @property
    def caption(self) -> str:
        """The title in one line, as it is told and looked for."""
        return _BREAKS.sub(" ", self.title)


@dataclass(frozen=True)
class Layer:
    """A window that lies on the desktop, or the desktop itself."""

    region: Region
    inside: Region | None  # where its lists and texts are: not its title, menu bar or frame
    active: bool  # the active window, or what its program has opened over it: a menu, a list
    title: str = ""


@dataclass(frozen=True)
class Front:
    """The active window and what has the focus; either may be missing for a moment."""

    active: Window | None
    focus: Window | None
    layers: tuple[Layer, ...] = ()  # the topmost first
    layout: int | None = None  # the code of the keyboard layout; DOS has its own, not told here
    menu: bool = False  # one is open
    thread: int = 0  # which one listens to the keyboard: its queue
    handle: int = 0  # of the active window

    def layer_at(self, x: int, y: int) -> Layer | None:
        """Return the topmost window at a place."""
        spot = Region(x, y, 1, 1)
        return next((layer for layer in self.layers if layer.region.contains(spot)), None)

    def holds(self, x: int, y: int, *, inside: bool = False) -> bool:
        """Tell whether the active window shows at a place; ``inside``: not its title or frame."""
        layer = self.layer_at(x, y)
        if layer is None or not layer.active:
            return False
        return not inside or (
            layer.inside is not None and layer.inside.contains(Region(x, y, 1, 1))
        )

    def part_of(self, screen: ScreenText, *, inside: bool = False) -> ScreenText:
        """Return only the text of the active window; ``inside``: not that of its title or frame."""
        wanted = partial(self.holds, inside=inside)
        return ScreenText(tuple(piece for line in screen.lines for piece in line.pieces(wanted)))

    def lines(self) -> list[str]:
        """Return the two windows in words, for people and agents."""
        active = self.active.describe() if self.active else "none"
        focus = [f"focus: {self.focus.describe()}"] if self.focus else []
        layout = [] if self.layout is None else [f"keyboard layout: {layout_of(self.layout).name}"]
        return [f"active window: {active}", *focus, *layout]
