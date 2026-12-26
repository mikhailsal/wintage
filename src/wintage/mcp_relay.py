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
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, cast

from wintage.discmaking import check_sources
from wintage.hosts import Host, no_answer
from wintage.mcp_carried import Asked, Told
from wintage.parcel import pack, receive
from wintage.recipe import SUFFIX
from wintage.remote import Cargo
from wintage.serving import copy_bytes
from wintage.streams import own_streams

if TYPE_CHECKING:
    from collections.abc import Mapping

_ENDING_S = 30.0  # for the calls that still run there once the client is gone


def _file(arguments: Mapping[str, object], name: str, suffix: str) -> Path | None:
    """Return the file an argument names. What is no name of a file is refused there."""
    value = arguments.get(name)
    if not isinstance(value, str) or not value.lower().endswith(suffix) or "\0" in value:
        return None
    return Path(value) if Path(value).is_absolute() else None


def files_of(arguments: Mapping[str, object]) -> Cargo:
    """Find the files among the arguments of a tool; OSError or ValueError if one is no good."""
    cargo = Cargo("/")
    if (template := _file(arguments, "until_image", ".png")) is not None:
        template.stat()  # better told in the words for this computer
        cargo.read(template)
    if (recipe := _file(arguments, "recipe", SUFFIX)) is not None:
        cargo.read_recipe(recipe)
    named = arguments.get("files")
    if isinstance(named, list) and all(isinstance(each, str) for each in named):
        files = [Path(each) for each in named]
        if files and all(file.is_absolute() for file in files):
            check_sources(files)
            for file in files:
                cargo.read(file)
    if (picture := _file(arguments, "save_to", ".png")) is not None:
        if os.path.lexists(picture):
            raise ValueError(f"{picture} exists already: give a new name")
        cargo.write(picture)
    return cargo


def _call_in(line: bytes) -> tuple[str | int, Mapping[str, object]] | None:
    """Return the id and the arguments, if the line calls a tool; the server judges the rest."""
    try:
        message = json.loads(line)
        if message["method"] != "tools/call":
            return None
        key, arguments = message["id"], message["params"]["arguments"]
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
    if isinstance(key, bool) or not isinstance(key, (str, int)) or not isinstance(arguments, dict):
        return None
    return key, arguments


def send_line(line: bytes, to: BinaryIO) -> None:
    """Send a line of the client with the files that it names."""
    if (call := _call_in(line)) is None:
        to.write(pack(Asked(line)))
        to.flush()
        return
    key, arguments = call
    with tempfile.TemporaryFile() as archive:
        try:
            cargo = files_of(arguments)
            if cargo.reads:
                cargo.pack(archive, mode="w:")
        except (OSError, ValueError) as error:
            asked = Asked(line, key, refused=str(error))
        else:
            size = archive.tell()
            archive.seek(0)
            named = key if cargo.reads or cargo.writes else None
            asked = Asked(line, named, cargo.places(), cargo.outputs(), size)
        to.write(pack(asked))
        copy_bytes(cast("BinaryIO", archive), to, asked.cargo)
    to.flush()


def answer_of(told: Told) -> bytes:
    """Write the files that came with an answer; return its line, which tells if that failed."""
    lost = []
    for name, data in told.files.items():
        try:
            with Path(name).open("xb") as file:  # never over another file
                file.write(data)
        except OSError as error:
            lost.append({"type": "text", "text": f"NOT saved on this computer: {error}"})
    if not lost:
        return told.line + b"\n"
    message = json.loads(told.line)
    message["result"]["content"][:0] = lost
    return json.dumps(message).encode("ascii") + b"\n"


def _send_all(incoming: int, to: BinaryIO) -> None:
    """Send the lines of the client until it closes its input."""
    # Unbuffered: this thread may still wait for a line when the program ends, and a buffer
    # that is locked then would make Python abort.
    with contextlib.suppress(BrokenPipeError), open(incoming, "rb", 0, closefd=False) as lines:
        for line in lines:
            if line.strip():
                send_line(line.rstrip(b"\r\n"), to)
    with contextlib.suppress(BrokenPipeError):
        to.close()


def serve_agents_there(host: Host) -> int:
    """Pass the MCP server of that computer on to the client on our input and output."""
    command = host.wintage("serve --agents")
    with own_streams() as (reader, writer):
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        to, answers = cast("BinaryIO", process.stdin), cast("BinaryIO", process.stdout)
        sending = (reader.fileno(), to)
        threading.Thread(target=_send_all, args=sending, daemon=True).start()
        try:
            while True:
                try:
                    told = receive(answers)
                except EOFError:
                    break
                if not isinstance(told, Told):
                    raise TypeError(f"not an answer: {told!r}")
                writer.write(answer_of(told))
                writer.flush()
            code = process.wait(_ENDING_S)
        finally:
            process.terminate()
    if code:
        sys.stderr.write(f"wintage: {no_answer(host, code, 'serve --agents')}\n")
    return code
