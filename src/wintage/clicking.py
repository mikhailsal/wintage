"""A click: on a text of the screen, or at a place of it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.pointer import NotClickedError
from wintage.textscreen import TextScreen

if TYPE_CHECKING:
    from wintage.png import RgbImage
    from wintage.pointer import Place
    from wintage.screentext import Match
    from wintage.vm import Vm

BUTTONS = ("left", "right")
SHOWN = 8  # places to name when a text is there several times
_PLACE = re.compile(r"\s*(\d{1,5})\s*,\s*(\d{1,5})\s*\Z")


@dataclass(frozen=True)
class Click:
    """What to click: a regular expression for a text, or a place."""

    text: str | None = None
    at: Place | None = None
    button: str = "left"
    double: bool = False

    def __post_init__(self) -> None:
        """Refuse what cannot be clicked before anything is done."""
        if (self.text is None) == (self.at is None):
            raise ValueError("click a text or a place: one of the two")
        if self.button not in BUTTONS:
            raise ValueError(f"no mouse button {self.button!r}: {' or '.join(BUTTONS)}")
        if self.text is not None:
            if not self.text:
                raise ValueError("click on what? The text is empty")
            try:
                re.compile(self.text)
            except re.error as error:
                raise ValueError(f"bad regular expression {self.text!r}: {error}") from error

    @classmethod
    def of(
        cls, text: str | None, at: str | None, button: str | None, *, double: bool
    ) -> Click | None:
        """Build a click from options as they are written; None if they ask for none."""
        if text is None and at is None:
            if button is not None or double:
                raise ValueError("a button or a double click needs a text or a place to click")
            return None
        place = None
        if at is not None:
            match = _PLACE.match(at)
            if match is None:
                raise ValueError(f"a place is x,y in pixels, not {at!r}")
            place = int(match[1]), int(match[2])
        return cls(text, place, button or "left", double)

    def describe(self) -> str:
        """Return the click in words, for messages."""
        how = " ".join(
            [*(["double"] if self.double else []), *(["right"] if self.button == "right" else [])]
        )
        what = repr(self.text) if self.at is None else f"{self.at[0]},{self.at[1]}"
        return f"{how} click {what}".strip()


def place_of(vm: Vm, click: Click, frame: RgbImage) -> Place:
    """Return the place to click on this frame of the screen."""
    if click.text is None:
        if click.at is None:  # a Click has one of the two
            raise AssertionError("a click on nothing")
        return click.at
    screen = vm.read_screen(frame)
    if isinstance(screen, TextScreen):
        raise NotClickedError("the screen is in a text mode, it has no pixels to click at")
    if not any(True for _ in screen.matching(click.text)):  # this one has a time limit
        raise NotClickedError(f"{click.text!r} is not on the screen")
    return _spot(_only(screen.find(click.text), click.text))


def _only(matches: list[Match], pattern: str) -> Match:
    """Return the match that is meant: the only one, or the only one that is a whole line."""
    if not matches:
        raise NotClickedError(f"{pattern!r} is on the screen only across lines: name one line")
    whole = [match for match in matches if match.text == match.line.text]
    for candidates in (matches, whole):
        if len(candidates) == 1:
            return candidates[0]
    places = [f"{x},{y} {match.line.text!r}" for match in matches for x, y in [_spot(match)]]
    more = ", …" if len(places) > SHOWN else ""
    raise NotClickedError(
        f"{pattern!r} is on the screen {len(places)} times: {', '.join(places[:SHOWN])}{more}; "
        "click at a place, or write more of the line"
    )


def _spot(match: Match) -> Place:
    """Return the lowest row of a text: the arrow hangs down from there, and hides no letter."""
    region = match.region
    return region.x + region.width // 2, region.y + region.height - 1
