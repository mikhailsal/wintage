"""``wintage build`` with a real emulator, and a guest of 60 bytes in place of Windows."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wintage import cli
from wintage.fat import first_partition, run
from wintage.throwaway import run_names
from wintage.workspace import Workspace

sys.path.insert(0, str(Path(__file__).parents[1] / "unit"))
from cdimage import make_cd

pytestmark = pytest.mark.integration

CODE = 62  # where the code of the boot sector starts, after what describes the floppy
SAY = bytes.fromhex(
    "31c0 8ed8"  # xor ax,ax; mov ds,ax
    # A second of the BIOS timer: a guest off at once may be gone before `start` looks for it
    "fb 8b1e6c04 83c312 f4 a16c04 2bc3 78f8"  # sti; bx = [46c] + 18; hlt until [46c] is there
    "be{}7c fc"  # mov si,text; cld
    "ac 84c0 7408 b400 31d2 cd17 ebf3"  # each letter to the BIOS printer service, LPT1
    "b80153 31db cd15"  # connect to the power management of the BIOS
    "b80753 bb0100 b90300 cd15 f4 ebfd".format(f"{CODE + 58:02x}")  # all devices: off
)
MACHINE = """
[qemu]
memory_mb = 16
[disk]
size = "600M"
[cdrom]
media = "cd"
[ports]
parallel_file = true
"""
INSTALL = """
done = "test: done"
failed = "test: failed"
timeout = {timeout}
not_on_floppy = ["OLD.TXT"]
[[copy]]
from = "SYSTEM"
to = "c:/A/CABS"
[[file]]
text = "answers.txt"
to = "c:/A/CABS/ANSWERS.INF"
encoding = "cp1251"
[[file]]
text = "answers.txt"
to = "a:/ANSWERS.INF"
encoding = "cp866"
"""


def _floppy(folder: Path, words: bytes) -> bytes:
    sector, image = folder / "sector", folder / "floppy"
    sector.write_bytes((b"\xeb\x3c\x90".ljust(CODE, b"\0") + SAY + words + b"\0").ljust(512, b"\0"))
    run(["mformat", "-C", "-i", str(image), "-f", "1440", "-B", str(sector), "::"])
    (folder / "OLD.TXT").write_text("old")
    run(["mcopy", "-i", str(image), str(folder / "OLD.TXT"), "::"])
    data = bytearray(image.read_bytes())
    data[510:512] = b"\x55\xaa"
    return bytes(data)


def _root(folder: Path, words: bytes, timeout: int = 60) -> Path:
    for name in ("qemu-system-i386", "qemu-img", "mformat"):
        if shutil.which(name) is None:
            pytest.skip(f"no {name}")
    files = {"SYSTEM/BASE1.CAB": b"one" * 5000, "SYSTEM/BASE2.CAB": b"two"}
    (folder / "cd").write_bytes(make_cd(files, _floppy(folder, words)))
    (folder / "local.toml").write_text(
        f'[media]\ncd = "{folder / "cd"}"\n[secrets]\nkey = "very secret"\n'
    )
    (folder / "machines").mkdir()
    (folder / "machines" / "tiny.toml").write_text(MACHINE)
    (folder / "installs" / "tiny").mkdir(parents=True)
    (folder / "installs" / "tiny" / "install.toml").write_text(INSTALL.format(timeout=timeout))
    (folder / "installs" / "tiny" / "answers.txt").write_text("Ключ={secret:key}\n", "utf-8")
    return folder


def _read(image: str, path: str) -> bytes:
    environment = {**os.environ, "MTOOLS_SKIP_CHECK": "1"}
    command = ["mtype", "-i", image, f"::{path}"]
    return subprocess.run(command, check=True, capture_output=True, env=environment).stdout


def test_a_machine_is_built_and_its_disk_has_the_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _root(tmp_path, b"test: begins\r\ntest: done\r\n")
    assert cli.main(["--root", str(root), "build", "tiny"]) == 0
    told = capsys.readouterr()
    assert "test: begins" in told.out
    assert "no fonts" in told.err  # it is no Windows
    assert "very secret" not in told.out + told.err
    disk = root / "var" / "tiny" / "disk.qcow2"
    raw = tmp_path / "raw"
    run(["qemu-img", "convert", "-O", "raw", str(disk), str(raw)])
    partition = first_partition(raw)
    assert _read(partition, "A/CABS/BASE1.CAB") == b"one" * 5000
    assert _read(partition, "A/CABS/ANSWERS.INF") == "Ключ=very secret\r\n".encode("cp1251")
    workspace = Workspace(root)
    assert run_names(workspace.paths(workspace.machine("tiny"))) == []
    assert cli.main(["--root", str(root), "build", "tiny"]) == 1
    assert "has a disk already" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("words", "message"),
    [(b"test: failed\r\n", "setup failed|before it said"), (b"what?\r\n", "before it said")],
)
def test_no_disk_is_left_of_a_build_that_failed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], words: bytes, message: str
) -> None:
    root = _root(tmp_path, words)
    assert cli.main(["--root", str(root), "build", "tiny"]) == 1
    error = capsys.readouterr().err
    assert any(part in error for part in message.split("|")), error
    assert not (root / "var" / "tiny" / "disk.qcow2").exists()
    assert not list((root / "var" / "tiny" / "runs").iterdir())
