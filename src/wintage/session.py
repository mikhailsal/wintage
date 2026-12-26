"""The other end of a test that runs on another computer: one throwaway machine held for it.

``wintage serve --session`` starts the machine and then does what comes in on its standard input,
call by call (:mod:`wintage.farvm` sends them). When the input ends, by the end of the test or of
the connection, a call that still runs is interrupted, and the machine is stopped and deleted.
"""

from __future__ import annotations

import os
import queue
import signal
import tarfile
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from wintage.carried import Carried, carrying
from wintage.parcel import pack, receive
from wintage.serving import INTERRUPTED
from wintage.streams import own_streams
from wintage.throwaway import RunOptions, throwaway

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from contextlib import AbstractContextManager

    from wintage.vm import Vm
    from wintage.workspace import Workspace

COPY = 1 << 20


@dataclass(frozen=True)
class Wanted:
    """The machine a test asks for."""

    machine: str
    ready: str | None


@dataclass(frozen=True)
class Call:
    """A method of the machine to call. If files go along, an archive of ``cargo`` bytes follows."""

    method: str
    args: tuple[object, ...] = ()
    named: Mapping[str, object] = field(default_factory=dict)
    folder: str = "/"
    places: Mapping[str, str] = field(default_factory=dict)  # the user's name -> the archive's
    cargo: int = 0


@dataclass(frozen=True)
class Answer:
    """What came of it."""

    value: object = None
    error: Exception | None = None


def run_of(workspace: Workspace, name: str, ready: str | None = None) -> AbstractContextManager[Vm]:
    """Return a throwaway machine for the length of a ``with`` block."""
    machine = workspace.machine(name)
    cdrom = None if ready else workspace.cdrom(machine)
    options = RunOptions(ready=ready, cdrom=cdrom)
    return throwaway(machine, workspace.paths(machine), options)


class _Calls:
    """The calls as they come in. A thread reads them, so the end is noticed at once."""

    def __init__(self, reader: BinaryIO, folder: Path) -> None:
        self._reader, self._folder = reader, folder
        self._waiting: queue.SimpleQueue[tuple[Call, Path] | None] = queue.SimpleQueue()
        self._guard = threading.Lock()
        self._busy = False
        self._ended = False

    def begin(self) -> None:
        """Start to read."""
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        try:
            for number in range(1 << 62):
                call = receive(self._reader)
                if not isinstance(call, Call):
                    raise TypeError(f"not a call: {call!r}")
                folder = self._folder / str(number)
                if call.cargo:
                    self._unload(call.cargo, folder)
                self._waiting.put((call, folder))
        except EOFError:
            pass  # the test is over
        finally:
            with self._guard:
                self._ended = True
                if self._busy:  # nobody waits for its answer
                    os.kill(os.getpid(), signal.SIGINT)
            self._waiting.put(None)

    def _unload(self, size: int, folder: Path) -> None:
        with tempfile.TemporaryFile(dir=self._folder) as file:
            while size:
                part = self._reader.read(min(size, COPY))
                if not part:
                    raise EOFError
                file.write(part)
                size -= len(part)
            file.seek(0)
            with tarfile.open(fileobj=file, mode="r:") as archive:
                archive.extractall(folder, filter="data")  # nothing outside of the folder

    def busy(self, *, now: bool) -> None:
        """Say whether something is being done that the end of the input is to interrupt."""
        with self._guard:
            if now and self._ended:
                raise KeyboardInterrupt
            self._busy = now

    def __iter__(self) -> Iterator[tuple[Call, Path]]:
        """Return them one after another, until the end."""
        while (each := self._waiting.get()) is not None:
            yield each


def _method(vm: Vm, name: str) -> Callable[..., object]:
    """Return a method of the machine, or of something in it: ``qmp.execute``."""
    target: object = vm
    for part in name.split("."):
        target = getattr(target, part)
    if not callable(target):
        raise TypeError(f"{name} is no method")
    return target


def _do(vm: Vm, call: Call, folder: Path) -> bytes:
    """Call the method, return the parcel with what came of it."""
    copies = {name: folder / place for name, place in call.places.items()}
    try:
        with carrying(Carried(call.folder, copies)):
            return pack(Answer(_method(vm, call.method)(*call.args, **call.named)))
    except Exception as error:  # noqa: BLE001 - the test gets it, whatever it is
        try:
            return pack(Answer(error=error))
        except TypeError:  # it holds something that cannot go
            return pack(Answer(error=RuntimeError(f"{type(error).__name__}: {error}")))


def hold(workspace: Workspace) -> int:
    """Start the machine that is asked for and do the calls, until the input ends."""
    with own_streams() as (reader, writer), tempfile.TemporaryDirectory(prefix="wintage-") as name:
        wanted = receive(reader)
        if not isinstance(wanted, Wanted):
            raise TypeError(f"no machine, but {wanted!r}")
        calls = _Calls(reader, Path(name))
        calls.busy(now=True)
        calls.begin()
        try:
            _hold(workspace, wanted, calls, writer)
        except KeyboardInterrupt:
            return INTERRUPTED
        except BrokenPipeError:
            return 1
    return 0


def _hold(workspace: Workspace, wanted: Wanted, calls: _Calls, writer: BinaryIO) -> None:
    started = False
    try:
        with run_of(workspace, wanted.machine, wanted.ready) as vm:
            started = True
            try:
                writer.write(pack(Answer((vm.machine, vm.paths))))
                writer.flush()
                calls.busy(now=False)
                for call, folder in calls:
                    calls.busy(now=True)
                    answer = _do(vm, call, folder)
                    writer.write(answer)
                    writer.flush()
                    calls.busy(now=False)
            finally:  # nothing is to interrupt what stops and deletes the machine
                calls.busy(now=False)
    except Exception as error:
        if started:
            raise
        calls.busy(now=False)  # the test ends as soon as it reads this
        writer.write(pack(Answer(error=error)))
        writer.flush()
