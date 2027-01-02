"""``wintage build``: install a machine from its CD with nobody at the keyboard."""

from __future__ import annotations

import sys
import time
from typing import TYPE_CHECKING

from wintage.cli_fonts import say_left_out, take_fonts
from wintage.installing import BUILD, build
from wintage.qemu import LaunchError
from wintage.targets import UsageError

if TYPE_CHECKING:
    import argparse

    from wintage.workspace import Workspace


def cmd_build(workspace: Workspace, args: argparse.Namespace) -> int:
    """Install a machine onto a new disk, then take its fonts, so that its screen can be read."""
    if "@" in args.machine:
        raise UsageError("a run has its disk from the machine: build the machine itself")
    machine = workspace.machine(args.machine)
    began = time.monotonic()

    def tell(what: str) -> None:
        minutes, seconds = divmod(int(time.monotonic() - began), 60)
        print(f"{minutes:3}:{seconds:02} {what}", flush=True)

    print(f"to look at it meanwhile: wintage shot {machine.name}@{BUILD} screen.png", flush=True)
    disk = build(workspace, machine, tell)
    tell(f"installed: {disk}")
    try:
        taken = take_fonts(machine, workspace.paths(machine))
    except (LaunchError, ValueError, OSError) as error:  # the machine is there all the same
        print(f"wintage: no fonts to read graphics modes with: {error}", file=sys.stderr)
    else:
        tell(f"{len(taken.fonts) + len(taken.faces)} fonts to read its screen with")
        say_left_out(taken.wrong)
    return 0


def add_build_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``build``."""
    building = sub.add_parser("build", help="install a machine from its CD, with no questions")
    building.add_argument("machine", help="one with a folder in installs/ and no disk yet")
    building.set_defaults(handler=cmd_build)
