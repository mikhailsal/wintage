"""The wait commands at the command line: exit codes, refusals before acting, --shot, health."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

import pytest

from wintage import cli, cli_input
from wintage.acting import Step
from wintage.cli_wait import (
    EXIT_MACHINE,
    EXIT_USAGE,
    after_input,
    health,
    rest_for_shot,
    run_wait,
    spec_from_args,
)
from wintage.health import Probe, parse_registers
from wintage.png import RgbImage, decode_png, save_png
from wintage.qmp import QmpClosedError, QmpError
from wintage.vm import Vm
from wintage.waiting import (
    FailureSeenError,
    MachineStateError,
    WaitResult,
    WaitSpec,
    WaitTimeoutError,
)

if TYPE_CHECKING:
    from pathlib import Path

    from wintage.machine import Machine
    from wintage.qemu import MachinePaths
    from wintage.qmp import QmpClient

REAL_MODE = (
    "SS =0000 0\nCS =f000 000f0000\nESP=00001000 EIP=0000b5a8 EFL=00000246 HLT=0 CR0=00000010\n"
)
BLACK = RgbImage(4, 2, bytes(24))
WHITE = RgbImage(4, 2, b"\xff" * 24)


@dataclass
class FakeVm:
    """Just what the wait commands ask of a Vm."""

    outcome: WaitResult | Exception | None = None
    probes: list[Probe] = field(default_factory=list)
    frames: list[RgbImage] = field(default_factory=lambda: [BLACK])

    def status(self) -> str:
        return "running"

    def wait(
        self, _spec: WaitSpec, _reference: RgbImage | None = None, *_how: object
    ) -> WaitResult:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        assert self.outcome is not None
        return self.outcome

    def frame(self) -> RgbImage:
        return self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]

    def probe(self) -> Probe:
        return self.probes.pop(0)


def as_vm(fake: FakeVm) -> Vm:
    return cast("Vm", fake)


# Value: protects=exit codes 3 (timeout), 4 (machine stopped or hung) and 1 (other errors).
# Value: fails_when=main maps a wait failure to the wrong code or hides it from stderr.
# Value: why_new=no unit test calls main(); only the real-QEMU suite raises these errors.
# Value: seam=none; no_claim=which handler raised; the messages beyond their prefix.
@pytest.mark.parametrize(
    ("error", "code", "words"),
    [
        (
            WaitTimeoutError("not seen in 1 s", "a logo", None),
            3,
            "timeout: not seen in 1 s; a logo",
        ),
        (MachineStateError("the machine is paused"), 4, "the machine is paused"),
        (FailureSeenError("the screen shows 'E'", "E 5", None), 5, "the screen shows 'E'; E 5"),
        (QmpError("no QMP greeting"), 1, "no QMP greeting"),
        (ValueError("region 9,9,1,1 is outside the 4x2 screen"), 1, "outside"),
    ],
)
def test_main_maps_failures_to_exit_codes(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    code: int,
    words: str,
) -> None:
    def fail(_workspace: object, _args: argparse.Namespace) -> int:
        raise error

    monkeypatch.setattr(cli_input, "cmd_wait", fail)
    assert cli.main(["wait", "m", "--stable", "1"]) == code
    assert words in capsys.readouterr().err


def test_the_window_and_the_line_come_from_their_own_options() -> None:
    def spec(*options: str) -> WaitSpec | None:
        return spec_from_args(cli.build_parser().parse_args(["key", "m", "ret", *options]))

    assert spec("--highlighted", "b") == WaitSpec(highlighted="b")
    assert spec("--window", "a") == WaitSpec(window="a")


# Value: protects=a wait that cannot be built (bad regex, bad PNG, nothing asked) fails first.
# Value: fails_when=key/type press keys, or wait connects, before the options were validated.
# Value: why_new=waiting tests build WaitSpec directly; the argparse-to-spec step has none.
# Value: seam=none; no_claim=argparse help text; the exact wording of the messages.
@pytest.mark.parametrize(
    ("argv", "code", "words"),
    [
        (["wait", "m"], 2, "give a pattern"),
        (["wait", "m", "("], 2, "bad regular expression"),
        (["key", "m", "ret", "--text", "("], 2, "bad regular expression"),
        (["wait", "m", "Setup", "--region", "0,0,8,8"], 2, "region looks at pictures"),
        (["wait", "m", "x", "--fail-text", "("], 2, "bad regular expression"),
        (["key", "m", "ret", "--fail-text", "x"], 2, "goes with a wait"),
        (["wait", "m", "--change", "--image", "{tmp}/ok.png"], 2, "not several"),
        (["wait", "m", "--window", "("], 2, "bad regular expression"),
        (["key", "m", "ret", "--highlighted", "a", "--change"], 2, "not several"),
        (["type", "m", "x", "--image", "{tmp}/not.png"], 1, "not a PNG"),
        (["key", "m", "ret", "--stable", "-1"], 2, "stable must be 0 or more"),
        (["wait", "m", "x", "--hang-after", "nan"], 2, "hang_after must be 0 or more"),
        (["wait", "m", "x", "--hang-after", "-1"], 2, "hang_after must be 0 or more"),
    ],
)
def test_a_wait_that_cannot_be_built_fails_before_the_machine_is_touched(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    code: int,
    words: str,
) -> None:
    (tmp_path / "not.png").write_bytes(b"GIF89a")
    save_png(WHITE, tmp_path / "ok.png")
    root = ["--root", str(tmp_path)]  # an empty root: any machine lookup would fail differently
    assert cli.main(root + [a.format(tmp=tmp_path) for a in argv]) == code
    assert words in capsys.readouterr().err


# Value: protects=--shot saves a picture also when the wait times out, and then still fails.
# Value: fails_when=a timeout loses the screen for --shot, or a found image is reported wrongly.
# Value: why_new=the only coverage of run_wait is the real-QEMU suite, which never uses --shot.
# Value: seam=none; no_claim=stdout wording of a text wait; elapsed time formatting.
def test_run_wait_saves_the_screen_and_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = argparse.Namespace(shot=tmp_path / "s.png")
    spec = WaitSpec(image=BLACK)
    fake = FakeVm(WaitResult(WHITE, None, (3, 1), 1.5))
    assert run_wait(as_vm(fake), spec, args) == 0
    assert "found at 3,1 after 1.5 s" in capsys.readouterr().out
    assert decode_png((tmp_path / "s.png").read_bytes()) == WHITE

    late = FakeVm(WaitTimeoutError("late", "", WHITE), frames=[BLACK])
    args.shot = tmp_path / "late.png"
    with pytest.raises(WaitTimeoutError):
        run_wait(as_vm(late), spec, args)
    assert decode_png((tmp_path / "late.png").read_bytes()) == WHITE

    args.shot = tmp_path / "none.png"
    assert after_input(as_vm(FakeVm(frames=[BLACK])), Step(), args, None) == 0
    assert decode_png((tmp_path / "none.png").read_bytes()) == BLACK


def probe(when: float, ticks: int, status: str = "running") -> Probe:
    return Probe(when, status, ticks, parse_registers(REAL_MODE))


# Value: protects=`health` exits 0 for a live machine and 4 for a hung or stopped one.
# Value: fails_when=the verdict or the exit code of a hung machine is lost on the way out.
# Value: why_new=verdict() is unit-tested, but not the command that turns it into an exit code.
# Value: seam=none; no_claim=exact wording of the cpu and timer lines; the real sleep.
@pytest.mark.parametrize(
    ("last", "code", "words"),
    [
        (probe(2, 36), 0, "verdict: ok"),
        (probe(2, 0), EXIT_MACHINE, "verdict: hung"),
        (probe(2, 0, "paused"), EXIT_MACHINE, "verdict: paused: it stands still"),
    ],
)
def test_health_exit_code_follows_the_verdict(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    last: Probe,
    code: int,
    words: str,
) -> None:
    slept: list[float] = []
    monkeypatch.setattr("wintage.cli_wait.time.sleep", slept.append)
    fake = FakeVm(probes=[probe(0, 0), last], frames=[BLACK, WHITE])
    assert health(as_vm(fake), 2) == code
    assert slept == [2]
    out = capsys.readouterr().out
    assert words in out
    assert "changed in 0,0,4,2" in out


@pytest.mark.parametrize("seconds", ["0", "0.1", "-1", "nan", "inf", "x"])
def test_health_refuses_a_watch_too_short_to_see_the_timer_tick(
    seconds: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as told:
        cli.main(["health", "m", "--seconds", seconds])
    assert told.value.code == EXIT_USAGE
    assert "--seconds" in capsys.readouterr().err


class ClosedQmp:
    """A QMP connection whose QEMU has exited."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def execute(self, _command: str, _arguments: dict[str, object] | None = None) -> object:
        raise self.error


# Value: protects=QEMU exiting under a wait is reported as a stopped machine (exit code 4).
# Value: fails_when=a closed QMP socket leaks as a QmpError (code 1) or a traceback mid-wait.
# Value: why_new=only the real-QEMU suite could kill a machine, and it does not.
# Value: seam=none; no_claim=other QmpError causes keep their own message; timing.
@pytest.mark.parametrize(
    ("error", "words"),
    [
        (QmpClosedError("QEMU closed the QMP connection"), "QEMU exited"),
        (BrokenPipeError("pipe"), "QEMU exited"),
        (TimeoutError("timed out"), "QEMU does not answer"),
    ],
)
def test_qemu_exiting_during_a_wait_is_a_stopped_machine(error: Exception, words: str) -> None:
    qmp = cast("QmpClient", ClosedQmp(error))
    vm = Vm(cast("Machine", None), cast("MachinePaths", None), qmp)
    with pytest.raises(MachineStateError, match=words):
        vm.wait(WaitSpec(stable=1))


# Value: protects=a wait that times out by itself stays exit 3, though WaitTimeoutError is a
# Value: TimeoutError like a QMP read timeout (exit 4). fails_when=Vm.wait turns it into a hang.
# Value: why_new=the real-QEMU suite caught this once; units run before every push.
# Value: seam=none; no_claim=the timeout message.
def test_the_waits_own_timeout_stays_a_timeout() -> None:
    error = WaitTimeoutError("text 'x': not seen in 1 s", "", None)
    vm = Vm(cast("Machine", None), cast("MachinePaths", None), cast("QmpClient", ClosedQmp(error)))
    with pytest.raises(WaitTimeoutError):
        vm.wait(WaitSpec(stable=1))


class GoneVm(FakeVm):
    """A machine whose QEMU has exited: there is no screen left to take."""

    def status(self) -> str:
        raise QmpClosedError("QEMU closed the QMP connection")

    def frame(self) -> RgbImage:
        raise QmpClosedError("QEMU closed the QMP connection")


# Value: protects=--shot saves the last screen on exit 4 while QEMU still answers.
# Value: fails_when=a hang leaves no picture, or a gone QEMU turns exit 4 into another error.
# Value: why_new=test_run_wait_saves_the_screen_and_reports covers success and timeout only.
# Value: seam=none; no_claim=which screen a real hung guest shows.
def test_a_stopped_or_hung_machine_still_leaves_its_screen(tmp_path: Path) -> None:
    args = argparse.Namespace(shot=tmp_path / "hung.png")
    hung = FakeVm(MachineStateError("the machine is hung"), frames=[WHITE])
    with pytest.raises(MachineStateError, match="hung"):
        run_wait(as_vm(hung), WaitSpec(stable=1), args)
    assert decode_png((tmp_path / "hung.png").read_bytes()) == WHITE

    args.shot = tmp_path / "gone.png"
    gone = GoneVm(MachineStateError("the machine stopped: QEMU exited"))
    with pytest.raises(MachineStateError, match="QEMU exited"):
        run_wait(as_vm(gone), WaitSpec(stable=1), args)
    assert not args.shot.exists()


@pytest.mark.parametrize(
    "error",
    [
        WaitTimeoutError("late", "", WHITE),
        FailureSeenError("the screen shows 'E'", "E 5", WHITE),
        MachineStateError("the machine is hung"),
    ],
)
def test_a_picture_that_cannot_be_written_does_not_hide_the_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], error: Exception
) -> None:
    args = argparse.Namespace(shot=tmp_path / "no-such-folder" / "s.png")
    with pytest.raises(type(error)) as told:
        run_wait(as_vm(FakeVm(error)), WaitSpec(stable=1), args)
    assert told.value is error
    assert f"no picture in {args.shot}" in capsys.readouterr().err


def test_a_picture_cut_short_does_not_hide_the_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def cut_short() -> RgbImage:
        raise ValueError("a PPM cut short")

    args = argparse.Namespace(shot=tmp_path / "s.png")
    fake = FakeVm(MachineStateError("the machine is hung"))
    monkeypatch.setattr(fake, "frame", cut_short)
    with pytest.raises(MachineStateError, match="hung"):
        run_wait(as_vm(fake), WaitSpec(stable=1), args)


def test_a_machine_that_stops_before_its_picture_is_told_with_the_picture_there_is(
    tmp_path: Path,
) -> None:
    off, shot = FakeVm(MachineStateError("the machine stopped"), frames=[WHITE]), tmp_path / "s.png"
    with pytest.raises(MachineStateError):
        rest_for_shot(as_vm(off), Step(keys=("ret",)), shot, BLACK)
    assert decode_png(shot.read_bytes()) == WHITE
    rest_for_shot(as_vm(off), Step(keys=("ret",)), None, BLACK)  # else the wait would raise


def test_the_picture_saved_is_the_one_that_is_told_about(tmp_path: Path) -> None:
    """A moment later the next screen may be there, and the words would be about the old one."""
    args = argparse.Namespace(shot=tmp_path / "s.png")
    seen = WaitResult(WHITE, None, None, 1.0)
    vm = FakeVm(seen, frames=[BLACK])
    assert after_input(as_vm(vm), Step(keys=("ret",)), args, BLACK) == 0
    assert decode_png((tmp_path / "s.png").read_bytes()) == WHITE
