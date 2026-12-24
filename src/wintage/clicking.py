"""A click: on a text of the screen, or at a place of it."""

from __future__ import annotations

import contextlib
import re
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from wintage.fontfiles import FontsMissingError
from wintage.image import Region, crop
from wintage.matching import SlowPatternError
from wintage.pointer import NotClickedError
from wintage.textscreen import TextScreen
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from wintage.png import RgbImage
    from wintage.pointer import Place, Sleep
    from wintage.screentext import Match
    from wintage.vm import Vm

BUTTONS = ("left", "right")
DRAWN_S = 0.15  # the pointer is drawn at its new place, and what it points at has lit up
PAGE_LAG_S = 1.0  # by then a web page has told that it was scrolled: it looks each 0.5 s
AIMS = 8  # looks at a text that lights up under the pointer, or moves away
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
            except (re.error, OverflowError, RecursionError) as error:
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
        return cls(text, place, "left" if button is None else button, double)

    def describe(self) -> str:
        """Return the click in words, for messages."""
        how = " ".join(
            [*(["double"] if self.double else []), *(["right"] if self.button == "right" else [])]
        )
        what = repr(self.text) if self.at is None else f"{self.at[0]},{self.at[1]}"
        return f"{how} click {what}".strip()


def aim(vm: Vm, click: Click, frame: RgbImage, sleep: Sleep = time.sleep) -> RgbImage:
    """Bring the pointer to what is to be clicked; return the screen as it is then.

    The way takes a second or more. So a text is looked for again if the picture of its line has
    changed: another one may have come to its place. So is one chosen for its window, if another
    window has become active. A text of a web page must be the same in the same place twice: the
    page may have been scrolled just before the first look. By the second it has said at least that
    it moves, and then its places are waited for.
    """
    target = _target(vm, click, frame)
    pointer: Place | None = None
    told: _Target | None = None  # by a web page, on the look before
    for _ in range(AIMS):
        if target.place != pointer:
            vm.move_to(target.place, sleep)
            sleep(DRAWN_S)
            pointer = target.place
        settled = not target.on_page or (told == target and not target.moved)
        if not settled:
            told = target
            sleep(PAGE_LAG_S)
        now = vm.frame()  # reading takes a second too: the last thing before the click is a look
        same = target.line is None or _same(frame, now, target.line)
        if settled and same and _in_front(vm, now, target):
            return now
        if not same:
            told = None  # the page may not know yet what is seen already
        frame = now
        target = _target(vm, click, frame)
    raise NotClickedError(f"{click.text!r} does not stay in one place")


def _same(frame: RgbImage, now: RgbImage, part: Region) -> bool:
    """Tell whether a part of the screen looks the same on both."""
    sizes = (frame.width, frame.height), (now.width, now.height)
    return sizes[0] == sizes[1] and crop(frame, part) == crop(now, part)


def _in_front(vm: Vm, frame: RgbImage, target: _Target) -> bool:
    """Tell whether a text chosen for its window is still in the active one."""
    if target.chosen:
        with contextlib.suppress(WindowsUnreadError):
            return vm.front(frame).holds(*target.place)
    return not target.chosen


@dataclass(frozen=True)
class _Target:
    """The place to click on a frame."""

    place: Place
    line: Region | None = None  # the line of the text without the row the pointer is on
    chosen: bool = False  # of several places, because it is in the active window
    on_page: bool = False  # it is a web page that has told the text
    moved: bool = False  # and it has said since that it moves
    text: str = ""


def _target(vm: Vm, click: Click, frame: RgbImage) -> _Target:
    """Return what to click on this frame."""
    if click.at is not None:
        return _Target(click.at)
    pattern = click.text or ""
    try:
        screen = vm.read_screen(frame)
        if isinstance(screen, TextScreen):
            raise NotClickedError("the screen is in a text mode, it has no pixels to click at")
        matches = [match for match in screen.find(pattern) if match.text]
        if not matches:
            spread = any("\n" in text for text in screen.matching(pattern))
            across = " in one line, only across lines" if spread else ""
            raise NotClickedError(f"{pattern!r} is not on the screen{across}")
    except (FontsMissingError, SlowPatternError) as error:
        raise NotClickedError(str(error)) from error
    match, chosen = _meant(vm, frame, matches, pattern)
    region = match.line.region
    line = replace(region, height=max(1, region.height - 1))
    told = match.line
    return _Target(_spot(match), line, chosen, told.on_page, told.moved, told.text)


def _meant(vm: Vm, frame: RgbImage, matches: list[Match], pattern: str) -> tuple[Match, bool]:
    """Return the match that is meant, and whether it is so only for being in the active window."""
    try:
        return _only(matches, pattern), False
    except NotClickedError:
        with contextlib.suppress(WindowsUnreadError, NotClickedError):
            front = vm.front(frame)
            inside = [match for match in matches if front.holds(*_spot(match))]
            if inside:
                return _only(inside, pattern), True
        raise  # with all the places


def _only(matches: list[Match], pattern: str) -> Match:
    """Return the match that is meant: the only one, or the only one that is a whole line."""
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
