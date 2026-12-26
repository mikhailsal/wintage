"""Other computers that machines run on, and how to reach them: by SSH, with a login by key.

``[hosts]`` in local.toml says how ``wintage`` is started there, if not by ``~/.local/bin/wintage``:

    [hosts]
    server = "cd wintage && .venv/bin/wintage"

The name is the one that ``ssh`` knows (``~/.ssh/config`` or ``user@address``).
"""

from __future__ import annotations

import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.machine import load_hosts
from wintage.targets import UsageError

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from wintage.workspace import Workspace

HOST_ENV = "WINTAGE_HOST"
USUAL_COMMAND = ".local/bin/wintage"  # from the home folder, where SSH begins
SSH_FAILED = 255
# A login that fails does so at once, with no question; a dead connection is noticed in a minute.
_ALWAYS = ("-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=20")
_ALONE = ("-o", "ControlPath=none")
KEPT = "10m"  # the connection stays open for the next command: to log in takes a second or more
LONGEST_FOLDER = 40  # letters: a socket has room for 107, of which ssh itself takes over 60
_OPEN = "open"


class HostError(OSError):
    """The other computer cannot be reached, or has no such wintage."""


@dataclass(frozen=True)
class Host:
    """A computer with machines."""

    name: str
    command: str = USUAL_COMMAND

    def ssh(self, command: str, options: Sequence[str] = _ALONE) -> list[str]:
        """Return the command line that runs a command there."""
        return ["ssh", *_ALWAYS, *options, "--", self.name, command]

    def wintage(self, word: str, *, shared: bool = False) -> list[str]:
        """Return the command line for a command of the wintage there."""
        return self.ssh(f"{self.command} {word}", _shared() if shared else _ALONE)


def _shared() -> tuple[str, ...]:
    """Let commands that follow each other use one connection."""
    folder = Path.home() / ".ssh"
    if not folder.is_dir():
        return _ALONE
    if len(str(folder)) > LONGEST_FOLDER:
        return _ALONE
    path = str(folder).replace("%", "%%") + "/wintage-%C"
    return "-o", "ControlMaster=auto", "-o", f'ControlPath="{path}"', "-o", f"ControlPersist={KEPT}"


def no_answer(host: Host, code: int, word: str) -> HostError:
    """Say why a command for that computer ended with this code and no answer."""
    if code == SSH_FAILED:
        return HostError(f"no connection to {host.name}, or it was lost")
    return HostError(
        f"the wintage of {host.name} gave no answer (`{host.command} {word}`): "
        "see docs/other-computer.md"
    )


def host_of(workspace: Workspace, name: str) -> Host:
    """Return the computer of this name with the command that local.toml gives it, if any."""
    if name.startswith("-"):
        raise UsageError(f"no name of a computer: {name}")
    return Host(name, load_hosts(workspace.local_toml).get(name, USUAL_COMMAND))


@contextmanager
def tunnel(host: Host, ports: Sequence[int]) -> Iterator[subprocess.Popen[bytes]]:
    """Let programs there, and so their guests, reach these ports of this computer.

    It is open once the block begins. The process ends early only if the connection is lost.
    """
    ways = [word for port in ports for word in ("-R", f"127.0.0.1:{port}:127.0.0.1:{port}")]
    options = (*_ALONE, "-o", "ExitOnForwardFailure=yes", *ways)
    command = host.ssh(f"echo {_OPEN}; exec cat", options)
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        assert process.stdin is not None  # noqa: S101 - for the type checker: both are pipes
        assert process.stdout is not None  # noqa: S101
        try:
            if process.stdout.readline().strip() != _OPEN.encode():
                named = ", ".join(map(str, ports))
                raise HostError(f"no tunnel from {host.name} to port {named} of this computer")
            yield process
        finally:
            process.stdin.close()
            process.terminate()
