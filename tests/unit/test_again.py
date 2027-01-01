"""A stopped run boots again from its own disk, with a stand-in for QEMU; no failure deletes it."""

# Value: protects=the work on a run's disk: every refusal and every failed start keeps the folder
# Value: fails_when=a stopped run cannot go on, goes on over changed disks, or is deleted by `up`
# Value: why_new=until now a run started once; seam=`start` and `stop`; no_claim=a real boot,
#   which test_throwaway_runs has

from __future__ import annotations

import json
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from wintage import again, targets, throwaway
from wintage.again import start_again
from wintage.cddrive import BEFORE, NOW, last_cd, note_cd
from wintage.journal import read_journal
from wintage.machine import Machine, parse_machine
from wintage.mcp_server import Cancel
from wintage.mcp_tools import Toolbox
from wintage.pointer import KNOWN as POINTER
from wintage.pruning import OWNER, owned
from wintage.qemu import LaunchError, MachinePaths
from wintage.targets import StartOptions, UsageError
from wintage.throwaway import Record, RunOptions, discard, discard_left, run_names, start_run
from wintage.workspace import Workspace

DEFINITION = '[qemu]\nmemory_mb = 16\n[disk]\nsize = "1M"\n'


class Qemu:
    """Which machines run, and how they were started."""

    def __init__(self) -> None:
        self.runs: dict[Path, int] = {}
        self.starts: list[dict[str, object]] = []
        self.error: BaseException | None = None

    def start(self, machine: Machine, paths: MachinePaths, **options: object) -> int:
        paths.scratch.mkdir(exist_ok=True)
        self.starts.append({"vnc": machine.vnc_display, **options})
        self.runs[paths.folder] = 42
        if self.error:
            raise self.error
        return 42

    def stop(self, paths: MachinePaths) -> bool:
        return self.runs.pop(paths.folder, None) is not None

    def pid(self, paths: MachinePaths) -> int | None:
        return self.runs.get(paths.folder)


@pytest.fixture
def qemu(monkeypatch: pytest.MonkeyPatch) -> Qemu:
    def create(layer: Path, _under: Path) -> None:
        layer.write_bytes(b"installed for ten minutes")

    fake = Qemu()
    monkeypatch.setattr(throwaway, "_emulator_version", lambda _machine: "QEMU 1")
    monkeypatch.setattr(throwaway, "_create_layer", create)
    monkeypatch.setattr(throwaway, "_disks_under", lambda layer: [layer.parents[2] / "disk.qcow2"])
    for module in (again, throwaway):
        monkeypatch.setattr(module, "start", fake.start)
        monkeypatch.setattr(module, "stop", fake.stop)
    for module in (again, throwaway, targets):
        monkeypatch.setattr(module, "running_pid", fake.pid)
    return fake


@pytest.fixture
def machine() -> Machine:
    return parse_machine("m", {"qemu": {"memory_mb": 16}, "disk": {"size": "1M"}})


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    (tmp_path / "machines").mkdir()
    (tmp_path / "machines" / "m.toml").write_text(DEFINITION, encoding="utf-8")
    return Workspace(tmp_path)


@pytest.fixture
def base(workspace: Workspace, machine: Machine) -> MachinePaths:
    paths = workspace.paths(machine)
    paths.folder.mkdir(parents=True)
    paths.disk("disk.qcow2").write_bytes(b"base")
    return paths


@pytest.fixture
def own_cd(tmp_path: Path) -> Path:
    file = tmp_path / "windows.iso"
    file.write_bytes(b"cd")
    return file


@pytest.fixture
def stopped(qemu: Qemu, machine: Machine, base: MachinePaths, own_cd: Path) -> MachinePaths:
    """Return the run ``r``: started with a CD, and then its guest switched itself off."""
    paths = start_run(machine, base, "r", RunOptions(cdrom=own_cd))
    qemu.runs.clear()
    qemu.starts.clear()
    return paths


def files(paths: MachinePaths) -> dict[str, bytes]:
    found = (file for file in paths.folder.rglob("*") if file.is_file())
    return {str(file.relative_to(paths.folder)): file.read_bytes() for file in found}


def put_disc(paths: MachinePaths, before: Path) -> Path:
    """Leave behind what ``put`` does."""
    disc = paths.scratch.resolve() / "put-1234.iso"
    disc.write_bytes(b"files")
    (paths.scratch / BEFORE).write_text(json.dumps(str(before)))
    (paths.scratch / NOW).write_text(json.dumps(str(disc)))
    return disc


def test_up_boots_a_stopped_run_from_its_own_disk(
    workspace: Workspace, qemu: Qemu, stopped: MachinePaths, own_cd: Path
) -> None:
    layer = stopped.disk("disk.qcow2").read_bytes()
    said = targets.bring_up(workspace, "m@r", StartOptions())
    assert "m@r runs again (pid 42)" in said
    assert "boots from its own disk" in said
    assert f"in the CD drive: {own_cd}" in said
    assert stopped.disk("disk.qcow2").read_bytes() == layer
    # No memory of a ready point, and the VNC display is asked for anew.
    assert qemu.starts == [{"vnc": None, "cdrom": own_cd, "boot_once": None}]


def test_the_tool_of_an_agent_boots_it_too(
    workspace: Workspace, qemu: Qemu, stopped: MachinePaths
) -> None:
    toolbox = Toolbox(workspace)
    with pytest.raises(LaunchError, match="without a ready point"):
        toolbox.up({"machine": "m@r", "ready": "desktop"}, Cancel())
    with pytest.raises(LaunchError, match="`wintage up m@r` boots it again"):
        toolbox.act({"machine": "m@r"}, Cancel())
    assert "m@r runs again" in str(toolbox.up({"machine": "m@r"}, Cancel()))
    assert stopped.folder in qemu.runs


def test_boot_and_vnc_options_hold_for_the_new_start(
    workspace: Workspace, qemu: Qemu, stopped: MachinePaths, tmp_path: Path
) -> None:
    other = tmp_path / "other.iso"
    other.write_bytes(b"other")
    put_disc(stopped, other)
    options = StartOptions(vnc=7, cdrom=other, boot_once="d")
    assert "VNC on 127.0.0.1:5907" in targets.bring_up(workspace, "m@r", options)
    assert qemu.starts == [{"vnc": 7, "cdrom": other, "boot_once": "d"}]
    assert last_cd(stopped, None) == (other, True)  # the CD of `put` is not in the drive any more
    assert Record.read(stopped.folder / "run.json").cd_file == other


def test_a_running_run_is_left_alone(
    workspace: Workspace, qemu: Qemu, stopped: MachinePaths
) -> None:
    qemu.runs[stopped.folder] = 7
    for options in (StartOptions(), StartOptions(ready="desktop")):
        with pytest.raises(LaunchError, match=r"m@r runs already: .*wintage down m@r"):
            targets.bring_up(workspace, "m@r", options)
    assert qemu.runs == {stopped.folder: 7}


def test_a_ready_point_is_refused_with_both_ways_out(
    workspace: Workspace, qemu: Qemu, stopped: MachinePaths
) -> None:
    before = files(stopped)
    with pytest.raises(LaunchError, match=r"`wintage up m@r` without .*`wintage down m@r` del"):
        targets.bring_up(workspace, "m@r", StartOptions(ready="desktop"))
    with pytest.raises(UsageError, match="no CD or boot options"):
        targets.bring_up(workspace, "m@r", StartOptions(ready="desktop", boot_once="d"))
    assert files(stopped) == before
    assert not qemu.starts


def test_the_cd_of_put_is_still_in_the_drive(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths, own_cd: Path
) -> None:
    disc = put_disc(stopped, own_cd)
    for _ in range(2):  # the second time the run's record knows no CD
        drive = start_again(machine, base, "r")
        assert str(drive) == "the files of the last `put`"
        assert qemu.starts[-1]["cdrom"] == disc
        # The next `put` deletes the file, and `ready` would miss it: the record has the own one.
        assert Record.read(stopped.folder / "run.json").cd_file == own_cd
        qemu.runs.clear()
    assert json.loads((stopped.scratch / BEFORE).read_text()) == str(own_cd)  # for `put --back`


@pytest.mark.parametrize(("now", "expected"), [("null", None), ('"/a.iso"', "/a.iso"), ("", "own")])
def test_the_last_change_of_the_cd_counts(
    stopped: MachinePaths, own_cd: Path, now: str, expected: str | None
) -> None:
    (stopped.scratch).mkdir(exist_ok=True)
    (stopped.scratch / NOW).write_text(now)
    found, sure = last_cd(stopped, own_cd)
    assert sure
    assert (str(found) if found else None) == (str(own_cd) if expected == "own" else expected)


def test_a_cd_that_changed_or_is_gone_does_not_cost_the_run(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths, own_cd: Path
) -> None:
    own_cd.write_bytes(b"another disc")
    assert start_again(machine, base, "r").cdrom == own_cd
    Record.read(stopped.folder / "run.json").check(machine, "")  # `ready` goes by the new one
    qemu.runs.clear()
    own_cd.unlink()
    drive = start_again(machine, base, "r")
    assert str(drive) == f"nothing, for the CD that was there is gone: {own_cd}"
    assert qemu.starts[-1]["cdrom"] is None


def test_a_cut_off_put_is_guessed_and_told(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths, own_cd: Path
) -> None:
    disc = put_disc(stopped, own_cd)
    (stopped.scratch / NOW).unlink()  # killed in between, or `put` by an older wintage
    drive = start_again(machine, base, "r")
    assert str(drive).startswith("the files of the last `put`, as far as can be told (`wintage put")
    assert qemu.starts[-1]["cdrom"] == disc  # `put --back` still knows the other one
    assert json.loads((stopped.scratch / BEFORE).read_text()) == str(own_cd)


def test_the_cd_from_before_put_is_not_taken_for_another(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths, own_cd: Path
) -> None:
    put_disc(stopped, own_cd)
    own_cd.write_bytes(b"replaced while the machine was off")  # no matter: it boots
    start_again(machine, base, "r")
    record = Record.read(stopped.folder / "run.json")
    record.check(machine, "")
    own_cd.write_bytes(b"replaced while the guest may have it")
    with pytest.raises(LaunchError, match=r"windows\.iso changed since"):  # so says `ready`
        record.check(machine, "")
    qemu.runs.clear()
    own_cd.unlink()
    known = Record.read(stopped.folder / "run.json").cdrom
    start_again(machine, base, "r")
    assert Record.read(stopped.folder / "run.json").cdrom == known


def test_a_change_of_the_cd_right_after_the_start_counts(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths, own_cd: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    def start(*args: object, **options: object) -> int:
        pid = qemu.start(*args, **options)  # type: ignore[arg-type]
        note_cd(stopped, str(own_cd))  # another command: `put --back`
        return pid

    put_disc(stopped, own_cd)
    monkeypatch.setattr(again, "start", start)
    start_again(machine, base, "r")
    assert last_cd(stopped, None) == (own_cd, True)


def test_what_was_known_of_the_memory_is_forgotten_and_of_the_disk_kept(
    machine: Machine, base: MachinePaths, stopped: MachinePaths
) -> None:
    for name in ("pointer.json", "proxy.json"):
        (stopped.folder / name).write_text("8118")
    start_again(machine, base, "r")
    assert not (stopped.folder / "pointer.json").exists()
    assert (stopped.folder / "proxy.json").exists()  # a setting of the browser, on the disk


def test_changed_disks_and_definitions_are_refused(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths
) -> None:
    before = files(stopped)
    bigger = replace(machine, qemu=replace(machine.qemu, memory_mb=32))
    with pytest.raises(
        LaunchError, match=r"changed since \(qemu\): m@r cannot start again, and stays"
    ):
        start_again(bigger, base, "r")
    base.disk("disk.qcow2").write_bytes(b"the base machine ran")
    with pytest.raises(LaunchError, match=r"disk\.qcow2 changed since or is gone: m@r cannot"):
        start_again(machine, base, "r")
    assert files(stopped) == before
    assert not qemu.starts


def test_a_newer_emulator_may_boot_the_disk(
    machine: Machine, base: MachinePaths, stopped: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(throwaway, "_emulator_version", lambda _machine: "QEMU 2")
    start_again(machine, base, "r")
    assert Record.read(stopped.folder / "run.json").hardware["emulator"] == "QEMU 2"


def test_a_run_without_its_disk_or_record_is_refused(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths
) -> None:
    (stopped.folder / "run.json").unlink()  # as of an install that was cut off
    with pytest.raises(LaunchError, match=r"cannot use .*run\.json.*`wintage down m@r` deletes"):
        start_again(machine, base, "r")
    stopped.disk("disk.qcow2").unlink()  # QEMU's start would make an empty one
    with pytest.raises(LaunchError, match="has no disk any more"):
        start_again(machine, base, "r")
    assert not qemu.starts


def test_a_run_is_not_started_beside_its_base_or_a_lost_qemu(
    machine: Machine,
    base: MachinePaths,
    qemu: Qemu,
    stopped: MachinePaths,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    qemu.runs[base.folder] = 7
    with pytest.raises(LaunchError, match="m itself runs"):
        start_again(machine, base, "r")
    qemu.runs.clear()
    monkeypatch.setattr(again, "answers", lambda _paths: True)
    with pytest.raises(LaunchError, match="does not tell its pid"):
        start_again(machine, base, "r")
    assert stopped.folder.is_dir()
    assert not qemu.starts


@pytest.mark.parametrize("error", [LaunchError("the VNC port is taken"), KeyboardInterrupt()])
def test_a_failed_start_leaves_the_run_as_it_was(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths, error: BaseException
) -> None:
    (stopped.folder / "pointer.json").write_text("[]")
    (stopped.folder / OWNER).touch()
    put_disc(stopped, stopped.folder)
    before = files(stopped)
    qemu.error = error
    with pytest.raises(type(error)):
        start_again(machine, base, "r", RunOptions(vnc_display=7))
    assert files(stopped) == before
    assert not qemu.runs  # a QEMU that came half-way up is stopped
    qemu.error = None
    start_again(machine, base, "r")


@pytest.mark.parametrize("last", [POINTER, NOW, OWNER])
def test_an_interrupt_between_the_steps_undoes_them_all(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths,
    monkeypatch: pytest.MonkeyPatch, last: str,
) -> None:  # fmt: skip
    for name in (POINTER, OWNER):
        (stopped.folder / name).write_text("old")
    put_disc(stopped, base.folder / "windows.iso")
    other = base.folder / "other.iso"
    other.write_bytes(b"other")
    before, unlink = files(stopped), Path.unlink
    replaced: list[Path | None] = []

    def interrupted(file: Path, *, missing_ok: bool = False) -> None:
        unlink(file, missing_ok=missing_ok)
        if file.name == last and not replaced:
            replaced.append(Record.read(stopped.folder / "run.json").cd_file)
            raise KeyboardInterrupt

    monkeypatch.setattr(Path, "unlink", interrupted)
    with pytest.raises(KeyboardInterrupt):
        start_again(machine, base, "r", RunOptions(cdrom=other))
    assert replaced == [other]  # it was after the new record had come
    assert files(stopped) == before
    assert not qemu.runs


def test_a_full_disk_does_not_cost_the_record(
    machine: Machine, base: MachinePaths, stopped: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(_record: Record, file: Path) -> None:
        file.write_text("{")
        raise OSError("No space left on device")

    before = files(stopped)
    monkeypatch.setattr(Record, "write", full)
    with pytest.raises(OSError, match="No space left"):
        start_again(machine, base, "r")
    assert files(stopped) == before


def test_of_two_starts_at_once_one_wins(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths
) -> None:
    said: list[str] = []

    def up() -> None:
        try:
            start_again(machine, base, "r")
            said.append("runs")
        except LaunchError as error:
            said.append(str(error)[:16])

    threads = [threading.Thread(target=up) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(said) == ["m@r runs already", "runs"]
    assert len(qemu.starts) == 1
    assert stopped.folder.is_dir()


def test_down_waits_for_the_start_and_a_deleted_run_is_told(
    machine: Machine, base: MachinePaths, qemu: Qemu, monkeypatch: pytest.MonkeyPatch,
    stopped: MachinePaths,
) -> None:  # fmt: skip
    down = threading.Thread(target=discard, args=(base, "r"))
    waited: list[bool] = []

    def start(*args: object, **options: object) -> int:
        down.start()
        down.join(0.2)
        waited.append(down.is_alive() and stopped.folder.is_dir())
        return qemu.start(*args, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(again, "start", start)
    start_again(machine, base, "r")
    down.join()
    assert waited == [True]
    assert run_names(base) == []
    assert not qemu.runs
    with pytest.raises(LaunchError, match="m@r was deleted just now"):
        start_again(machine, base, "r")


def test_the_run_of_a_test_is_its_own_until_the_test_is_dead(
    machine: Machine, base: MachinePaths, qemu: Qemu, stopped: MachinePaths
) -> None:
    with (
        owned(stopped.folder),
        pytest.raises(LaunchError, match="belongs to a test or a build that still runs"),
    ):
        start_again(machine, base, "r")
    assert not qemu.starts
    start_again(machine, base, "r")  # from now on it is a run of `up`
    assert not discard_left(base, "r")
    assert stopped.folder.is_dir()


def test_the_journal_tells_of_the_boot(
    workspace: Workspace, machine: Machine, base: MachinePaths, stopped: MachinePaths
) -> None:
    start_again(machine, base, "r")
    (entry,) = read_journal(stopped)
    assert (entry.did, entry.ok) == ({"up": "again"}, True)
    with pytest.raises(ValueError, match="no step to write down"):
        targets.draft_of(workspace, "m@r")


def test_others_tell_how_to_go_on(workspace: Workspace, qemu: Qemu, stopped: MachinePaths) -> None:
    stays = r"m@r is not running: .*`wintage up m@r` boots it .*`wintage down m@r` deletes it"
    with pytest.raises(LaunchError, match=stays), targets.running(workspace, "m@r"):
        pass
    with (
        pytest.raises(LaunchError, match=r"m@x is not running \(wintage up m@x\)"),
        targets.running(workspace, "m@x"),
    ):
        pass
    assert "m@r  stopped (throwaway; `wintage up m@r` boots it again" in targets.overview(workspace)
    qemu.runs[stopped.folder] = 7
    assert "boots it again" not in targets.overview(workspace)


def test_up_is_not_offered_where_it_cannot_work(
    workspace: Workspace, base: MachinePaths, stopped: MachinePaths
) -> None:
    def said() -> str:
        line = next(line for line in targets.overview(workspace).splitlines() if "m@r" in line)
        assert line == "  m@r  stopped (throwaway; `wintage down m@r` deletes it)"
        with pytest.raises(LaunchError) as error, targets.running(workspace, "m@r"):
            pass
        assert "wintage up" not in str(error.value)
        return str(error.value)

    with owned(stopped.folder):
        assert "not running: its machine has stopped. m@r belongs to a test" in said()
    disk = base.disk("disk.qcow2")
    disk.write_bytes(b"the base machine ran")
    assert "disk.qcow2 changed since" in said()
    (stopped.folder / "run.json").unlink()  # an install that was cut off
    assert "run.json" in said()


@pytest.mark.parametrize(
    "damage",
    [
        {"cdrom": {"size": 123}},
        {"cdrom": {}},
        {"cdrom": []},
        {"cdrom": {"file": 5, "size": 1, "mtime_ns": 1}},
        {"cdrom": "/a.iso"},
        {"disks": [{"file": "/a.qcow2"}]},
        {"disks": [5]},
        {"disks": {}},
        {"disks": None},
        {"hardware": []},
        {"hardware": None},
    ],
)
def test_a_damaged_record_does_not_hide_the_other_machines(
    workspace: Workspace, stopped: MachinePaths, damage: dict[str, object]
) -> None:
    file = stopped.folder / "run.json"
    file.write_text(json.dumps({**json.loads(file.read_text()), **damage}))
    assert "  m@r  stopped (throwaway; `wintage down m@r` deletes it)" in targets.overview(
        workspace
    )
    with pytest.raises(LaunchError, match=r"cannot use .*run\.json.*`wintage down m@r` deletes"):
        targets.bring_up(workspace, "m@r", StartOptions())


def test_a_run_that_is_gone_at_once_is_not_said_to_run(
    workspace: Workspace, qemu: Qemu, stopped: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def start_and_lose(*_args: object) -> None:
        qemu.runs.clear()

    monkeypatch.setattr(targets, "start_again", start_and_lose)
    assert stopped.folder.is_dir()
    with pytest.raises(LaunchError, match="m@r was started again, and has been stopped or"):
        targets.bring_up(workspace, "m@r", StartOptions())
