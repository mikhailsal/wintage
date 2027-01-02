"""The commands that act on a guest and then wait: click, move, wheel, key, type; and wait."""

from __future__ import annotations

import sys
from dataclasses import replace
from typing import TYPE_CHECKING

from wintage.acting import Step, give_input
from wintage.answers import told_still
from wintage.cli_turn import add_turn_command
from wintage.cli_wait import add_wait_options, after_input, before_input, spec_from_args
from wintage.clicking import NO_BUTTON, Click
from wintage.journal import recording, step_fields
from wintage.targets import UsageError, running
from wintage.turns import awake, runs_on, stands_still

if TYPE_CHECKING:
    import argparse

    from wintage.vm import Vm
    from wintage.workspace import Workspace


def _do(workspace: Workspace, args: argparse.Namespace, step: Step) -> int:
    """Click, type, press, then wait; a change counts from before the input."""

    def run(vm: Vm) -> int:
        done = step
        reference = before_input(vm, step, args.shot)  # if it fails, the journal has no entry
        with recording(vm, step_fields(step)) as result:
            if step.acts:
                still = stands_still(vm)
                with awake(vm, still=still):  # between turns it runs only for this
                    done, reference = give_input(vm, step, reference)
                loose = runs_on(vm) if still else ""
                if still and step.wait is None:
                    print(told_still(step, args.machine, loose))
                elif loose:  # the wait finds it running, and would not know that it should not be
                    print(loose)
            code = after_input(vm, done, args, reference)
            result.ok, result.message = True, "done"
        return code

    with running(workspace, args.machine) as vm:
        return run(vm)


def cmd_key(workspace: Workspace, args: argparse.Namespace) -> int:
    """Press key combinations, one after another; then wait if asked."""
    try:
        step = Step(keys=tuple(args.combos), wait=spec_from_args(args), hold_seconds=args.hold)
    except ValueError as error:
        raise UsageError(str(error)) from error
    return _do(workspace, args, step)


def cmd_type(workspace: Workspace, args: argparse.Namespace) -> int:
    """Type text, Latin or Russian; then wait if asked."""
    return _do(workspace, args, Step(args.text, wait=spec_from_args(args)))


def cmd_click(workspace: Workspace, args: argparse.Namespace) -> int:
    """Click on a text or at a place; then wait if asked."""
    said = {
        "click": args.what,
        "click_at": args.at,
        "button": "right" if args.right else None,
        "double": args.double,
        "drop": args.drop,
        "drop_at": args.drop_at,
        "hold": args.hold,
    }
    try:
        click = Click.of(said)
    except ValueError as error:
        raise UsageError(str(error)) from error
    if click is None:
        raise UsageError("click on what? Give a text, or --at X,Y")
    return _do(workspace, args, Step(wait=spec_from_args(args), click=click))


def cmd_move(workspace: Workspace, args: argparse.Namespace) -> int:
    """Bring the pointer to a text or a place and press nothing; then wait if asked."""
    try:
        click = Click.of({"click": args.what, "click_at": args.at})
        if click is None:
            raise UsageError("move where? Give a text, or --at X,Y")
    except ValueError as error:
        raise UsageError(str(error)) from error
    click = replace(click, button=NO_BUTTON)
    return _do(workspace, args, Step(wait=spec_from_args(args), click=click))


def cmd_wheel(workspace: Workspace, args: argparse.Namespace) -> int:
    """Turn the mouse wheel; then wait if asked."""
    if not args.notches:
        raise UsageError("turn the wheel by how much? 3 is down, -3 is up")
    try:
        step = Step(wait=spec_from_args(args), wheel=args.notches)
    except ValueError as error:
        raise UsageError(str(error)) from error
    return _do(workspace, args, step)


def cmd_wait(workspace: Workspace, args: argparse.Namespace) -> int:
    """Wait for text, a window, a highlighted line, a picture, a change or stillness."""
    spec = spec_from_args(args)
    if spec is None:
        print(
            "wintage wait: give a pattern, --window, --highlighted, --image, --change or --stable",
            file=sys.stderr,
        )
        return 2
    return _do(workspace, args, Step(wait=spec))


def add_input_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the commands for the mouse and the keyboard, `turn` and `wait`."""
    key = sub.add_parser("key", help="press key combinations (ret, ctrl-alt-delete, ...)")
    key.add_argument("machine")
    key.add_argument("combos", nargs="+")
    key.add_argument(
        "--hold", type=float, default=0.0, metavar="S", help="keep each down for S seconds"
    )
    add_wait_options(key, after_action=True)
    key.set_defaults(handler=cmd_key)
    typing = sub.add_parser("type", help="type Latin or Russian text")
    typing.add_argument("machine")
    typing.add_argument("text")
    add_wait_options(typing, after_action=True)
    typing.set_defaults(handler=cmd_type)
    click = sub.add_parser("click", help="click on a text of the screen, or at a place")
    click.add_argument("machine")
    click.add_argument("what", nargs="?", help="regular expression for the text to click on")
    click.add_argument("--at", metavar="X,Y", help="click here, in pixels")
    click.add_argument("--right", action="store_true", help="with the right button")
    click.add_argument("--double", action="store_true", help="twice")
    click.add_argument("--drop", metavar="REGEX", help="drag it to this text")
    click.add_argument(
        "--drop-at", metavar="X,Y", help="drag it here, or so far: --drop-at=+100,-20"
    )
    click.add_argument("--hold", metavar="KEYS", help="with ctrl, shift or ctrl-shift held")
    add_wait_options(click, after_action=True)
    click.set_defaults(handler=cmd_click)
    move = sub.add_parser("move", help="point at a text or a place, and press nothing")
    move.add_argument("machine")
    move.add_argument("what", nargs="?", help="regular expression for the text to point at")
    move.add_argument("--at", metavar="X,Y", help="point here, in pixels")
    add_wait_options(move, after_action=True)
    move.set_defaults(handler=cmd_move)
    wheel = sub.add_parser("wheel", help="turn the mouse wheel: scrolls what has the focus")
    wheel.add_argument("machine")
    wheel.add_argument("notches", type=int, help="3 is down, -3 is up")
    add_wait_options(wheel, after_action=True)
    wheel.set_defaults(handler=cmd_wheel)
    add_turn_command(sub)
    wait = sub.add_parser("wait", help="wait for text, a window, a picture, a change, ...")
    wait.add_argument("machine")
    add_wait_options(wait, after_action=False)
    wait.set_defaults(handler=cmd_wait)
