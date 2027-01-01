"""What people and agents name: ``name`` is a base machine, ``name@run`` a throwaway run of it.

The command line and the MCP server start, stop and freeze machines through here, so both keep
the same rules and say the same words.
"""

from __future__ import annotations

import shutil
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.again import check_can_start, start_again
from wintage.cddrive import TAKEN_OUT
from wintage.draft import draft
from wintage.fontfiles import COPY_PREFIX
from wintage.journal import recording
from wintage.machine import machine_names
from wintage.pruning import is_left
from wintage.qemu import (
    VNC_BASE_PORT,
    VNC_DISPLAYS,
    LaunchError,
    machine_paths,
    running_pid,
    start,
    stop,
)
from wintage.qmp import QmpError
from wintage.recipe import load_recipe, recipe_names
from wintage.tables import DefinitionError
from wintage.throwaway import (
    RunOptions,
    discard,
    discard_left,
    no_starts,
    ready_names,
    run_names,
    run_paths,
    save_locked,
    start_run,
    subfolders,
)
from wintage.vm import connect

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from wintage.machine import Machine
    from wintage.qemu import MachinePaths
    from wintage.vm import Vm
    from wintage.workspace import Workspace


STOPPED = "stopped"


class UsageError(ValueError):
    """The request contradicts itself or is malformed (exit code 2 of the command line)."""


@dataclass(frozen=True)
class StartOptions:
    """How to start a machine; ``ready`` and ``vnc`` are for throwaway runs."""

    ready: str | None = None
    vnc: int | None = None
    cdrom: Path | None = None  # instead of the definition's CD
    boot_once: str | None = None


def resolve(workspace: Workspace, target: str) -> tuple[Machine, MachinePaths, str | None]:
    """Split ``name`` or ``name@run``: the machine, its state folder and the run, if any."""
    name, at, run = target.partition("@")
    machine = workspace.machine(name)
    base = workspace.paths(machine)
    return (machine, run_paths(base, run), run) if at else (machine, base, None)


@contextmanager
def running(workspace: Workspace, target: str) -> Iterator[Vm]:
    """Connect to a machine that runs; a LaunchError says how to start one that does not."""
    machine, paths, run = resolve(workspace, target)
    if running_pid(paths) is None:
        if run is not None and paths.folder.is_dir():
            stopped = f"{target} is not running: its machine has stopped"
            try:
                check_can_start(machine, target, paths)
            except LaunchError as error:
                raise LaunchError(f"{stopped}. {error}") from error
            raise LaunchError(
                f"{stopped}. `wintage up {target}` boots it again from its own disk, "
                f"`wintage down {target}` deletes it"
            )
        raise LaunchError(f"{target} is not running (wintage up {target})")
    with connect(machine, paths) as vm:
        vm.recipes = workspace.recipes_dir
        yield vm


def overview(workspace: Workspace) -> str:
    """List the machines: whether each runs, its runs (a dead one takes space), points, recipes."""
    lines = []
    for name in machine_names(workspace.machines_dir):
        machine = workspace.machine(name)
        base = workspace.paths(machine)
        lines.append(f"{name:16} {_state(base):8} {machine.description}")
        for run in run_names(base):
            paths = run_paths(base, run)
            state, on = _state(paths), ""
            if state == STOPPED:
                with suppress(LaunchError):
                    check_can_start(machine, f"{name}@{run}", paths)
                    on = f"`wintage up {name}@{run}` boots it again, "
            hint = f"(throwaway; {on}`wintage down {name}@{run}` deletes it)"
            lines.append(f"  {name}@{run}  {state} {hint}")
        if tags := ready_names(base):
            lines.append(f"  ready points: {', '.join(tags)}")
        folder = workspace.recipes_dir / name
        lines += [f"  recipe {_about(folder / f'{own}.toml')}" for own in recipe_names(folder)]
    return "\n".join(lines)


def _about(file: Path) -> str:
    """Describe a recipe; a broken one must not hide the rest of the list."""
    try:
        recipe = load_recipe(file)
    except (DefinitionError, OSError) as error:
        return f"{file.stem}: BROKEN: {error}"
    return f"{recipe.signature()}: {recipe.about}"


def _state(paths: MachinePaths) -> str:
    return "running" if running_pid(paths) else STOPPED


def bring_up(workspace: Workspace, target: str, options: StartOptions) -> str:
    """Start a machine or a throwaway run, a stopped one again; return what to tell the user."""
    machine, paths, run = resolve(workspace, target)
    if run is None and (options.ready is not None or options.vnc is not None):
        raise UsageError(f"--ready and --vnc are for throwaway runs: {machine.name}@some-name")
    if options.vnc is not None and options.vnc not in VNC_DISPLAYS:
        raise UsageError(f"a VNC display must be 1 to {VNC_DISPLAYS[-1]}, not {options.vnc}")
    exists = run is not None and paths.folder.is_dir()
    cdrom = options.cdrom
    if cdrom is None and options.ready is None and not exists:  # else it has its own
        cdrom = workspace.cdrom(machine)
    if run is None:
        pid = start(machine, paths, cdrom=cdrom, boot_once=options.boot_once)
        return f"{target} runs (pid {pid}{_vnc(machine.vnc_display)})"
    try:
        run_options = RunOptions(options.ready, cdrom, options.boot_once, options.vnc)
    except ValueError as error:
        raise UsageError(str(error)) from error
    if exists:
        drive = start_again(machine, workspace.paths(machine), run, run_options)
        if (again := running_pid(paths)) is None:  # a `down` waited for the end of the start
            raise LaunchError(f"{target} was started again, and has been stopped or deleted since")
        return (
            f"{target} runs again (pid {again}{_vnc(options.vnc)}): it boots from its own disk, "
            f"as it was left; in the CD drive: {drive}; `wintage down` deletes it"
        )
    started = running_pid(start_run(machine, workspace.paths(machine), run, run_options))
    return f"{target} runs (pid {started}{_vnc(options.vnc)}); `wintage down` deletes it"


def _vnc(display: int | None) -> str:
    return "" if display is None else f", VNC on 127.0.0.1:{VNC_BASE_PORT + display}"


def take_down(workspace: Workspace, target: str) -> str:
    """Power a machine off; a throwaway run is deleted as well. Return what happened."""
    machine, paths, run = resolve(workspace, target)
    if run is not None:
        deleted = discard(workspace.paths(machine), run)
        return "stopped and deleted" if deleted else "no such run"
    return "stopped" if stop(paths) else "was not running"


def prune(workspace: Workspace) -> tuple[str, bool]:
    """Delete what killed programs left; return what was done, and whether all of it worked.

    It goes by the state folders: a definition may be gone or broken by now.
    """
    done: list[str] = []
    failed: list[str] = []
    for name in subfolders(workspace.var_dir):
        try:
            _prune_machine(name, machine_paths(workspace.var_dir, name), done, failed)
        except (OSError, LaunchError) as error:
            failed.append(f"{name}: NOT searched: {error}")
    return "\n".join(done + failed) or "nothing was left behind", not failed


def _prune_machine(name: str, base: MachinePaths, done: list[str], failed: list[str]) -> None:
    for run in run_names(base):
        try:
            if discard_left(base, run):
                done.append(f"{name}@{run}: stopped and deleted, its test session is gone")
        except (OSError, LaunchError, QmpError, ValueError) as error:
            failed.append(f"{name}@{run}: NOT deleted: {error}")
    for copy in sorted(base.scratch.glob(f"{COPY_PREFIX}*")):
        try:
            if is_left(copy):
                shutil.rmtree(copy)
                done.append(f"{copy}: deleted, a copy of the disk left by `wintage fonts`")
        except OSError as error:
            failed.append(f"{copy}: NOT deleted: {error}")


def freeze(workspace: Workspace, target: str, tag: str, *, replace: bool) -> str:
    """Turn a throwaway run into a ready point; the run ends. Return how to use the point."""
    machine, _paths, run = resolve(workspace, target)
    if run is None:
        raise UsageError(f"a ready point is made from a throwaway run: {machine.name}@some-name")
    base = workspace.paths(machine)
    with no_starts(base), running(workspace, target) as vm:
        save_locked(vm, base, tag, replace=replace)
    return f"ready point {tag}: wintage up {machine.name}@some-name --ready {tag}"


def put_files(workspace: Workspace, target: str, files: Sequence[Path]) -> str:
    """Give the guest files on a CD, or with none, its own CD back; return what is in the drive."""
    with running(workspace, target) as vm, recording(vm, {"put": [str(f) for f in files]}) as done:
        if files:
            said = str(vm.put(*files))
        else:
            said = f"in the CD drive: {vm.put_back() or 'nothing'}{TAKEN_OUT}"
        done.ok, done.message = True, said
    return said


def draft_of(workspace: Workspace, target: str) -> str:
    """Make a recipe of what was done with a throwaway run; its QEMU may be gone already."""
    machine, paths, run = resolve(workspace, target)
    if run is None:
        raise UsageError(f"only a throwaway run has a journal: {machine.name}@some-name")
    if not paths.folder.is_dir():
        raise UsageError(f"there is no run {target}")
    return draft(target, machine, paths)
