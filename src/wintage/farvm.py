"""A machine on another computer, for a test that runs on this one.

:class:`FarVm` is a :class:`~wintage.vm.Vm` whose QEMU is there. Whatever takes a file or many looks
at the screen goes over as one call, and only the answer comes back; the rest is done here, by
single commands of QMP. The other end is :mod:`wintage.session`; each machine has a connection of
its own.
"""

from __future__ import annotations

import contextlib
import subprocess
import tempfile
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, BinaryIO, cast

from wintage.discmaking import check_sources
from wintage.hosts import Host, HostError, no_answer
from wintage.parcel import NoParcelError, pack, receive
from wintage.qmp import QmpClient, QmpClosedError
from wintage.remote import Cargo
from wintage.serving import copy_bytes
from wintage.session import Answer, Call, Wanted
from wintage.vm import Vm

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from pathlib import Path

    from wintage.cddrive import Put
    from wintage.machine import Machine
    from wintage.qemu import MachinePaths

ENDING_S = 60.0  # to stop the machine there and delete it
# Methods of Vm that go over as one call. The others need no word here: they use these, or QMP.
AT_ONCE = (
    "_dump",
    "text_screen",
    "read_screen",
    "front",
    "probe",
    "whole_memory",
    "wait",
    "press",
    "type_text",
    "move_to",
    "pointer_place",
    "pointer_places",
    "press_button",
    "roll",
    "drag_to",
    "click",
    "perform",
    "go_through",
    "put_back",
    "go_on",
)


class Line:
    """The connection to the machine: a call goes over, its answer comes back."""

    def __init__(self, host: Host, process: subprocess.Popen[bytes]) -> None:
        """Talk to the ``wintage serve --session`` that this process of ssh has started."""
        self._host, self._process = host, process
        self._to = cast("BinaryIO", process.stdin)
        self._from = cast("BinaryIO", process.stdout)
        self._whole = True

    def ask(self, wanted: Wanted | Call, cargo: BinaryIO | None = None) -> Any:  # noqa: ANN401
        """Send a call and wait for what comes of it; an error there is raised here."""
        if not self._whole:
            raise QmpClosedError(f"the connection to the machine on {self._host.name} is over")
        data = pack(wanted)
        self._whole = False  # until the answer is here: Ctrl+C may come between
        try:
            self._to.write(data)
            if cargo is not None and isinstance(wanted, Call):
                copy_bytes(cargo, self._to, wanted.cargo)
            self._to.flush()
            answer = receive(self._from)
        except (EOFError, BrokenPipeError) as error:
            self._process.wait()
            raise no_answer(self._host, self._process.returncode, "serve --session") from error
        except NoParcelError as error:
            raise HostError(f"{self._host.name}: {error}") from error
        self._whole = True
        if not isinstance(answer, Answer):
            raise HostError(f"{self._host.name}: not an answer: {answer!r}")
        if answer.error is not None:
            raise answer.error
        return answer.value


class _FarQmp(QmpClient):
    """The QMP connection there."""

    def __init__(self, line: Line, socket_path: Path) -> None:
        super().__init__(socket_path)
        self._line = line

    def execute(self, command: str, arguments: Mapping[str, object] | None = None) -> object:
        """Run one command there."""
        return self._line.ask(Call("qmp.execute", (command, arguments)))

    def connect(self) -> None:
        """Connect again there."""
        self._line.ask(Call("qmp.connect"))

    def close(self) -> None:
        """Close it there."""
        self._line.ask(Call("qmp.close"))


class FarVm(Vm):
    """A running machine on another computer. Its ``paths`` are those of that computer."""

    def __init__(self, line: Line, machine: Machine, paths: MachinePaths) -> None:
        """Wrap the connection; prefer :func:`far_throwaway`."""
        super().__init__(machine, paths, _FarQmp(line, paths.qmp_socket))
        self._line = line

    def put(self, *files: Path) -> Put:
        """Give the guest files and folders of this computer, on a CD."""
        check_sources(files)
        cargo = Cargo()
        for file in files:
            cargo.read(file)
        with tempfile.TemporaryFile() as archive:
            cargo.pack(archive, mode="w:")
            size = archive.tell()
            archive.seek(0)
            call = Call("put", files, {}, cargo.folder, cargo.places(), size)
            put: Put = self._line.ask(call, cast("BinaryIO", archive))
        return put

    def save_memory(self, out: Path) -> None:
        """Refuse: the memory is of use only beside the machine's disk, and that stays there."""
        raise HostError(
            f"{out}: the memory of a machine is saved only on its own computer, for a ready point: "
            "use `wintage --host NAME ready` with a run of `wintage --host NAME up`"
        )


def _at_once(name: str) -> Callable[..., Any]:
    def method(self: FarVm, /, *args: object, **named: object) -> Any:  # noqa: ANN401
        return self._line.ask(Call(name, args, named))

    method.__name__, method.__doc__ = name, getattr(Vm, name).__doc__
    return method


for _name in AT_ONCE:
    setattr(FarVm, _name, _at_once(_name))


@contextmanager
def far_throwaway(host: Host, machine: str, ready: str | None = None) -> Iterator[FarVm]:
    """Run a throwaway machine on that computer for the length of a ``with`` block."""
    command = host.wintage("serve --session", shared=True)
    # In a session of its own: Ctrl+C is for us, and the machine is to be stopped after it.
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True
    ) as process:
        line = Line(host, process)
        try:
            definition, paths = line.ask(Wanted(machine, ready))
            yield FarVm(line, definition, paths)
        finally:
            with contextlib.suppress(BrokenPipeError):
                cast("BinaryIO", process.stdin).close()  # the end: the machine is deleted there
            try:
                process.wait(ENDING_S)
            except subprocess.TimeoutExpired:
                process.terminate()
