"""Pressing and typing: what QEMU is told, and how long the keys stay down."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from wintage.clicking import Click
from wintage.covering import DRAWN_S
from wintage.holding import COMBO_HOLD_S, REPEAT_AFTER_S, REPEAT_S
from wintage.machine import parse_machine
from wintage.mouse import BUTTON_HOLD_S, DOUBLE_PAUSE_S, DROP_S, NOTCH_S
from wintage.png import RgbImage
from wintage.pointer import NotClickedError
from wintage.qemu import machine_paths
from wintage.qmp import QmpError
from wintage.typist import HalfTypedError, NotTypedError
from wintage.uptake import READ_S, SEEN_S
from wintage.vm import (
    PRESS_HOLD_S,
    TYPE_HOLD_S,
    Vm,
)
from wintage.win9x import TextModeError

if TYPE_CHECKING:
    from wintage.front import Front
    from wintage.qmp import QmpClient


class Keyboard:
    """Records key events and the time between them; refuses unknown keys, as QEMU does."""

    def __init__(self) -> None:
        self.log: list[str | float] = []
        self.interrupt = False
        self.breaks: BaseException | None = None  # instead of the answer to the first event
        self.connections = 1
        self.holds = 0
        self.owed: list[list[dict[str, object]]] = []
        self.unanswered = False
        self.blind = False
        self.closed = 0
        self.looks = 0
        self.now = 0.0
        self.unread: list[int] = []  # so many looks find a key unread, before each input

    def execute(self, command: str, arguments: dict[str, list[dict[str, object]]]) -> object:
        if command == "pmemsave":
            return self.save_flags(cast("dict[str, object]", arguments))
        assert command == "input-send-event"
        for event in arguments["events"]:
            data = cast("dict[str, dict[str, str]]", event["data"])
            key = data["button"] if event["type"] == "btn" else data["key"]["data"]
            self.log.append(("+" if data["down"] else "-") + str(key))
        if self.breaks is not None:
            error, self.breaks = self.breaks, None
            # A QmpError is an answer, and after a BrokenPipeError nothing was sent.
            self.unanswered = type(error) not in (QmpError, BrokenPipeError)
            raise error
        return {}

    def hmp(self, command: str) -> str:
        assert command == "i /1bx 0x64"
        if self.unread and self.unread[0]:
            self.unread[0] -= 1
            return "portb[0x0064] = 0x1d\r\n"
        del self.unread[:1]
        return "portb[0x0064] = 0x1c\r\n"

    def close(self) -> None:
        self.connections -= 1
        self.closed += 1

    def connect(self) -> None:
        self.connections += 1
        self.unanswered = False

    def save_flags(self, arguments: dict[str, object]) -> object:
        """The guest sees the keys at the third look, or never."""
        assert (arguments["val"], arguments["size"]) == (0x417, 1)
        self.looks += 1
        seen = self.looks >= 3 and not self.blind
        Path(str(arguments["filename"])).write_bytes(bytes([0b1100 if seen else 0]))
        return {}

    def sleep(self, seconds: float) -> None:
        if seconds == 0:  # only asks whether to go on
            return
        self.log.append(round(seconds, 3))
        self.now += seconds
        if self.interrupt:
            raise KeyboardInterrupt


@pytest.fixture
def keyboard(monkeypatch: pytest.MonkeyPatch) -> Keyboard:
    keyboard = Keyboard()

    def front(_vm: Vm) -> Front:
        raise TextModeError("a text mode")

    monkeypatch.setattr(Vm, "front", front)
    monkeypatch.setattr("wintage.vm.time.sleep", keyboard.sleep)
    monkeypatch.setattr("wintage.vm.time.monotonic", lambda: keyboard.now)
    return keyboard


@pytest.fixture
def vm(keyboard: Keyboard, tmp_path: Path) -> Vm:
    machine = parse_machine("m", {"qemu": {"memory_mb": 16}})
    paths = machine_paths(tmp_path, "m")
    paths.folder.mkdir()  # as a machine that runs has it
    return Vm(machine, paths, cast("QmpClient", keyboard))


def test_a_combination_is_held_until_the_guest_has_seen_it(vm: Vm, keyboard: Keyboard) -> None:
    vm.press("ctrl-esc")
    looks = [0.02, 0.02]
    assert keyboard.log[:-1] == ["+ctrl", "+esc", *looks, COMBO_HOLD_S, "-esc", "-ctrl"]


def test_a_guest_that_keeps_no_flags_gets_the_keys_too(vm: Vm, keyboard: Keyboard) -> None:
    keyboard.blind = True
    vm.press("ctrl-esc")
    assert keyboard.log[-4:-1] == [COMBO_HOLD_S, "-esc", "-ctrl"]
    assert SEEN_S <= keyboard.now < SEEN_S + 1


@pytest.mark.parametrize("taken", [True, False])
def test_the_keys_go_down_one_by_one_where_the_guest_tells_of_them(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch, *, taken: bool
) -> None:
    class Told:
        tells = True

        def __init__(self, *_: object) -> None:
            keyboard.log.append("look")

        def aim(self) -> None:
            keyboard.log.append("aimed")

        def wait(self) -> None:
            keyboard.log.append("taken")
            self.tells = taken

        def settle(self) -> None:
            keyboard.log.append("settled")

    monkeypatch.setattr("wintage.vm.Uptake", Told)
    vm.press("ctrl-esc")
    held: list[object] = ["settled"] if taken else [0.02, 0.02, COMBO_HOLD_S]
    down = ["look", "+ctrl", "taken", "aimed", "+esc", "taken"]
    assert keyboard.log[:-1] == [*down, *held, "-esc", "-ctrl"]


# Value: protects=no key stays down when a combination is broken off half-way
# Value: fails_when=the keys sent before are released only at the end
# Value: why_new=the other interrupts come when all keys are down; seam=none; no_claim=QEMU
def test_keys_sent_one_by_one_all_go_up_after_a_failure(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken:
        tells = True

        def __init__(self, *_: object) -> None:
            self.waits = 0

        def aim(self) -> None:
            pass

        def wait(self) -> None:
            self.waits += 1
            if self.waits == 2:
                raise InterruptedError

    monkeypatch.setattr("wintage.vm.Uptake", Broken)
    with pytest.raises(InterruptedError):
        vm.press("ctrl-esc")
    assert keyboard.log == ["+ctrl", "+esc", "-esc", "-ctrl"]


def test_a_press_cancelled_while_windows_is_looked_at_sends_no_key(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancelled: list[bool] = []

    def front(_vm: Vm) -> Front:
        cancelled.append(True)
        raise TextModeError("a text mode")

    def sleep(_seconds: float) -> None:
        if cancelled:
            raise InterruptedError

    monkeypatch.setattr(Vm, "front", front)
    with pytest.raises(InterruptedError):
        vm.press("meta_l-r", sleep)
    assert keyboard.log == []


# Value: protects=a combination is not told as pressed when the guest has not read its first key
# Value: fails_when=the keys after it are sent all the same
# Value: why_new=the guest always read the keys of a combination; seam=none; no_claim=QEMU
@pytest.mark.parametrize(
    ("down", "told"), [("ctrl", True), ("ctrl-esc", True), ("ctrl-esc", False)]
)
def test_a_combination_ends_when_the_guest_does_not_read_a_key_of_it(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch, down: str, *, told: bool
) -> None:
    keys = down.split("-")

    class Silent:
        tells = told

        def __init__(self, *_: object) -> None:
            pass

        def aim(self) -> None:
            pass

        def wait(self) -> None:
            if "+" + keys[-1] in keyboard.log:
                keyboard.unread = [10_000]

    monkeypatch.setattr("wintage.vm.Uptake", Silent)
    with pytest.raises(HalfTypedError, match=rf"busy or hung \({down} went down\)"):
        vm.press("ctrl-esc")
    assert [event for event in keyboard.log if isinstance(event, str)] == [
        *("+" + key for key in keys),
        *("-" + key for key in reversed(keys)),
    ]


def test_a_single_key_is_short(vm: Vm, keyboard: Keyboard) -> None:
    vm.press("ret")
    assert keyboard.log[:-1] == ["+ret", PRESS_HOLD_S, "-ret"]


def test_typing_gives_a_shifted_character_twice_the_time(vm: Vm, keyboard: Keyboard) -> None:
    vm.type_text("aB")
    hold = TYPE_HOLD_S
    plain = ["+a", hold, "-a", hold]
    assert keyboard.log == [*plain, "+shift", "+b", hold, "-b", "-shift", 3 * hold]


def test_no_key_is_sent_before_the_last_one_was_read(vm: Vm, keyboard: Keyboard) -> None:
    """QEMU keeps 16 bytes for the guest and drops what comes after them."""
    keyboard.unread = [1, 2]
    vm.type_text("ab")
    hold = TYPE_HOLD_S
    assert keyboard.log == [0.02, "+a", hold, "-a", hold, 0.02, 0.02, "+b", hold, "-b", hold]
    keyboard.log.clear()
    keyboard.unread = [1]
    vm.press("ret")
    assert keyboard.log[:-1] == [0.02, "+ret", PRESS_HOLD_S, "-ret"]


def test_the_wait_for_the_guest_to_read_is_measured(vm: Vm, keyboard: Keyboard) -> None:
    keyboard.unread = [3, 0]
    assert vm.wait_read(keyboard.sleep) == pytest.approx(3 * 0.02)
    assert vm.wait_read(keyboard.sleep) == 0


def test_a_guest_that_reads_no_keys_is_told(vm: Vm, keyboard: Keyboard) -> None:
    keyboard.unread = [0, 0, 10_000]
    with pytest.raises(HalfTypedError, match=r"not read its keyboard .*typed before it: 2 char"):
        vm.type_text("abc")
    assert [event for event in keyboard.log if isinstance(event, str)] == ["+a", "-a", "+b", "-b"]
    assert READ_S <= keyboard.now < READ_S + 1
    keyboard.log.clear()
    for do in (vm.press, vm.type_text):
        with pytest.raises(NotTypedError, match="busy or hung") as told:
            do("a")
        assert not isinstance(told.value, HalfTypedError)
    assert "+a" not in keyboard.log


def test_an_answer_that_is_not_understood_is_not_taken_for_a_read_keyboard(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keyboard, "hmp", lambda _command: "unknown command: 'i'\r\n")
    with pytest.raises(QmpError, match="unknown command"):
        vm.type_text("a")
    assert keyboard.log == []


def test_nothing_is_typed_if_a_character_has_no_key(vm: Vm, keyboard: Keyboard) -> None:
    with pytest.raises(ValueError, match="no key types 'é'"):
        vm.type_text("abé")
    with pytest.raises(NotTypedError, match=r"'ж': the Russian layout cannot be .* page is cp437"):
        vm.type_text("abж")  # a machine of another country
    with pytest.raises(NotTypedError, match="'alt-ф'"):
        vm.press("alt-ф")
    assert keyboard.log == []


def test_an_unknown_key_leaves_nothing_down(vm: Vm, keyboard: Keyboard) -> None:
    with pytest.raises(ValueError, match="no key 'nokey' in 'ctrl-nokey'"):
        vm.press("ctrl-nokey")
    assert keyboard.log == []


def test_an_interrupted_press_releases_the_keys(vm: Vm, keyboard: Keyboard) -> None:
    keyboard.interrupt = True
    with pytest.raises(KeyboardInterrupt):
        vm.press("alt-f4")
    assert keyboard.log == ["+alt", "+f4", 0.02, "-f4", "-alt"]
    assert keyboard.closed == 0  # a connection given up may go to somebody else


@pytest.mark.parametrize("error", [KeyboardInterrupt(), TimeoutError("silent")])
def test_keys_whose_answer_did_not_come_go_up_on_a_new_connection(
    vm: Vm, keyboard: Keyboard, error: BaseException
) -> None:
    keyboard.breaks = error
    with pytest.raises(type(error)):
        vm.press("alt-f4")
    assert keyboard.log == ["+alt", "+f4", "-f4", "-alt"]
    assert keyboard.connections == 1


def test_keys_that_could_not_be_released_are_released_again(vm: Vm, keyboard: Keyboard) -> None:
    def sleep(seconds: float) -> None:
        if seconds == PRESS_HOLD_S:
            keyboard.breaks = TimeoutError("silent")

    with pytest.raises(TimeoutError):
        vm.press("ret", sleep)
    assert keyboard.log == ["+ret", "-ret", "-ret"]
    assert (keyboard.closed, keyboard.connections) == (1, 1)


def test_keys_go_up_though_the_connection_was_lost_while_they_were_held(
    vm: Vm, keyboard: Keyboard
) -> None:
    def sleep(seconds: float) -> None:
        if seconds == PRESS_HOLD_S:
            keyboard.breaks = BrokenPipeError()
            raise InterruptedError

    with pytest.raises(InterruptedError):
        vm.press("ret", sleep)
    assert keyboard.log == ["+ret", "-ret", "-ret"]  # the first one was lost
    assert (keyboard.closed, keyboard.connections) == (1, 1)


def test_typing_can_be_given_up_between_two_characters(vm: Vm, keyboard: Keyboard) -> None:
    pauses: list[float] = []

    def sleep(seconds: float) -> None:
        pauses.append(seconds)
        if len(pauses) == 5:  # the second character is down
            raise InterruptedError

    with pytest.raises(InterruptedError):
        vm.type_text("abc", sleep)
    assert keyboard.log == ["+a", "-a", "+b", "-b"]


@pytest.mark.parametrize("tag", ["", "-x", "a b", "a\nquit", "a;b"])
def test_a_state_has_a_plain_name(vm: Vm, tag: str) -> None:
    for do in (vm.save_state, vm.load_state):
        with pytest.raises(ValueError, match="bad name of a saved state"):
            do(tag)


def test_input_given_up_before_it_begins_presses_nothing(vm: Vm, keyboard: Keyboard) -> None:
    def sleep(_seconds: float) -> None:
        raise InterruptedError

    for do in (vm.press, vm.type_text):
        with pytest.raises(InterruptedError):
            do("a", sleep)
    assert keyboard.log == []


def test_a_machine_silent_after_the_keys_went_down_is_told_as_that(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    def silent(_arguments: object) -> object:
        keyboard.unanswered = True
        raise TimeoutError("silent")

    monkeypatch.setattr(keyboard, "save_flags", silent)
    monkeypatch.setattr(keyboard, "connect", lambda: silent(None))
    with pytest.raises(TimeoutError, match="silent"):
        vm.press("alt-f4")
    assert keyboard.connections == 0


def test_a_double_click_is_quick_enough_for_windows(vm: Vm, keyboard: Keyboard) -> None:
    vm.press_button("left", double=True)
    once = ["+left", BUTTON_HOLD_S, "-left"]
    assert keyboard.log == [*once, DOUBLE_PAUSE_S, *once]
    assert 2 * BUTTON_HOLD_S + DOUBLE_PAUSE_S < 0.5


def test_a_mouse_button_does_not_stay_down(vm: Vm, keyboard: Keyboard) -> None:
    """Left down, it would drag and select with every later move."""
    keyboard.interrupt = True
    with pytest.raises(KeyboardInterrupt):
        vm.press_button("right")
    assert keyboard.log == ["+right", BUTTON_HOLD_S, "-right"]


def test_the_mouse_moves_both_ways_at_once(vm: Vm, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[object] = []
    monkeypatch.setattr(vm.qmp, "execute", lambda *command: sent.append(command))
    vm.move_mouse(3, -4)
    ways = [("x", 3), ("y", -4)]
    events = [{"type": "rel", "data": {"axis": axis, "value": way}} for axis, way in ways]
    assert sent == [("input-send-event", {"events": events})]


def test_all_of_the_memory_is_searched(vm: Vm, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("wintage.vm.MEMORY_PART", 7 << 20)  # of the 16 MB of the machine
    monkeypatch.setattr(Vm, "read_memory", lambda _vm, address, size: b"%d %d," % (address, size))
    assert vm.whole_memory() == b"0 7340032,7340032 7340032,14680064 2097152,"


def test_a_click_presses_where_the_pointer_was_brought(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = RgbImage(1, 1, bytes(3))
    monkeypatch.setattr(Vm, "frame", lambda _vm: frame)
    monkeypatch.setattr("wintage.mouse.text_mode", lambda _vm, _frame: True)  # nobody can look
    monkeypatch.setattr(Vm, "move_to", lambda _vm, place, _sleep: keyboard.log.append(str(place)))
    vm.click(at=(5, 6), button="right")
    assert keyboard.log == ["(5, 6)", DRAWN_S, "+right", BUTTON_HOLD_S, "-right"]


class Way:
    """A pointer whose way with the button down is recorded, or ends badly."""

    def __init__(self, keyboard: Keyboard, error: BaseException | None = None) -> None:
        self.keyboard = keyboard
        self.error = error
        self.known: tuple[int, int] | None = (1, 1)

    def __call__(self, _vm: Vm, _sleep: object, *, search: bool) -> Way:
        assert not search  # it goes to the corners, and would drop things there
        return self

    def place(self) -> tuple[int, int] | None:
        return self.known

    def is_at(self, _place: tuple[int, int]) -> bool:
        return True

    def is_gone(self, _place: tuple[int, int]) -> bool:
        return False

    def limited(self, _what: str) -> contextlib.AbstractContextManager[None]:
        return contextlib.nullcontext()

    def wait_read(self) -> None:
        pass

    def hold_at(self, place: tuple[int, int], pause: float) -> None:
        self.keyboard.log += [f"to {place[0]},{place[1]}", pause]
        if self.error is not None:
            raise self.error


@pytest.fixture
def way(keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch) -> Way:
    way = Way(keyboard)
    monkeypatch.setattr("wintage.mouse.Pointer", way)
    monkeypatch.setattr("wintage.mouse.text_mode", lambda _vm, _frame: None)
    monkeypatch.setattr(Vm, "frame", lambda _vm: None)
    return way


PICKED = ["+left", BUTTON_HOLD_S, "to 3,4", DROP_S]


@pytest.mark.usefixtures("way")
def test_a_drag_keeps_the_button_down_on_its_way(vm: Vm, keyboard: Keyboard) -> None:
    vm.drag_to((3, 4), "left", keyboard.sleep)
    assert keyboard.log == [*PICKED, "-left"]


@pytest.mark.parametrize("error", [NotClickedError("stuck"), KeyboardInterrupt()])
def test_a_drag_given_up_drops_nothing(
    vm: Vm, keyboard: Keyboard, way: Way, error: BaseException
) -> None:
    """Let go of half-way, a file would be moved to where the pointer came to."""
    way.error = error
    with pytest.raises(
        type(error), match="called off: the button went down, but stuck" if str(error) else None
    ):
        vm.drag_to((3, 4), "left", keyboard.sleep)
    assert keyboard.log == [*PICKED, "+esc", "-esc", "-left"]


def test_a_drag_is_called_off_over_a_new_connection_after_a_silence(
    vm: Vm, keyboard: Keyboard, way: Way
) -> None:
    keyboard.unanswered = True
    way.error = TimeoutError("silent")
    with pytest.raises(NotClickedError, match="the button went down, but silent"):
        vm.drag_to((3, 4), "left", keyboard.sleep)
    assert keyboard.log == [*PICKED, "+esc", "-esc", "-left"]
    assert keyboard.closed == 1


@pytest.mark.usefixtures("way")
def test_a_drop_whose_answer_was_lost_is_not_called_off(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The thing is dropped, and ``esc`` would close the question that Windows asks about it."""
    execute = keyboard.execute

    def losing(command: str, arguments: dict[str, list[dict[str, object]]]) -> object:
        answer = execute(command, arguments)
        if keyboard.log[-1] == "-left" and not keyboard.closed:
            keyboard.unanswered = True
            raise TimeoutError("lost")
        return answer

    monkeypatch.setattr(keyboard, "execute", losing)
    with pytest.raises(TimeoutError, match="lost"):
        vm.drag_to((3, 4), "left", keyboard.sleep)
    assert keyboard.log == [*PICKED, "-left", "-left"]


def test_a_drag_cancelled_before_it_began_presses_nothing(
    vm: Vm, keyboard: Keyboard, way: Way
) -> None:
    def cancelled(_seconds: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        vm.drag_to((3, 4), "left", cancelled)
    way.known = None  # nor is anything picked up that nobody can bring anywhere
    with pytest.raises(NotClickedError, match="where the pointer is"):
        vm.drag_to((3, 4), "left", keyboard.sleep)
    assert keyboard.log == []


def test_keys_are_kept_down_for_a_time_and_the_last_one_repeats(vm: Vm, keyboard: Keyboard) -> None:
    vm.press("ctrl-right", seconds=0.75)
    again = ["+right", REPEAT_S]
    ups = ["-right", "-ctrl"]
    assert keyboard.log[:-1] == [
        "+ctrl",
        "+right",
        REPEAT_AFTER_S,
        *again * 2,
        "+right",
        0.05,
        *ups,
    ]
    assert keyboard.now < 1


def test_a_busy_guest_gets_no_repeats_and_reads_all_before_the_keys_go_up(
    vm: Vm, keyboard: Keyboard
) -> None:
    keyboard.unread = [0, 99]  # nothing before the key; then so many looks
    vm.press("right", seconds=0.7)
    assert keyboard.log[:4] == ["+right", REPEAT_AFTER_S, REPEAT_S, REPEAT_S]
    assert keyboard.log.count("+right") == 1
    assert keyboard.log[-2] == "-right"
    assert keyboard.unread == []


def test_a_guest_that_stops_reading_is_told_with_the_key_that_was_held(
    vm: Vm, keyboard: Keyboard
) -> None:
    keyboard.unread = [0, 9999]
    with pytest.raises(HalfTypedError, match="right was held"):
        vm.press("right", seconds=1)
    assert keyboard.log[-1] == "-right"


def test_a_combination_is_not_held_for_less_than_windows_needs(vm: Vm, keyboard: Keyboard) -> None:
    vm.press("ctrl-esc", seconds=0.05)
    assert keyboard.log[:4] == ["+ctrl", "+esc", REPEAT_AFTER_S, "+esc"]
    assert keyboard.now >= COMBO_HOLD_S


def test_a_short_hold_counts_from_when_the_key_is_down(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    execute = keyboard.execute

    def slow(command: str, arguments: dict[str, list[dict[str, object]]]) -> object:
        keyboard.now += 5
        return execute(command, arguments)

    monkeypatch.setattr(keyboard, "execute", slow)
    vm.press("right", seconds=0.01)
    assert keyboard.log[:3] == ["+right", 0.01, "-right"]


def test_a_key_held_goes_up_when_it_is_given_up(vm: Vm, keyboard: Keyboard) -> None:
    keyboard.interrupt = True
    with pytest.raises(KeyboardInterrupt):
        vm.press("right", seconds=5)
    assert [each for each in keyboard.log if isinstance(each, str)] == ["+right", "-right"]


def test_the_wheel_turns_notch_by_notch(vm: Vm, keyboard: Keyboard) -> None:
    vm.roll(2)
    vm.roll(-1)
    down, up = ["+wheel-down", "-wheel-down", NOTCH_S], ["+wheel-up", "-wheel-up", NOTCH_S]
    assert keyboard.log == [*down, *down, *up]


def test_a_notch_waits_until_the_last_one_was_taken(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Told:
        tells = True

        def __init__(self, *_: object) -> None:
            keyboard.log.append("look")

        def aim(self) -> None:
            keyboard.log.append("aimed")

        def wait(self) -> None:
            keyboard.log.append("taken")

    monkeypatch.setattr("wintage.mouse.Uptake", Told)
    keyboard.unread = [1, 0]  # Windows itself is late for the first one
    vm.roll(2)
    notch = ["+wheel-down", "-wheel-down"]
    assert keyboard.log == ["look", *notch, 0.02, "taken", "aimed", *notch, "taken"]


def test_the_wheel_stops_when_it_is_told_to(vm: Vm, keyboard: Keyboard) -> None:
    def sleep(_seconds: float) -> None:
        if keyboard.log:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        vm.roll(9, sleep)
    assert keyboard.log == ["+wheel-down", "-wheel-down"]


@pytest.mark.usefixtures("way")
def test_a_key_is_held_until_the_thing_has_been_dropped(vm: Vm, keyboard: Keyboard) -> None:
    """The guest knows of the key before the button goes down, and still after it went up."""
    with vm.holding(("ctrl",), keyboard.sleep):
        vm.drag_to((3, 4), "left", keyboard.sleep, ("ctrl",))
    keys = [each for each in keyboard.log if isinstance(each, str)]
    assert keys == ["+ctrl", "+left", "to 3,4", "-left", "-ctrl"]
    assert keyboard.looks == 3
    assert keyboard.log[-2:] == [COMBO_HOLD_S, "-ctrl"]


def test_a_drag_with_ctrl_is_not_called_off_with_ctrl_esc(
    vm: Vm, keyboard: Keyboard, way: Way
) -> None:
    """That would open the Start menu."""
    way.error = NotClickedError("stuck")
    with (
        pytest.raises(NotClickedError, match="called off"),
        vm.holding(("ctrl", "shift"), keyboard.sleep),
    ):
        vm.drag_to((3, 4), "left", keyboard.sleep, ("ctrl", "shift"))
    ends = ["-shift", "-ctrl", "+esc", "-esc", "-left"]
    assert keyboard.log[-7:] == [*ends, "-shift", "-ctrl"]


def test_a_button_that_could_not_be_let_go_goes_up_with_the_key_around_it(
    vm: Vm, keyboard: Keyboard, way: Way, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else the next move of the mouse would drag the thing on."""
    connect = keyboard.connect
    refusals = [OSError("no connection")]

    def refused_once() -> None:
        if refusals:
            raise refusals.pop()
        connect()

    monkeypatch.setattr(keyboard, "connect", refused_once)
    way.error = NotClickedError("stuck")

    def lose_the_answer(seconds: float) -> None:
        keyboard.unanswered = seconds == BUTTON_HOLD_S  # with the button down

    with pytest.raises(NotClickedError), vm.holding(("ctrl",), lose_the_answer):
        vm.drag_to((3, 4), "left", lose_the_answer, ("ctrl",))
    assert keyboard.log[-6:] == [DROP_S, "-ctrl", "+esc", "-esc", "-left", "-ctrl"]
    assert keyboard.owed == []


@pytest.mark.parametrize(
    ("trouble", "escapes"),
    [
        (TimeoutError("silent"), 1),  # a second one could close a window
        (KeyboardInterrupt(), 1),
        (QmpError("no such button"), 2),
        (BrokenPipeError("not sent"), 2),  # else the thing would be dropped halfway
    ],
)
def test_a_drag_is_called_off_once(
    vm: Vm, keyboard: Keyboard, way: Way, trouble: BaseException, escapes: int
) -> None:
    def answer(seconds: float) -> None:
        if seconds == BUTTON_HOLD_S:  # with the button down
            keyboard.breaks = trouble

    way.error = NotClickedError("stuck")
    with pytest.raises((NotClickedError, KeyboardInterrupt)), vm.holding(("ctrl",), answer):
        vm.drag_to((3, 4), "left", answer, ("ctrl",))
    ends = [each for each in keyboard.log if str(each).startswith("-")]
    assert ends[-1] == "-ctrl"
    assert ends.count("-left") == 2
    assert ends.count("-esc") == escapes


@pytest.mark.parametrize("refused", [False, True])
def test_nothing_is_called_off_once_another_key_goes_down(
    vm: Vm, keyboard: Keyboard, *, refused: bool
) -> None:
    """The escape owed for a drag could close the window that has come since."""

    def ups(*names: str) -> dict[str, object]:
        keys = [{"down": False, "key": {"type": "qcode", "data": name}} for name in names]
        return {"events": [{"type": "key", "data": key} for key in keys]}

    def go_on() -> None:
        with vm.holding(("ctrl",), keyboard.sleep):
            keyboard.owed.append([ups("esc", "a"), ups("a")])
            keyboard.breaks = BrokenPipeError("not sent") if refused else None
            vm.press("ret")
            raise KeyboardInterrupt

    with pytest.raises((KeyboardInterrupt, OSError)):
        go_on()
    keys = [each for each in keyboard.log if isinstance(each, str)]
    assert (keys[2:4] == ["-esc", "-a"]) is refused  # then nothing has come since
    assert keys[-3:] == (["-a", "-ret", "-ctrl"] if refused else ["-ret", "-a", "-ctrl"])


def test_what_is_owed_ends_with_the_outermost_key(
    vm: Vm, keyboard: Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another key pressed meanwhile keeps it; after that it could get into another window."""

    def dead() -> None:
        raise OSError

    monkeypatch.setattr(keyboard, "connect", dead)

    def hold_two() -> None:
        with vm.holding(("ctrl",), keyboard.sleep):
            with contextlib.suppress(NotClickedError), vm.holding(("shift",), keyboard.sleep):
                keyboard.unanswered = True
                raise NotClickedError
            keyboard.unanswered = False
            vm.press("ret")
            assert len(keyboard.owed) == 1
            keyboard.breaks = QmpError("refused")

    with pytest.raises(QmpError, match="refused"):
        hold_two()
    assert keyboard.log[-3:] == ["-ctrl", "-shift", "-ctrl"]
    assert (keyboard.owed, keyboard.holds) == ([], 0)


def test_no_key_goes_down_for_a_click_that_is_given_up(vm: Vm, keyboard: Keyboard) -> None:
    def sleep(_seconds: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt), vm.holding(("shift",), sleep):
        pass
    assert keyboard.log == []


def test_nothing_goes_beside_a_whole_click(vm: Vm) -> None:
    with pytest.raises(ValueError, match="nothing goes beside it"):
        vm.click(Click(at=(1, 2)), double=True)
