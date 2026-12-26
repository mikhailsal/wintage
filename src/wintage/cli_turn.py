"""``wintage turn``: a machine that stands still between the moves of its driver."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.acting import Step, perform
from wintage.carried import here
from wintage.cli_wait import EXIT_MACHINE, region
from wintage.image import crop, sheet
from wintage.journal import recording, step_fields
from wintage.png import save_png
from wintage.targets import UsageError, running
from wintage.turns import Turn

if TYPE_CHECKING:
    import argparse

    from wintage.workspace import Workspace


def cmd_turn(workspace: Workspace, args: argparse.Namespace) -> int:
    """Make some moves; the machine stands still before and after them."""
    try:
        step = Step(turn=Turn(tuple(args.moves), args.frames, args.go_on))
    except ValueError as error:
        raise UsageError(str(error)) from error
    if args.shot is None and (args.frames > 1 or args.region):
        raise UsageError("where to put the pictures? Add --shot PNG")
    with running(workspace, args.machine) as vm:
        with recording(vm, step_fields(step)) as result:
            outcome = perform(vm, step)
            result.take(outcome)
        print(outcome.message)
        if not outcome.ok:
            return EXIT_MACHINE
        if args.shot is not None:
            try:
                picture = sheet([crop(frame, args.region) for frame in outcome.frames])
            except ValueError as error:  # the moves are made: that is no failure of the turn
                print(f"NO PICTURE: {error}", file=sys.stderr)
                return 0
            width, height = save_png(picture, here(args.shot))
            print(f"{args.shot}: {width}x{height}")
    return 0


def add_turn_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``turn``."""
    turn = sub.add_parser(
        "turn", help="play in turns: hold keys for so long, then the machine stands still"
    )
    turn.add_argument("machine")
    turn.add_argument(
        "moves",
        nargs="*",
        metavar="keys:seconds",
        help="up:0.5, left-up:0.2, spc (0.1 s), :0.3 (press nothing); none: only stand still",
    )
    turn.add_argument("--shot", type=Path, metavar="PNG", help="save the screen at the end")
    turn.add_argument(
        "--frames",
        type=int,
        default=1,
        metavar="N",
        help="so many pictures, evenly over the turn, in one PNG: rows, left to right",
    )
    turn.add_argument("--region", type=region, metavar="X,Y,W,H", help="only this part of them")
    turn.add_argument("--go-on", action="store_true", help="then let the machine run on")
    turn.set_defaults(handler=cmd_turn)
