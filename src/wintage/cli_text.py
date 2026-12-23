"""Text on the screen from the command line: ``text``, ``find`` and ``fonts``."""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING

from wintage.cli_wait import print_screen
from wintage.fontfiles import FontsMissingError, fetch_fonts
from wintage.highlight import in_text, in_windows
from wintage.layouts import layout_of
from wintage.screentext import ScreenText
from wintage.targets import UsageError
from wintage.textscreen import TextScreen

if TYPE_CHECKING:
    import argparse

    from wintage.vm import Vm
    from wintage.waiting import AnyScreen
    from wintage.workspace import Workspace


def _screen(vm: Vm, *, active: bool) -> AnyScreen:
    """Read the screen; or only the active window, which in a text mode is all of it."""
    frame = vm.frame() if active else None
    screen = vm.read_screen(frame)
    if active and isinstance(screen, ScreenText):
        return vm.front(frame).part_of(screen)
    return screen


def print_text(vm: Vm, *, active: bool = False) -> int:
    """Print the text on the screen; in a graphics mode, each line with its place."""
    print_screen(_screen(vm, active=active))
    return 0


def print_front(vm: Vm) -> int:
    """Print what is in front: place, kind and title of each thing.

    That is the active window, what has the focus, the keyboard layout and the highlighted lines.
    """
    screen, frame = vm.text_screen(), vm.frame()
    if screen is not None and screen.state.draws(frame.width, frame.height):
        found = [f"highlighted\t{line.row()}" for line in in_text(screen)]
    else:
        front = vm.front(frame)
        windows = ("active", front.active), ("focus", front.focus)
        found = [f"{name}\t{window.row()}" for name, window in windows if window is not None]
        if front.layout is not None:
            found.append(f"layout\t-\tkeyboard\t{layout_of(front.layout).name}")
        try:
            words = vm.read_screen(frame)
        except FontsMissingError as error:
            print(f"highlighted lines are not looked for: {error}", file=sys.stderr)
        else:
            if isinstance(words, ScreenText):
                found += [f"highlighted\t{x.row()}" for x in in_windows(words, front, frame)]
    for row in found:
        print(row)
    if not found:
        print("no active window, and nothing is highlighted", file=sys.stderr)
    return 0 if found else 1


def checked_pattern(pattern: str) -> str:
    """Refuse a malformed regular expression before touching the machine."""
    try:
        re.compile(pattern)
    except re.error as error:
        raise UsageError(f"bad regular expression {pattern!r}: {error}") from error
    return pattern


def print_places(vm: Vm, pattern: str, *, active: bool = False) -> int:
    """Print where a regular expression matches: the point to click, then the line."""
    screen = _screen(vm, active=active)
    if isinstance(screen, TextScreen):
        raise UsageError("the screen is in a text mode, it has no pixels to point at: use `text`")
    matches = screen.find(pattern)
    for match in matches:
        x, y = match.center
        print(f"{x},{y}\t{match.line.text}")
    if not matches:
        where = "in the active window" if active else "on the screen"
        print(f"{pattern!r} is not {where}", file=sys.stderr)
    return 0 if matches else 1


def cmd_fonts(workspace: Workspace, args: argparse.Namespace) -> int:
    """Copy the screen fonts from a machine's disk."""
    name, is_run, _run = args.machine.partition("@")
    if is_run:
        raise UsageError(f"a run reads with its machine's fonts: wintage fonts {name}")
    machine = workspace.machine(name)
    paths = workspace.paths(machine)
    names = fetch_fonts(machine, paths)
    print(f"{paths.fonts}: {', '.join(names)}")
    return 0
