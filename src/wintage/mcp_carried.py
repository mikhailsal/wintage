"""The MCP server for an agent at another computer: the files of its calls come along with them.

``wintage serve --agents`` gets each line of the client as an :class:`Asked`, with an archive of
the files that the call reads, and gives each line of its own back as a :class:`Told`, with the
files that the call wrote. The tools know the files by the agent's own names
(:mod:`wintage.carried`). The other end is :mod:`wintage.mcp_relay`.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from wintage.carried import Carried, carrying
from wintage.mcp_server import Server
from wintage.mcp_tools import EXPECTED, INSTRUCTIONS, Toolbox
from wintage.parcel import pack, receive
from wintage.serving import unload
from wintage.streams import own_streams

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from contextlib import AbstractContextManager

    from wintage.mcp_server import JsonObject
    from wintage.workspace import Workspace


@dataclass(frozen=True)
class Asked:
    """A line of the client. If it calls a tool with files, an archive of them follows."""

    line: bytes
    reads: Mapping[str, str] = field(default_factory=dict)  # the agent's name -> the archive's
    writes: Mapping[str, str] = field(default_factory=dict)
    cargo: int = 0  # bytes
    refused: str | None = None  # what is wrong with the files, for the agent to read


@dataclass(frozen=True)
class Told:
    """A line for the client, and the files that go to the agent's computer before it."""

    line: bytes
    files: Mapping[str, bytes] = field(default_factory=dict)


class CarriedFiles:
    """The files of the calls that are in work."""

    def __init__(self, folder: Path) -> None:
        """Keep the copies in this folder."""
        self._folder = folder
        self._line: tuple[Asked, Path] | None = None  # that is being taken on
        self._written: dict[str | int, dict[str, bytes]] = {}

    def lines(self, reader: BinaryIO) -> Iterator[bytes]:
        """Return the lines of the client; each is taken on before the next one is asked for."""
        for number in range(1 << 62):
            try:
                asked = receive(reader)
                if not isinstance(asked, Asked):
                    raise TypeError(f"not a line of a client: {asked!r}")
                folder = self._folder / str(number)
                try:
                    if asked.cargo:
                        unload(reader, asked.cargo, folder)
                except OSError as error:  # a full disk is not the end of the other calls
                    asked = replace(asked, refused=str(error))
            except EOFError:
                return
            self._line = asked, folder
            yield asked.line
            if self._line is not None:  # no call, or one that was refused
                shutil.rmtree(folder, ignore_errors=True)

    def of(self, key: str | int) -> AbstractContextManager[None]:
        """Return the files of the call that is being taken on, for the length of its work."""
        if self._line is None:
            raise RuntimeError("a call without a line")
        (asked, folder), self._line = self._line, None
        self._written.pop(key, None)  # of an earlier call that was given up at its very end
        return self._carried(key, asked, folder)

    @contextmanager
    def _carried(self, key: str | int, asked: Asked, folder: Path) -> Iterator[None]:
        try:
            if asked.refused is not None:
                raise ValueError(asked.refused)
            written = {name: folder / place for name, place in asked.writes.items()}
            for file in written.values():
                file.parent.mkdir(parents=True)
            copies = {name: folder / place for name, place in asked.reads.items()}
            with carrying(Carried("/", {**copies, **written})):
                yield
            self._written[key] = {
                name: file.read_bytes() for name, file in written.items() if file.is_file()
            }
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def told(self, message: JsonObject) -> Told:
        """Return an answer with the files that its call wrote."""
        key = message.get("id")
        files = self._written.pop(key, {}) if isinstance(key, (str, int)) else {}
        return Told(json.dumps(message).encode("ascii"), files)


def serve_far_agent(workspace: Workspace) -> int:
    """Serve one client at another computer until it closes its input."""
    with own_streams() as (reader, writer), tempfile.TemporaryDirectory(prefix="wintage-") as name:
        files = CarriedFiles(Path(name))

        def send(message: JsonObject) -> None:
            writer.write(pack(files.told(message)))
            writer.flush()

        tools = Toolbox(workspace).tools()
        Server(tools, INSTRUCTIONS, send, EXPECTED, files.of).serve(files.lines(reader))
    return 0
