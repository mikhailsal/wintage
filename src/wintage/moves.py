"""The moves of a turn as they are written: keys, the mouse, and for how long.

    up:0.5                      keys that are down together, and seconds
    :0.3                        the time passes with nothing pressed
    click@300,200               the pointer goes to this pixel, and the button is pressed there
    shift-right-click@300,200   also double-click@; `click` alone: where the pointer is
    move@799,300:1              the pointer goes there and stays
    drag@100,100..300,250:0.5   the button is down on the way; ..+200,+150: so far from the start
    aim@+40,0                   the mouse itself moves by so many of its units, with no look where
    w-click-aim@+40,-5:0.3      with a button and a key down meanwhile

What a place is follows from its signs, as for ``--drop-at``: 300,200 is a pixel, +40,0 a way. A way
is never taken for a place, nor the other way round: that is refused, for a wrong guess would cost
a move in a game.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from wintage.keys import parse_combo

PRESS_S = 0.1  # of a move that names no time
DRAG_S = 0.3
DOUBLE_S = 0.3  # down, up and down: Windows takes two clicks within 0.5 s as a double one
KEYS_AFTER_S = 0.1  # a program looks whether shift is down when it gets to the button
LONGEST_TURN_S = 60.0
MOST_UNITS = 2000  # of the mouse, in one move

CLICK, MOVE, DRAG, AIM = ACTIONS = ("click", "move", "drag", "aim")
_SIDES = ("left", "right")
_HELD = ("shift", "ctrl", "control", "alt", "shift_r", "ctrl_r", "alt_r")  # held for a click
_PLACE = re.compile(r"([0-9]{1,5})\s*,\s*([0-9]{1,5})")
_WAY = re.compile(r"([+-][0-9]{1,5}|0)\s*,\s*([+-][0-9]{1,5}|0)")
_KEYS_FORM = (
    "keys:seconds, such as up:0.5, left-up:0.2, or :0.3 with nothing pressed; or the mouse: "
    "click@300,200"
)
_FORMS = {
    CLICK: "click@300,200, or right-click@, double-click@, shift-click@; `click`: where it is",
    MOVE: "move@300,200:0.5 brings the pointer to a pixel",
    DRAG: "drag@100,100..300,250, or drag@100,100..+200,+150 from the start",
    AIM: "aim@+40,0 moves the mouse by units of its own, each number with its sign",
}


@dataclass(frozen=True)
class Mouse:
    """What the mouse does in a move."""

    path: tuple[tuple[int, int], ...] = ()  # pixels the pointer comes to; a drag has several
    way: tuple[int, int] | None = None  # or so many units at once
    button: str | None = None
    double: bool = False


@dataclass(frozen=True)
class Move:
    """Keys that are down together, and for how long; none: the time only passes."""

    keys: tuple[str, ...]
    seconds: float
    mouse: Mouse | None = None

    @property
    def keys_after(self) -> float:
        """Return how long the keys stay down after the button has gone up."""
        return KEYS_AFTER_S if self.keys and self.mouse and self.mouse.button else 0.0

    @property
    def lasts(self) -> float:
        """Return how much of the guest's time it takes, without the pointer's way."""
        return self.seconds + self.keys_after

    @classmethod
    def parse(cls, written: str) -> Move:
        """Read one of the forms above."""
        head, at, rest = written.strip().partition("@")
        if not at:
            head, colon, after = head.partition(":")
            words = head.split("-")
            if words[-1].lower() not in ACTIONS:
                seconds = _seconds(written, after if colon else None, PRESS_S)
                return cls(_keys(written, head), seconds)
            where = None
        else:
            words = head.split("-")
            where, colon, after = rest.partition(":")
        *before, action = (word.strip().lower() for word in words)
        if action not in ACTIONS:
            raise ValueError(_what_to_do(written, before, action, where))
        if "" in before:  # a slip, or the minus key: nobody can tell
            raise ValueError(f"bad move {written!r}: what is the - for? {_FORMS[action]}")
        before, mouse = _mouse(written, action, before, where)
        if mouse.double and colon:
            raise ValueError(f"bad move {written!r}: a double click has its own time, no seconds")
        usual = DOUBLE_S if mouse.double else DRAG_S if action == DRAG else PRESS_S
        seconds = _seconds(written, after if colon else None, usual)
        return cls(_keys(written, "-".join(before)), seconds, mouse)


def _seconds(written: str, after: str | None, usual: float) -> float:
    if after is None:
        return usual
    try:
        seconds = float(after) if after.isascii() and "_" not in after else math.nan
    except ValueError:
        seconds = math.nan
    if not 0 < seconds <= LONGEST_TURN_S:  # so nan is refused too
        raise ValueError(f"bad move {written!r}: {_KEYS_FORM}")
    return seconds


def _keys(written: str, combo: str) -> tuple[str, ...]:
    if not combo.isascii():
        raise ValueError(f"bad move {written!r}: a turn does not change the keyboard layout")
    return parse_combo(combo) if combo else ()


def _what_to_do(written: str, before: list[str], action: str, where: str | None) -> str:
    if action in (*_SIDES, "double"):
        meant = "-".join([*before, action, CLICK])
        return f"bad move {written!r}: is it {meant}@{where}?"
    forms = "; ".join(_FORMS.values())
    return f"bad move {written!r}: what is the mouse to do there? {forms}"


def _mouse(
    written: str, action: str, before: list[str], where: str | None
) -> tuple[list[str], Mouse]:
    """Return the keys among the words before the action, and what the mouse does."""
    before = list(before)
    presses = action in (CLICK, DRAG)
    if action == AIM and before and before[-1] == CLICK:
        before.pop()
        presses = True
    how: list[str] = []
    while presses and before and before[-1] in (*_SIDES, "double"):
        if (word := before[-1]) in how or (word in _SIDES and set(how) & set(_SIDES)):
            break  # the other one is the arrow key
        how.append(before.pop())
    if presses and not set(how) & set(_SIDES):
        _check_side(written, action, before, how, where)
    double = "double" in how
    button = ("right" if "right" in how else "left") if presses else None
    if (double and action != CLICK) or CLICK in before:
        raise ValueError(f"bad move {written!r}: {_FORMS[action]}")
    if action == AIM:
        return before, Mouse(way=_way(written, where), button=button)
    if where is None and action == CLICK:
        return before, Mouse(button=button, double=double)
    return before, Mouse(_path(written, action, where or ""), button=button, double=double)


def _check_side(
    written: str, action: str, before: list[str], how: list[str], where: str | None
) -> None:
    """Refuse ``right-shift-click``: the right button or the right arrow? Nobody can tell."""
    for number, side in enumerate(before):
        if side in _SIDES and (held := [word for word in before[number:] if word in _HELD]):
            rest = [*before[:number], *before[number + 1 :]]
            what = f"{CLICK}-{AIM}" if action == AIM else action
            at = what if where is None else f"{what}@{where}"
            button = "-".join([*rest, side, *how, at])
            arrow = "-".join([*rest, side, "left", *how, at])
            raise ValueError(
                f"bad move {written!r}: is the {side} button meant? Then the word stands after "
                f"{held[-1]}: {button}. With the {side} arrow key held and the left button: {arrow}"
            )


def _way(written: str, where: str | None) -> tuple[int, int]:
    match = _WAY.fullmatch((where or "").strip())
    way = (int(match[1]), int(match[2])) if match else (0, 0)
    if way == (0, 0):
        raise ValueError(f"bad move {written!r}: {_FORMS[AIM]}")
    if max(abs(each) for each in way) > MOST_UNITS:
        raise ValueError(f"bad move {written!r}: {MOST_UNITS} units at most")
    return way


def _path(written: str, action: str, where: str) -> tuple[tuple[int, int], ...]:
    """Read the pixels; the end of a drag may be a way from its start."""
    parts = [part.strip() for part in where.split("..")]
    places = [(int(each[1]), int(each[2])) for part in parts if (each := _PLACE.fullmatch(part))]
    way = _WAY.fullmatch(parts[-1])
    if action == DRAG and len(parts) == 2 and len(places) == 1 and way:  # noqa: PLR2004 - a pair
        x, y = places[0][0] + int(way[1]), places[0][1] + int(way[2])
        if min(x, y) < 0:
            raise ValueError(f"bad move {written!r}: it ends at {x},{y}, outside the screen")
        places.append((x, y))
    if len(places) != len(parts) or (len(places) > 1) != (action == DRAG):
        signed = action != DRAG and where.strip()[:1] in ("+", "-")
        hint = f"; {_FORMS[AIM]}" if signed else ""
        raise ValueError(f"bad move {written!r}: {_FORMS[action]}{hint}")
    return tuple(places)
