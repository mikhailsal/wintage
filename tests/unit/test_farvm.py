"""A test here, its machine on another computer.

The other computer is a folder of this one, ``ssh`` a script that runs the command there, and the
machine a stand-in that answers as :class:`wintage.vm.Vm` would.
"""

from __future__ import annotations

import contextlib
import inspect
import io
import os
import pickle
import sys
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from wintage import session
from wintage.acting import Step
from wintage.discmaking import DiscError
from wintage.farvm import AT_ONCE, FarVm, far_throwaway
from wintage.fontfiles import FontsMissingError
from wintage.hosts import Host, HostError
from wintage.parcel import SIGN, NoParcelError, pack, receive
from wintage.playing import RecipeFailedError
from wintage.png import RgbImage, read_png
from wintage.qemu import LaunchError
from wintage.qmp import QmpClosedError, QmpError
from wintage.session import Call, Wanted, hold
from wintage.vm import Vm
from wintage.waiting import FailureSeenError, WaitSpec, WaitTimeoutError
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Iterator

SEEN = RgbImage(4, 2, b"\1\2\3" * 8)
SSH = """\
#!/bin/sh
for last; do :; done
cd "$HOME/there" && exec sh -c "$last"
"""
OTHER = """
import contextlib, sys, time
from pathlib import Path
from wintage import cli, session, vm
from wintage.acting import Outcome
from wintage.cddrive import Put
from wintage.machine import load_machine
from wintage.playing import Played
from wintage.png import RgbImage
from wintage.qemu import LaunchError, machine_paths
from wintage.qmp import QmpError
from wintage.waiting import FailureSeenError, WaitTimeoutError

SEEN = RgbImage(4, 2, bytes((1, 2, 3)) * 8)

if Path("small-disk").exists():
    import resource, signal
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))

class FakeQmp:
    def execute(self, command, arguments=None):
        if command == "human-monitor-command":
            return "said " + arguments["command-line"]
        if command == "query-status":
            return {"status": "running"}
        raise QmpError(command)

class FakeVm:
    machine = load_machine(Path(MACHINES), "bios-only")
    paths = machine_paths(Path("var").absolute(), "bios-only")
    qmp = FakeQmp()
    def status(self):
        return "running"
    def _dump(self, suffix, command, **arguments):
        return b"P6 4 2 255\\n" + SEEN.pixels
    def wait(self, spec, reference=None):
        if spec.text == "long":
            Path("began").write_text("")
            time.sleep(60)
        if spec.text == "failure":
            raise FailureSeenError("it showed", "a menu", SEEN)
        raise WaitTimeoutError("not seen", f"{reference and reference.width}", SEEN)
    put = vm.Vm.put
    def go_through(self, recipe, values):
        said = f"{recipe.name} {values} {recipe.steps[0].wait.image.width}"
        return Played(ok=False, lines=(said,), outcome=Outcome(ok=False, message="", frame=SEEN))
    def read_screen(self, frame=None, page=None):
        raise OSError(2, "no fonts", "here")
    def drag_to(self, place):
        assert place == (3, 4)
    def press(self, combo):
        raise ZeroDivisionError("a bug") if combo == "esc" else UnknownError("strange")

class UnknownError(Exception):
    pass

def put(vm, files):
    names = [each.name for file in files for each in [file, *sorted(file.rglob("*"))]]
    return Put(tuple(names), sum(each.stat().st_size for each in files if each.is_file()), True)

@contextlib.contextmanager
def run_of(workspace, name, ready):
    if ready == "nowhere":
        raise LaunchError("no ready point 'nowhere'")
    try:
        yield FakeVm()
    finally:
        time.sleep(0.2)
        Path("deleted").write_text(str(sys.exc_info()[0]))

session.run_of, vm.put = run_of, put
sys.exit(cli.main())
"""
MACHINES = Path(__file__).resolve().parents[2] / "machines"


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    """Return the other computer; its home folder is ``there``."""
    for name in ("bin", "there"):
        (tmp_path / name).mkdir()
    ssh = tmp_path / "bin" / "ssh"
    ssh.write_text(SSH)
    ssh.chmod(0o755)
    (tmp_path / "there" / "other.py").write_text(f"MACHINES = {str(MACHINES)!r}\n{OTHER}")
    monkeypatch.setenv("PATH", f"{ssh.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path))
    return Host("server", f"{sys.executable} other.py")


@pytest.fixture
def vm(host: Host) -> Iterator[FarVm]:
    with far_throwaway(host, "win98se", "desktop") as running:
        yield running


def test_the_machine_answers_from_there(vm: FarVm, tmp_path: Path) -> None:
    assert vm.machine.name == "bios-only"
    assert vm.paths.folder == tmp_path / "there" / "var" / "bios-only"
    assert vm.status() == "running"
    assert vm.monitor("info") == "said info"
    assert vm.frame() == SEEN
    assert vm.screenshot(tmp_path / "seen.png") == (4, 2)
    assert read_png(tmp_path / "seen.png") == SEEN


def test_errors_there_are_errors_here_with_all_they_know(vm: FarVm) -> None:
    with pytest.raises(WaitTimeoutError, match="not seen; 4") as late:
        vm.wait(WaitSpec(text="never"), SEEN)
    assert (late.value.reason, late.value.frame) == ("not seen", SEEN)
    with pytest.raises(FailureSeenError, match="it showed; a menu") as failed:
        vm.wait_for_text("failure")
    assert (failed.value.frame, failed.value.screen) == (SEEN, None)
    with pytest.raises(QmpError, match=r"^eject$"):
        vm.qmp.execute("eject")
    with pytest.raises(FileNotFoundError, match="no fonts: 'here'"):
        vm.read_screen()
    with pytest.raises(ZeroDivisionError, match="a bug"):
        vm.press("esc")
    with pytest.raises(RuntimeError, match="UnknownError: strange"):
        vm.press("ret")
    assert vm.status() == "running", "the connection is of no use after an error"


def test_files_and_folders_go_to_the_guest_there(vm: FarVm, tmp_path: Path) -> None:
    (tmp_path / "Игра").mkdir()
    (tmp_path / "Игра" / "one.txt").write_text("1")
    (tmp_path / "two.txt").write_text("22")
    put = vm.put(tmp_path / "Игра", tmp_path / "two.txt")
    assert (put.names, put.size) == (("Игра", "one.txt", "two.txt"), 2)
    assert vm.status() == "running", "the archive was not read to its end"
    with pytest.raises(DiscError, match="no such file"):
        vm.put(tmp_path / "nothing")


def test_a_full_disk_there_is_told(host: Host, tmp_path: Path) -> None:
    (tmp_path / "there" / "small-disk").write_text("")
    big = tmp_path / "big.bin"
    big.write_bytes(os.urandom(3 << 20))
    with far_throwaway(host, "win98se") as vm:
        with pytest.raises(OSError, match="did not get to the other computer"):
            vm.put(big)
        assert vm.status() == "running"


def test_a_recipe_of_this_computer_is_played_there(vm: FarVm, tmp_path: Path) -> None:
    vm.screenshot(tmp_path / "ok.png")
    recipe = tmp_path / "go.toml"
    recipe.write_text('about = "Go"\n[[step]]\nuntil_image = "ok.png"\n')
    vm.pictures = tmp_path / "failed"
    with pytest.raises(RecipeFailedError, match=r"go \{\} 4") as failed:
        vm.play(recipe)
    assert failed.value.outcome.frame == SEEN
    assert read_png(tmp_path / "failed" / "go-failed.png") == SEEN


def test_the_memory_is_not_saved_under_a_name_of_this_computer(vm: FarVm, tmp_path: Path) -> None:
    with pytest.raises(HostError, match="only on its own computer"):
        vm.save_memory(tmp_path / "memory")
    assert vm.status() == "running"


def test_the_machine_is_gone_when_the_test_ends(host: Host, tmp_path: Path) -> None:
    with far_throwaway(host, "win98se") as vm:
        assert not (tmp_path / "there" / "deleted").exists()
    assert (tmp_path / "there" / "deleted").read_text() == "None"
    with pytest.raises((HostError, ValueError)):
        vm.status()


def test_a_call_nobody_waits_for_is_interrupted(
    host: Host, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(_reader: object) -> object:
        while not (tmp_path / "there" / "began").exists():
            time.sleep(0.01)
        raise KeyboardInterrupt

    began = time.monotonic()
    with pytest.raises(KeyboardInterrupt), far_throwaway(host, "win98se") as vm:  # noqa: PT012
        monkeypatch.setattr("wintage.farvm.receive", interrupted)
        try:
            vm.wait(WaitSpec(text="long"))
        except KeyboardInterrupt:
            with pytest.raises(QmpClosedError, match="is over"):  # an old answer may still come
                vm.status()
            raise
    assert time.monotonic() - began < 30
    assert "KeyboardInterrupt" in (tmp_path / "there" / "deleted").read_text()


def test_a_machine_that_does_not_start_says_why(
    host: Host, capfd: pytest.CaptureFixture[str]
) -> None:
    with (
        pytest.raises(LaunchError, match="no ready point 'nowhere'"),
        far_throwaway(host, "win98se", "nowhere"),
    ):
        pass
    assert capfd.readouterr().err == ""  # the end of the test interrupts nothing there


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("exit 1;", "gave no answer"),
        ("exit 255;", "no connection to server"),
        ("echo Welcome to this computer;", "no parcel of wintage, but b'Welcome to this"),
    ],
)
def test_a_computer_with_no_such_wintage_is_told(host: Host, command: str, message: str) -> None:
    with (
        pytest.raises(HostError, match=message),
        far_throwaway(Host(host.name, command), "win98se"),
    ):
        pass


def test_a_function_cannot_go(vm: FarVm) -> None:
    with pytest.raises(TypeError, match="a function cannot go to another computer: sleep"):
        vm.press("ret", time.sleep)
    with pytest.raises(TypeError, match="cannot go to another computer: Foreign"):
        vm.press(Foreign())  # type: ignore[arg-type]
    vm.drag_to((3, 4))
    assert vm.status() == "running"


def test_each_method_that_goes_over_is_one_of_the_machine() -> None:
    for name in AT_ONCE:
        assert inspect.isfunction(inspect.getattr_static(Vm, name)), name
        assert getattr(FarVm, name).__doc__ == getattr(Vm, name).__doc__


@dataclass(frozen=True)
class Foreign:
    """Not one of wintage's."""

    name: str = "x"


def test_only_plain_data_comes_out_of_a_parcel(tmp_path: Path) -> None:
    def through(value: object) -> object:
        file = tmp_path / "parcel"
        file.write_bytes(pack(value))
        with file.open("rb") as reader:
            got = receive(reader)
            with pytest.raises(EOFError):
                receive(reader)
        return got

    step = Step(keys=("ret",), wait=WaitSpec(image=SEEN, image_file=Path("a/b.png")))
    assert through([step, {"a": (1, 2.5, None, b"x")}]) == [step, {"a": (1, 2.5, None, b"x")}]
    assert isinstance(through(FontsMissingError("no fonts")), FontsMissingError)
    with pytest.raises(UnicodeEncodeError) as caught:
        "\u20ac".encode("cp866")
    assert str(through(caught.value)) == str(caught.value)


@pytest.mark.parametrize("bad", [Foreign(), Foreign, Step, os.stat_result, range(3)])
def test_what_the_other_end_would_refuse_does_not_go(bad: object) -> None:
    with pytest.raises(TypeError, match="cannot go to another computer"):
        pack(Call("wait", (bad,)))


@pytest.mark.parametrize(
    "crafted",
    [
        b"cos\nsystem\n(S'true'\ntR.",
        b"cwintage.parcel\n_made\n(S'os'\nS'stat_result'\n}tR.",
        b"cwintage.parcel\n_raised\n(S'builtins'\nS'eval'\n(S'1'\nt}tR.",
        b"cwintage.waiting\nWaitSpec\n(N}S'timeout'\nI1\nstb.",  # would set it for the class
    ],
)
def test_a_crafted_parcel_reaches_nothing_else(crafted: bytes) -> None:
    data = zlib.compress(crafted)
    parcel = io.BytesIO(SIGN + len(data).to_bytes(8) + data)
    with pytest.raises(pickle.UnpicklingError, match="has no place in a parcel"):
        receive(parcel)


def test_a_parcel_cut_short_is_told(tmp_path: Path) -> None:
    file = tmp_path / "parcel"
    whole = pack(Call("wait"))
    file.write_bytes(whole[:-1])
    with file.open("rb") as reader, pytest.raises(NoParcelError, match="was cut"):
        receive(reader)


def test_nothing_is_to_be_interrupted_once_an_answer_goes_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test may read it and end before the next line runs here: that is no broken call."""
    busy = [True]
    while_it_went: list[bool] = []

    class Machine:
        machine, paths = "m", "p"

        def status(self) -> str:
            assert busy[-1]
            return "running"

    class Writer(io.BytesIO):
        def write(self, _data: object, /) -> int:
            while_it_went.append(busy[-1])
            return 0

    @contextlib.contextmanager
    def run_of(_workspace: object, name: str, _ready: object) -> Iterator[Machine]:
        if name == "broken":
            raise LaunchError("no disk")
        yield Machine()

    @contextlib.contextmanager
    def own_streams() -> Iterator[tuple[io.BytesIO, Writer]]:
        yield io.BytesIO(asked), Writer()

    def note(_calls: object, *, now: bool) -> None:
        busy.append(now)

    monkeypatch.setattr(session, "run_of", run_of)
    monkeypatch.setattr(session, "own_streams", own_streams)
    monkeypatch.setattr(session._Calls, "busy", note)
    monkeypatch.setattr(os, "kill", lambda *_: None)
    for name, answers in (("good", 2), ("broken", 1)):
        asked = pack(Wanted(name, None)) + pack(Call("status"))
        while_it_went.clear()
        assert hold(Workspace(tmp_path)) == 0
        assert while_it_went == [False] * answers
