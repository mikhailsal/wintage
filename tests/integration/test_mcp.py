"""``wintage mcp`` as a client sees it: a process, lines of JSON, a real QEMU behind it."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from wintage.keys import KEYS
from wintage.machine import load_machine
from wintage.mcp_server import META, MODERN
from wintage.png import decode_png
from wintage.qemu import machine_paths, running_pid
from wintage.vm import connect

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.integration
REPO_MACHINES = Path(__file__).resolve().parents[2] / "machines"
MACHINE = "bios-only"
RUN = "import sys; from wintage.cli import main; sys.exit(main())"


class Client:
    """A client of one server process."""

    def __init__(self, root: Path) -> None:
        self.server = subprocess.Popen(
            [sys.executable, "-c", RUN, "--root", str(root), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.last = 0

    def request(self, method: str, **params: object) -> dict[str, Any]:
        self.last += 1
        meta = {f"{META}protocolVersion": MODERN[0], f"{META}clientCapabilities": {}}
        message = {"jsonrpc": "2.0", "id": self.last, "method": method}
        message["params"] = {**params, "_meta": meta}
        assert self.server.stdin is not None
        assert self.server.stdout is not None
        self.server.stdin.write(json.dumps(message).encode() + b"\n")
        self.server.stdin.flush()
        answer = json.loads(self.server.stdout.readline())
        assert answer["id"] == self.last
        result: dict[str, Any] = answer["result"]
        return result

    def call(self, tool: str, **arguments: object) -> tuple[str, list[dict[str, Any]]]:
        """Call a tool; return its text and its pictures."""
        result = self.request("tools/call", name=tool, arguments=arguments)
        first, *pictures = result["content"]
        assert not result["isError"], first["text"]
        return first["text"], pictures


@pytest.fixture
def root(tmp_path: Path) -> Path:
    if shutil.which("qemu-system-i386") is None:
        pytest.skip("qemu-system-i386 is not installed")
    shutil.copytree(REPO_MACHINES, tmp_path / "machines")
    return tmp_path


@pytest.fixture
def client(root: Path) -> Iterator[Client]:
    client = Client(root)
    try:
        yield client
        client.call("down", machine=MACHINE)
    finally:
        client.server.communicate(timeout=20)
    assert client.server.returncode == 0
    assert running_pid(machine_paths(root / "var", MACHINE)) is None


def test_an_agent_starts_a_machine_acts_and_looks(client: Client, root: Path) -> None:
    names = [tool["name"] for tool in client.request("tools/list")["tools"]]
    assert names[:3] == ["act", "turn", "look"]
    assert "runs (pid" in client.call("up", machine=MACHINE)[0]
    said, pictures = client.call("look", machine=MACHINE, until_text="Press ESC for boot menu")
    assert "text mode:" in said
    assert "Press ESC for boot menu" in said
    assert pictures == []

    shot = root / "menu.png"
    said, pictures = client.call(
        "act",
        machine=MACHINE,
        keys=["esc"],
        until_text="Select boot device",
        show=["image", "changes"],
        save_to=str(shot),
    )
    assert "changed since the call began" in said
    whole, part = (decode_png(base64.b64decode(picture["data"])) for picture in pictures)
    assert whole == decode_png(shot.read_bytes())
    assert part.height < whole.height

    said, _ = client.call("look", machine=MACHINE, until_text="never there", timeout=0.5)
    assert said.startswith("TIMEOUT: ")
    assert "Select boot device" in said
    assert client.call("health", machine=MACHINE)[0].startswith("ok")


def test_every_key_name_is_known_to_qemu(client: Client, root: Path) -> None:
    client.call("up", machine=MACHINE)
    paths = machine_paths(root / "var", MACHINE)
    with connect(load_machine(REPO_MACHINES, MACHINE), paths) as vm:
        schema = vm.qmp.execute("query-qmp-schema")
    assert isinstance(schema, list)
    enums = [set(entry["values"]) for entry in schema if entry["meta-type"] == "enum"]
    known = [values for values in enums if {"meta_l", "kp_enter"} <= values]
    assert len(known) == 1
    assert known[0] >= KEYS
