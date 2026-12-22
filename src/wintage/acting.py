"""One step with a machine: type, press, wait, and see what became of the screen.

The outcome is data, also when the wait timed out or the machine died: whoever drives the
machine needs the screen most of all then.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.image import Region, diff_box
from wintage.keys import keys_for_char, parse_combo
from wintage.qmp import QmpError
from wintage.waiting import MachineStateError, WaitSpec, WaitTimeoutError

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
    has done anything. With input and no wait, the wait is for the reaction and for rest.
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


@dataclass(frozen=True)
class Outcome:
    """How a step ended."""

    ok: bool  # what the step waited for has come; without a wait of its own, always
    message: str
    frame: RgbImage | None  # the last screen; None when QEMU is gone
    changed: Region | None = None  # what differs from the screen before the step


def perform(vm: Vm, step: Step, sleep: Sleep = time.sleep) -> Outcome:
    """Do a step. ``sleep`` is called between keys and while waiting; it may raise to end it."""
    before = vm.frame()
    if step.text:
        vm.type_text(step.text)
    for combo in step.keys:
        sleep(0)
        vm.press(combo)
    frame, ok = None, True
    acted = bool(step.text or step.keys)
    try:
        if acted and _only_stable(step.wait) and not _reacts(vm, before, step.wait, sleep):
            message = f"NOTHING CHANGED on the screen in {REACT_S:g} s after the input"
        elif step.wait is not None:
            result = vm.wait(step.wait, before if step.wait.change else None, sleep)
            place = f" at {result.found_at[0]},{result.found_at[1]}" if result.found_at else ""
            message = f"{step.wait.describe()}: seen{place} after {result.elapsed:.1f} s"
            frame = result.frame
        else:
            message = _settle(vm, sleep) if acted else "looked"
    except WaitTimeoutError as error:
        message, frame, ok = f"TIMEOUT: {error.reason}", error.frame, False
    except MachineStateError as error:
        return _dead(vm, before, str(error))
    frame = frame or vm.frame()
    return Outcome(ok, message, frame, diff_box(before, frame))


def _only_stable(spec: WaitSpec | None) -> bool:
    """Tell whether nothing but stillness is waited for, asked for or not."""
    return spec is None or (spec.text is None and spec.image is None and not spec.change)


def _reacts(vm: Vm, before: RgbImage, spec: WaitSpec | None, sleep: Sleep) -> bool:
    """Wait for a first change after an input; False if there is none."""
    region = spec.region if spec else None
    try:
        vm.wait(WaitSpec(change=True, region=region, timeout=REACT_S), before, sleep)
    except WaitTimeoutError:
        return False
    return True


def _settle(vm: Vm, sleep: Sleep) -> str:
    """Wait for the screen to come to rest; tell how it went."""
    try:
        vm.wait(WaitSpec(stable=SETTLE_S, timeout=SETTLE_LIMIT_S), None, sleep)
    except WaitTimeoutError:
        return f"the screen changed and has not come to rest in {SETTLE_LIMIT_S:g} s"
    return "the screen changed and came to rest"


def _dead(vm: Vm, before: RgbImage, reason: str) -> Outcome:
    message = f"MACHINE STOPPED OR HUNG: {reason}"
    try:
        frame = vm.frame()
    except (QmpError, OSError):
        return Outcome(ok=False, message=message, frame=None)
    return Outcome(ok=False, message=message, frame=frame, changed=diff_box(before, frame))
