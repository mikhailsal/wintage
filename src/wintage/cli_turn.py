"""``wintage turn``: a machine that stands still between the moves of its driver."""

from __future__ import annotations

import argparse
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
    from wintage.workspace import Workspace

MOVES = """Play in turns: the machine runs only for these moves, then it stands still, as its clock.

  up:0.5  left-up:0.2         keys that are down together, and seconds (0.1 without them)
  :0.3                        let the time pass, press nothing
  click@300,200               lead the pointer to a pixel, press the left button there for 0.1 s
  right-click@300,200:0.5     the other button, for so long; also double-click@, shift-click@
  move@799,300:1              lead the pointer there, press nothing
  drag@100,100..300,250:0.5   hold the button from one pixel to the other; right-drag@, shift-drag@
  drag@100,100..+200,+150     or so far from the start; several stops: 9,9..90,9..90,90
  click:0.5  right-click      press a button where the pointer is
  aim@+40,0                   move the mouse itself by units of its own (a game that aims by it)
  w-click-aim@+40,-5:0.3      with a key and a button down meanwhile"""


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
        if outcome.frame is None:
            return EXIT_MACHINE
        code = 0 if outcome.ok else 1  # the mouse could not do its part
        if args.shot is not None:
            try:
                picture = sheet([crop(frame, args.region) for frame in outcome.frames])
            except ValueError as error:  # the moves are made: that is no failure of the turn
                print(f"NO PICTURE: {error}", file=sys.stderr)
                return code
            width, height = save_png(picture, here(args.shot))
            print(f"{args.shot}: {width}x{height}")
    return code


def add_turn_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``turn``."""
    turn = sub.add_parser(
        "turn",
        help="play in turns, by keys or mouse: after its moves the machine stands still",
        description=MOVES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    turn.add_argument("machine")
    turn.add_argument(
        "moves",
        nargs="*",
        metavar="move",
        help="as above; none: only stand still",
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
