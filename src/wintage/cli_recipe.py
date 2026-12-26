"""Recipes from the command line: ``play`` one, ``draft`` one from what was done by hand."""

from __future__ import annotations

import sys
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.carried import is_carrying
from wintage.cli_wait import EXIT_FAILED, save_failure, save_shot
from wintage.journal import recording
from wintage.playing import play, words_on_screen
from wintage.recipe import ParameterError, find_recipe
from wintage.targets import UsageError, draft_of, resolve, running

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence

    from wintage.vm import Vm
    from wintage.workspace import Workspace


def read_params(pairs: Sequence[str]) -> dict[str, str]:
    """Read ``name=value`` words."""
    values: dict[str, str] = {}
    for pair in pairs:
        name, sign, value = pair.partition("=")
        if not sign or not name:
            raise UsageError(f"give a parameter as name=value, not {pair!r}")
        if name in values:
            raise UsageError(f"parameter {name} is given twice")
        values[name] = value
    return values


def cmd_play(workspace: Workspace, args: argparse.Namespace) -> int:
    """Play a recipe, a line for each step; a failed step shows its screen."""
    values = read_params(args.params)
    machine, _paths, _run = resolve(workspace, args.machine)
    recipe = find_recipe(workspace.recipes_dir / machine.name, args.recipe)
    try:
        recipe.fill(values)  # before the machine is touched
    except ParameterError as error:
        raise UsageError(str(error)) from error
    with running(workspace, args.machine) as vm:
        with recording(vm, {"play": args.recipe, "params": values}) as result:
            played = play(vm, recipe, values, tell=partial(print, flush=True))
            result.take(played.outcome, played.end)
        if played.ok:
            save_shot(vm, args.shot, played.outcome.frame)
            return 0
        if played.outcome.frame is not None:  # else the machine is gone
            save_failure(vm, args.shot or _usual_place(vm, recipe.name), played.outcome.frame)
        print(f"screen:\n{words_on_screen(vm, played.outcome)}")
        return EXIT_FAILED


def _usual_place(vm: Vm, recipe: str) -> Path | None:
    if is_carrying():  # nobody would find it there
        print("wintage: no picture kept: --shot PNG brings one", file=sys.stderr)
        return None
    try:
        return vm.failure_picture(recipe)
    except OSError as error:  # the recipe's own failure counts, not this one
        print(f"wintage: no picture: {error}", file=sys.stderr)
        return None


def cmd_draft(workspace: Workspace, args: argparse.Namespace) -> int:
    """Print a recipe made of what was done with a run."""
    print(draft_of(workspace, args.machine), end="")
    return 0


def add_recipe_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``play`` and ``draft``."""
    playing = sub.add_parser("play", help="play a recipe: known steps, each with its wait")
    playing.add_argument("machine")
    playing.add_argument(
        "recipe", help="a .toml file, or the name of one in recipes/<machine>/ (see `machines`)"
    )
    playing.add_argument("params", nargs="*", metavar="name=value")
    playing.add_argument("--shot", type=Path, metavar="PNG", help="save the screen at the end")
    playing.set_defaults(handler=cmd_play)
    drafting = sub.add_parser("draft", help="write a recipe out of what was done with a run")
    drafting.add_argument("machine", metavar="name@run")
    drafting.set_defaults(handler=cmd_draft)
