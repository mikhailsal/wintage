"""One step with a machine: input, wait, and what is told about the screen."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest

from wintage.acting import Outcome, Step, perform
from wintage.fontfiles import FontsMissingError
from wintage.image import Region
from wintage.matching import SlowPatternError
from wintage.png import RgbImage
from wintage.qmp import QmpClosedError
from wintage.textscreen import TextScreen, VideoState
from wintage.waiting import (
    FailureSeenError,
    MachineStateError,
    WaitResult,
    WaitSpec,
    WaitTimeoutError,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.vm import Vm

BLACK = RgbImage(4, 2, bytes(24))
SPOT = RgbImage(4, 2, bytes(21) + b"\xff" * 3)  # the last pixel is white


class FakeVm:
    """Records the input; each wait has its prepared end."""

    def __init__(self, *ends: WaitResult | Exception, after: RgbImage | Exception = SPOT) -> None:
        self.ends = list(ends)
        self.after = after
        self.did: list[str] = []
        self.waits: list[tuple[WaitSpec, RgbImage | None]] = []

    def frame(self) -> RgbImage:
        if not self.did and not self.waits:
            return BLACK
        if isinstance(self.after, Exception):
            raise self.after
        return self.after

    def type_text(self, text: str, _sleep: Callable[[float], None]) -> None:
        self.did.append(f"type {text}")

    def press(self, combo: str, sleep: Callable[[float], None]) -> None:
        sleep(0)
        self.did.append(combo)
        if combo == "pull-the-plug":
            raise QmpClosedError("gone")

    def wait(
        self, spec: WaitSpec, reference: RgbImage | None, _sleep: Callable[[float], None]
    ) -> WaitResult:
        self.waits.append((spec, reference))
        end = self.ends.pop(0)
        if isinstance(end, Exception):
            raise end
        return end


def act(vm: FakeVm, step: Step) -> Outcome:
    return perform(cast("Vm", vm), step, lambda _seconds: None)


SEEN = WaitResult(SPOT, None, None, 1.25)
LATE = WaitTimeoutError("not seen", "", SPOT)


def test_types_first_then_presses_then_waits() -> None:
    vm = FakeVm(SEEN)
    spec = WaitSpec(change=True)
    outcome = act(vm, Step("dir", ("ret", "alt-f4"), spec))
    assert vm.did == ["type dir", "ret", "alt-f4"]
    assert vm.waits == [(spec, BLACK)]  # a change against the screen before the input
    assert outcome.ok
    assert "after 1.2 s" in outcome.message
    assert outcome.changed == Region(3, 1, 1, 1)


@pytest.mark.parametrize(
    ("ends", "after", "words", "waits"),
    [
        ([SEEN, SEEN], SPOT, "came to rest", 2),
        ([LATE], BLACK, "NOTHING CHANGED", 1),
        ([SEEN, LATE], SPOT, "has not come to rest", 2),
    ],
)
def test_without_a_wait_the_screen_settles(
    ends: list[WaitResult | Exception], after: RgbImage, words: str, waits: int
) -> None:
    vm = FakeVm(*ends, after=after)
    outcome = act(vm, Step(keys=("ret",)))
    assert outcome.ok
    assert words in outcome.message
    assert len(vm.waits) == waits
    assert (outcome.changed is None) == (after is BLACK)


def test_stillness_after_an_input_begins_with_a_reaction() -> None:
    region = Region(0, 0, 4, 2)
    still = WaitSpec(stable=2, region=region)
    vm = FakeVm(SEEN, SEEN)
    assert (
        "2 s without a change in 0,0,4,2: seen" in act(vm, Step(keys=("ret",), wait=still)).message
    )
    assert [(spec.change, spec.region) for spec, _ in vm.waits] == [(True, region), (False, region)]
    # One timeout for both: the reaction took 1.25 s of it.
    assert [spec.timeout for spec, _ in vm.waits] == [60, 58.75]
    nothing = act(FakeVm(LATE), Step(keys=("ret",), wait=still))
    assert (nothing.ok, "NOTHING CHANGED" in nothing.message) == (False, True)
    looking = FakeVm(SEEN)
    act(looking, Step(wait=still))
    assert [spec for spec, _ in looking.waits] == [still]


def test_only_looking_waits_for_nothing() -> None:
    vm = FakeVm(after=BLACK)
    assert act(vm, Step()) == Outcome(ok=True, message="looked", frame=BLACK, changed=None)
    assert vm.waits == []


def test_a_timeout_keeps_the_screen() -> None:
    outcome = act(FakeVm(LATE), Step(wait=WaitSpec(text="x", timeout=3)))
    assert (outcome.ok, outcome.message, outcome.frame) == (False, "TIMEOUT: not seen", SPOT)


@pytest.mark.parametrize(("after", "frame"), [(SPOT, SPOT), (QmpClosedError("gone"), None)])
def test_a_dead_machine_is_an_outcome(after: RgbImage | Exception, frame: RgbImage | None) -> None:
    vm = FakeVm(MachineStateError("it hung"), after=after)
    outcome = act(vm, Step(keys=("ret",)))
    assert not outcome.ok
    assert outcome.message.endswith("it hung")
    assert outcome.frame == frame


def test_a_machine_that_dies_under_the_keys_is_an_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("wintage.acting.parse_combo", lambda _combo: ())
    outcome = act(FakeVm(after=QmpClosedError("gone")), Step(keys=("pull-the-plug",)))
    assert (outcome.ok, outcome.frame) == (False, None)
    assert outcome.message.startswith("MACHINE STOPPED OR HUNG")


def test_a_pattern_that_never_ends_does_not_hide_the_screen() -> None:
    vm = FakeVm(SlowPatternError("too long"))
    outcome = act(vm, Step(keys=("ret",), wait=WaitSpec(text="(a+)+$")))
    assert (outcome.ok, outcome.frame) == (False, SPOT)
    assert outcome.message == "BAD PATTERN: too long"


def test_what_was_seen_before_the_machine_died_is_told() -> None:
    seen = WaitResult(None, None, None, 1.0)  # a text wait takes no picture
    vm = FakeVm(seen, after=QmpClosedError("gone"))
    outcome = act(vm, Step(keys=("ret",), wait=WaitSpec(text="safe to turn off")))
    assert outcome.ok
    assert "safe to turn off" in outcome.message
    assert "then MACHINE STOPPED" in outcome.message


def test_a_step_with_an_unknown_key_cannot_be_made() -> None:
    with pytest.raises(ValueError, match="no key 'retrun'"):
        Step("dir", ("ret", "retrun"))
    with pytest.raises(ValueError, match="US keyboard"):
        Step("да")


def test_a_cancelled_step_presses_no_more_keys() -> None:
    vm = FakeVm()

    def stop(_seconds: float) -> None:
        if len(vm.did) == 1:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        perform(cast("Vm", vm), Step(keys=("a", "b", "c")), stop)
    assert vm.did == ["a"]


@pytest.mark.parametrize(
    ("words", "old"), [("Error 5", True), ("fine", False), (FontsMissingError("a logo"), False)]
)
def test_a_failure_left_from_before_is_told_from_a_new_one(
    words: str | Exception, *, old: bool
) -> None:
    class Reading(FakeVm):
        def read_screen(self, frame: RgbImage) -> TextScreen:
            assert (frame, self.did) == (BLACK, [])  # before the input
            if isinstance(words, Exception):
                raise words
            return TextScreen(VideoState(3, 80, 25, 0, 0, 0), (words,), ())

    vm = Reading(FailureSeenError("the screen shows 'Error'", "", SPOT))
    outcome = act(vm, Step(keys=("ret",), wait=WaitSpec(text="x", fail_text="Error")))
    assert (outcome.ok, outcome.frame) == (False, SPOT)
    assert outcome.message == "FAILURE SEEN: the screen shows 'Error'"
    assert vm.waits[0][0].fail_is_old == old
