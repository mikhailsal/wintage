"""One step with a machine: click, type, press, wait, and see what became of the screen.

The outcome is data, also when the wait timed out or the machine died: whoever drives the
machine needs the screen most of all then.
"""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from wintage.answers import told_rest
from wintage.cells import text_mode
from wintage.clicking import NO_BUTTON, Click, press, ready
from wintage.fontfiles import FontsMissingError
from wintage.hover import Hover
from wintage.image import Region, diff_box
from wintage.keys import parse_combo
from wintage.labels import Missed, look, tell, unless_came
from wintage.layouts import check_text
from wintage.matching import SlowPatternError
from wintage.pagelink import look_at_page
from wintage.pointer import NOT_CLICKED, NotClickedError
from wintage.qmp import QmpError
from wintage.turns import BrokenOffError, Turn, awake, stands_still, take
from wintage.typist import (
    NOT_TYPED,
    NOTHING_DONE,
    HalfTypedError,
    NotTypedError,
    check_machine,
    choose_layout,
)
from wintage.waiting import (
    FailureSeenError,
    MachineStateError,
    UnwatchedError,
    WaitSpec,
    WaitTimeoutError,
    telling_loss,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.clicking import Aimed
    from wintage.pagelink import PageView
    from wintage.png import RgbImage
    from wintage.pointer import Place
    from wintage.textscreen import TextScreen
    from wintage.vm import Vm
    from wintage.waiting import AnyScreen, WaitResult

    Sleep = Callable[[float], None]

REACT_S = 5.0  # a menu of Windows 98 on a busy host opens 1-5 s after its key
SETTLE_S = 1.0  # the Start button goes down 0.5-1 s before its menu is there
SETTLE_LIMIT_S = 5.0
MOST_NOTCHES = 100
LONGEST_HOLD_S = 60.0
CLICKED_S = 1.0  # Internet Explorer 5 loses the wheel for some 0.5 s after a click
SIGN_S = 2.0  # the sign of the layout on the taskbar changes at once; it counts after a second


@dataclass(frozen=True)
class Step:
    """What to do: click, turn the wheel, type the text, press the keys, then wait.

    After input the screen must react first: stillness alone would be over before a slow machine
    has done anything. With input and no wait, the wait is for the reaction and for rest. The
    timeout of a wait for stillness holds for the reaction and the stillness together.
    """

    text: str = ""
    keys: tuple[str, ...] = ()
    wait: WaitSpec | None = None
    click: Click | None = None
    wheel: int = 0  # notches: down above 0, up below
    hold_seconds: float = 0.0  # how long each of the keys stays down; 0: only a press
    turn: Turn | None = None  # instead of all that: a turn of a machine that then stands still
    missed: Missed | None = None  # once it is done: what the click may have hit but a button
    doubt: str = ""  # once it is done: what else than its click may have changed the screen
    place: Place | None = None  # once it is done: where its click went, if nothing came after that

    @property
    def acts(self) -> bool:
        """Tell whether there is any input, or it only waits and looks."""
        return bool(self.click or self.wheel or self.text or self.keys)

    @property
    def takes_time(self) -> bool:
        """Tell whether the guest must run for it; a mere look does not need that."""
        return self.acts or self.wait is not None

    def __post_init__(self) -> None:
        """Refuse a key nobody has before the first one is pressed."""
        check_text(self.text)
        if not isinstance(self.wheel, int) or abs(self.wheel) > MOST_NOTCHES:
            raise ValueError(f"the wheel turns by whole notches, {MOST_NOTCHES} at most")
        if not 0 <= self.hold_seconds <= LONGEST_HOLD_S:  # so nan is refused too
            raise ValueError(f"a key is held for 0 to {LONGEST_HOLD_S:g} seconds")
        if self.hold_seconds and not self.keys:
            raise ValueError("hold which keys? Seconds to hold go with `keys`")
        if self.turn is not None and self.takes_time:
            raise ValueError("a turn is a step of its own: no other input and no wait beside it")
        for combo in self.keys:
            parse_combo(combo)

    def describe(self) -> str:
        """Return the input in words, for messages."""
        if self.turn is not None:
            return self.turn.describe()
        clicked = [self.click.describe()] if self.click else []
        typed = [f"type {self.text!r}"] if self.text else []
        rolled = [f"wheel {self.wheel:+}"] if self.wheel else []
        held = f" for {self.hold_seconds:g} s" if self.hold_seconds else ""
        pressed = [f"{combo}{held}" for combo in self.keys]
        return ", ".join([*clicked, *rolled, *typed, *pressed]) or "look"


@dataclass(frozen=True)
class Outcome:
    """How a step ended."""

    ok: bool  # what the step waited for has come; without a wait of its own, always
    message: str
    frame: RgbImage | None  # the last screen; None when QEMU is gone
    changed: Region | None = None  # what differs from the screen before the step
    screen: AnyScreen | None = None  # the text of the frame, if it was read and may be gone now
    frames: tuple[RgbImage, ...] = ()  # of a turn: all its pictures, the last one is `frame`


def perform(vm: Vm, step: Step, sleep: Sleep = time.sleep) -> Outcome:
    """Do a step. ``sleep`` is called during input and waiting; it may raise to end it.

    A machine that stands still between turns runs for as long as the step takes.
    """
    if step.turn is not None:
        return _take_turn(vm, step.turn, sleep)
    try:
        with telling_loss():
            before = vm.frame()
            still = step.takes_time and stands_still(vm)
    except MachineStateError as error:
        undone = NOTHING_DONE if step.acts else ""
        return Outcome(ok=False, message=f"MACHINE STOPPED OR HUNG: {error}{undone}", frame=None)
    with awake(vm, still=still):
        outcome, missed = _perform(vm, step, before, sleep)
    if still and outcome.frame is not None:
        with contextlib.suppress(QmpError, OSError):  # the picture of where it stands now
            outcome = replace(outcome, frame=vm.frame())
        outcome = replace(outcome, message=f"{outcome.message}; the machine stands still again")
    if told := tell(vm, missed, outcome.frame):  # a game does not run on for that
        outcome = replace(outcome, message=f"{outcome.message}; {told}")
    return outcome


def _take_turn(vm: Vm, turn: Turn, sleep: Sleep) -> Outcome:
    try:
        with telling_loss():
            before = vm.frame()
            try:
                taken = take(vm, turn, sleep)
            except BrokenOffError as error:
                message = f"TURN BROKEN OFF {error}; the machine stands still, nothing is pressed"
                frame = vm.frame()
                changed = diff_box(before, frame)
                return Outcome(
                    ok=False, message=message, frame=frame, changed=changed, frames=(frame,)
                )
    except MachineStateError as error:
        return Outcome(ok=False, message=f"MACHINE STOPPED OR HUNG: {error}", frame=None)
    frames = taken.pictures
    changed = diff_box(before, frames[-1])
    seen = "" if changed or not turn.moves else "; nothing changed on the screen"
    now = "runs on" if turn.go_on else "stands still until the next turn"
    message = f"{taken.told}{seen}; the machine {now}"
    return Outcome(ok=True, message=message, frame=frames[-1], changed=changed, frames=frames)


def _perform(vm: Vm, step: Step, before: RgbImage, sleep: Sleep) -> tuple[Outcome, Missed | None]:
    """Do it; return how it ended, and the click if it may have hit but a label."""
    screen, came = None, False
    try:
        with telling_loss():
            step, start = give_input(vm, step, before, sleep)
            before = start or before
        ok, message, frame = _wait(vm, step, before, sleep)
        came = ok
    except WaitTimeoutError as error:
        ok, message, frame = False, f"TIMEOUT: {error.reason}", error.frame
        came = error.came
    except FailureSeenError as error:
        ok, message, frame = False, f"FAILURE SEEN: {error.reason}", error.frame
        screen, came = error.screen, error.came
    except UnwatchedError as error:
        ok, message, frame = False, f"SCREEN NOT READ: {error}", error.frame
        came = error.came
    except NotClickedError as error:
        ok, message, frame = False, f"{NOT_CLICKED}: {error}", None
    except NotTypedError as error:
        ok, message, frame = False, f"{NOT_TYPED}: {error}", None
    except SlowPatternError as error:
        ok, message, frame = False, f"BAD PATTERN: {error}", None
    except MachineStateError as error:
        return _dead(vm, before, f"MACHINE STOPPED OR HUNG: {error}"), None
    try:
        with telling_loss():
            frame = frame or vm.frame()
    except MachineStateError as error:  # it may be meant: the last words of a shutdown were seen
        return Outcome(ok, f"{message}; then MACHINE STOPPED OR HUNG: {error}", None), None
    outcome = Outcome(ok, message, frame, diff_box(before, frame), screen)
    return outcome, unless_came(step.missed, step.wait if came else None)


def give_input(
    vm: Vm, step: Step, before: RgbImage | None, sleep: Sleep = time.sleep
) -> tuple[Step, RgbImage | None]:
    """Click, type and press.

    Return the step with the failures its wait must know as old ones, and the screen a change
    counts from. The pointer shows on the screen: its way to a click is no change, nor is what
    lights up under it. Nor is the sign of the keyboard layout on the taskbar. A NotTypedError
    tells if there was no input at all.
    """
    done: list[str] = []
    try:
        return _give(vm, step, before, sleep, done)
    except NotTypedError as error:
        if done or isinstance(error, HalfTypedError):
            raise
        raise NotTypedError(f"{error}{NOTHING_DONE}") from error


def _give(
    vm: Vm, step: Step, before: RgbImage | None, sleep: Sleep, done: list[str]
) -> tuple[Step, RgbImage | None]:
    check_machine(vm, step.text, step.keys)
    page: PageView | None = None
    dos: TextScreen | None = None
    if step.click:
        hover = _hover(vm, step, before, sleep)
        start = before or vm.frame()
        with ready(vm, step.click, start, sleep, hover) as aimed:
            before = aimed.frame
            if step.wait and step.wait.fail_text is not None:
                # These tell only how it is now: before the click.
                page = aimed.page or look_at_page(vm, before)
                dos = text_mode(vm, before)
            doubt = hover.doubt() if hover else ""
            press(vm, step.click, aimed, sleep)
        missed = look(vm, step.click, aimed, start)
        done.append("click")
        told = replace(step.wait, doubt=doubt) if step.wait else None
        step = replace(step, wait=told, doubt=doubt, missed=missed, place=_clicked(step, aimed))
    if step.wait and before and step.acts:  # not before the click: reading takes a while
        step = replace(step, wait=_knowing_old_failure(vm, step.wait, before, page, dos))
    if before and not step.click and (_only_stable(step.wait) or (step.wait and step.wait.change)):
        before = _with_layout(vm, step, before, sleep)
    if step.wheel:
        sleep(CLICKED_S if step.click else 0)
        done.append("wheel")  # already when it begins: some notches may have gone
        vm.roll(step.wheel, sleep)
    if step.text:
        vm.type_text(step.text, sleep)
        done.append("text")
    for combo in step.keys:
        vm.press(combo, sleep, step.hold_seconds)
        done.append(combo)
    return step, before


def _hover(vm: Vm, step: Step, before: RgbImage | None, sleep: Sleep) -> Hover | None:
    """Wait for what lights up under the pointer only if it could pass for what the click did.

    Of a mere move it is the result.
    """
    if before is None or step.click is None or step.click.button == NO_BUTTON:
        return None
    if step.wait is not None and step.wait.has_condition and not step.wait.change:
        return None
    return Hover(vm, sleep, step.wait.region if step.wait else None)


def _clicked(step: Step, aimed: Aimed) -> Place | None:
    """Return where the click went, if that is the last of the input and no drag or mere move."""
    after = step.wheel or step.text or step.keys
    if step.click is None or step.click.button == NO_BUTTON or aimed.drop or after:
        return None
    return aimed.targets[0].place if aimed.targets else None


def _with_layout(vm: Vm, step: Step, before: RgbImage, sleep: Sleep) -> RgbImage:
    """Choose the layout that the input begins with; return the screen with the sign of it."""
    if not choose_layout(vm, step.text, step.keys, sleep):
        return before
    _reaction(vm, before, WaitSpec(change=True, timeout=SIGN_S), sleep)
    return vm.frame()


def _knowing_old_failure(
    vm: Vm, spec: WaitSpec, before: RgbImage, page: PageView | None, dos: TextScreen | None
) -> WaitSpec:
    """Look which texts that mean failure were there before an input, from an earlier one."""
    if spec.fail_text is None:
        return spec
    try:
        old = frozenset((dos or vm.read_screen(before, page)).matching(spec.fail_text))
    except FontsMissingError:
        return spec
    return replace(spec, old_failures=old)


def _wait(vm: Vm, step: Step, before: RgbImage, sleep: Sleep) -> tuple[bool, str, RgbImage | None]:
    """Wait as the step says: whether it has come, how it went, and the last frame if taken."""
    spec = step.wait
    doubted = ""
    if step.acts and _only_stable(spec):
        doubted = f" ({step.doubt})" if step.doubt else ""
        change = (
            WaitSpec(change=True, timeout=REACT_S)
            if spec is None
            else replace(spec, change=True, stable=0.0)  # its fail_text counts from the start
        )
        reaction = _reaction(vm, before, change, sleep)
        if reaction is None:
            message = f"NOTHING CHANGED on the screen in {change.timeout:g} s after the input"
            return spec is None, message, None
        if spec is None:
            rest, frame = _settle(vm, sleep)
            return True, rest + told_rest(step, before, frame) + doubted, frame
        left = max(0.0, spec.timeout - reaction.elapsed)
        spec = replace(spec, timeout=left, old_failures=reaction.old_failures)
    if spec is None:
        return True, "looked", None
    # Without an input the wait takes its own reference, once QEMU has finished what it does.
    result = vm.wait(spec, before if spec.change and step.acts else None, sleep)
    place = f" at {result.found_at[0]},{result.found_at[1]}" if result.found_at else ""
    sure = spec.how_sure(result) + doubted
    return True, f"{spec.describe()}: seen{place} after {result.elapsed:.1f} s{sure}", result.frame


def come_to_rest(
    vm: Vm, step: Step, before: RgbImage, sleep: Sleep = time.sleep
) -> tuple[str, RgbImage | None]:
    """Wait for what an input does, and for rest; tell how it went, with the picture it is about."""
    return _wait(vm, replace(step, wait=None), before, sleep)[1:]


def _only_stable(spec: WaitSpec | None) -> bool:
    """Tell whether nothing but stillness is waited for, asked for or not."""
    return spec is None or not spec.has_condition


def _reaction(vm: Vm, before: RgbImage, change: WaitSpec, sleep: Sleep) -> WaitResult | None:
    """Wait for a first change after an input; None if there is none."""
    try:
        return vm.wait(change, before, sleep)
    except UnwatchedError as error:  # a logo on the way, perhaps: the next wait will tell
        return error.result
    except WaitTimeoutError:
        return None


def _settle(vm: Vm, sleep: Sleep) -> tuple[str, RgbImage | None]:
    """Wait for the screen to come to rest; tell how it went, with the last look at it."""
    try:
        rested = vm.wait(WaitSpec(stable=SETTLE_S, timeout=SETTLE_LIMIT_S), None, sleep)
    except WaitTimeoutError as error:
        rest = f"the screen changed and has not come to rest in {SETTLE_LIMIT_S:g} s"
        return f"{rest}{error.moved}", error.frame
    return "the screen changed and came to rest", rested.frame


def _dead(vm: Vm, before: RgbImage, message: str) -> Outcome:
    try:
        frame = vm.frame()
    except (QmpError, OSError):
        return Outcome(ok=False, message=message, frame=None)
    return Outcome(ok=False, message=message, frame=frame, changed=diff_box(before, frame))
