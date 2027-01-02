"""``--host``: a command runs on another computer, its files go there and come back.

The other computer is a folder of this one, and ``ssh`` a script that runs the command there.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from wintage import cli
from wintage.acting import Step
from wintage.carried import Carried, carrying, here
from wintage.cli_wait import EXIT_FAILED, EXIT_TIMEOUT, EXIT_USAGE
from wintage.faces import MAX_FILE
from wintage.hosts import KEPT, USUAL_COMMAND, Host, host_of
from wintage.journal import step_fields
from wintage.png import RgbImage, read_png, save_png
from wintage.targets import UsageError
from wintage.waiting import WaitSpec
from wintage.workspace import Workspace

SEEN = RgbImage(4, 2, b"\1\2\3" * 8)
SOUGHT = RgbImage(1, 1, b"\1\2\3")
SSH = """\
#!/bin/sh
printf '%s\\n' "$@" > "$HOME/ssh-said"
for last; do :; done
cd "$HOME/there" && exec sh -c "$last"
"""
# The wintage of the other computer, with a machine that is easy to please.
OTHER = """
import contextlib, sys, time
from pathlib import Path
from types import SimpleNamespace
from wintage import cli, cli_input, cli_recipe, targets, vm
from wintage.image import find
from wintage.png import RgbImage
from wintage.waiting import WaitResult, WaitTimeoutError

SEEN = RgbImage(4, 2, bytes((1, 2, 3)) * 8)

class Paths:
    folder = Path("run").absolute()
    base = None

class FakeVm:
    put = vm.Vm.put
    paths = Paths()
    def status(self):
        return "running"
    def frame(self):
        return SEEN
    def screenshot(self, out, region):
        out.write_bytes(b"a picture")
        return 4, 2
    def wait(self, spec, reference=None):
        if spec.text == "never":
            raise WaitTimeoutError("not seen", "nothing", SEEN)
        if spec.text == "long":
            Path("began").write_text("")
            try:
                time.sleep(60)
            finally:
                Path("ended").write_text(str(sys.exc_info()[0]))
        print("looking", flush=True)
        place = find(SEEN, spec.image) if spec.image else None
        return WaitResult(elapsed=0.5, frame=SEEN, screen=None, found_at=place)

@contextlib.contextmanager
def running(workspace, name):
    yield FakeVm()

def put(vm, files):
    inside = [(each, file.parent) for file in files for each in [file, *file.rglob("*")]]
    print(sorted(str(each.relative_to(folder)) for each, folder in inside))
    print([f.read_text() for f in files if f.is_file()])
    return "a CD"


def play(vm, recipe, values, tell):
    waits = [step.wait for step in recipe.steps]
    tell(f"{recipe.name}: {[(str(w.image_file), w.image.width) for w in waits if w.image]}")
    ok = recipe.name != "fails"
    outcome = SimpleNamespace(ok=ok, message="", frame=SEEN, screen=None)
    return SimpleNamespace(ok=ok, outcome=outcome, end="")

cli.running = cli_input.running = targets.running = cli_recipe.running = running
vm.put, cli_recipe.play = put, play
cli_recipe.words_on_screen = lambda vm, outcome: "a menu"
sys.exit(cli.main())
"""


@pytest.fixture
def there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return the home folder of the other computer; ours is the current one, ``here``."""
    for name in ("bin", "there/tmp", "here"):
        (tmp_path / name).mkdir(parents=True)
    ssh = tmp_path / "bin" / "ssh"
    ssh.write_text(SSH)
    ssh.chmod(0o755)
    other = tmp_path / "there" / "other.py"
    other.write_text(OTHER)
    monkeypatch.setenv("PATH", f"{ssh.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "there" / "tmp"))
    monkeypatch.chdir(tmp_path / "here")
    (tmp_path / "local.toml").write_text(f"[hosts]\nserver = '{sys.executable} other.py'\n")
    return tmp_path / "there"


def call(*words: str) -> int:
    root = str(Path.cwd().parent)
    return cli.main(["--root", root, "--host", "server", *words])


def test_a_command_prints_and_ends_as_it_would_here(
    there: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert call("wait", "win98se@a", "never", "--shot", "late.png") == EXIT_TIMEOUT
    said = capsys.readouterr()
    assert said.out == "late.png: 4x2\n"
    assert said.err.startswith("wintage: timeout: not seen")
    assert read_png(Path("late.png")) == SEEN
    assert not list((there / "tmp").iterdir()), "nothing stays behind there"


def test_the_picture_of_shot_comes_back_under_its_name(
    there: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "here" / "экран 1.png"
    assert call("shot", "win98se@a", str(out)) == 0
    assert out.read_bytes() == b"a picture"
    assert capsys.readouterr().out == f"{out}: 4x2\n"
    assert there.is_dir()


@pytest.mark.usefixtures("there")
def test_a_picture_to_wait_for_goes_along(capsys: pytest.CaptureFixture[str]) -> None:
    save_png(SOUGHT, Path("ok.png"))
    assert call("wait", "win98se@a", "--image", "ok.png", "--shot", "seen.png") == 0
    assert capsys.readouterr().out == "looking\nfound at 0,0 after 0.5 s\nseen.png: 4x2\n"
    assert read_png(Path("seen.png")) == SEEN


@pytest.mark.usefixtures("there")
def test_files_and_folders_of_put_go_along(capsys: pytest.CaptureFixture[str]) -> None:
    Path("data/empty").mkdir(parents=True)
    Path("data/a.txt").write_text("a")
    Path("read me.txt").write_text("текст")
    Path("link.txt").symlink_to("read me.txt")
    assert call("put", "win98se@a", "data", "read me.txt", "link.txt") == 0
    names = ["data", "data/a.txt", "data/empty", "link.txt", "read me.txt"]
    assert capsys.readouterr().out == f"{names}\n{['текст', 'текст']}\na CD\n"


@pytest.mark.usefixtures("there")
def test_a_font_to_add_goes_along(capsys: pytest.CaptureFixture[str]) -> None:
    Path("Game.ttf").write_bytes(b"no font")
    assert call("fonts", "win98se", "--add", "Game.ttf") == 1
    assert "Game.ttf: " in (said := capsys.readouterr().err)
    assert "No such file" not in said


@pytest.mark.usefixtures("there")
def test_a_recipe_goes_along_with_its_pictures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("steps").mkdir()
    save_png(SOUGHT, Path("steps/ok.png"))
    save_png(SEEN, tmp_path / "far.png")  # by its full name, as `draft` writes it
    Path("steps/own.toml").write_text(
        f'about = "Go"\n[[step]]\nuntil_image = "ok.png"\n[[step]]\n'
        f'until_image = "{tmp_path}/far.png"\n'
    )
    assert call("play", "win98se@a", "steps/own.toml", "--shot", "s.png") == 0
    pictures = [("steps/ok.png", 1), (f"{tmp_path}/far.png", 4)]
    assert capsys.readouterr().out == f"own: {pictures}\ns.png: 4x2\n"
    assert call("play", "win98se@a", "true-color") == 0  # one that is there
    assert capsys.readouterr().out == "true-color: []\n"
    Path("fails.toml").write_text('about = "Go"\n[[step]]\nstable = 1\n')
    assert call("play", "win98se@a", "fails.toml") == EXIT_FAILED
    assert "--shot PNG brings one" in capsys.readouterr().err
    Path("bad.toml").write_text('about = "Go"\n[[step]]\nuntil_image = "none.png"\n')
    assert call("play", "win98se@a", "bad.toml") == 1
    assert "none.png" in capsys.readouterr().err


def test_the_journal_there_has_the_names_of_the_files_here(tmp_path: Path) -> None:
    copy = tmp_path / "0" / "ok.png"
    copy.parent.mkdir()
    save_png(SOUGHT, copy)
    with carrying(Carried("/home/me/work", {"/home/me/ok.png": copy})):
        assert here(Path("../ok.png")) == copy
        assert here(Path("/other/file")) == Path("/other/file")
        spec = WaitSpec(image=read_png(copy), image_file=Path("../ok.png"))
        fields = step_fields(Step(wait=spec))
    assert fields == {"until_image": "/home/me/ok.png"}
    assert here(Path("../ok.png")) == Path("../ok.png")


@pytest.mark.usefixtures("there")
def test_what_cannot_go_is_told_before_anything_is_done(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert call("put", "win98se@a", "nothing.txt") == 1
    assert "no such file or folder: nothing.txt" in capsys.readouterr().err
    assert call("shot", "win98se@a", "nowhere/s.png") == EXIT_USAGE
    assert "no folder nowhere" in capsys.readouterr().err
    assert call("wait", "win98se@a", "--image", "nothing.png") == 1
    assert "nothing.png" in capsys.readouterr().err
    Path("large.ttf").touch()
    os.truncate("large.ttf", MAX_FILE + 1)
    Path("folder.ttf").mkdir()
    for name, why in (
        ("folder.ttf", "not a file"),
        ("large.ttf", "larger than 32 MB"),
        ("a.zip", "ends in .ttf"),
    ):
        assert call("fonts", "win98se", "--add", name) == EXIT_USAGE
        assert why in capsys.readouterr().err
    assert not (tmp_path / "ssh-said").exists()


@pytest.mark.usefixtures("there")
def test_a_picture_that_cannot_be_saved_here_is_an_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    Path("old.png").write_bytes(b"")
    Path("old.png").chmod(0o400)
    assert call("shot", "win98se@a", "old.png") == 1
    assert "Permission denied" in capsys.readouterr().err


def test_a_command_nobody_wants_any_more_is_interrupted(there: Path, tmp_path: Path) -> None:
    root = str(tmp_path)
    words = ["--root", root, "--host", "server", "wait", "win98se@a", "long"]
    command = [sys.executable, "-m", "wintage.cli", *words]
    with subprocess.Popen(command, stderr=subprocess.DEVNULL) as waiting:
        _until(there / "began")
        waiting.send_signal(signal.SIGINT)  # to that process alone, as when a connection is lost
    _until(there / "ended")
    assert "KeyboardInterrupt" in (there / "ended").read_text()
    end = time.monotonic() + 10
    while left := list((there / "tmp").iterdir()):
        assert time.monotonic() < end, left
        time.sleep(0.05)


def _until(file: Path) -> None:
    end = time.monotonic() + 20
    while not file.exists():
        assert time.monotonic() < end, f"no {file.name}"
        time.sleep(0.05)


def test_another_computer_without_wintage_is_told(
    there: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "local.toml").write_text("")
    assert call("machines") == 1
    assert f"the wintage of server gave no answer (`{USUAL_COMMAND} serve`)" in (
        capsys.readouterr().err
    )
    (tmp_path / "local.toml").write_text("[hosts]\nserver = 'echo Welcome; exit; echo'\n")
    assert call("machines") == 1
    assert "no answer of wintage, but b'Welcome" in capsys.readouterr().err
    (tmp_path / "local.toml").write_text("[hosts]\nserver = 'exit 255; echo'\n")
    assert call("machines") == 1
    assert "no connection to server" in capsys.readouterr().err
    assert there.is_dir()


@pytest.mark.usefixtures("there")
def test_an_option_unknown_there_is_an_error_of_use(capsys: pytest.CaptureFixture[str]) -> None:
    root = Path.cwd().parent
    other = root / "there" / "other.py"
    # An older one: it takes away what only the newer knows.
    other.write_text(
        textwrap.dedent("""
        import sys
        from wintage import cli
        made = cli.build_parser
        def older():
            parser = made()
            parser._subparsers._group_actions[0].choices.pop("health")
            return parser
        cli.build_parser = older
        sys.exit(cli.main())
        """)
    )
    assert call("health", "win98se@a") == EXIT_USAGE
    assert "invalid choice: 'health'" in capsys.readouterr().err


def test_the_name_of_the_computer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert host_of(Workspace(tmp_path), "server") == Host("server", USUAL_COMMAND)
    with pytest.raises(UsageError):
        host_of(Workspace(tmp_path), "-oProxyCommand=x")
    alone = Host("server").wintage("serve", shared=True)
    assert "ControlPath=none" in alone  # no place for the socket of a shared connection
    (tmp_path / ".ssh").mkdir()
    if len(str(tmp_path / ".ssh")) <= 40:
        assert f"ControlPersist={KEPT}" in Host("server").wintage("serve", shared=True)
    assert alone[-3:] == ["--", "server", f"{USUAL_COMMAND} serve"]


@pytest.mark.usefixtures("there")
def test_agents_get_the_server_of_the_other_computer(tmp_path: Path) -> None:
    words = ["--root", str(tmp_path), "--host", "server", "mcp"]
    asked = '{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
    command = [sys.executable, "-m", "wintage.cli", *words]
    said = subprocess.run(command, input=asked, capture_output=True, text=True, check=True)
    assert json.loads(said.stdout) == {"jsonrpc": "2.0", "id": 1, "result": {}}


@pytest.mark.usefixtures("there")
def test_a_tunnel_lets_the_guests_there_reach_a_port_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def stop(_process: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        if timeout is None and not told:
            told.append(capsys.readouterr().out)
            raise KeyboardInterrupt
        return 0

    told: list[str] = []
    monkeypatch.setattr(subprocess.Popen, "wait", stop)
    assert call("tunnel", "8000", "8001") == 0
    said = told[0]
    assert "port 8000 of this computer is 10.0.2.2:8000 for the guests" in said
    options = (tmp_path / "ssh-said").read_text().splitlines()
    assert "127.0.0.1:8001:127.0.0.1:8001" in options
    assert "ExitOnForwardFailure=yes" in options
    assert "ControlPath=none" in options  # a shared connection would keep the port open
