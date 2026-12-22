"""Text on the screen from the command line: ``text``, ``find`` and ``fonts``."""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING

from wintage.cli_wait import print_screen
from wintage.fontfiles import fetch_fonts
from wintage.targets import UsageError
from wintage.textscreen import TextScreen

if TYPE_CHECKING:
    import argparse

    from wintage.vm import Vm
    from wintage.workspace import Workspace


def print_text(vm: Vm) -> int:
    """Print the text on the screen; in a graphics mode, each line with its place."""
    print_screen(vm.read_screen())
    return 0


def checked_pattern(pattern: str) -> str:
    """Refuse a malformed regular expression before touching the machine."""
    try:
        re.compile(pattern)
    except re.error as error:
        raise UsageError(f"bad regular expression {pattern!r}: {error}") from error
    return pattern


def print_places(vm: Vm, pattern: str) -> int:
    """Print where a regular expression matches: the point to click, then the line."""
    screen = vm.read_screen()
    if isinstance(screen, TextScreen):
        raise UsageError("the screen is in a text mode, it has no pixels to point at: use `text`")
    matches = screen.find(pattern)
    for match in matches:
        x, y = match.center
        print(f"{x},{y}\t{match.line.text}")
    if not matches:
        print(f"{pattern!r} is not on the screen", file=sys.stderr)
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
