from __future__ import annotations

import shutil
import struct
from pathlib import Path

import pytest

from wintage import fat
from wintage.fat import first_partition, make_disk, run
from wintage.qemu import LaunchError


def test_a_failure_and_a_missing_program_are_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(LaunchError, match=r"ls: .*no-such-file"):
        run(["ls", str(tmp_path / "no-such-file")])
    monkeypatch.setattr("wintage.fat.shutil.which", lambda _name: None)
    with pytest.raises(LaunchError, match="install mtools"):
        run(["mcopy"])
    with pytest.raises(LaunchError, match="install qemu-utils"):
        run(["qemu-img"])


@pytest.mark.parametrize(
    ("kind", "signature", "offset"),
    [(0x0B, b"\x55\xaa", 63 * 512), (0x07, b"\x55\xaa", None), (0x0B, b"\0\0", None)],
)
def test_only_a_fat_partition_is_read(
    tmp_path: Path, kind: int, signature: bytes, offset: int | None
) -> None:
    table = bytearray(512)
    table[450], table[454], table[510:] = kind, 63, signature
    disk = tmp_path / "disk.raw"
    disk.write_bytes(table)
    if offset is None:
        with pytest.raises(LaunchError, match="not FAT"):
            first_partition(disk)
    else:
        assert first_partition(disk) == f"{disk}@@{offset}"


@pytest.fixture
def no_programs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the disk without qemu-img and mtools: only its first sector is looked at."""

    def fake(command: list[str]) -> None:
        if command[0] == "qemu-img":
            with Path(command[-2]).open("wb") as raw:
                raw.truncate(int(command[-1]))

    monkeypatch.setattr(fat, "run", fake)


@pytest.mark.usefixtures("no_programs")
@pytest.mark.parametrize(("gigabytes", "cylinders"), [(2, 520), (4, 1023), (100, 1023)])
def test_the_partition_ends_with_a_cylinder_that_dos_can_tell(
    tmp_path: Path, gigabytes: int, cylinders: int
) -> None:
    raw = tmp_path / "raw"
    assert make_disk(raw, str(gigabytes << 30)) == f"{raw}@@{63 * 512}"
    entry = struct.unpack("<8BII", raw.open("rb").read(512)[446:462])
    head, track, low = entry[5:8]
    assert (head + 1, track & 0x3F) == (128, 63)
    assert (track >> 6) << 8 | low == cylinders - 1
    assert entry[8] + entry[9] == cylinders * 128 * 63
    with raw.open("rb") as disk:  # else the boot code of Windows reads from the floppy
        for sector in (63, 69):
            disk.seek(sector * 512 + 0x40)
            assert disk.read(1) == b"\x80"


@pytest.mark.usefixtures("no_programs")
def test_a_disk_too_small_for_fat32_is_refused(tmp_path: Path) -> None:
    with pytest.raises(LaunchError, match="too small"):
        make_disk(tmp_path / "raw", str(100 << 20))


def test_a_disk_is_made_and_filled(tmp_path: Path) -> None:
    if shutil.which("mformat") is None or shutil.which("qemu-img") is None:
        pytest.skip("needs mtools and qemu-img")
    image = make_disk(tmp_path / "raw", "600M")
    for folder in ("WINDOWS/OPTIONS", "WINDOWS/OPTIONS", "WINDOWS/DRIVERS"):  # two are there
        fat.make_folders(image, folder)
    file = tmp_path / "a.txt"
    for text in ("old", "new"):
        file.write_text(text)
        fat.put(image, [file], "WINDOWS/OPTIONS/B.TXT")
    run(["mcopy", "-i", image, "::WINDOWS/OPTIONS/B.TXT", str(tmp_path / "back")])
    assert (tmp_path / "back").read_text() == "new"
    with pytest.raises(LaunchError):
        fat.delete(image, ["NONE.TXT"])
