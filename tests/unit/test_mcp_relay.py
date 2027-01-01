"""``--host NAME mcp``: the server is on another computer, the files are the agent's.

The other computer is a folder of this one, and ``ssh`` a script that runs the command there.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, cast

import pytest

from wintage.carried import is_carrying
from wintage.mcp_carried import Asked, CarriedFiles, Told
from wintage.mcp_relay import Relay, files_of
from wintage.mcp_server import Server, Tool
from wintage.parcel import pack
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
import contextlib, os, resource, sys, time
from pathlib import Path
from wintage import cli, mcp_tools, mcp_view, targets
from wintage.acting import Outcome
from wintage.playing import Played
from wintage.png import RgbImage

SEEN = RgbImage(4, 2, bytes((1, 2, 3)) * 8)
AGENT = str(Path.cwd().parent / "here")

def only_here(event, args):
    # There are two computers: nothing of the agent's can be opened.
    if event in ("open", "os.scandir", "os.listdir") and str(args[0]).startswith(AGENT):
        raise PermissionError(f"on the other computer: {args[0]}")

sys.addaudithook(only_here)
if Path("small-disk").exists():
    import signal
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))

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
    if step.text == "long":
        Path("began").write_text("")
        for _ in range(200):
            sleep(0.05)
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

    def send(self, method: str, params: dict[str, Any], key: int | None = None) -> None:
        assert self.server.stdin is not None
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        message |= {} if key is None else {"id": key}
        self.server.stdin.write(json.dumps(message).encode() + b"\n")
        self.server.stdin.flush()

    def heard(self) -> dict[str, Any]:
        assert self.server.stdout is not None
        answer: dict[str, Any] = json.loads(self.server.stdout.readline() or b"{}")
        return answer

    def ask(self, method: str, **params: object) -> dict[str, Any]:
        self.last += 1
        self.send(method, params, self.last)
        answer = self.heard()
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


def test_calls_at_once_keep_their_files_apart(agent: Agent, home: Path) -> None:
    here = home / "here"
    for width in (1, 2, 3):
        (here / f"{width}.png").write_bytes(encode_png(RgbImage(width, 1, b"\1\2\3" * width)))
    long = {"machine": "bios-only", "type": "long", "save_to": str(here / "never.png")}
    agent.send("tools/call", {"name": "act", "arguments": long}, 100)
    while not (home / "there" / "began").exists():
        time.sleep(0.01)
    for width in (1, 2, 3):  # the first two wait in line behind the long one
        machine = "win98se" if width == 3 else "bios-only"
        files = {"until_image": str(here / f"{width}.png"), "save_to": str(here / f"o{width}.png")}
        call = {"name": "act", "arguments": {"machine": machine, **files}}
        agent.send("tools/call", call, 100 + width)
    answers = [agent.heard()]
    agent.send("notifications/cancelled", {"requestId": 101})  # first, or it may get its turn
    agent.send("notifications/cancelled", {"requestId": 100})
    answers.append(agent.heard())
    assert [answer["id"] for answer in answers] == [103, 102]
    said = [answer["result"]["content"][0]["text"] for answer in answers]
    assert ["image: 3" in said[0], "image: 2" in said[1]] == [True, True]
    assert sorted(file.name for file in here.glob("*o*.png")) == ["o2.png", "o3.png"]
    assert not (here / "never.png").exists()


def test_a_refused_call_leaves_nothing_to_the_next(agent: Agent, home: Path) -> None:
    gone = {"until_image": str(home / "here" / "gone.png")}
    agent.send("tools/call", {"name": "nothing", "arguments": gone}, 7)
    assert "no tool" in agent.heard()["error"]["message"]
    call = {"name": "act", "arguments": {"machine": "bios-only", "keys": ["ret"]}}
    agent.send("tools/call", call, 7)
    assert agent.heard()["result"]["isError"] is False


def test_a_full_disk_there_fails_one_call(home: Path) -> None:
    (home / "there" / "small-disk").write_text("")
    big = home / "here" / "big.bin"
    big.write_bytes(os.urandom(3 << 20))
    agent = Agent(home)
    said = agent.call("put", files=[str(big)])
    assert said.startswith("ERROR the files did not get to the other computer")
    assert "image: None" in agent.call("act", keys=["ret"])
    agent.server.communicate(timeout=20)
    assert agent.server.returncode == 0


def test_a_failure_here_ends_the_server(tmp_path: Path) -> None:
    """It says why, and does not wait for an answer that cannot come."""

    class Broken(io.RawIOBase):
        def write(self, _data: object) -> int:
            raise MemoryError("no room")

        def writable(self) -> bool:
            return True

    lines = tmp_path / "lines"
    lines.write_text('{"id": 1}\n')
    relay = Relay()
    with lines.open("rb") as incoming:
        relay.send_all(incoming.fileno(), cast("BinaryIO", Broken()))
    with pytest.raises(MemoryError, match="no room"):
        relay.pass_on(io.BytesIO(), io.BytesIO())


def test_every_call_knows_that_the_agent_is_elsewhere(tmp_path: Path) -> None:
    """So a draft keeps the pictures that it cannot look at."""
    files = CarriedFiles(tmp_path)
    for _line in files.lines(io.BytesIO(pack(Asked(b"{}")))):
        with files.of(1):
            assert is_carrying()
    assert not is_carrying()


def test_a_call_that_is_not_begun_leaves_no_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("wintage.mcp_server.MAX_LINES", 0)
    picture = tmp_path / "a.png"
    picture.write_bytes(b"x")
    call: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    call["params"] = {"name": "look", "arguments": {"until_image": str(picture)}}
    came = io.BytesIO()
    Relay().send_line(b'{"jsonrpc": "2.0", "id": 0, "method": "initialize"}', came)
    Relay().send_line(json.dumps(call).encode(), came)
    came.seek(0)
    folder = tmp_path / "there"
    folder.mkdir()
    files, answers = CarriedFiles(folder), list[Any]()
    tool = Tool("look", "", {}, (), lambda _arguments, _cancel: [])
    Server([tool], "", answers.append, around=files.of).serve(files.lines(came))
    assert "was not begun" in answers[-1]["error"]["message"]
    assert list(folder.iterdir()) == []


def test_only_what_was_asked_for_is_written(tmp_path: Path) -> None:
    line = json.dumps({"id": 1, "result": {"content": [{"type": "text", "text": "saved: x"}]}})
    taken, wanted, other = (tmp_path / f"{name}.png" for name in ("taken", "wanted", "other"))
    relay = Relay()
    for file in (taken, wanted):
        call = {"method": "tools/call", "params": {"arguments": {"save_to": str(file)}}}
        relay.send_line(json.dumps(call).encode(), io.BytesIO())
    taken.write_text("mine")  # since then
    files = {str(file): b"new" for file in (taken, wanted, other)}
    answer = json.loads(relay.answer_of(Told(line.encode(), files)))
    first, second, last = (each["text"] for each in answer["result"]["content"])
    assert first.startswith("NOT saved on this computer")
    assert "no call has asked for it" in second
    assert last == "saved: x"
    assert (taken.read_text(), wanted.read_text(), other.exists()) == ("mine", "new", False)


def test_a_name_with_a_slash_at_its_end_is_carried_too(tmp_path: Path) -> None:
    """The server takes it for a picture as well."""
    assert list(files_of({"save_to": f"{tmp_path}/a.png/"}).writes) == [f"{tmp_path}/a.png"]
