"""``--host NAME mcp``: the server is on another computer, the files are the agent's.

The other computer is a folder of this one, and ``ssh`` a script that runs the command there.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from wintage.mcp_carried import Told
from wintage.mcp_relay import answer_of
from wintage.png import RgbImage, encode_png, read_png

if TYPE_CHECKING:
    from collections.abc import Iterator

SEEN = RgbImage(4, 2, b"\1\2\3" * 8)
SSH = """\
#!/bin/sh
for last; do :; done
[ "$last" = "nobody serve --agents" ] && exit 255
cd "$HOME/there" && exec sh -c "$last"
"""
# The wintage of the other computer: its machine waits for a picture and takes files.
OTHER = """
import contextlib, sys
from pathlib import Path
from wintage import cli, mcp_tools, mcp_view, targets
from wintage.acting import Outcome
from wintage.playing import Played
from wintage.png import RgbImage

SEEN = RgbImage(4, 2, bytes((1, 2, 3)) * 8)

class Paths:
    folder = Path("run").absolute()
    base = None

class FakeVm:
    paths = Paths()
    def frame(self):
        return SEEN
    def put(self, *files):
        from wintage.carried import here
        return [(here(f) / "a.txt").read_text() for f in files]

@contextlib.contextmanager
def running(workspace, name):
    yield FakeVm()

def perform(vm, step, sleep):
    image = step.wait and step.wait.image
    return Outcome(ok=True, message=f"image: {image and image.width}", frame=SEEN)

def play(vm, recipe, values, sleep):
    said = f"{recipe.name}: {[s.wait.image.width for s in recipe.steps if s.wait.image]}"
    return Played(True, (said,), Outcome(ok=True, message="", frame=SEEN))

mcp_tools.running = targets.running = running
mcp_tools.perform, mcp_tools.play = perform, play
mcp_view._read = lambda *args, **named: ("words", [])
sys.exit(cli.main())
"""


class Agent:
    """A client of ``wintage --host server mcp``."""

    def __init__(self, home: Path, host: str = "server") -> None:
        words = ["--root", str(home), "--host", host, "mcp"]
        self.server = subprocess.Popen(
            [sys.executable, "-m", "wintage.cli", *words],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.last = 0
        self.ask("initialize", protocolVersion="2025-06-18")

    def ask(self, method: str, **params: object) -> dict[str, Any]:
        assert self.server.stdin is not None
        assert self.server.stdout is not None
        self.last += 1
        message = {"jsonrpc": "2.0", "id": self.last, "method": method, "params": params}
        self.server.stdin.write(json.dumps(message).encode() + b"\n")
        self.server.stdin.flush()
        answer = json.loads(self.server.stdout.readline() or b"{}")
        assert answer.get("id", self.last) == self.last
        result: dict[str, Any] = answer.get("result", {})
        return result

    def call(self, tool: str, **arguments: object) -> str:
        result = self.ask("tools/call", name=tool, arguments={"machine": "bios-only", **arguments})
        said = "\n".join(each.get("text", "") for each in result["content"])
        return f"ERROR {said}" if result["isError"] else said


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make both computers; ours is the folder ``here``, the other one ``there``."""
    for folder in ("bin", "here", "there/tmp"):
        (tmp_path / folder).mkdir(parents=True)
    ssh = tmp_path / "bin" / "ssh"
    ssh.write_text(SSH)
    ssh.chmod(0o755)
    (tmp_path / "there" / "other.py").write_text(OTHER)
    machines = Path(__file__).resolve().parents[2] / "machines"
    (tmp_path / "there" / "machines").symlink_to(machines)
    monkeypatch.setenv("PATH", f"{ssh.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "there" / "tmp"))
    monkeypatch.setenv("WINTAGE_ROOT", str(tmp_path / "there"))
    command = f"{sys.executable} other.py"
    (tmp_path / "local.toml").write_text(f"[hosts]\nserver = '{command}'\nnobody = 'nobody'\n")
    return tmp_path


@pytest.fixture
def agent(home: Path) -> Iterator[Agent]:
    agent = Agent(home)
    yield agent
    _, said = agent.server.communicate(timeout=20)  # closes its input first
    assert (agent.server.returncode, said) == (0, b"")
    assert list((home / "there" / "tmp").iterdir()) == []


def test_a_picture_is_saved_on_the_computer_of_the_agent(agent: Agent, home: Path) -> None:
    out = home / "here" / "меню.png"
    assert f"saved: {out}" in agent.call("act", save_to=str(out))
    assert read_png(out) == SEEN
    assert agent.call("act", save_to=str(out)) == f"ERROR {out} exists already: give a new name"
    nowhere = home / "nowhere" / "a.png"
    assert agent.call("act", save_to=str(nowhere)) == f"ERROR no folder {nowhere.parent}"
    assert agent.call("act", save_to="a.png").startswith("ERROR save_to must be the absolute path")


def test_the_picture_to_wait_for_is_that_of_the_agent(agent: Agent, home: Path) -> None:
    template = home / "here" / "ok.png"
    template.write_bytes(encode_png(RgbImage(3, 1, b"\1\2\3" * 3)))
    out = home / "here" / "end.png"
    said = agent.call("act", until_image=str(template), save_to=str(out))
    assert "image: 3" in said
    assert out.is_file()
    template.write_text("no picture")
    assert agent.call("act", until_image=str(template)).startswith("ERROR ")
    template.unlink()
    said = agent.call("act", until_image=str(template))
    assert said.startswith("ERROR ")
    assert "No such file" in said
    assert str(template) in said


def test_a_recipe_goes_along_with_its_pictures(agent: Agent, home: Path) -> None:
    folder = home / "here"
    (folder / "ok.png").write_bytes(encode_png(RgbImage(2, 1, b"\1\2\3" * 2)))
    recipe = folder / "mine.toml"
    recipe.write_text('about = "d"\n[[step]]\nkeys = ["ret"]\nuntil_image = "ok.png"\n')
    assert "mine: [2]" in agent.call("play", recipe=str(recipe))
    recipe.write_text("nonsense")
    assert agent.call("play", recipe=str(recipe)).startswith(f"ERROR {recipe}")


def test_files_for_the_guest_go_along(agent: Agent, home: Path) -> None:
    data = home / "here" / "данные"
    data.mkdir()
    (data / "a.txt").write_text("hello")
    assert agent.call("put", files=[str(data)]) == "['hello']"
    missing = home / "here" / "nothing"
    assert agent.call("put", files=[str(missing)]).startswith("ERROR no such file")
    assert agent.call("put", files=["data"]).startswith("ERROR give absolute paths")
    assert agent.call("put", files=[1]).startswith("ERROR put: files")


def test_the_server_judges_what_is_no_call(home: Path) -> None:
    asked = b'nonsense\n\n{"jsonrpc":"2.0","id":7,"method":"ping"}\r\n[]\n'
    command = [sys.executable, "-m", "wintage.cli", "--root", str(home), "--host", "server", "mcp"]
    said = subprocess.run(command, input=asked, capture_output=True, check=True).stdout
    wrong, pong, no_request = map(json.loads, said.splitlines())
    assert wrong["error"]["code"] == -32700
    assert pong == {"jsonrpc": "2.0", "id": 7, "result": {}}
    assert no_request["error"]["code"] == -32600


def test_the_end_of_the_connection_ends_the_server_here(home: Path) -> None:
    """Though the client keeps its end open: it is to see that the server is gone."""
    agent = Agent(home, "nobody")
    assert agent.server.wait(20) == 255
    assert agent.server.stderr is not None
    assert agent.server.stderr.read().decode().splitlines() == [
        "wintage: no connection to nobody, or it was lost"
    ]


def test_a_picture_that_cannot_be_written_is_told(tmp_path: Path) -> None:
    line = json.dumps({"id": 1, "result": {"content": [{"type": "text", "text": "saved: x"}]}})
    taken = tmp_path / "taken.png"
    taken.write_text("mine")
    data = base64.b64decode("AAAA")
    answer = json.loads(answer_of(Told(line.encode(), {str(taken): data})))
    first, second = answer["result"]["content"]
    assert first["text"].startswith("NOT saved on this computer")
    assert second["text"] == "saved: x"
    assert taken.read_text() == "mine"
