"""Throwaway runs from the command line: ``name@run`` targets, ``up --ready``, ``ready``."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.cli_wait import UsageError
from wintage.qemu import running_pid
from wintage.throwaway import (
    RunOptions,
    ready_names,
    run_names,
    run_paths,
    save_ready,
    start_run,
)
from wintage.vm import connect

if TYPE_CHECKING:
    import argparse

    from wintage.machine import Machine
    from wintage.qemu import MachinePaths
    from wintage.workspace import Workspace


def resolve(workspace: Workspace, target: str) -> tuple[Machine, MachinePaths, str | None]:
    """Split ``name`` or ``name@run``: the machine, its state folder and the run, if any."""
    name, at, run = target.partition("@")
    machine = workspace.machine(name)
    base = workspace.paths(machine)
    return (machine, run_paths(base, run), run) if at else (machine, base, None)


def print_runs(name: str, base: MachinePaths) -> None:
    """List a machine's runs (a dead one still takes disk space) and ready points."""
    for run in run_names(base):
        state = "running" if running_pid(run_paths(base, run)) else "stopped"
        print(f"  {name}@{run}  {state} (throwaway; `wintage down {name}@{run}` deletes it)")
    if tags := ready_names(base):
        print(f"  ready points: {', '.join(tags)}")


def up_run(workspace: Workspace, machine: Machine, run: str, args: argparse.Namespace) -> int:
    """Start a throwaway run."""
    cdrom = Path(args.cdrom) if args.cdrom else None
    if cdrom is None and args.ready is None:
        cdrom = workspace.cdrom(machine)
    try:
        options = RunOptions(args.ready, cdrom, args.boot_once, args.vnc)
    except ValueError as error:
        raise UsageError(str(error)) from error
    pid = running_pid(start_run(machine, workspace.paths(machine), run, options))
    where = f", VNC on 127.0.0.1:{5900 + args.vnc}" if args.vnc is not None else ""
    print(f"{machine.name}@{run} runs (pid {pid}{where}); `wintage down` deletes it")
    return 0


def cmd_ready(workspace: Workspace, args: argparse.Namespace) -> int:
    """Freeze a throwaway run into a ready point; the run ends."""
    machine, paths, run = resolve(workspace, args.machine)
    if run is None:
        raise UsageError(f"a ready point is made from a throwaway run: {machine.name}@some-name")
    if running_pid(paths) is None:
        print(f"{args.machine} is not running (wintage up {args.machine})", file=sys.stderr)
        return 1
    with connect(machine, paths) as vm:
        save_ready(vm, workspace.paths(machine), args.tag, replace=args.replace)
    print(f"ready point {args.tag}: wintage up {machine.name}@some-name --ready {args.tag}")
    return 0


def add_ready_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``ready`` subcommand."""
    ready = sub.add_parser("ready", help="freeze a throwaway run: others start from it")
    ready.add_argument("machine", metavar="name@run")
    ready.add_argument("tag")
    ready.add_argument("--replace", action="store_true", help="replace the point of this name")
    ready.set_defaults(handler=cmd_ready)
