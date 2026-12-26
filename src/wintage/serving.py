"""The other end of ``wintage --host``: run one command for a user at another computer.

``wintage serve`` gets on its standard input a line of JSON (the words of the command, the user's
folder, the names of the files) and then the files the command reads, as a tar archive. On its
standard output it answers with parts, each a line of JSON and as many bytes as that says:
what the command prints, as it comes; the files it wrote; its exit code. Nothing stays behind.

The input stays open while the command is wanted. When it ends early, the user has pressed Ctrl+C
or the connection is lost, and the command is interrupted as by Ctrl+C.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import sys
import tarfile
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from wintage.carried import Carried, carrying
from wintage.streams import own_streams

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from _typeshed import ReadableBuffer as Buffer

PROTOCOL = 1
COPY = 1 << 20
INTERRUPTED = 130  # the exit code after Ctrl+C, as shells have it


class Answer:
    """What goes back to the user, part by part."""

    def __init__(self, writer: BinaryIO) -> None:
        """Send by ``writer``."""
        self._writer = writer
        self._one_at_a_time = threading.Lock()

    def send(self, kind: str, data: bytes = b"", **more: int) -> None:
        """Send one part."""
        head = json.dumps({"kind": kind, "size": len(data), **more})
        with self._one_at_a_time:
            self._writer.write(head.encode("ascii") + b"\n" + data)
            self._writer.flush()


class Told(io.RawIOBase):
    """What is written here goes to the user as a part of one kind."""

    def __init__(self, answer: Answer, kind: str) -> None:
        """Send by ``answer``."""
        super().__init__()
        self._answer, self._kind = answer, kind

    def writable(self) -> bool:
        """Say that it can be written to."""
        return True

    def write(self, data: Buffer) -> int:
        """Send some bytes."""
        sent = bytes(data)
        self._answer.send(self._kind, sent)
        return len(sent)


def _text_to(answer: Answer, kind: str) -> io.TextIOWrapper:
    """Return an output for texts, whose lines go out as they come."""
    raw = io.BufferedWriter(Told(answer, kind))
    return io.TextIOWrapper(raw, "utf-8", "surrogateescape", line_buffering=True)


def _parts(reader: BinaryIO, size: int) -> Iterator[bytes]:
    while size:
        part = reader.read(min(size, COPY))
        if not part:
            raise EOFError
        size -= len(part)
        yield part


def copy_bytes(reader: BinaryIO, to: BinaryIO, size: int) -> None:
    """Copy so many bytes; EOFError if there are fewer."""
    to.writelines(_parts(reader, size))


def unload(reader: BinaryIO, size: int, folder: Path) -> None:
    """Unpack an archive of so many bytes into a new folder.

    After an OSError, as of a full disk, the reader stands behind the archive all the same.
    """
    parts = _parts(reader, size)
    try:
        with tempfile.TemporaryFile(dir=folder.parent) as file:
            for part in parts:
                file.write(part)
            file.seek(0)
            with tarfile.open(fileobj=file, mode="r:") as archive:
                archive.extractall(folder, filter="data")  # nothing outside of the folder
    except (OSError, tarfile.TarError) as error:
        for _ in parts:
            pass
        raise OSError(f"the files did not get to the other computer: {error}") from error


def _take_files(reader: BinaryIO, folder: Path) -> None:
    with tarfile.open(fileobj=reader, mode="r|") as archive:
        archive.extractall(folder, filter="data")  # nothing outside of the folder


def _interrupt_at_end(incoming: int, done: threading.Event) -> None:
    """Wait for the end of the input; if the command still runs, nobody wants it any more."""
    with contextlib.suppress(OSError):
        while os.read(incoming, io.DEFAULT_BUFFER_SIZE):
            pass
    if not done.is_set():
        os.kill(os.getpid(), signal.SIGINT)


def _run(words: list[str], run: Callable[[list[str]], int], answer: Answer) -> int:
    """Run the command with its output going to the user."""
    out, err = _text_to(answer, "out"), _text_to(answer, "err")
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            return run(words)
        except SystemExit as error:  # argparse: this wintage does not know such an option
            return error.code if isinstance(error.code, int) else 1
        finally:
            out.flush()
            err.flush()


def serve(run: Callable[[list[str]], int]) -> int:
    """Run the one command that comes in, by ``run``; its exit code goes to the user."""
    done = threading.Event()
    with own_streams() as (reader, writer), tempfile.TemporaryDirectory(prefix="wintage-") as name:
        folder, answer = Path(name), Answer(writer)
        asked = json.loads(reader.readline())
        if asked["protocol"] != PROTOCOL:
            sys.stderr.write("wintage: not the same version on both computers\n")
            return 1
        _take_files(reader, folder)
        copies = {each: folder / place for each, place in asked["inputs"].items()}
        outputs = {each: folder / place for each, place in asked["outputs"].items()}
        for file in outputs.values():
            file.parent.mkdir(exist_ok=True)
        watching = (reader.fileno(), done)
        threading.Thread(target=_interrupt_at_end, args=watching, daemon=True).start()
        try:
            with carrying(Carried(asked["folder"], {**outputs, **copies})):
                code = _run(asked["words"], run, answer)
            for number, file in enumerate({**outputs, **copies}[each] for each in outputs):
                if file.is_file():
                    answer.send("file", file.read_bytes(), number=number)
        except KeyboardInterrupt:
            return INTERRUPTED
        done.set()
        answer.send("end", code=code)
    return 0
