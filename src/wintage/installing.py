"""Install a guest from its CD with nobody at the keyboard: ``wintage build``.

``installs/<machine>/install.toml`` tells what to lay out for the guest's own setup program: which
folders of the CD go onto the new hard disk, which files of ours go there and onto the boot floppy
(a copy of the one the CD boots from). The format is in docs/installs.md.

The guest is built as the run ``build`` of the machine, so all commands work on ``name@build``
meanwhile. It tells how far it is on its parallel port, and turns itself off in the end. Only then
the disk becomes the machine's own; a disk that is there already is never replaced.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import re
import tempfile
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from wintage import fat
from wintage.iso9660 import IsoError, open_iso
from wintage.machine import load_secrets
from wintage.pruning import owned
from wintage.qemu import LaunchError, running_pid, start
from wintage.qmp import QmpError
from wintage.tables import DefinitionError, Table
from wintage.throwaway import PRIVATE, discard, run_paths
from wintage.vm import connect

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

    from wintage.machine import Machine
    from wintage.qemu import MachinePaths
    from wintage.workspace import Workspace

BUILD = "build"  # the name of the run
DEFINITION = "install.toml"
PLACEHOLDER = re.compile(r"\{secret:([^{}]*)\}")
FLOPPY, DISK = "a:/", "c:/"
LOOK_EVERY = 1.0  # seconds
MUCH = 1024 * 1024  # bytes: no guest that installs itself says more
LAST_WORDS = 60.0  # seconds from the last message until the guest must have turned itself off


@dataclass(frozen=True)
class Answers:
    """A text of ours for the guest: a file next to install.toml, and where it goes."""

    text: str
    to: str  # "a:/CONFIG.SYS" or "c:/..."
    encoding: str


@dataclass(frozen=True)
class Install:
    """What install.toml says."""

    folder: Path
    copies: tuple[tuple[str, str], ...]  # a folder of the CD -> a folder of the hard disk
    answers: tuple[Answers, ...]
    not_on_floppy: tuple[str, ...]
    done: str  # what the guest says on its parallel port before it turns itself off
    failed: str
    timeout: float


def load_install(folder: Path) -> Install:
    """Read ``install.toml`` of a folder; every unknown field is an error."""
    file = folder / DEFINITION
    if not file.is_file():
        raise DefinitionError(f"nobody has written down how to install it: no {file}")
    with file.open("rb") as opened:
        top = Table(tomllib.load(opened), str(file))
    copies, answers = [], []
    for table in top.tables("copy"):
        copies.append((table.text("from", ""), _place(table, DISK).removeprefix(DISK)))
        table.finish()
    for table in top.tables("file"):
        to, encoding = _place(table, FLOPPY, DISK), table.text("encoding", "ascii")
        answers.append(Answers(table.text("text", ""), to, encoding))
        table.finish()
    install = Install(
        folder=folder,
        copies=tuple(copies),
        answers=tuple(answers),
        not_on_floppy=top.texts("not_on_floppy"),
        done=top.text("done", ""),
        failed=top.text("failed", ""),
        timeout=top.seconds("timeout", 7200),
    )
    top.finish()
    if not (install.done and install.failed):
        raise top.fail("`done` and `failed` are what the guest says on its parallel port")
    return install


def _place(table: Table, *drives: str) -> str:
    to = table.text("to", "")
    if not to.startswith(drives) or not PurePosixPath(to[len(FLOPPY) :]).name or "\\" in to:
        raise table.fail(f"`to` must be a path on {' or '.join(drives)}, with / in it")
    return to


def fill(text: str, secrets: Mapping[str, str], where: Path) -> str:
    """Put the owner's secrets in place of ``{secret:name}``; messages tell only names."""

    def value(found: re.Match[str]) -> str:
        name = found[1]
        if not secrets.get(name):
            raise DefinitionError(f'add `{name} = "..."` to [secrets] in {where}')
        return secrets[name]

    return PLACEHOLDER.sub(value, text)


def build(workspace: Workspace, machine: Machine, tell: Callable[[str], None]) -> Path:
    """Install a machine from its CD onto a new disk; return the disk. It takes an hour or so."""
    base = workspace.paths(machine)
    if machine.disk is None or not machine.parallel_file:
        raise DefinitionError(f"{machine.name} needs a [disk] and [ports] parallel_file = true")
    target = base.disk(machine.disk.file)
    if os.path.lexists(target):
        raise LaunchError(f"{machine.name} has a disk already: move {target} away first")
    install = load_install(workspace.installs_dir / machine.name)
    cdrom = workspace.cdrom(machine)
    if cdrom is None:
        raise DefinitionError(f"{machine.name} has no [cdrom] media to install from")
    secrets = load_secrets(workspace.local_toml)
    texts = _texts(install, secrets, workspace.local_toml)
    picture = base.scratch / f"{BUILD}-failed.png"
    picture.unlink(missing_ok=True)  # of another build
    paths = run_paths(base, BUILD)
    paths.folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        paths.folder.mkdir(mode=PRIVATE)
    except FileExistsError as error:
        what = f"{machine.name}@{BUILD}"
        raise LaunchError(f"{what} is there already (`wintage down {what}` deletes it)") from error
    with owned(paths.folder), _deleted_at_the_end(base, paths.folder):
        disk = paths.disk(machine.disk.file)
        floppy = lay_out(install, texts, cdrom, disk, machine.disk.size)
        tell("the disk and the boot floppy are ready")
        quiet = dataclasses.replace(machine, vnc_display=None)  # the base's display is not ours
        start(quiet, paths, cdrom=cdrom, floppy=floppy, boot_once="a")
        _follow(install, quiet, paths, picture, _without(secrets.values(), tell))
        _publish(disk, target)
    return target


@contextlib.contextmanager
def _deleted_at_the_end(base: MachinePaths, folder: Path) -> Iterator[None]:
    """Delete the run, unless ``wintage down`` has done it and another build is in its place."""
    ours = os.open(folder, os.O_RDONLY)  # while it is open, no other folder gets its number
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            if os.path.samestat(os.fstat(ours), folder.stat()):
                discard(base, BUILD)
        os.close(ours)


def _without(secrets: Iterable[str], tell: Callable[[str], None]) -> Callable[[str], None]:
    """Hide the owner's secrets in what the guest says: it has read our answers."""
    hidden = [secret for secret in secrets if secret]

    def told(line: str) -> None:
        for secret in hidden:
            line = line.replace(secret, "...")
        tell(line)

    return told


def _publish(disk: Path, target: Path) -> None:
    """Make the disk that of the machine; one that came there meanwhile is not replaced."""
    disk.chmod(0o600)  # the product key is on it
    try:
        os.link(disk, target)
    except FileExistsError:
        spare = target.with_name(f"{target.stem}-{time.strftime('%Y%m%d-%H%M%S')}{target.suffix}")
        os.link(disk, spare)
        raise LaunchError(f"{target} has come meanwhile: the installed disk is {spare}") from None


def _texts(install: Install, secrets: Mapping[str, str], local: Path) -> dict[Answers, bytes]:
    """Read our files as the guest wants them, before anything is made: they may be wrong."""
    texts = {}
    for answers in install.answers:
        file = install.folder / answers.text
        text = fill(file.read_text(encoding="utf-8"), secrets, local)
        try:
            texts[answers] = text.replace("\n", "\r\n").encode(answers.encoding)
        except (UnicodeError, LookupError):
            # Not the error's own text or cause: they may quote the line with the secret.
            raise DefinitionError(f"{file} cannot be written in {answers.encoding}") from None
    return texts


def lay_out(
    install: Install, texts: Mapping[Answers, bytes], cdrom: Path, disk: Path, size: str
) -> Path:
    """Make the hard disk and, next to it, the boot floppy; return the floppy."""
    floppy = disk.with_name("floppy.img")
    with (
        tempfile.TemporaryDirectory(dir=disk.parent) as scratch,
        open_iso(cdrom) as iso,
    ):
        floppy.write_bytes(iso.boot_floppy())
        if install.not_on_floppy:
            fat.delete(str(floppy), install.not_on_floppy)
        raw = Path(scratch, "disk.raw")
        partition = fat.make_disk(raw, size)
        room = raw.stat().st_size
        for number, (source, to) in enumerate(install.copies):
            folder = Path(scratch, f"copy{number}")
            folder.mkdir()
            for entry in iso.files(source):
                if "/" in entry.name or not entry.name:
                    raise IsoError(f"a file with a strange name in {source}")
                room -= entry.size
                if room < 0:
                    raise IsoError(f"the files do not fit on a disk of {size}")
                (folder / entry.name).write_bytes(iso.read(entry))
            fat.make_folders(partition, to)
            fat.put(partition, sorted(folder.iterdir()), to)
        for number, (answers, data) in enumerate(texts.items()):
            file = Path(scratch, f"text{number}")
            file.write_bytes(data)
            image = str(floppy) if answers.to.startswith(FLOPPY) else partition
            fat.put(image, [file], answers.to[len(FLOPPY) :])
        fat.run(["qemu-img", "convert", "-f", "raw", "-O", "qcow2", str(raw), str(disk)])
    return floppy


def _follow(
    install: Install,
    machine: Machine,
    paths: MachinePaths,
    picture: Path,
    tell: Callable[[str], None],
) -> None:
    """Tell what the guest says until it is done and off; else leave a picture of its screen."""
    deadline = time.monotonic() + install.timeout
    told: list[str] = []
    while True:
        gone = running_pid(paths) is None  # before the reading: these words are its last ones
        said = _said(paths)
        for line in said[len(told) :]:
            tell(line)
        if install.failed in said:
            raise LaunchError(f"setup failed{_photograph(machine, paths, picture)}")
        if install.done in said and install.done not in told:
            deadline = time.monotonic() + LAST_WORDS
        told = said
        if gone and install.done in said:
            return
        if gone:
            raise LaunchError(f"the machine turned itself off before it said {install.done!r}")
        if time.monotonic() > deadline:
            raise LaunchError(f"not done in time{_photograph(machine, paths, picture)}")
        time.sleep(LOOK_EVERY)


def _said(paths: MachinePaths) -> list[str]:
    """Return the whole lines that came out of the parallel port."""
    try:
        with paths.parallel_file.open("rb") as port:
            text = port.read(MUCH).decode("ascii", errors="replace")
    except FileNotFoundError:
        return []
    lines = text.replace("\r", "").split("\n")[:-1]
    return [line.strip() for line in lines if line.strip()]


def _photograph(machine: Machine, paths: MachinePaths, picture: Path) -> str:
    with contextlib.suppress(OSError, QmpError, ValueError):
        picture.parent.mkdir(parents=True, exist_ok=True)
        with connect(machine, paths) as vm:
            vm.screenshot(picture)
        return f": its screen is in {picture}"
    return ""
