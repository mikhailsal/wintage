"""Playing a recipe: its steps one after another, up to the first that does not go as written."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.acting import Outcome, perform
from wintage.fontfiles import FontsMissingError
from wintage.pagelink import remember_proxy
from wintage.qmp import QmpError
from wintage.typist import NotTypedError, check_machine
from wintage.waiting import MachineStateError, telling_loss

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from wintage.acting import Sleep, Step
    from wintage.recipe import Recipe
    from wintage.vm import Vm


class RecipeFailedError(RuntimeError):
    """A recipe stopped half-way; the machine stands as the failed step left it."""

    def __init__(self, message: str, outcome: Outcome) -> None:
        """Say which step failed and why; keep the step's outcome with the last screen."""
        super().__init__(message)
        self.outcome = outcome


@dataclass(frozen=True)
class Played:
    """How a recipe went."""

    ok: bool
    lines: tuple[str, ...]  # one for each step done, then how it ended
    outcome: Outcome  # of the last step

    @property
    def end(self) -> str:
        """The last line: that it was played, or where it failed."""
        return self.lines[-1]


def play(
    vm: Vm,
    recipe: Recipe,
    values: Mapping[str, str],
    sleep: Sleep = time.sleep,
    tell: Callable[[str], None] = lambda _line: None,
) -> Played:
    """Do the steps of a recipe. ``tell`` gets each line at once, ``sleep`` may raise to end it."""
    steps = recipe.fill(values)
    numbered = list(enumerate(steps, 1))
    refused = [(number, step) for number, step in numbered if not _possible(vm, step)]
    lines: list[str] = []

    def say(line: str) -> None:
        lines.append(line)
        tell(line)

    outcome = Outcome(ok=True, message="", frame=None)
    for number, step in refused[:1] or numbered:  # one that is refused fails before any other
        outcome = perform(vm, step, sleep)
        if not outcome.ok:
            where = f"step {number} of {len(steps)} ({step.describe()})"
            say(f"RECIPE FAILED: {recipe.name}, {where}: {outcome.message}")
            return Played(ok=False, lines=tuple(lines), outcome=outcome)
        say(f"{number}/{len(steps)} {step.describe()}: {outcome.message}")
    if recipe.page_port:
        remember_proxy(vm.paths, recipe.proxy_port(values))
    say(f"played {recipe.name}")
    return Played(ok=True, lines=tuple(lines), outcome=outcome)


def _possible(vm: Vm, step: Step) -> bool:
    try:
        check_machine(vm, step.text, step.keys)
    except NotTypedError:
        return False
    return True


def words_on_screen(vm: Vm, outcome: Outcome) -> str:
    """Return the text of a step's last screen, or why there is none."""
    if outcome.frame is None:
        return "(the machine is gone)"
    try:
        with telling_loss():
            screen = outcome.screen or vm.read_screen(outcome.frame)
            return screen.text() or "(no text on the screen)"
    except (FontsMissingError, MachineStateError, QmpError, OSError) as error:
        return f"(no text: {error})"
