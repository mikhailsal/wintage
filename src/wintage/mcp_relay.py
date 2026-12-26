"""``wintage --host NAME mcp``: the MCP server of another computer, with the files of this one.

Every line of the client goes there and every answer comes back as it is. Only the files that a call
names are seen to: those it reads go along, a picture that it saves is written here. The other end
is :mod:`wintage.mcp_carried`; one connection of SSH carries all.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, cast

from wintage.discmaking import check_sources
from wintage.hosts import Host, no_answer
from wintage.mcp_carried import Asked, Told
from wintage.mcp_view import png_path
from wintage.parcel import pack, receive
from wintage.recipe import SUFFIX
from wintage.remote import Cargo
from wintage.serving import copy_bytes
from wintage.streams import own_streams
from wintage.targets import UsageError

if TYPE_CHECKING:
    from wintage.mcp_server import JsonObject

_ENDING_S = 30.0  # for the calls that still run there once the client is gone


def _png(arguments: JsonObject, name: str) -> Path | None:
    """Return the picture an argument names; what the server would refuse is left to it."""
    try:
        return png_path(arguments, name)
    except UsageError:
        return None


def _recipe(arguments: JsonObject) -> Path | None:
    name = arguments.get("recipe")
    if not isinstance(name, str) or not name.endswith(SUFFIX) or not Path(name).is_absolute():
        return None
    return Path(name)


def files_of(arguments: JsonObject) -> Cargo:
    """Find the files among the arguments of a tool; OSError or ValueError if one is no good."""
    cargo = Cargo("/")
    if (template := _png(arguments, "until_image")) is not None:
        template.stat()  # better told in the words for this computer
        cargo.read(template)
    if (recipe := _recipe(arguments)) is not None:
        cargo.read_recipe(recipe)
    named = arguments.get("files")
    if isinstance(named, list) and all(isinstance(each, str) for each in named):
        files = [Path(each) for each in named]
        if files and all(file.is_absolute() for file in files):
            check_sources(files)
            for file in files:
                cargo.read(file)
    if (picture := _png(arguments, "save_to")) is not None:
        if os.path.lexists(picture):
            raise ValueError(f"{picture} exists already: give a new name")
        cargo.write(picture)
    return cargo


def _arguments_in(line: bytes) -> JsonObject | None:
    """Return the arguments, if the line calls a tool; the server judges the rest."""
    try:
        message = json.loads(line)
        if message["method"] != "tools/call":
            return None
        arguments = message["params"]["arguments"]
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
    return arguments if isinstance(arguments, dict) else None


class Relay:
    """Both directions of the connection. Each has a thread of its own."""

    def __init__(self) -> None:
        """Begin with nothing asked for."""
        self._to_write: set[str] = set()  # only these files may come back
        self._failed: Exception | None = None

    def send_line(self, line: bytes, to: BinaryIO) -> None:
        """Send a line of the client with the files that it names."""
        with ExitStack() as stack:
            asked, archive = Asked(line), None
            try:
                if (arguments := _arguments_in(line)) is not None:
                    cargo = files_of(arguments)
                    asked = Asked(line, cargo.places(), cargo.outputs())
                    self._to_write.update(asked.writes)
                    if cargo.reads:
                        archive = stack.enter_context(tempfile.TemporaryFile())
                        cargo.pack(archive, mode="w:")
                        asked = replace(asked, cargo=archive.tell())
                        archive.seek(0)
            except (OSError, ValueError, tarfile.TarError) as error:
                asked, archive = Asked(line, refused=str(error)), None
            to.write(pack(asked))
            if archive is not None:
                copy_bytes(cast("BinaryIO", archive), to, asked.cargo)
            to.flush()

    def answer_of(self, told: Told) -> bytes:
        """Write the files that came with an answer; return its line, which tells if that failed."""
        lost = []
        for name, data in told.files.items():
            try:
                if name not in self._to_write:
                    raise PermissionError(f"{name}: no call has asked for it")
                self._to_write.discard(name)
                _write_new(Path(name), data)
            except OSError as error:
                lost.append({"type": "text", "text": f"NOT saved on this computer: {error}"})
        if not lost:
            return told.line + b"\n"
        message = json.loads(told.line)
        message["result"]["content"][:0] = lost
        return json.dumps(message).encode("ascii") + b"\n"

    def send_all(self, incoming: int, to: BinaryIO) -> None:
        """Send the lines of the client until it closes its input."""
        try:
            # Unbuffered: this thread may still wait for a line when the program ends, and a buffer
            # that is locked then would make Python abort.
            with open(incoming, "rb", 0, closefd=False) as lines:
                for line in lines:
                    if line.strip():
                        self.send_line(line.rstrip(b"\r\n"), to)
        except BrokenPipeError:
            pass  # the main thread sees the end of the answers, and tells of it
        except Exception as error:  # noqa: BLE001 - raised in the main thread
            self._failed = error
        finally:  # the server there ends then, and with it this one
            with contextlib.suppress(BrokenPipeError):
                to.close()

    def pass_on(self, answers: BinaryIO, writer: BinaryIO) -> None:
        """Give the client the answers until there are no more."""
        while True:
            try:
                told = receive(answers)
            except EOFError:
                break
            if not isinstance(told, Told):
                raise TypeError(f"not an answer: {told!r}")
            writer.write(self.answer_of(told))
            writer.flush()
        if self._failed is not None:
            raise self._failed


def _write_new(path: Path, data: bytes) -> None:
    """Write a file that is not there yet, whole or not at all."""
    with path.open("xb") as file:
        try:
            file.write(data)
            file.flush()
        except OSError:
            path.unlink()
            raise


def serve_agents_there(host: Host) -> int:
    """Pass the MCP server of that computer on to the client on our input and output."""
    command = host.wintage("serve --agents")
    relay = Relay()
    with own_streams() as (reader, writer):
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        to, answers = cast("BinaryIO", process.stdin), cast("BinaryIO", process.stdout)
        sending = (reader.fileno(), to)
        threading.Thread(target=relay.send_all, args=sending, daemon=True).start()
        try:
            relay.pass_on(answers, writer)
            code = process.wait(_ENDING_S)
        finally:
            process.terminate()
    if code:
        sys.stderr.write(f"wintage: {no_answer(host, code, 'serve --agents')}\n")
    return code
