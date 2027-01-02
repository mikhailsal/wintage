"""One step with a machine: input, wait, and what is told about the screen."""

from __future__ import annotations

import dataclasses
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from wintage.acting import Outcome, Step, perform
from wintage.clicking import Click
from wintage.fontfiles import FontsMissingError
from wintage.front import Front
from wintage.image import Region
from wintage.layouts import RUSSIAN, US
from wintage.machine import parse_machine
from wintage.matching import SlowPatternError
from wintage.png import RgbImage
from wintage.pointer import NotClickedError, PressedError
from wintage.qemu import MachinePaths, machine_paths
from wintage.qmp import QmpClosedError, QmpError
from wintage.textscreen import TextScreen, VideoState
from wintage.typist import NOTHING_DONE, HalfTypedError, NotTypedError
from wintage.waiting import (
    FailureSeenError,
    MachineStateError,
    UnwatchedError,
    WaitResult,
    WaitSpec,
    WaitTimeoutError,
)
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.pagelink import PageView
    from wintage.vm import Vm

pytestmark = pytest.mark.usefixtures("even_clock")  # clicks look at it before the button

BLACK = RgbImage(4, 2, bytes(24))
SPOT = RgbImage(4, 2, bytes(21) + b"\xff" * 3)  # the last pixel is white


class FakeVm:
    """Records the input; each wait has its prepared end."""

    def __init__(
        self,
        *ends: WaitResult | Exception,
        before: RgbImage | Exception = BLACK,
        after: RgbImage | Exception = SPOT,
    ) -> None:
        self.ends = list(ends)
        self.before = before
        self.after = after
        self.did: list[str] = []
        self.waits: list[tuple[WaitSpec, RgbImage | None]] = []
        self.machine = parse_machine("m", {"qemu": {"memory_mb": 16}})
        self.paths = MachinePaths(Path("none"))  # its windows were never seen
        self.layouts: list[int] = []  # of its Windows, the one that is on first
        self.sign = BLACK  # the screen with the sign of the other layout

    def status(self) -> str:
        return "running"

    def front(self) -> Front:
        if not self.layouts:
            raise WindowsUnreadError("no Windows")
        return Front(None, None, layout=self.layouts[0])

    def frame(self) -> RgbImage:
        frame = self.after if self.did or (self.waits and not self.layouts) else self.before
        if isinstance(frame, Exception):
            raise frame
        return frame

    def read_screen(self, _frame: RgbImage, _page: PageView | None) -> TextScreen:
        return TextScreen(VideoState(3, 80, 25, 0, 0, 0), ("Error",), ())

    def type_text(self, text: str, _sleep: Callable[[float], None]) -> None:
        self.did.append(f"type {text}")

    def press(self, combo: str, sleep: Callable[[float], None], _seconds: float = 0.0) -> None:
        sleep(0)
        if combo == "alt-shift":
            self.layouts.reverse()
            self.before = self.sign
            return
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
SAME = WaitTimeoutError("not seen", "", BLACK)  # its last look shows no change


def test_types_first_then_presses_then_waits() -> None:
    vm = FakeVm(SEEN)
    spec = WaitSpec(change=True)
    outcome = act(vm, Step("dir", ("ret", "alt-f4"), spec))
    assert vm.did == ["type dir", "ret", "alt-f4"]
    assert vm.waits == [(spec, BLACK)]  # a change against the screen before the input
    assert outcome.ok
    assert "after 1.2 s" in outcome.message
    assert outcome.changed == Region(3, 1, 1, 1)


def test_a_look_for_a_change_begins_with_the_wait() -> None:
    """The screen before may be an old one: QEMU is loading the machine."""
    vm = FakeVm(SEEN)
    act(vm, Step(wait=WaitSpec(change=True)))
    assert vm.waits == [(WaitSpec(change=True), None)]


@pytest.mark.parametrize("spec", [WaitSpec(window="Run"), WaitSpec(highlighted="Open")])
def test_an_input_waits_for_a_window_or_a_line_at_once(spec: WaitSpec) -> None:
    vm = FakeVm(SEEN)
    assert act(vm, Step(keys=("ret",), wait=spec)).ok
    assert vm.waits == [(spec, None)]  # not for a reaction first


@pytest.mark.parametrize(
    ("ends", "after", "words", "waits"),
    [
        ([SEEN, SEEN], SPOT, "came to rest", 2),
        ([SAME], BLACK, "NOTHING CHANGED", 1),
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


def test_a_machine_that_is_gone_before_the_input_is_an_outcome() -> None:
    vm = FakeVm(before=QmpClosedError("gone"))
    outcome = act(vm, Step(keys=("ret",)))
    assert (outcome.ok, outcome.frame, vm.did) == (False, None, [])
    assert outcome.message.startswith("MACHINE STOPPED OR HUNG")
    assert outcome.message.endswith(NOTHING_DONE)  # so a draft leaves it out
    assert not act(FakeVm(before=QmpClosedError("gone")), Step()).message.endswith(NOTHING_DONE)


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


@pytest.mark.parametrize(
    ("cause", "after", "then"),
    [
        (QmpClosedError("gone"), QmpError("not connected"), "MACHINE STOPPED OR HUNG: gone"),
        (TimeoutError("silent"), QmpError("not connected"), "MACHINE STOPPED OR HUNG: silent"),
        (NotClickedError("moved"), QmpClosedError("gone"), "MACHINE STOPPED OR HUNG: gone"),
        (OSError("disk full"), OSError("disk full"), "NO PICTURE: disk full"),
    ],
)
def test_a_press_is_told_even_if_no_picture_can_be_taken_after_it(
    monkeypatch: pytest.MonkeyPatch, cause: Exception, after: Exception, then: str
) -> None:
    """Else somebody would just press again."""

    def pressed(vm: FakeVm, *_: object) -> None:
        vm.did.append("down")
        raise PressedError("the button went down, but") from cause

    monkeypatch.setattr("wintage.acting.give_input", pressed)
    outcome = act(FakeVm(after=after), Step(keys=("ret",)))
    assert (outcome.ok, outcome.frame) == (False, None)
    assert outcome.message == f"CLICK IN DOUBT: the button went down, but; then {then}"


def test_a_step_with_an_unknown_key_cannot_be_made() -> None:
    with pytest.raises(ValueError, match="no key 'retrun'"):
        Step("dir", ("ret", "retrun"))
    with pytest.raises(ValueError, match="no key types 'é'"):
        Step("да, café")


def test_a_text_that_cannot_be_typed_is_told_and_nothing_follows() -> None:
    class LatinVm(FakeVm):
        def type_text(self, text: str, _sleep: Callable[[float], None]) -> None:
            raise NotTypedError(f"{text[0]!r}: no Russian layout")

        def press(self, combo: str, sleep: Callable[[float], None], _seconds: float = 0.0) -> None:
            if "ф" in combo:
                raise NotTypedError(f"{combo!r}: no Russian layout")
            super().press(combo, sleep)

    vm = LatinVm()
    vm.machine = dataclasses.replace(vm.machine, codepage="cp866")
    outcome = act(vm, Step("да", ("ret",), wait=WaitSpec(text="x")))
    assert not outcome.ok
    nothing = "NOT TYPED: 'д': no Russian layout; no text or key of the step reached the guest"
    assert (outcome.message, vm.did, vm.waits) == (nothing, [], [])
    assert act(vm, Step(keys=("ret", "alt-ф"))).message == "NOT TYPED: 'alt-ф': no Russian layout"
    assert vm.did == ["ret"]


# Value: protects=the sign of the layout on the taskbar is not taken for the reaction to an input
# Value: fails_when=a change counts from the screen before the change of the layout
# Value: why_new=found by two reviewers with a fake; seam=none; no_claim=a real taskbar
@pytest.mark.parametrize("spec", [WaitSpec(change=True), WaitSpec(stable=1), None])
@pytest.mark.parametrize(("text", "keys"), [("да", ()), ("", ("alt-ф",))])
def test_the_sign_of_the_layout_is_no_reaction(
    text: str, keys: tuple[str, ...], spec: WaitSpec | None
) -> None:
    vm = FakeVm(SEEN, SEEN, SEEN)
    vm.machine = dataclasses.replace(vm.machine, codepage="cp866")
    vm.layouts = [US.code, RUSSIAN.code]
    vm.sign = RgbImage(4, 2, b"\xff" + bytes(23))
    act(vm, Step(text, keys, spec))
    assert [reference for _spec, reference in vm.waits[:2]] == [BLACK, vm.sign]


def test_russian_is_refused_before_a_click_where_it_is_never_typed() -> None:
    vm = FakeVm()
    outcome = act(vm, Step("", ("ret", "alt-ф"), click=Click(at=(1, 1))))
    assert "NOT TYPED: 'alt-ф': the Russian layout cannot be chosen" in outcome.message
    assert (vm.did, vm.waits) == ([], [])


# Value: protects=text that was typed is not said to be missing, nor left out of a draft
# Value: fails_when=a failed look after the last key counts as a refusal of the whole input
# Value: why_new=the other tests refuse before the first key; seam=none; no_claim=the layout
@pytest.mark.parametrize("step", [Step("да"), Step(keys=("alt-ф",))])
def test_a_failure_after_the_input_does_not_say_that_nothing_was_done(step: Step) -> None:
    class HalfVm(FakeVm):
        def type_text(self, _text: str, _sleep: Callable[[float], None]) -> None:
            raise HalfTypedError("the layout went away")

        def press(
            self, _combo: str, _sleep: Callable[[float], None], _seconds: float = 0.0
        ) -> None:
            raise HalfTypedError("the layout went away")

    vm = HalfVm()
    vm.machine = dataclasses.replace(vm.machine, codepage="cp866")
    assert act(vm, step).message == "NOT TYPED: the layout went away"


def test_a_wheel_that_has_not_turned_is_not_said_to_have(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object) -> bool:
        raise NotTypedError("a menu is open")

    monkeypatch.setattr("wintage.acting.choose_layout", refuse)
    vm = FakeVm()
    vm.machine = dataclasses.replace(vm.machine, codepage="cp866")
    assert act(vm, Step("д", wheel=3)).message == f"NOT TYPED: a menu is open{NOTHING_DONE}"
    assert vm.did == []


# Value: protects=a click or a text before the refused key is not said to be missing
# Value: fails_when=the input that was given is not recorded: `draft` would leave it out
# Value: why_new=only a pressed key before the refusal had a test; seam=none; no_claim=the layout
@pytest.mark.parametrize(
    "step", [Step(click=Click(at=(1, 1)), keys=("alt-ф",)), Step("a", ("alt-ф",))]
)
def test_a_refused_key_after_other_input_does_not_say_that_nothing_was_done(step: Step) -> None:
    class RefusingVm(FakeVm):
        def move_to(self, _place: tuple[int, int], _sleep: Callable[[float], None]) -> float:
            """Pretend that there is a mouse."""
            return 0.1

        def press_button(self, button: str, **_how: object) -> None:
            self.did.append(button)

        def holding(self, _keys: object, _sleep: object) -> AbstractContextManager[None]:
            return nullcontext()

        def press(
            self, _combo: str, _sleep: Callable[[float], None], _seconds: float = 0.0
        ) -> None:
            raise NotTypedError("no layout")

    vm = RefusingVm()
    vm.machine = dataclasses.replace(vm.machine, codepage="cp866")
    assert act(vm, step).message == "NOT TYPED: no layout"
    assert vm.did


def test_a_cancelled_step_presses_no_more_keys() -> None:
    vm = FakeVm()

    def stop(_seconds: float) -> None:
        if len(vm.did) == 1:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        perform(cast("Vm", vm), Step(keys=("a", "b", "c")), stop)
    assert vm.did == ["a"]


@pytest.mark.parametrize(
    ("words", "old"),
    [("Error 5", {"Error 5"}), ("fine", set()), (FontsMissingError("a logo"), set())],
)
@pytest.mark.parametrize("asked", [{"text": "x"}, {"stable": 1}])
def test_a_failure_left_from_before_is_told_from_a_new_one(
    words: str | Exception, old: set[str], asked: dict[str, Any]
) -> None:
    class Reading(FakeVm):
        def read_screen(self, frame: RgbImage, _page: PageView | None) -> TextScreen:
            assert (frame, self.did) == (BLACK, [])  # before the input
            if isinstance(words, Exception):
                raise words
            return TextScreen(VideoState(3, 80, 25, 0, 0, 0), (words,), ())

    vm = Reading(FailureSeenError("the screen shows 'Error'", "", SPOT))
    outcome = act(vm, Step(keys=("ret",), wait=WaitSpec(**asked, fail_text=r"Error \d")))
    assert (outcome.ok, outcome.frame) == (False, SPOT)
    assert outcome.message == "FAILURE SEEN: the screen shows 'Error'"
    ((spec, _),) = vm.waits  # for stillness too: a failure may show before the screen reacts
    assert (spec.fail_text, set(spec.old_failures)) == (r"Error \d", old)


def test_a_failure_right_after_a_click_in_a_text_mode_is_a_new_one(tmp_path: Path) -> None:
    """The text of such a mode is that of now, not that of a picture taken before."""

    class DosVm(FakeVm):
        paths = machine_paths(tmp_path, "m")

        def text_screen(self) -> TextScreen:
            words = "Error" if self.did else "fine"
            return TextScreen(VideoState(3, 80, 25, 0, 0, 0), (words,), ())

        def read_screen(self, _frame: RgbImage, _page: PageView | None) -> TextScreen:
            return self.text_screen()

        def pointer_place(self) -> None:
            """Tell nothing, as in a text mode."""

        def move_to(self, _place: tuple[int, int], _sleep: Callable[[float], None]) -> float:
            """Pretend that there is a mouse."""
            return 0.1

        def press_button(self, button: str, **_how: object) -> None:
            self.did.append(button)

        def holding(self, _keys: object, _sleep: object) -> AbstractContextManager[None]:
            return nullcontext()

    vm = DosVm(SEEN, before=RgbImage(720, 400, bytes(720 * 400 * 3)))
    act(vm, Step(click=Click(at=(1, 1)), wait=WaitSpec(change=True, fail_text="Error")))
    assert [set(spec.old_failures) for spec, _ in vm.waits] == [set()]


def test_a_failure_that_went_away_while_the_screen_reacted_counts_when_it_is_back() -> None:
    old = frozenset({"Error"})
    reacted = WaitResult(SPOT, None, None, 1.0, old_failures=frozenset())
    vm = FakeVm(reacted, SEEN)
    act(vm, Step(keys=("ret",), wait=WaitSpec(stable=1, fail_text="Error")))
    assert [set(spec.old_failures) for spec, _ in vm.waits] == [old, set()]


def test_a_failure_keeps_its_own_screen() -> None:
    box = TextScreen(VideoState(3, 80, 25, 0, 0, 0), ("Error 5",), ())
    error = FailureSeenError("the screen shows 'Error'", "", BLACK, box)
    outcome = act(FakeVm(error), Step(wait=WaitSpec(text="x", fail_text="Error")))
    assert (outcome.frame, outcome.screen) == (BLACK, box)


def test_a_failure_nobody_could_look_for_is_told() -> None:
    unread = UnwatchedError(SEEN, FontsMissingError("no fonts"))
    asked = Step(keys=("ret",), wait=WaitSpec(stable=1, fail_text="Error"))
    vm = FakeVm(unread, SEEN)  # only a logo, while the screen reacted
    assert act(vm, asked).ok
    outcome = act(FakeVm(SEEN, unread), asked)
    assert (outcome.ok, outcome.frame) == (False, SPOT)
    assert outcome.message.startswith("SCREEN NOT READ: ")
    assert outcome.message.endswith("no fonts")
