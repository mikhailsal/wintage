"""The ``wintage`` command: start machines and look at and type into them.

wintage machines
wintage up win98se --boot-once d     # first boot from the CD, later boots from the disk
wintage text win98se                 # the text screen, read from video memory
wintage shot win98se screen.png
wintage key win98se ret              # or ctrl-alt-delete, alt-f4, ...
wintage type win98se "fdisk"
wintage wait win98se "Setup" --timeout 120
wintage save win98se installed       # whole machine state, inside its disk
wintage load win98se installed
wintage down win98se
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from wintage.machine import DefinitionError, machine_names
from wintage.qemu import LaunchError, running_pid, start, stop
from wintage.qmp import QmpError
from wintage.vm import Vm, WaitTimeoutError, connect
from wintage.workspace import Workspace, default_root

Handler = Callable[[Workspace, argparse.Namespace], int]


def _with_vm(workspace: Workspace, name: str, action: Callable[[Vm], int]) -> int:
    machine = workspace.machine(name)
    paths = workspace.paths(machine)
    if running_pid(paths) is None:
        print(f"{name} is not running (wintage up {name})", file=sys.stderr)
        return 1
    with connect(machine, paths) as vm:
        return action(vm)


def cmd_machines(workspace: Workspace, _args: argparse.Namespace) -> int:
    """List the machine definitions and whether each runs."""
    for name in machine_names(workspace.machines_dir):
        machine = workspace.machine(name)
        state = "running" if running_pid(workspace.paths(machine)) else "stopped"
        print(f"{name:16} {state:8} {machine.description}")
    return 0


def cmd_up(workspace: Workspace, args: argparse.Namespace) -> int:
    """Start a machine."""
    machine = workspace.machine(args.machine)
    cdrom = Path(args.cdrom) if args.cdrom else workspace.cdrom(machine)
    pid = start(machine, workspace.paths(machine), cdrom=cdrom, boot_once=args.boot_once)
    vnc = machine.vnc_display
    where = f", VNC on 127.0.0.1:{5900 + vnc}" if vnc is not None else ""
    print(f"{machine.name} runs (pid {pid}{where})")
    return 0


def cmd_down(workspace: Workspace, args: argparse.Namespace) -> int:
    """Power a machine off."""
    machine = workspace.machine(args.machine)
    print("stopped" if stop(workspace.paths(machine)) else "was not running")
    return 0


def _print_status(vm: Vm) -> int:
    print(vm.status())
    return 0


def cmd_status(workspace: Workspace, args: argparse.Namespace) -> int:
    """Print the run state (running, paused, ...)."""
    return _with_vm(workspace, args.machine, _print_status)


def _print_text(vm: Vm) -> int:
    screen = vm.text_screen()
    if screen is None:
        print("(graphics mode: use `wintage shot`)")
        return 0
    print(screen.text())
    return 0


def cmd_text(workspace: Workspace, args: argparse.Namespace) -> int:
    """Print the text screen."""
    return _with_vm(workspace, args.machine, _print_text)


def cmd_shot(workspace: Workspace, args: argparse.Namespace) -> int:
    """Save a screenshot as PNG."""

    def shoot(vm: Vm) -> int:
        width, height = vm.screenshot(Path(args.out))
        print(f"{args.out}: {width}x{height}")
        return 0

    return _with_vm(workspace, args.machine, shoot)


def cmd_key(workspace: Workspace, args: argparse.Namespace) -> int:
    """Press key combinations, one after another."""

    def press(vm: Vm) -> int:
        for combo in args.combos:
            vm.press(combo)
        return 0

    return _with_vm(workspace, args.machine, press)


def cmd_type(workspace: Workspace, args: argparse.Namespace) -> int:
    """Type text (US layout)."""

    def type_text(vm: Vm) -> int:
        vm.type_text(args.text)
        return 0

    return _with_vm(workspace, args.machine, type_text)


def cmd_wait(workspace: Workspace, args: argparse.Namespace) -> int:
    """Wait until the text screen matches a regular expression, then print it."""

    def wait(vm: Vm) -> int:
        print(vm.wait_for_text(args.pattern, timeout=args.timeout).text())
        return 0

    return _with_vm(workspace, args.machine, wait)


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
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("machines", help="list machines").set_defaults(handler=cmd_machines)
    simple: list[tuple[str, Handler, str]] = [
        ("down", cmd_down, "power off"),
        ("status", cmd_status, "run state"),
        ("text", cmd_text, "print the text screen"),
    ]
    for name, handler, text in simple:
        command = sub.add_parser(name, help=text)
        command.add_argument("machine")
        command.set_defaults(handler=handler)
    up = sub.add_parser("up", help="start a machine")
    up.add_argument("machine")
    up.add_argument("--cdrom", help="ISO to insert instead of the definition's media")
    up.add_argument("--boot-once", help="boot this drive letter once (d = CD)")
    up.set_defaults(handler=cmd_up)
    shot = sub.add_parser("shot", help="save a PNG screenshot")
    shot.add_argument("machine")
    shot.add_argument("out")
    shot.set_defaults(handler=cmd_shot)
    key = sub.add_parser("key", help="press key combinations (ret, ctrl-alt-delete, ...)")
    key.add_argument("machine")
    key.add_argument("combos", nargs="+")
    key.set_defaults(handler=cmd_key)
    _add_text_commands(sub)
    return parser


def _add_text_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    typing = sub.add_parser("type", help="type text (US layout)")
    typing.add_argument("machine")
    typing.add_argument("text")
    typing.set_defaults(handler=cmd_type)
    wait = sub.add_parser("wait", help="wait for a regular expression on the text screen")
    wait.add_argument("machine")
    wait.add_argument("pattern")
    wait.add_argument("--timeout", type=float, default=60.0)
    wait.set_defaults(handler=cmd_wait)
    for name, handler, text in (("save", cmd_save, "save state"), ("load", cmd_load, "load")):
        parser = sub.add_parser(name, help=text)
        parser.add_argument("machine")
        parser.add_argument("tag")
        parser.set_defaults(handler=handler)


def main(argv: list[str] | None = None) -> int:
    """Entry point of the ``wintage`` command."""
    args = build_parser().parse_args(argv)
    workspace = Workspace(args.root or default_root())
    handler: Handler = args.handler
    try:
        return handler(workspace, args)
    except (DefinitionError, LaunchError, QmpError, WaitTimeoutError, OSError) as error:
        print(f"wintage: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
