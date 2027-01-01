"""The ``wintage`` command: start machines and look at and type into them.

wintage machines
wintage build win98se                # install it from its CD: an hour, no questions
wintage up win98se --boot-once d     # first boot from the CD, later boots from the disk
wintage text win98se                 # the text on the screen (video memory, or by the fonts)
wintage find win98se "OK"            # where to click: x,y and the line
wintage front win98se                # the active window, focus, layout, highlighted line
wintage fonts win98se                # once: copy the fonts that graphics modes are read with
wintage shot win98se screen.png [--region x,y,w,h]
wintage key win98se ret              # or ctrl-alt-delete, alt-f4, ...
wintage key win98se ret --change --stable 1 --shot s.png   # act, wait, look: one call
wintage key win98se right --hold 2   # keep it down for 2 s, as in a game
wintage type win98se "fdisk"         # Russian text too: the layout is changed as needed
wintage wait win98se "Setup" --timeout 100                 # any screen
wintage wait win98se --image ok-button.png                 # any screen
wintage wait win98se --stable 3                            # nothing moves for 3 s
wintage health win98se               # running? hung? (BIOS timer, CPU mode, screen)
wintage boot win98se d               # the next reboots start from the CD; "c": from the disk
wintage monitor win98se "info registers"                   # a command of QEMU's own monitor
wintage save win98se installed       # whole machine state, inside its disk
wintage load win98se installed
wintage down win98se

wintage up win98se@try1              # a throwaway run over the disk; once stopped: again
wintage ready win98se@try1 desktop   # freeze the run: a point to start other runs from
wintage up win98se@try2 --ready desktop                    # goes on from there, no boot
wintage down win98se@try2            # stop the run and delete what it wrote
wintage prune                        # the same for the runs that killed test sessions left

wintage play win98se@try2 open-page.toml url=http://10.0.2.2:8000/ title=Home
wintage draft win98se@try2           # a recipe made of what was done with the run by hand

wintage put win98se@try2 game.exe data/   # files for the guest, on a CD; --back: its own CD

wintage turn win98se@try2 up:0.5 click@300,200 --shot s.png   # a game: stands still between turns

wintage proxy --host site.ru=127.0.0.1:8000    # a web proxy for the browser in the guest
wintage page "Log in"                          # x,y of a text on its web page, through that proxy

wintage mcp                          # the same for AI agents: an MCP server on stdio

wintage --host server shot win98se@try2 s.png  # any of these with the machines of another computer
wintage --host server tunnel 8000              # a site of this computer for the guests there
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.acting import Step, give_input
from wintage.carried import here
from wintage.cli_build import add_build_command
from wintage.cli_host import add_host_option, add_tunnel_command, cmd_there, goes_away
from wintage.cli_proxy import add_page_command, add_proxy_command
from wintage.cli_put import add_put_command
from wintage.cli_recipe import add_recipe_commands
from wintage.cli_text import checked_pattern, cmd_fonts, print_front, print_places, print_text
from wintage.cli_turn import add_turn_command
from wintage.cli_wait import (
    EXIT_FAILED,
    EXIT_MACHINE,
    EXIT_TIMEOUT,
    EXIT_USAGE,
    add_wait_options,
    health,
    region,
    rest_for_shot,
    run_wait,
    spec_from_args,
    watch_time,
)
from wintage.clicking import NO_BUTTON, Click
from wintage.journal import recording, step_fields
from wintage.mcp_carried import serve_far_agent
from wintage.mcp_tools import serve_stdio
from wintage.qemu import LaunchError
from wintage.qmp import QmpError
from wintage.serving import serve
from wintage.session import hold
from wintage.tables import DefinitionError
from wintage.targets import (
    StartOptions,
    UsageError,
    bring_up,
    freeze,
    overview,
    prune,
    running,
    take_down,
)
from wintage.turns import awake, stands_still
from wintage.vm import boot_order
from wintage.waiting import FailureSeenError, MachineStateError, WaitTimeoutError
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from wintage.vm import Vm

Handler = Callable[[Workspace, argparse.Namespace], int]


def _with_vm(workspace: Workspace, name: str, action: Callable[[Vm], int]) -> int:
    with running(workspace, name) as vm:
        return action(vm)


def cmd_machines(workspace: Workspace, _args: argparse.Namespace) -> int:
    """List the machine definitions, whether each runs, its runs and ready points."""
    print(overview(workspace))
    return 0


def cmd_up(workspace: Workspace, args: argparse.Namespace) -> int:
    """Start a machine, or a throwaway run of it (``name@run``), a stopped one too."""
    cdrom = Path(args.cdrom) if args.cdrom else None
    options = StartOptions(args.ready, args.vnc, cdrom, args.boot_once)
    print(bring_up(workspace, args.machine, options))
    return 0


def cmd_down(workspace: Workspace, args: argparse.Namespace) -> int:
    """Power a machine off; a throwaway run is deleted as well."""
    print(take_down(workspace, args.machine))
    return 0


def cmd_prune(workspace: Workspace, _args: argparse.Namespace) -> int:
    """Delete what killed programs left behind."""
    told, worked = prune(workspace)
    print(told)
    return 0 if worked else 1


def cmd_monitor(workspace: Workspace, args: argparse.Namespace) -> int:
    """Run a command of QEMU's own monitor and print the answer."""

    def ask(vm: Vm) -> int:
        print(vm.qmp.hmp(" ".join(args.words)).rstrip())
        return 0

    return _with_vm(workspace, args.machine, ask)


def cmd_ready(workspace: Workspace, args: argparse.Namespace) -> int:
    """Freeze a throwaway run into a ready point; the run ends."""
    print(freeze(workspace, args.machine, args.tag, replace=args.replace))
    return 0


def cmd_mcp(workspace: Workspace, _args: argparse.Namespace) -> int:
    """Serve AI agents over standard input and output until the client closes them."""
    return serve_stdio(workspace)


def _print_status(vm: Vm) -> int:
    print(vm.status())
    return 0


def cmd_status(workspace: Workspace, args: argparse.Namespace) -> int:
    """Print the run state (running, paused, ...)."""
    return _with_vm(workspace, args.machine, _print_status)


def cmd_text(workspace: Workspace, args: argparse.Namespace) -> int:
    """Print the text on the screen."""
    return _with_vm(workspace, args.machine, lambda vm: print_text(vm, active=args.active))


def cmd_front(workspace: Workspace, args: argparse.Namespace) -> int:
    """Say which window is active, what has the focus and what is highlighted."""
    return _with_vm(workspace, args.machine, print_front)


def cmd_find(workspace: Workspace, args: argparse.Namespace) -> int:
    """Say where a text is on a graphics screen."""
    pattern = checked_pattern(args.pattern)
    return _with_vm(
        workspace, args.machine, lambda vm: print_places(vm, pattern, active=args.active)
    )


def cmd_shot(workspace: Workspace, args: argparse.Namespace) -> int:
    """Save a screenshot as PNG."""

    def shoot(vm: Vm) -> int:
        width, height = vm.screenshot(here(Path(args.out)), args.region)
        print(f"{args.out}: {width}x{height}")
        return 0

    return _with_vm(workspace, args.machine, shoot)


def _do(workspace: Workspace, args: argparse.Namespace, step: Step) -> int:
    """Click, type, press, then wait; a change counts from before the input."""

    def run(vm: Vm) -> int:
        done = step
        # Before the journal's entry: an input that never began does not belong in a draft.
        reference = vm.frame() if step.acts and (step.wait or args.shot) else None
        with recording(vm, step_fields(step)) as result:
            if step.acts:
                with awake(vm, still=stands_still(vm)):  # between turns it runs only for this
                    done, reference = give_input(vm, step, reference)
                rest_for_shot(vm, done, args.shot, reference)
            code = run_wait(vm, done.wait, args, reference)
            result.ok, result.message = True, "done"
        return code

    return _with_vm(workspace, args.machine, run)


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


def cmd_health(workspace: Workspace, args: argparse.Namespace) -> int:
    """Say whether the machine runs, idles or hangs."""
    return _with_vm(workspace, args.machine, lambda vm: health(vm, args.seconds))


def cmd_boot(workspace: Workspace, args: argparse.Namespace) -> int:
    """Choose the drives that the running machine boots from after its next reset."""

    def choose(vm: Vm) -> int:
        vm.set_boot_order(args.drives)
        print(f"boots from {args.drives} after the next reset")
        print("(after `up --boot-once` only once the machine has been reset: that reset undoes it)")
        return 0

    return _with_vm(workspace, args.machine, choose)


def cmd_save(workspace: Workspace, args: argparse.Namespace) -> int:
    """Save the machine's whole state under a name."""

    def save(vm: Vm) -> int:
        vm.save_state(args.tag)
        return 0

    return _with_vm(workspace, args.machine, save)


def cmd_load(workspace: Workspace, args: argparse.Namespace) -> int:
    """Return the machine to a saved state."""

    def load(vm: Vm) -> int:
        vm.load_state(args.tag)
        return 0

    return _with_vm(workspace, args.machine, load)


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser: one subcommand per handler."""
    parser = argparse.ArgumentParser(prog="wintage", description="Drive vintage machines.")
    parser.add_argument("--root", type=Path, default=None, help="wintage checkout")
    add_host_option(parser)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("machines", help="list machines").set_defaults(handler=cmd_machines)
    simple: list[tuple[str, Handler, str]] = [
        ("down", cmd_down, "power off"),
        ("status", cmd_status, "run state"),
        ("front", cmd_front, "the active window, the focus and the highlighted lines"),
        ("fonts", cmd_fonts, "copy the screen fonts from the disk, to read graphics modes"),
    ]
    for name, handler, text in simple:
        command = sub.add_parser(name, help=text)
        command.add_argument("machine")
        command.set_defaults(handler=handler)
    up = sub.add_parser("up", help="start a machine; a stopped run boots again")
    up.add_argument("machine")
    up.add_argument(
        "--cdrom", help="ISO to insert, not the definition's (with --host: of that computer)"
    )
    up.add_argument("--boot-once", help="boot this drive letter once (d = CD)")
    up.add_argument("--ready", metavar="TAG", help="go on from a ready point (name@run only)")
    up.add_argument("--vnc", type=int, metavar="N", help="VNC display of the run (default: none)")
    up.set_defaults(handler=cmd_up)
    shot = sub.add_parser("shot", help="save a PNG screenshot")
    shot.add_argument("machine")
    shot.add_argument("out")
    shot.add_argument("--region", type=region, metavar="X,Y,W,H", help="only this part")
    shot.set_defaults(handler=cmd_shot)
    whole = sub.add_parser("text", help="print the text on the screen")
    whole.set_defaults(handler=cmd_text)
    find = sub.add_parser("find", help="where is this text?")
    find.set_defaults(handler=cmd_find)
    for reading in (whole, find):
        reading.add_argument("machine")
        reading.add_argument("--active", action="store_true", help="only in the active window")
    find.add_argument("pattern", help="regular expression")
    check = sub.add_parser("health", help="running, hung or stopped?")
    check.add_argument("machine")
    check.add_argument("--seconds", type=watch_time, default=2.0, help="how long to watch")
    check.set_defaults(handler=cmd_health)
    boot = sub.add_parser("boot", help="the drives to boot from after the next reset")
    boot.add_argument("machine")
    boot.add_argument(
        "drives", type=boot_order, help="in this order: a floppy, c disk, d CD, n network"
    )
    boot.set_defaults(handler=cmd_boot)
    _add_input_commands(sub)
    add_recipe_commands(sub)
    add_put_command(sub)
    add_proxy_command(sub)
    add_page_command(sub)
    add_tunnel_command(sub)
    _add_upkeep_commands(sub)
    add_build_command(sub)
    sub.add_parser("mcp", help="serve AI agents (MCP over stdio)").set_defaults(handler=cmd_mcp)
    serving = sub.add_parser("serve", help="the other end of --host; not for people")
    serving.add_argument("--session", action="store_true", help="hold a machine for a test")
    serving.add_argument("--agents", action="store_true", help="the MCP server, with files")
    serving.set_defaults(handler=cmd_serve)
    return parser


def _add_upkeep_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    ready = sub.add_parser("ready", help="freeze a throwaway run: others start from it")
    ready.add_argument("machine", metavar="name@run")
    ready.add_argument("tag")
    ready.add_argument("--replace", action="store_true", help="replace the point of this name")
    ready.set_defaults(handler=cmd_ready)
    prune_help = "delete the runs of killed test sessions, and disk copies of a killed `fonts`"
    sub.add_parser("prune", help=prune_help).set_defaults(handler=cmd_prune)
    monitor = sub.add_parser("monitor", help="run a command of QEMU's monitor (HMP)")
    monitor.add_argument("machine")
    monitor.add_argument("words", nargs="+", help='such as "info registers"')
    monitor.set_defaults(handler=cmd_monitor)


def _add_input_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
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
    for name, handler, text in (("save", cmd_save, "save state"), ("load", cmd_load, "load")):
        parser = sub.add_parser(name, help=text)
        parser.add_argument("machine")
        parser.add_argument("tag")
        parser.set_defaults(handler=handler)


def cmd_serve(workspace: Workspace, args: argparse.Namespace) -> int:
    """Run one command for a ``wintage --host`` on another computer."""
    if args.session:
        return hold(workspace)
    if args.agents:
        return serve_far_agent(workspace)

    def run(argv: list[str]) -> int:
        args = build_parser().parse_args(argv)
        return _run(args.handler, workspace, args)

    return serve(run)


def main(argv: list[str] | None = None) -> int:
    """Entry point of the ``wintage`` command."""
    words = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(words)
    away = goes_away(args)
    handler: Handler = partial(cmd_there, argv=words) if away else args.handler
    return _run(handler, Workspace(args.root or default_root()), args)


def _run(handler: Handler, workspace: Workspace, args: argparse.Namespace) -> int:
    """Do what a command says; every failure gets a line and its exit code."""
    try:
        return handler(workspace, args)
    except WaitTimeoutError as error:
        print(f"wintage: timeout: {error}", file=sys.stderr)
        return EXIT_TIMEOUT
    except FailureSeenError as error:
        print(f"wintage: {error}", file=sys.stderr)
        return EXIT_FAILED
    except MachineStateError as error:
        print(f"wintage: {error}", file=sys.stderr)
        return EXIT_MACHINE
    except UsageError as error:
        print(f"wintage: {error}", file=sys.stderr)
        return EXIT_USAGE
    except (DefinitionError, LaunchError, QmpError, OSError, ValueError) as error:
        print(f"wintage: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
