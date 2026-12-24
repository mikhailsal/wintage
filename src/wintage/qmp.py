"""A small client for the QEMU Machine Protocol (QMP) over a Unix socket.

QMP sends one JSON object per line. On connect QEMU sends a greeting, and the client
must answer with ``qmp_capabilities`` before any other command. Events can arrive
between a command and its answer; the client keeps them in ``events``.
"""

from __future__ import annotations

import json
import socket
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    import io
    from collections.abc import Mapping
    from pathlib import Path
    from types import TracebackType

JsonObject = dict[str, object]


class QmpError(RuntimeError):
    """QEMU refused a command, or the connection broke."""


class QmpClosedError(QmpError):
    """QEMU closed the connection: it exited (the guest powered off, ``quit``, a crash)."""


class QmpClient:
    """One QMP connection. Use it as a context manager."""

    def __init__(self, socket_path: Path, timeout: float = 30.0) -> None:
        """Remember where to connect; ``timeout`` is per read, in seconds."""
        self._path = socket_path
        self._timeout = timeout
        self._sock: socket.socket | None = None
        self._reader: io.BufferedReader | None = None
        self.events: list[JsonObject] = []
        self.unanswered = False  # a command was sent, and its answer has not been read
        self.silent = False  # one was not answered in time: nothing more is sent here
        self.holds = 0  # keys and buttons held down now, one inside another (holding.py)
        self.owed: list[list[JsonObject]] = []  # of them, what could not be let go yet

    def connect(self) -> None:
        """Connect, read the greeting and enter command mode."""
        self.close()  # one that went silent must not be used again if this fails
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self._timeout)
        try:
            sock.connect(str(self._path))
        except OSError:
            sock.close()
            raise
        self._sock = sock
        self._reader = sock.makefile("rb")
        try:
            greeting = self._read_message()
        except TimeoutError as error:
            self.close()
            raise QmpError(
                f"no QMP greeting in {self._timeout:g} s: QEMU serves one client at a time, and "
                "another one (a running `wintage wait`?) holds the connection"
            ) from error
        if "QMP" not in greeting:
            self.close()
            raise QmpError(f"not a QMP greeting: {greeting!r}")
        self.execute("qmp_capabilities")

    def execute(self, command: str, arguments: Mapping[str, object] | None = None) -> object:
        """Run one command and return its ``return`` value.

        After a command that was not answered in time each other one is refused, not sent: QEMU
        would do it, a key would be pressed, but nobody could tell.
        """
        if self.silent:
            raise TimeoutError("an earlier command was not answered; this one was not sent")
        if self._sock is None:
            raise QmpError("not connected")
        request: JsonObject = {"execute": command}
        if arguments:
            request["arguments"] = dict(arguments)
        self.unanswered = True
        try:
            return self._ask(command, request)
        except TimeoutError:  # half of the request may be sent, or the answer still come
            self.silent = True
            raise

    def _ask(self, command: str, request: JsonObject) -> object:
        """Send a request and read up to its answer."""
        self._send(request)
        while True:
            message = self._read_message()
            if "event" in message:
                self.events.append(message)
                continue
            self.unanswered = not ("error" in message or "return" in message)
            if "error" in message:
                raise QmpError(f"{command}: {message['error']}")
            if "return" in message:
                return message["return"]
            raise QmpError(f"{command}: unexpected message {message!r}")

    def hmp(self, command_line: str) -> str:
        """Run a human monitor command (for those QMP lacks, such as ``savevm``)."""
        result = self.execute("human-monitor-command", {"command-line": command_line})
        if not isinstance(result, str):
            raise QmpError(f"{command_line}: unexpected answer {result!r}")
        return result

    def close(self) -> None:
        """Close the connection; safe to call twice."""
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        self.silent = False

    def __enter__(self) -> Self:
        """Connect on entering the ``with`` block."""
        self.connect()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close on leaving the ``with`` block."""
        self.close()

    def _send(self, message: JsonObject) -> None:
        if self._sock is None:
            raise QmpError("not connected")
        try:
            self._sock.sendall(json.dumps(message).encode() + b"\n")
        except TimeoutError:
            raise
        except OSError:  # the connection is lost, and QEMU does nothing with a part of a command
            self.unanswered = False
            raise

    def _read_message(self) -> JsonObject:
        if self._reader is None:
            raise QmpError("not connected")
        line = self._reader.readline()
        if not line:
            raise QmpClosedError("QEMU closed the QMP connection")
        message = json.loads(line)
        if not isinstance(message, dict):
            raise QmpError(f"not a JSON object: {line!r}")
        return message
