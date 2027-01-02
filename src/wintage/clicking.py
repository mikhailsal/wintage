"""A click on a text of the screen, or at a place of it; a drag from there to another."""

from __future__ import annotations

import contextlib
import re
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from wintage.cells import on_pixels, text_mode
from wintage.covering import DRAWN_S, covered, uncover
from wintage.fontfiles import FontsMissingError
from wintage.image import Region, crop, diff_box
from wintage.keys import parse_combo
from wintage.matching import SlowPatternError
from wintage.pagelink import look_at_page
from wintage.pointer import NotClickedError
from wintage.screentext import ScreenText
from wintage.textscreen import TextScreen
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from wintage.hover import Hover
    from wintage.pagelink import PageView
    from wintage.png import RgbImage
    from wintage.pointer import Place, Sleep
    from wintage.screentext import Match
    from wintage.vm import Vm

NO_BUTTON = "none"  # only point at it
BUTTONS = ("left", "right", NO_BUTTON)
HELD = ("ctrl", "shift")
CARET_LOOKS, CARET_S = 12, 0.1  # a caret blinks each 0.5 s
NEXT, AFTER = 16, 32  # pixels: a word so near after a text is of the same line
PAGE_LAG_S = 1.0  # by then a web page has told that it was scrolled: it looks each 0.5 s
TIP_LOOKS, TIP_S = 14, 0.5  # Windows takes a tip away after 5 s
AIMS = 8  # looks at a text that lights up under the pointer, or moves away
SHOWN = 8  # places to name when a text is there several times
# The fields of a recipe that say what to click, beside `double`.
FIELDS = ("click", "click_at", "button", "drop", "drop_at", "hold")
_PLACE = re.compile(r"\s*(\d{1,5})\s*,\s*(\d{1,5})\s*\Z")
_WAY = re.compile(r"\s*([+-]\d{1,5})\s*,\s*([+-]\d{1,5})\s*\Z")


@dataclass(frozen=True)
class Drop:
    """Where to let go of what is dragged: on a text, at a place, or so far from its start."""

    text: str | None = None
    at: Place | None = None
    by: Place | None = None

    def __post_init__(self) -> None:
        """Refuse what says no place, or two, and a pattern that cannot be looked for."""
        if sum(each is not None for each in (self.text, self.at, self.by)) != 1:
            raise ValueError("drop on a text, at a place or so far from the start: one of them")
        if self.text is not None:
            _check_pattern(self.text, "drop on")

    @classmethod
    def of(cls, text: str | None, at: str | None) -> Drop | None:
        """Build it from options as they are written; None if they ask for none."""
        if text is not None and at is not None:
            raise ValueError("drop on a text or at a place: one of the two")
        if at is None:
            return None if text is None else cls(text)
        way = _WAY.match(at)
        if way is not None:
            return cls(by=(int(way[1]), int(way[2])))
        place = _PLACE.match(at)
        if place is None:
            raise ValueError(f"drop at x,y in pixels, or +x,-y from the start, not {at!r}")
        return cls(at=(int(place[1]), int(place[2])))

    @property
    def written(self) -> str | None:
        """The place or the way as it is written."""
        if self.by is not None:
            return f"{self.by[0]:+},{self.by[1]:+}"
        return None if self.at is None else f"{self.at[0]},{self.at[1]}"

    def describe(self) -> str:
        """Return it in words, for messages."""
        if self.text is not None:
            return f"to {self.text!r}"
        return f"{'to' if self.by is None else 'by'} {self.written}"


@dataclass(frozen=True)
class Click:
    """What to click: a regular expression for a text, or a place."""

    text: str | None = None
    at: Place | None = None
    button: str = "left"
    double: bool = False
    drop: Drop | None = None  # hold the button until there
    hold: tuple[str, ...] = ()  # keys that are down meanwhile

    def __post_init__(self) -> None:
        """Refuse what cannot be clicked before anything is done."""
        if (self.text is None) == (self.at is None):
            raise ValueError("click a text or a place: one of the two")
        if self.button not in BUTTONS:
            raise ValueError(f"no mouse button {self.button!r}: {' or '.join(BUTTONS)}")
        if self.drop is not None and self.double:
            raise ValueError("a double click drags nothing")
        if self.button == NO_BUTTON and (self.drop is not None or self.double or self.hold):
            raise ValueError("with no button there is no double click, no drag and nothing to hold")
        if set(self.hold) - set(HELD) or len(set(self.hold)) != len(self.hold):
            held = "-".join(self.hold)
            raise ValueError(f"hold ctrl, shift or ctrl-shift during a click, not {held!r}")
        if self.text is not None:
            _check_pattern(self.text, "click on")

    @classmethod
    def of(cls, said: Mapping[str, object]) -> Click | None:
        """Build a click from the fields of a recipe (see FIELDS); None if they ask for none."""
        text, at, button, dropped, end, hold = (
            None if said.get(name) is None else str(said[name]) for name in FIELDS
        )
        double, drop = said.get("double") is True, Drop.of(dropped, end)
        if text is None and at is None:
            if double or any(each is not None for each in (button, drop, hold)):
                raise ValueError(
                    "a button, a double click, a drop or a held key needs a text or a place to "
                    "click"
                )
            return None
        place = None
        if at is not None:
            match = _PLACE.match(at)
            if match is None:
                raise ValueError(f"a place is x,y in pixels, not {at!r}")
            place = int(match[1]), int(match[2])
        keys = () if hold is None else parse_combo(hold)
        return cls(text, place, "left" if button is None else button, double, drop, keys)

    def describe(self) -> str:
        """Return the click in words, for messages."""
        how = " ".join(
            [
                *self.hold,
                *(["double"] if self.double else []),
                *(["right"] if self.button == "right" else []),
            ]
        )
        what = repr(self.text) if self.at is None else f"{self.at[0]},{self.at[1]}"
        if self.drop is not None:
            return f"{how} drag {what} {self.drop.describe()}".strip()
        if self.button == NO_BUTTON:
            return f"point at {what}"
        return f"{how} click {what}".strip()


def _check_pattern(pattern: str, what: str) -> None:
    if not pattern:
        raise ValueError(f"{what} what? The text is empty")
    try:
        re.compile(pattern)
    except (re.error, OverflowError, RecursionError) as error:
        raise ValueError(f"bad regular expression {pattern!r}: {error}") from error


@dataclass(frozen=True)
class Aimed:
    """The pointer is where the button is to be pressed."""

    frame: RgbImage  # the screen as it is then
    drop: Place | None = None  # where to let go, for a drag
    targets: tuple[_Target, ...] = ()  # what was found on it
    page: PageView | None = None  # what a web page told then, if it was asked


def aim(
    vm: Vm, click: Click, frame: RgbImage, sleep: Sleep = time.sleep, hover: Hover | None = None
) -> Aimed:
    """Bring the pointer to what is to be clicked, and look where to drag it."""
    drop = click.drop
    if drop is None:
        now, start = _aim(vm, click, frame, sleep, hover)
        return Aimed(now, targets=(start,))
    if text_mode(vm, frame):  # nothing would tell where the pointer is on its way
        raise NotClickedError("the screen is in a text mode: nothing can be dragged there")
    for _ in range(AIMS):
        # Looked for first, for the last thing before the button is a look at the start.
        end = None
        if not drop.by:
            frame, end = _first(vm, Click(drop.text, drop.at), frame, sleep)
        if end is not None and end.on_page:  # as for a click: told twice, for it may have moved
            sleep(PAGE_LAG_S)
            frame = vm.frame()
            told, end = end, _target(vm, Click(drop.text, drop.at), frame)
            if told != end or end.moved:
                continue
        now, start = _aim(vm, click, frame, sleep, hover)
        if end is None or _stays(vm, frame, now, end):
            way = drop.by or (0, 0)
            place = end.place if end else (start.place[0] + way[0], start.place[1] + way[1])
            if not (0 <= place[0] < now.width and 0 <= place[1] < now.height):
                raise NotClickedError(f"{place[0]},{place[1]} is outside the screen")
            return Aimed(now, place, (start, end) if end else (start,))
        frame = now
    raise NotClickedError(f"{drop.text!r} does not stay in one place")


def _stays(vm: Vm, frame: RgbImage, now: RgbImage, target: _Target) -> bool:
    """Tell whether what was found is still what it was when it was looked for."""
    return target.line is None or (_same(vm, frame, now, target) and _in_front(vm, now, target))


@contextlib.contextmanager
def ready(
    vm: Vm, click: Click, frame: RgbImage, sleep: Sleep, hover: Hover | None = None
) -> Iterator[Aimed]:
    """Bring the pointer there and hold the keys; what is yielded is the last look before.

    With ``hover`` what lights up under the pointer is waited for, and is on that look.
    """
    aimed = aim(vm, click, frame, sleep, hover)
    with vm.holding(click.hold, sleep):
        yield _look_again(vm, aimed, "-".join(click.hold), sleep) if click.hold else aimed


def press(vm: Vm, click: Click, aimed: Aimed, sleep: Sleep) -> None:
    """Click where the pointer is, or drag from there; with no button leave it at that."""
    if click.button == NO_BUTTON:
        return
    at = None if (start := aimed.targets[0]).in_cells else start.place
    if aimed.drop is None:
        vm.press_button(click.button, double=click.double, sleep=sleep, at=at)
    else:
        vm.drag_to(aimed.drop, click.button, sleep, click.hold, at)


def _look_again(vm: Vm, aimed: Aimed, held: str, sleep: Sleep) -> Aimed:
    """Refuse if something has changed while the guest took its time to notice the keys.

    The text is not read off the screen again: the pointer lies on it now and may hide a letter.
    A web page is asked first, for that takes the longest, and the pointer comes last.
    """
    meanwhile = f"while {held} was being pressed"
    now = vm.frame()
    for look in range(1 + CARET_LOOKS):  # a caret blinking on it is no change
        sleep(CARET_S if look else 0)
        page = look_at_page(vm, now)
        now = vm.frame()
        if all(_stays(vm, aimed.frame, now, target) for target in aimed.targets):
            break
    for target in aimed.targets:
        if not _stays(vm, aimed.frame, now, target):
            raise NotClickedError(f"{target.text!r} changed {meanwhile}")
    if (now.width, now.height) != (aimed.frame.width, aimed.frame.height):
        raise NotClickedError(f"the screen changed its size {meanwhile}")
    lines = page.on(ScreenText(())).lines
    told = {(_upper(line.region), line.text) for line in lines if not line.moved}
    for target in aimed.targets:
        if target.on_page and (target.line, target.text) not in told:
            raise NotClickedError(f"{target.text!r} on the web page changed {meanwhile}")
    if vm.pointer_place() not in (None, aimed.targets[0].place):
        raise NotClickedError(f"the pointer was moved away {meanwhile}")
    return replace(aimed, frame=now, page=page)


def _aim(
    vm: Vm, click: Click, frame: RgbImage, sleep: Sleep, hover: Hover | None
) -> tuple[RgbImage, _Target]:
    """Bring the pointer to what is to be clicked; return the screen as it is then, and that.

    The way takes a second or more. So a text is looked for again if the picture of its line has
    changed: another one may have come to its place. So is one chosen for its window, if another
    window has become active. A text of a web page must be the same in the same place twice: the
    page may have been scrolled just before the first look. By the second it has said at least that
    it moves, and then its places are waited for.
    """
    frame, target = _first(vm, click, frame, sleep)
    pointer: Place | None = None
    told: _Target | None = None  # by a web page, on the look before
    for _ in range(AIMS):
        now = None
        if target.place != pointer:
            rested = vm.move_to(target.place, sleep)
            if hover:
                now = hover.settle(rested)
            else:
                sleep(DRAWN_S)
            pointer = target.place
        settled = not target.on_page or (told == target and not target.moved)
        if not settled:
            told = target
            sleep(PAGE_LAG_S)
            now = None
        # Reading takes a second too: the last thing before the click is a look.
        now = now or vm.frame()
        same = _same(vm, frame, now, target)
        if settled and same and _in_front(vm, now, target):
            return now, target
        if not same:
            told = None  # the page may not know yet what is seen already
        frame, target = _uncovered(vm, click, (frame, target), now, sleep)
    raise NotClickedError(f"{click.text!r} does not stay in one place")


def _first(vm: Vm, click: Click, frame: RgbImage, sleep: Sleep) -> tuple[RgbImage, _Target]:
    """Look for the target; if it is not there, once more with the pointer out of the way.

    After a click it stays where it was, and the same item of a menu has a hidden letter then.
    So too if a text was found: the one that is meant may be the one under the pointer.
    """
    try:
        target = _target(vm, click, frame)
    except _GoneError as error:
        now = uncover(vm, frame, error.screen, sleep)
        if now is None:
            raise
    else:
        screen = target.screen
        now = uncover(vm, frame, screen, sleep) if screen and covered(vm, screen) else None
        if now is None:
            return frame, target
    return now, _target(vm, click, now)


def _uncovered(
    vm: Vm, click: Click, before: tuple[RgbImage, _Target], now: RgbImage, sleep: Sleep
) -> tuple[RgbImage, _Target]:
    """Look for the target again; if it is not there, wait as long as a tip may lie over it.

    Windows shows one next to a pointer that rests, and the first way there takes some seconds.
    When it goes, the pointer may still hide a part of a letter. So the text need not be read
    again if its line looks as it did before. Of a web page the look says nothing.
    """
    frame, target = before
    end = time.monotonic() + TIP_LOOKS * TIP_S  # reading takes a second or two each time
    for look in range(1 + TIP_LOOKS):
        if look:
            sleep(TIP_S)
            now = vm.frame()
            if not target.on_page and _same(vm, frame, now, target):
                break
        try:
            return now, _meant_now(vm, click, now, target)
        except _GoneError:
            if look == TIP_LOOKS or time.monotonic() > end:
                raise
    return now, target


def _meant_now(vm: Vm, click: Click, now: RgbImage, target: _Target) -> _Target:
    """Look for the target again; another place of the text, passed over before, is not it."""
    found = _target(vm, click, now)
    if found.line in target.others and target.line not in found.others:
        words = f"{click.text!r} is no longer where it was, only in another place"
        raise _GoneError(words, ScreenText(()))
    return found


def _same(vm: Vm, frame: RgbImage, now: RgbImage, target: _Target) -> bool:
    """Tell whether the line of a target looks the same on both, or reads the same.

    It is read in a text mode, and where something has changed right after it: "Bin" may have become
    "Binary". A web page tells its lines itself.
    """
    if target.line is None:
        return True
    if (frame.width, frame.height) != (now.width, now.height):
        return False
    if target.in_cells:
        screen = text_mode(vm, now)
        return screen is not None and _reads_so(on_pixels(screen, now.width, now.height), target)
    if crop(frame, target.line) != crop(now, target.line):
        return False
    after = _after(frame, target.line)
    if target.on_page or diff_box(frame, now, after) is None:
        return True
    read = vm.read_screen(now)
    return isinstance(read, ScreenText) and _reads_so(read, target)


def _after(frame: RgbImage, line: Region) -> Region:
    """Return where a text would go on: up to what is drawn there, but not less than a word's gap.

    The Quick Launch icons next to the Start button change by themselves.
    """
    strip = replace(line, x=line.x + line.width, width=AFTER).within(frame.width, frame.height)
    if strip is None:
        return replace(line, x=line.x + line.width, width=NEXT)
    seen = crop(frame, strip)
    row = 3 * seen.width
    bare = seen.pixels[:3] * seen.height
    free = (
        x
        for x in range(seen.width)
        if b"".join(seen.pixels[y * row + 3 * x :][:3] for y in range(seen.height)) != bare
    )
    return replace(strip, width=max(NEXT, next(free, AFTER)))


def _reads_so(screen: ScreenText, target: _Target) -> bool:
    """Tell whether the line of a target is on it, with the same text in the same place."""
    lines = {(_upper(line.region), line.text) for line in screen.lines}
    return (target.line, target.text) in lines


def _in_front(vm: Vm, frame: RgbImage, target: _Target) -> bool:
    """Tell whether a text chosen for its window is still in the active one."""
    if target.chosen:
        with contextlib.suppress(WindowsUnreadError):
            return vm.front(frame).holds(*target.place)
    return not target.chosen


class _GoneError(NotClickedError):
    """The text is nowhere on the screen."""

    def __init__(self, reason: str, screen: ScreenText) -> None:
        super().__init__(reason)
        self.screen = screen  # what was read instead


@dataclass(frozen=True)
class _Target:
    """The place to click on a frame."""

    place: Place
    line: Region | None = None  # the line of the text without the row the pointer is on
    chosen: bool = False  # of several places, because it is in the active window
    on_page: bool = False  # it is a web page that has told the text
    moved: bool = False  # and it has said since that it moves
    text: str = ""
    in_cells: bool = False  # it is in a text mode, where the pointer changes a cell of the line
    others: tuple[Region, ...] = field(default=(), compare=False)  # passed over: the same text
    screen: ScreenText | None = field(default=None, compare=False, repr=False)  # it was read off


def _target(vm: Vm, click: Click, frame: RgbImage) -> _Target:
    """Return what to click on this frame."""
    if click.at is not None:
        return _Target(click.at)
    pattern = click.text or ""
    try:
        screen = vm.read_screen(frame)
        in_cells = isinstance(screen, TextScreen)
        if isinstance(screen, TextScreen):
            screen = on_pixels(screen, frame.width, frame.height)
        matches = [match for match in screen.find(pattern) if match.text]
        if not matches:
            spread = any("\n" in text for text in screen.matching(pattern))
            across = " in one line, only across lines" if spread else ""
            raise _GoneError(f"{pattern!r} is not on the screen{across}", screen)
    except (FontsMissingError, SlowPatternError) as error:
        raise NotClickedError(str(error)) from error
    match, chosen = _meant(vm, frame, matches, pattern)
    told = match.line
    line = _upper(told.region)
    others = tuple(_upper(each.line.region) for each in matches if each.line is not told)
    return _Target(
        _spot(match), line, chosen, told.on_page, told.moved, told.text, in_cells, others, screen
    )


def _upper(line: Region) -> Region:
    """Return a line of text without the row that the pointer is on."""
    return replace(line, height=max(1, line.height - 1))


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
