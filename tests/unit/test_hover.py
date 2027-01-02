"""What lights up under the pointer is not what the click did: a guest with a clock of its own."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from wintage import hover
from wintage.acting import Outcome, Step, give_input, perform
from wintage.cli_wait import before_input
from wintage.clicking import Click, Drop
from wintage.health import Probe, parse_registers
from wintage.hover import LAST_S, LOOK_S, TIP_S, Hover
from wintage.image import Region
from wintage.png import RgbImage
from wintage.qemu import MachinePaths
from wintage.waiting import WaitSpec, wait
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from wintage.pagelink import PageView
    from wintage.vm import Vm
    from wintage.waiting import WaitResult

    Sleep = Callable[[float], None]
    Box = tuple[int, int, int, int]

WIDTH, HEIGHT = 120, 60
LIT: Box = (10, 10, 40, 10)  # the item under the pointer
NEXT: Box = (0, 0, 120, 30)  # a new screen
BOX: Box = (60, 12, 9, 9)  # a checkbox: as small as a cursor
TIP: Box = (30, 50, 60, 8)
TIP_LAG_S = 0.55  # from the pointer's last move to the tooltip: on Windows 98 0.6 s and more
LAG_S = 0.35  # from the pointer's last move to the light
SEEN_S = 0.1  # from there until the pointer is seen to have come: as on a real computer
ENDLESS_S = 1000.0  # and as many frames: nobody waits for so long
ALWAYS = float("inf")
REGISTERS = (
    "SS =0000 0\nCS =f000 000f0000\nESP=00001000 EIP=0000b5a8 EFL=00000246 HLT=1 CR0=00000010\n"
)


def drawn(boxes: list[Box]) -> RgbImage:
    pixels = bytearray(WIDTH * HEIGHT * 3)
    for left, top, width, height in boxes:
        for y in range(top, top + height):
            pixels[(y * WIDTH + left) * 3 : (y * WIDTH + left + width) * 3] = b"\xff" * (width * 3)
    return RgbImage(WIDTH, HEIGHT, bytes(pixels))


class Guest:
    """Lights an item after the pointer comes, and does something after the button or a key."""

    def __init__(
        self,
        lag: float = LAG_S,
        *,
        light: Box = LIT,
        does: Box = NEXT,
        late: float = 3.0,
        walks: float = 0.0,
        lasts: float = ALWAYS,
    ) -> None:
        self.light = light
        self.lag, self.does, self.late, self.lasts = lag, does, late, lasts
        self.walks = walks
        self.cost = 0.0  # seconds that a frame takes
        self.seen = SEEN_S
        self.taken = self.looks = 0
        self.t = 0.0
        self.came: float | None = None  # the pointer
        self.down: float | None = None  # the button
        self.acted: float | None = None
        self.did: list[str] = []
        self.state = "running"
        self.qmp = self
        self.paths = MachinePaths(Path("none"))  # so there is no proxy

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0
        self.t += seconds
        assert self.t < ENDLESS_S

    def frame(self) -> RgbImage:
        """Show what is there when the look begins; to get it takes its time."""
        self.taken += 1
        assert self.taken < ENDLESS_S
        shown = self._shown()
        self.sleep(self.cost)
        return shown

    def _shown(self) -> RgbImage:
        boxes: list[Box] = []
        if self.came is not None and self.t >= self.came + self.lag:
            boxes.append(self.light)
        if self.acted is not None and self.late <= self.t - self.acted < self.late + self.lasts:
            boxes.append(self.does)
        if self.came is not None and self.down is None:  # the button calls it off
            boxes += [TIP] if self.t >= self.came + TIP_LAG_S else []
        if self.t < (self.came or 0) + self.walks:  # a figure, in 20,40,70,10: new on each look
            self.looks += 1
            boxes.append((20 + self.looks % 6 * 10, 40, 20, 10))
        return drawn(boxes)

    def status(self) -> str:
        return self.state

    def execute(self, command: str) -> None:
        self.state = {"cont": "running", "stop": "paused"}[command]

    unanswered = False

    def probe(self) -> Probe:
        return Probe(self.t, self.state, int(self.t * 18.2), parse_registers(REGISTERS))

    def text_screen(self) -> None:
        return None

    def read_screen(self, _frame: RgbImage, _page: PageView | None = None) -> None:
        raise AssertionError("nothing asks for a text")

    def front(self, _frame: RgbImage | None = None) -> None:
        raise WindowsUnreadError("not Windows")

    def move_to(self, place: tuple[int, int], sleep: Sleep) -> float:
        self.t += 1 - self.seen
        self.came = self.t
        sleep(self.seen)
        self.did.append(f"to {place[0]},{place[1]}")
        return self.seen

    def pointer_place(self) -> None:
        return None

    def pointer_places(self) -> list[tuple[int, int]]:
        return []

    def _act(self, what: str) -> None:
        self.acted = self.t
        self.did.append(what)

    def press_button(self, button: str, *, double: bool, sleep: Sleep, at: object) -> None:
        del at
        self.down = self.t
        sleep(0.1)
        self._act(f"{button}{' twice' if double else ''}")

    def drag_to(self, place: tuple[int, int], button: str, _sleep: Sleep, *_how: object) -> None:
        self.down = self.t
        self._act(f"{button} to {place[0]},{place[1]}")

    def press(self, combo: str, _sleep: Sleep, _seconds: float = 0.0) -> None:
        self._act(combo)

    @contextmanager
    def holding(self, _keys: tuple[str, ...], _sleep: Sleep) -> Iterator[None]:
        yield

    def wait(self, spec: WaitSpec, reference: RgbImage | None, sleep: Sleep) -> WaitResult:
        return wait(cast("Any", self), spec, reference, now=lambda: self.t, sleep=sleep)


ITEM = Click(at=(20, 15))
CHANGE = WaitSpec(change=True, timeout=20)


@contextmanager
def its_clock(guest: Guest) -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hover, "monotonic", lambda: guest.t, raising=False)
        yield


def act(guest: Guest, step: Step) -> Outcome:
    with its_clock(guest):
        return perform(cast("Vm", guest), step, guest.sleep)


def after_input(guest: Guest) -> float:
    assert guest.acted is not None
    return round(guest.t - guest.acted, 3)


@pytest.mark.parametrize("lag", [0, 0.1, 0.2, LAG_S])
@pytest.mark.parametrize(
    "click",
    [
        ITEM,
        Click(at=(20, 15), button="right"),
        Click(at=(20, 15), double=True),
        Click(at=(20, 15), hold=("ctrl",)),
        Click(at=(20, 15), drop=Drop(at=(90, 50))),
    ],
)
def test_the_light_under_the_pointer_is_no_change(click: Click, lag: float) -> None:
    guest = Guest(lag)
    outcome = act(guest, Step(click=click, wait=CHANGE))
    assert outcome.ok
    assert 3 <= after_input(guest) < 3.5
    assert outcome.frame == drawn([LIT, NEXT])
    assert outcome.message.startswith("a change: seen after 3.")
    assert f" s, in {Region(*NEXT)}" in outcome.message


@pytest.mark.parametrize("spec", [None, WaitSpec(stable=0.5, timeout=20)])
def test_nor_is_it_the_reaction_to_a_click_that_is_followed_by_rest(spec: WaitSpec | None) -> None:
    guest = Guest()
    outcome = act(guest, Step(click=ITEM, wait=spec))
    assert outcome.ok
    assert outcome.frame == drawn([LIT, NEXT])


def test_a_click_that_does_nothing_changes_nothing() -> None:
    outcome = act(Guest(late=99), Step(click=ITEM))
    assert outcome.message.startswith("NOTHING CHANGED")


def test_a_small_change_by_the_click_still_counts() -> None:
    guest = Guest(does=BOX, late=0)
    outcome = act(guest, Step(click=ITEM, wait=CHANGE))
    assert outcome.ok
    assert after_input(guest) < 1.5  # a second of it shows that it is no cursor
    assert f"in {Region(*BOX)}" in outcome.message


def test_where_nothing_lights_up_a_click_takes_two_looks_longer() -> None:
    def pressed(spec: WaitSpec) -> float:
        guest = Guest(lag=99, late=0)
        with its_clock(guest):
            give_input(cast("Vm", guest), Step(click=ITEM, wait=spec), guest.frame(), guest.sleep)
        assert guest.acted is not None
        return guest.acted

    picture = WaitSpec(image=drawn([NEXT]))  # what is waited for is no change: nothing to settle
    assert pressed(CHANGE) - pressed(picture) == pytest.approx(2 * LOOK_S)


@pytest.mark.parametrize("lag", [99, 0.2])
def test_a_click_is_quicker_than_a_tooltip(lag: float) -> None:
    """Of Windows 98, measured: 0.6 s after the pointer moved, and looks take their time too."""
    guest = Guest(lag)
    act(guest, Step(click=ITEM, wait=CHANGE))
    assert guest.acted is not None
    assert guest.came is not None
    assert guest.acted - guest.came < TIP_LAG_S


def test_a_digit_of_the_clock_does_not_hold_up_the_press() -> None:
    guest = Guest(LAG_S, light=(60, 12, 5, 9))
    act(guest, Step(click=ITEM, wait=CHANGE))
    assert guest.acted is not None
    assert guest.came is not None
    assert guest.acted - guest.came < TIP_LAG_S


def test_without_a_frame_to_measure_from_a_click_does_not_wait() -> None:
    guest = Guest()
    give_input(cast("Vm", guest), Step(click=ITEM), None, guest.sleep)
    assert guest.acted == pytest.approx(1.25)  # the way, the picture of the pointer, the button


def test_what_a_mere_move_lights_up_is_its_result() -> None:
    guest = Guest()
    outcome = act(guest, Step(click=Click(at=(20, 15), button="none"), wait=CHANGE))
    assert outcome.ok
    assert outcome.frame == drawn([LIT])


def test_a_key_is_measured_from_before_it_and_not_held_up() -> None:
    guest = Guest(late=0)
    outcome = act(guest, Step(keys=("ret",), wait=CHANGE))
    assert outcome.ok
    assert guest.t == 0


def test_a_screen_that_moves_by_itself_is_not_waited_for_but_told() -> None:
    guest = Guest(lag=0, walks=ALWAYS)
    outcome = act(guest, Step(click=ITEM, wait=CHANGE))
    assert guest.acted is not None
    assert guest.down == pytest.approx(1 - SEEN_S + LAST_S)
    assert outcome.ok  # something has changed; what has made it nobody knows
    moving = outcome.message.partition(" (")[2]
    assert moving.endswith(" changed before the click too)")
    left, top, width, height = map(int, moving.partition(" ")[0].split(","))
    assert (top, height) == (40, 10)
    assert left >= 20
    assert left + width <= 90


def test_only_the_last_place_the_pointer_was_brought_to_counts() -> None:
    """The text was gone when it came; it is brought to where the text is now."""
    guest = Guest(walks=ALWAYS)
    guest.came = 0
    hover = Hover(cast("Vm", guest), guest.sleep)
    with its_clock(guest):
        hover.settle(0)
        assert hover.moving is not None
        guest.walks = 0
        hover.settle(0)
        assert hover.moving is None


def test_with_a_region_beside_what_moves_the_change_is_that_of_the_click() -> None:
    guest = Guest(walks=ALWAYS)
    spec = WaitSpec(change=True, timeout=20, region=Region(0, 0, 120, 35))
    outcome = act(guest, Step(click=ITEM, wait=spec))
    assert 3 <= after_input(guest) < 3.5
    assert "before the click" not in outcome.message  # the light is over, the figure beside it


def test_a_timeout_of_stillness_tells_where_it_moved() -> None:
    guest = Guest(walks=ALWAYS, late=0)
    outcome = act(guest, Step(keys=("ret",), wait=WaitSpec(stable=2, timeout=8)))
    assert outcome.message.startswith("TIMEOUT")
    assert "in the last 5.0 s it changed in 20,40,70,10" in outcome.message
    rest = act(Guest(walks=ALWAYS, late=0), Step(keys=("ret",)))
    assert (
        "has not come to rest in 5 s; in the last 5.0 s it changed in 20,40,70,10" in rest.message
    )


def test_between_turns_the_machine_runs_for_it_and_stands_still_again() -> None:
    guest = Guest()
    guest.state = "paused"
    outcome = act(guest, Step(click=ITEM, wait=CHANGE))
    assert 3 <= after_input(guest) < 3.5
    assert outcome.message.endswith("the machine stands still again")
    assert guest.state == "paused"


@pytest.mark.parametrize("cost", [0, 0.008, 0.017, 0.05, 0.08, 0.11, 0.2])
@pytest.mark.parametrize("walks", [0, 0.47, ALWAYS])
def test_however_long_a_frame_takes_the_button_is_quicker_than_a_tooltip(
    walks: float, cost: float
) -> None:
    guest = Guest(walks=walks, late=99)
    guest.cost = cost
    outcome = act(guest, Step(click=ITEM, wait=CHANGE))
    assert guest.down is not None
    assert guest.came is not None
    assert guest.down - guest.came <= LAST_S + 1e-6
    assert "tooltip" not in outcome.message
    if not walks:  # a light drawn after 0.35 s is on the look that counts, up to 0.12 s a frame
        assert outcome.ok == (cost > LAST_S - LAG_S)


@pytest.mark.parametrize("seen", [0.1, 0.233, 0.33])
def test_the_time_until_the_pointer_was_seen_to_have_come_counts_too(seen: float) -> None:
    """Windows reckons from the last move; to read the pointer's place takes its time."""
    guest = Guest(late=99)
    guest.seen, guest.cost = seen, 0.009
    outcome = act(guest, Step(click=ITEM, wait=CHANGE))
    assert guest.down is not None
    assert guest.came is not None
    assert guest.down - guest.came < TIP_S
    assert outcome.message.startswith("TIMEOUT")


@pytest.mark.parametrize(
    ("wait", "begins"),
    [
        (CHANGE, "a change: seen"),
        (WaitSpec(stable=0.5, timeout=20), "0.5 s without a change: seen"),
        (None, "the screen changed and came to rest"),
    ],
)
def test_a_button_that_was_too_late_for_a_tooltip_is_told(
    wait: WaitSpec | None, begins: str
) -> None:
    """One look took long, after the quick ones had been reckoned with."""
    guest = Guest(late=99)

    def slow_now_and_then() -> RgbImage:
        guest.cost = 0.4 if guest.t > 1.2 and guest.down is None else 0.01
        return Guest.frame(guest)

    guest.frame = slow_now_and_then  # type: ignore[method-assign]
    outcome = act(guest, Step(click=ITEM, wait=wait))
    assert guest.down is not None
    assert guest.down - 1 > TIP_S
    assert outcome.ok
    assert outcome.message.startswith(begins)
    assert outcome.message.endswith(
        "(the button went down 0.7 s after the pointer had come: a tooltip may have come or gone)"
    )


@pytest.mark.parametrize(("gone", "told"), [(True, ", and it is as before again"), (False, "")])
def test_a_change_that_went_back_while_the_screen_came_to_rest_has_its_place(
    *, gone: bool, told: str
) -> None:
    guest = Guest(late=0, lasts=0.5 if gone else ALWAYS)
    outcome = act(guest, Step(click=ITEM, wait=WaitSpec(change=True, stable=1, timeout=20)))
    assert outcome.ok
    assert outcome.message.endswith(f" s, in {Region(*NEXT)}{told}")


@pytest.mark.parametrize(
    ("state", "wait", "looks"),
    [("paused", None, False), ("running", None, True), ("paused", CHANGE, True)],
)
def test_between_turns_a_click_with_a_mere_picture_does_not_let_a_game_go_on(
    state: str, wait: WaitSpec | None, *, looks: bool
) -> None:
    guest = Guest(0.2)
    guest.state = state
    step = Step(click=ITEM, wait=wait)
    reference = before_input(cast("Vm", guest), step, Path("s.png"))
    assert (reference is not None) == looks
    with its_clock(guest):
        give_input(cast("Vm", guest), step, reference, guest.sleep)
    assert guest.down == pytest.approx(1.29 if looks else 1.15)
