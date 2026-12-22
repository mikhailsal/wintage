"""One step with a machine: type, press, wait, and see what became of the screen.

The outcome is data, also when the wait timed out or the machine died: whoever drives the
machine needs the screen most of all then.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from wintage.fontfiles import FontsMissingError
from wintage.image import Region, diff_box
from wintage.keys import keys_for_char, parse_combo
from wintage.matching import SlowPatternError
from wintage.qmp import QmpError
from wintage.waiting import (
    FailureSeenError,
    MachineStateError,
    WaitSpec,
    WaitTimeoutError,
    telling_loss,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.png import RgbImage
    from wintage.vm import Vm

    Sleep = Callable[[float], None]

REACT_S = 5.0  # a menu of Windows 98 on a busy host opens 1-5 s after its key
SETTLE_S = 1.0  # the Start button goes down 0.5-1 s before its menu is there
SETTLE_LIMIT_S = 5.0


@dataclass(frozen=True)
class Step:
    """What to do: type the text, then press the keys, then wait.

    After input the screen must react first: stillness alone would be over before a slow machine
    has done anything. With input and no wait, the wait is for the reaction and for rest. The
    timeout of a wait for stillness holds for the reaction and the stillness together.
    """

    text: str = ""
    keys: tuple[str, ...] = ()
    wait: WaitSpec | None = None

    def __post_init__(self) -> None:
        """Refuse a key nobody has before the first one is pressed."""
        for char in self.text:
            keys_for_char(char)
        for combo in self.keys:
            parse_combo(combo)

    def describe(self) -> str:
        """Return the input in words, for messages."""
        typed = [f"type {self.text!r}"] if self.text else []
        return ", ".join([*typed, *self.keys]) or "look"


@dataclass(frozen=True)
class Outcome:
    """How a step ended."""

    ok: bool  # what the step waited for has come; without a wait of its own, always
    message: str
    frame: RgbImage | None  # the last screen; None when QEMU is gone
    changed: Region | None = None  # what differs from the screen before the step


def perform(vm: Vm, step: Step, sleep: Sleep = time.sleep) -> Outcome:
    """Do a step. ``sleep`` is called while typing, pressing and waiting; it may raise to end it."""
    before = vm.frame()
    try:
        with telling_loss():
            if step.wait and (step.text or step.keys):
                step = replace(step, wait=knowing_old_failure(vm, step.wait, before))
            if step.text:
                vm.type_text(step.text, sleep)
            for combo in step.keys:
                vm.press(combo, sleep)
        ok, message, frame = _wait(vm, step, before, sleep)
    except WaitTimeoutError as error:
        ok, message, frame = False, f"TIMEOUT: {error.reason}", error.frame
    except FailureSeenError as error:
        ok, message, frame = False, f"FAILURE SEEN: {error.reason}", error.frame
    except SlowPatternError as error:
        ok, message, frame = False, f"BAD PATTERN: {error}", None
    except MachineStateError as error:
        return _dead(vm, before, f"MACHINE STOPPED OR HUNG: {error}")
    try:
        with telling_loss():
            frame = frame or vm.frame()
    except MachineStateError as error:  # it may be meant: the last words of a shutdown were seen
        return Outcome(ok, f"{message}; then MACHINE STOPPED OR HUNG: {error}", None)
    return Outcome(ok, message, frame, diff_box(before, frame))


def knowing_old_failure(vm: Vm, spec: WaitSpec, before: RgbImage) -> WaitSpec:
    """Look, before an input, whether the text that means failure is there from an earlier one."""
    if spec.fail_text is None:
        return spec
    try:
        old = vm.read_screen(before).contains(spec.fail_text)
    except FontsMissingError:
        return spec
    return replace(spec, fail_is_old=old)


def _wait(vm: Vm, step: Step, before: RgbImage, sleep: Sleep) -> tuple[bool, str, RgbImage | None]:
    """Wait as the step says: whether it has come, how it went, and the last frame if taken."""
    spec = step.wait
    if (step.text or step.keys) and _only_stable(spec):
        limit = REACT_S if spec is None else spec.timeout
        reaction = _reaction(vm, before, spec.region if spec else None, limit, sleep)
        if reaction is None:
            message = f"NOTHING CHANGED on the screen in {limit:g} s after the input"
            return spec is None, message, None
        if spec is None:
            return True, _settle(vm, sleep), None
        spec = replace(spec, timeout=max(0.0, spec.timeout - reaction))
    if spec is None:
        return True, "looked", None
    result = vm.wait(spec, before if spec.change else None, sleep)
    place = f" at {result.found_at[0]},{result.found_at[1]}" if result.found_at else ""
    return True, f"{spec.describe()}: seen{place} after {result.elapsed:.1f} s", result.frame


def _only_stable(spec: WaitSpec | None) -> bool:
    """Tell whether nothing but stillness is waited for, asked for or not."""
    return spec is None or (spec.text is None and spec.image is None and not spec.change)


def _reaction(
    vm: Vm, before: RgbImage, region: Region | None, limit: float, sleep: Sleep
) -> float | None:
    """Wait for a first change after an input: the seconds it took, or None if there is none."""
    try:
        return vm.wait(WaitSpec(change=True, region=region, timeout=limit), before, sleep).elapsed
    except WaitTimeoutError:
        return None


def _settle(vm: Vm, sleep: Sleep) -> str:
    """Wait for the screen to come to rest; tell how it went."""
    try:
        vm.wait(WaitSpec(stable=SETTLE_S, timeout=SETTLE_LIMIT_S), None, sleep)
    except WaitTimeoutError:
        return f"the screen changed and has not come to rest in {SETTLE_LIMIT_S:g} s"
    return "the screen changed and came to rest"


def _dead(vm: Vm, before: RgbImage, message: str) -> Outcome:
    try:
        frame = vm.frame()
    except (QmpError, OSError):
        return Outcome(ok=False, message=message, frame=None)
    return Outcome(ok=False, message=message, frame=frame, changed=diff_box(before, frame))
