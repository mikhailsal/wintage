"""Turns: how long the guest runs, which keys are down then, and that it stands still after it."""

from __future__ import annotations

import contextlib
import time
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Self, cast

import pytest

from wintage import cli, cli_input, cli_turn, mcp_tools
from wintage.acting import Step, perform
from wintage.clicking import Click
from wintage.draft import write_draft
from wintage.image import sheet
from wintage.journal import Entry, Shown, step_fields
from wintage.mcp_server import Cancel, CancelledCallError
from wintage.mcp_tools import Toolbox
from wintage.mcp_turn import turn_step
from wintage.moves import Move
from wintage.png import RgbImage, read_png
from wintage.qemu import MachinePaths
from wintage.qmp import QmpClosedError, QmpError
from wintage.recipe import parse_recipe
from wintage.shownwords import Words
from wintage.tables import DefinitionError
from wintage.turns import Turn, awake, runs_on
from wintage.waiting import WaitResult, WaitSpec
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from wintage.vm import Vm


LOOSE = "THE MACHINE DOES NOT STAND STILL (running): a `turn` with no moves stops it"


class Game:
    """A machine with a clock of its own, which is also its QMP client."""

    def __init__(self, folder: Path = Path("none")) -> None:
        self.paths = MachinePaths(folder)
        self.state = "running"
        self.now = self.lived = 0.0  # our time, and the guest's
        self.log: list[str] = []
        self.unanswered = False
        self.holds = 0
        self.owed: list[object] = []
        self.busy = False  # the guest has not read the last key yet
        self.dies = False
        self.calls = 0
        self.cancelled_after = 1000

    @property
    def qmp(self) -> Game:
        return self

    def status(self) -> str:
        return self.state

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.calls += 1
        if self.calls > self.cancelled_after:
            raise CancelledCallError("cancelled")
        self.now += seconds
        if self.state == "running":
            self.lived += seconds

    def execute(self, command: str, events: list[dict[str, object]] | None = None) -> object:
        if self.dies and command == "input-send-event":
            raise QmpClosedError("gone")
        if command in ("cont", "stop"):
            self.state = "running" if command == "cont" else "paused"
            self.log.append(f"{command} {self.lived:.2f}")
            return {}
        assert self.state == "running", "QEMU refuses input to a machine that is paused"
        for event in cast("dict[str, list[dict[str, object]]]", events)["events"]:
            data = cast("dict[str, dict[str, str]]", event["data"])
            sign = "+" if data["down"] else "-"
            self.log.append(f"{sign}{data['key']['data']} {self.lived:.2f}")
        return {}

    def monitor(self, _command: str) -> str:
        return f"portb[0x0064] = 0x{0x1D if self.busy else 0x1C:x}\r\n"

    def close(self) -> None:
        self.log.append("close")

    def connect(self) -> None:
        self.unanswered = False

    def frame(self) -> RgbImage:
        """The picture shows the guest's time, in hundredths of a second."""
        self.now += 0.2  # to take it costs only our time
        return RgbImage(1, 1, round(self.lived * 100).to_bytes(3, "big"))

    def wait(self, _spec: WaitSpec, _reference: object, sleep: object) -> WaitResult:
        assert self.state == "running"
        assert sleep is not None
        self.sleep(1)
        return WaitResult(self.frame(), None, None, 1.0)


@pytest.fixture
def game(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Game:
    game = Game(tmp_path)
    monkeypatch.setattr(time, "monotonic", game.monotonic)
    return game


def times(frames: tuple[RgbImage, ...]) -> list[int]:
    return [int.from_bytes(frame.pixels, "big") for frame in frames]


@pytest.mark.parametrize(
    ("written", "keys", "seconds"),
    [
        ("up:0.5", ("up",), 0.5),
        (" left-up:2 ", ("left", "up"), 2),
        ("ctrl", ("ctrl",), 0.1),
        (":0.3", (), 0.3),
    ],
)
def test_a_move_is_keys_and_seconds(written: str, keys: tuple[str, ...], seconds: float) -> None:
    assert Move.parse(written) == Move(keys, seconds)


@pytest.mark.parametrize(
    "written", ["", "up:", "up:0", "up:-1", "up:nan", "up:inf", "up:61", "nokey:1", "ф:1", "up:x"]
)
def test_a_bad_move_is_refused_before_the_machine_is_touched(written: str) -> None:
    if written:
        with pytest.raises(ValueError, match=r"move|key"):
            Step(turn=Turn(("up:1", written)))


@pytest.mark.parametrize(
    ("moves", "frames"), [(("up:40", "up:21"), 1), (("up",), 0), (("up",), 10), ((), 2)]
)
def test_a_turn_has_its_limits(moves: tuple[str, ...], frames: int) -> None:
    with pytest.raises(ValueError, match=r"at most|frames"):
        Turn(moves, frames)


def test_a_turn_is_a_step_of_its_own() -> None:
    turn = Turn(("up",))
    for other in (
        {"keys": ("ret",)},
        {"text": "a"},
        {"click": Click("OK")},
        {"wheel": 1},
        {"wait": WaitSpec(stable=1)},
    ):
        with pytest.raises(ValueError, match="step of its own"):
            Step(turn=turn, **other)


def test_the_guest_lives_only_while_the_moves_last(game: Game) -> None:
    turn = Step(turn=Turn(("up:0.3", ":0.2", "left-ctrl")))
    outcome = perform(cast("Vm", game), turn, game.sleep)
    assert game.log == [
        "cont 0.00",
        "+up 0.00",
        "-up 0.30",
        "+left 0.50",
        "+ctrl 0.50",
        "-ctrl 0.60",
        "-left 0.60",
        "stop 0.60",
    ]
    assert outcome.ok
    assert (
        outcome.message == "0.6 s of its time went by; the machine stands still until the next turn"
    )
    assert times(outcome.frames) == [60]
    game.sleep(100)  # its driver thinks
    assert times(perform(cast("Vm", game), turn, game.sleep).frames) == [120]


def test_pictures_are_taken_evenly_with_the_keys_still_down(game: Game) -> None:
    outcome = perform(cast("Vm", game), Step(turn=Turn(("up:0.4", "x:0.4"), 4)), game.sleep)
    assert times(outcome.frames) == [20, 40, 60, 80]
    assert game.log.count("+up 0.00") == game.log.count("-up 0.40") == 1
    assert game.log[-1] == "stop 0.80"


def test_there_are_as_many_pictures_as_asked_for_on_a_busy_computer(game: Game) -> None:
    def late(seconds: float) -> None:
        game.sleep(seconds + 0.1)

    outcome = perform(cast("Vm", game), Step(turn=Turn(("up:0.05",), 4)), late)
    assert times(outcome.frames) == [11, 11, 11, 11]


def test_the_keys_go_up_when_the_connection_breaks_at_a_picture(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    lost, execute, connect = [False], game.execute, game.connect

    def frame() -> RgbImage:
        if game.state == "paused":
            lost[0] = True
            raise QmpClosedError("gone")
        return Game.frame(game)

    def sent(command: str, events: list[dict[str, object]] | None = None) -> object:
        if lost[0]:
            raise QmpClosedError("not connected")
        return execute(command, events)

    def again() -> None:
        lost[0] = False
        connect()

    for name, fake in (("frame", frame), ("execute", sent), ("connect", again)):
        monkeypatch.setattr(game, name, fake)
    outcome = perform(cast("Vm", game), Step(turn=Turn(("up:0.4",), 2)), game.sleep)
    assert not outcome.ok
    assert game.log[-4:] == ["close", "cont 0.20", "-up 0.20", "stop 0.20"]


def test_a_key_that_is_down_comes_again_as_from_a_keyboard(game: Game) -> None:
    perform(cast("Vm", game), Step(turn=Turn(("shift-up:0.75",))), game.sleep)
    assert [each for each in game.log if each.startswith("+")] == [
        "+shift 0.00",
        "+up 0.00",
        "+up 0.50",
        "+up 0.60",
        "+up 0.70",
    ]
    game.log.clear()
    game.busy = True  # one more would be dropped, or come after the key went up
    perform(cast("Vm", game), Step(turn=Turn(("up:0.75",))), game.sleep)
    assert len([each for each in game.log if each.startswith("+")]) == 1


def test_a_turn_without_moves_only_stops_it_and_go_on_lets_it_run(game: Game) -> None:
    for _ in range(2):  # the second one does not let it run for a moment
        stopped = perform(cast("Vm", game), Step(turn=Turn()), game.sleep)
        assert game.log.pop() == "stop 0.00"
        assert not game.log
    assert (game.state, stopped.message) == (
        "paused",
        "0 s of its time went by; the machine stands still until the next turn",
    )
    gone_on = perform(cast("Vm", game), Step(turn=Turn(go_on=True)), game.sleep)
    assert (game.state, gone_on.message) == (
        "running",
        "0 s of its time went by; the machine runs on",
    )
    perform(cast("Vm", game), Step(turn=Turn(("up",), go_on=True)), game.sleep)
    assert game.state == "running"


@pytest.mark.parametrize("still", [True, False])
def test_a_wait_lets_a_machine_that_stands_still_run_meanwhile(game: Game, still: bool) -> None:  # noqa: FBT001
    game.state = "paused" if still else "running"
    outcome = perform(cast("Vm", game), Step(wait=WaitSpec(stable=1)), game.sleep)
    assert outcome.ok
    assert game.state == ("paused" if still else "running")
    assert outcome.message.endswith("; the machine stands still again") == still
    assert outcome.frame is not None
    assert times((outcome.frame,)) == [100]
    game.log.clear()
    perform(cast("Vm", game), Step(), game.sleep)  # a mere look
    assert game.log == []


def test_a_machine_that_refuses_to_stop_is_not_told_to_stand_still(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    execute = game.execute

    def refuse(command: str, events: list[dict[str, object]] | None = None) -> object:
        if command == "stop":
            raise QmpError("refused")
        return execute(command, events)

    monkeypatch.setattr(game, "execute", refuse)
    game.state = "paused"
    outcome = perform(cast("Vm", game), Step(wait=WaitSpec(stable=1)), game.sleep)
    assert outcome.message.endswith(f"; {LOOSE}")
    assert "stands still again" not in outcome.message


def test_a_machine_that_gives_no_answer_is_not_told_to_stand_still(
    game: Game, monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone() -> str:
        raise QmpClosedError("gone")

    monkeypatch.setattr(game, "status", gone)
    assert runs_on(cast("Vm", game)) == "NOT KNOWN if the machine stands still again: gone"


def test_a_cancelled_turn_lets_the_keys_go_and_stops(game: Game) -> None:
    game.cancelled_after = 0
    with pytest.raises(CancelledCallError):
        perform(cast("Vm", game), Step(turn=Turn(("up:1",))), game.sleep)
    assert game.log == ["cont 0.00", "+up 0.00", "-up 0.00", "stop 0.00"]


def test_an_unanswered_command_does_not_keep_the_machine_running(game: Game) -> None:
    game.state = "paused"
    with contextlib.suppress(KeyboardInterrupt), awake(cast("Vm", game), still=True):
        game.unanswered = True
        raise KeyboardInterrupt
    assert game.log == ["cont 0.00", "close", "stop 0.00"]


def test_a_machine_that_is_gone_or_never_ran_is_an_outcome(game: Game) -> None:
    game.dies = True
    gone = perform(cast("Vm", game), Step(turn=Turn(("up",))), game.sleep)
    assert not gone.ok
    assert gone.message.startswith("MACHINE STOPPED OR HUNG")
    game.state = "shutdown"
    never = perform(cast("Vm", game), Step(turn=Turn(("up",))), game.sleep)
    assert "not running (shutdown)" in never.message


def test_a_sheet_puts_pictures_in_rows() -> None:
    def dot(value: int) -> RgbImage:
        return RgbImage(1, 1, bytes([value]) * 3)

    assert sheet([dot(7)]) == dot(7)
    whole = sheet([dot(1), dot(2), dot(3)])
    assert (whole.width, whole.height) == (6, 6)
    rows = [whole.pixels[y * 18 : (y + 1) * 18 : 3] for y in range(6)]
    white = b"\xff" * 4
    assert rows == [b"\1" + white + b"\2", *[b"\xff" * 6] * 4, b"\3" + white + b"\0"]
    tall = sheet([RgbImage(1, 2, bytes(6)), RgbImage(2, 1, b"\1" * 6)])
    assert (tall.width, tall.height) == (8, 2)


def test_recipes_know_turns() -> None:
    def steps(text: str) -> tuple[Step, ...]:
        return parse_recipe("r", tomllib.loads(f'about = "a"\n[[step]]\n{text}'), Path()).steps

    assert steps('turn = ["up:0.5"]\ngo_on = true') == (Step(turn=Turn(("up:0.5",), go_on=True)),)
    assert steps("turn = []") == (Step(turn=Turn()),)
    for wrong, words in (
        ('turn = ["up:0"]', "bad move"),
        ('turn = ["up"]\nstable = 1', "only go_on"),
        ('go_on = true\nkeys = ["a"]', "only go_on"),
    ):
        with pytest.raises(DefinitionError, match=words):
            steps(wrong)


def test_turns_one_after_another_are_one_step_of_a_draft() -> None:
    def entry(turn: Turn, *, ok: bool = True) -> Entry:
        return Entry(step_fields(Step(turn=turn)), ok, "said", Shown("a"), Shown("b"))

    def drafted(*entries: Entry) -> list[dict[str, object]]:
        nothing = Words((), lambda _pattern: False, (), (), lambda _pattern: False)
        data = tomllib.loads(write_draft("m@r", entries, lambda _shown: nothing))
        parse_recipe("draft", data, Path())
        return cast("list[dict[str, object]]", data["step"])

    up, end = Turn(("up:0.5",)), Turn(("x",), go_on=True)
    assert drafted(entry(up), entry(up), entry(end)) == [
        {"turn": ["up:0.5", "up:0.5", "x"], "go_on": True}
    ]
    assert len(drafted(entry(end), entry(up))) == 2
    assert len(drafted(entry(up, ok=False), entry(up))) == 2
    assert len(drafted(entry(Turn(("up:40",))), entry(Turn(("up:40",))))) == 2
    late = Entry({"until_text": "Won"}, False, "TIMEOUT", None, None)  # noqa: FBT003
    assert len(drafted(entry(up), late, entry(up))) == 2  # the guest ran on in between
    look = Entry({"until_text": "Won"}, True, "", None, None)  # noqa: FBT003
    assert drafted(entry(up), look) == [{"turn": ["up:0.5"]}, {"until_text": "Won"}]


class _Running:
    """``running`` that gives the game."""

    def __init__(self, game: Game) -> None:
        self.game = game

    def __call__(self, _workspace: object, _name: str) -> _Running:
        return self

    def __enter__(self) -> Game:
        return self.game

    def __exit__(self, *_error: object) -> None:
        return None


@pytest.fixture
def quick(game: Game, monkeypatch: pytest.MonkeyPatch) -> Game:
    monkeypatch.setattr(time, "sleep", game.sleep)
    for module in (cli_turn, mcp_tools):
        monkeypatch.setattr(module, "running", _Running(game))
        monkeypatch.setattr(module, "recording", lambda _vm, _fields: _Recorded())
    monkeypatch.setattr(cli_turn, "perform", lambda vm, step: perform(vm, step, game.sleep))
    return game


class _Recorded:
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_error: object) -> None:
        return None

    def take(self, _outcome: object) -> None:
        return None


def test_the_command_saves_all_pictures_as_one(
    quick: Game, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, shot = ["--root", str(tmp_path)], tmp_path / "s.png"
    turn = ["turn", "m", "up:0.4", "--frames", "2", "--shot", str(shot)]
    assert cli.main(root + turn) == 0
    assert read_png(shot).width == 6
    assert "stands still" in capsys.readouterr().out
    assert cli.main([*root, *turn, "--region", "5,5,9,9"]) == 0  # the moves are made
    assert "NO PICTURE" in capsys.readouterr().err
    assert cli.main([*root, "turn", "m", "--go-on"]) == 0
    assert quick.state == "running"
    quick.state = "shutdown"
    assert cli.main([*root, "turn", "m"]) == 4
    capsys.readouterr()
    for wrong, words in (
        (["up:x"], "bad move"),
        (["up", "--frames", "2"], "--shot"),
        (["--region", "0,0,1,1"], "--shot"),
    ):
        assert cli.main([*root, "turn", "m", *wrong]) == 2
        assert words in capsys.readouterr().err


def test_other_commands_let_it_run_meanwhile_and_show_where_it_stands(
    quick: Game, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def press(combo: str, _sleep: object, _seconds: float) -> None:
        quick.log.append(f"{combo} while {quick.state}")

    monkeypatch.setattr(quick, "press", press, raising=False)
    monkeypatch.setattr(
        quick, "wait", lambda spec, reference, _sleep=0: Game.wait(quick, spec, reference, 0)
    )
    monkeypatch.setattr(cli_input, "running", _Running(quick))
    monkeypatch.setattr(cli_input, "recording", lambda _vm, _fields: _Recorded())
    quick.state, shot = "paused", tmp_path / "s.png"
    words = ["--root", str(tmp_path), "key", "m", "ret"]
    assert cli.main(words) == 0
    assert quick.log == ["cont 0.00", "ret while running", "stop 0.00"]
    words += ["--shot", str(shot)]
    assert cli.main(words) == 0
    assert quick.log[3:] == ["cont 0.00", "ret while running", "stop 0.00"]  # no game goes on
    assert times((read_png(shot),)) == [0]
    told = capsys.readouterr().out.splitlines()
    assert len(told) == 3  # the first one is of the command with no picture
    assert told[0] == told[1]
    assert told[0].startswith("the keys are pressed: do not repeat it. The machine stands still")
    assert "`turn m :0.3`" in told[0]
    assert cli.main([*words, "--change"]) == 0
    told = capsys.readouterr().out.splitlines()
    assert told[-1] == "the machine stands still again"
    assert not any("do not repeat" in line for line in told)  # the wait has seen to it
    assert times((read_png(shot),)) == [100]
    assert quick.log[-1] == "stop 1.00"
    assert quick.state == "paused"
    quick.state = "running"
    assert cli.main(words) == 0  # what the key does is waited for, and then that it is done
    out = capsys.readouterr().out
    assert "came to rest" in out
    assert "stands still" not in out
    monkeypatch.setattr(quick, "execute", lambda *_: {})  # `cont` was taken, no `stop` is
    for more, states in (
        ([], ["paused", "running"]),
        (["--change"], ["paused", "running", "running"]),  # refused after the key
        (["--change"], ["paused", "paused", "paused", "running"]),  # and after the wait
    ):
        monkeypatch.setattr(quick, "status", iter(states).__next__)
        assert cli.main([*words[:5], *more]) == 0
        out = capsys.readouterr().out
        assert LOOSE in out
        assert "stands still again" not in out
    assert times((read_png(shot),)) == [300]


def test_the_tool_returns_every_picture_in_order(quick: Game, tmp_path: Path) -> None:
    class Quick(Cancel):
        def sleep(self, seconds: float) -> None:
            quick.sleep(seconds)

    toolbox = Toolbox(Workspace(tmp_path))
    told = toolbox.turn({"machine": "m", "moves": ["up:0.4"], "frames": 2}, Quick())
    assert [each["type"] for each in told] == ["text", "image", "image"]
    assert quick.state == "paused"
    shot = tmp_path / "all.png"
    asked = {"machine": "m", "moves": ["up"], "frames": 2, "save_to": str(shot)}
    toolbox.turn(asked, Quick())
    assert read_png(shot).width == 6  # all of them


def test_the_tool_understands_its_arguments() -> None:
    assert turn_step({"machine": "m"}) == Step(turn=Turn())
    asked = {"moves": ["up"], "frames": 3, "go_on": True}
    assert turn_step(asked) == Step(turn=Turn(("up",), 3, go_on=True))
