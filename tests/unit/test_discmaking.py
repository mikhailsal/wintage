"""CD images made of files of this computer."""

from __future__ import annotations

import os
import struct
from typing import TYPE_CHECKING

import pytest

from wintage.discmaking import DiscError, make_disc
from wintage.iso9660 import SECTOR, open_iso

if TYPE_CHECKING:
    from pathlib import Path


def joliet(disc: Path) -> dict[str, bytes]:
    """Read the files by their real names, as Windows does."""
    data = disc.read_bytes()
    volume = data[17 * SECTOR : 18 * SECTOR]
    assert (volume[0], volume[88:91]) == (2, b"%/E")
    found: dict[str, bytes] = {}

    def walk(record: bytes, path: str) -> None:
        sector, size = struct.unpack_from("<I", record, 2)[0], struct.unpack_from("<I", record, 10)
        content = data[sector * SECTOR : sector * SECTOR + size[0]]
        if not record[25] & 2:
            found[path.removesuffix(";1")] = content
            return
        at = 0
        while at < len(content):
            length = content[at]
            if not length:  # the rest of the sector is empty
                at += SECTOR - at % SECTOR
                continue
            each = content[at : at + length]
            name = each[33 : 33 + each[32]]
            if len(name) > 1:
                walk(each, f"{path}/{name.decode('utf-16-be')}")
            at += length

    walk(volume[156:190], "")
    return found


def test_files_keep_their_names_and_bytes(tmp_path: Path) -> None:
    game = tmp_path / "Игра про космос"
    (game / "data" / "deep").mkdir(parents=True)
    (game / "Прочти меня.txt").write_bytes("привет".encode("cp1251"))
    (game / "empty.dat").touch()
    (game / "data" / "deep" / "big.bin").write_bytes(b"0123456789" * 1000)
    single = tmp_path / "setup.exe"
    single.write_bytes(b"MZ")
    disc = tmp_path / "out.iso"
    size = make_disc([single, game], disc)
    assert size == disc.stat().st_size
    assert size % SECTOR == 0
    assert joliet(disc) == {
        "/setup.exe": b"MZ",
        "/Игра про космос/Прочти меня.txt": "привет".encode("cp1251"),
        "/Игра про космос/empty.dat": b"",
        "/Игра про космос/data/deep/big.bin": b"0123456789" * 1000,
    }


def test_dos_sees_short_names_each_its_own(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    for name in ("long name one.txt", "long name two.txt", "LONG_NAM.TXT", "readme"):
        (folder / name).write_text(name)
    disc = tmp_path / "out.iso"
    make_disc([folder], disc)
    with open_iso(disc) as image:
        assert image.read(image.find("IN/LONG_NAM.TXT")) == b"LONG_NAM.TXT"  # a short name is kept
        assert image.read(image.find("IN/LONG_N_1.TXT")) == b"long name one.txt"
        assert image.read(image.find("IN/LONG_N_2.TXT")) == b"long name two.txt"


def test_a_folder_of_many_files_takes_many_sectors(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    for number in range(500):
        (folder / f"file number {number}.txt").write_text(str(number))
    disc = tmp_path / "out.iso"
    make_disc([folder], disc)
    files = joliet(disc)
    assert len(files) == 500
    assert files["/in/file number 321.txt"] == b"321"


def test_what_cannot_be_on_a_cd_is_told(tmp_path: Path) -> None:
    disc = tmp_path / "out.iso"
    with pytest.raises(DiscError, match="no such file"):
        make_disc([tmp_path / "none"], disc)
    bad = tmp_path / "what?.txt"
    bad.touch()
    with pytest.raises(DiscError, match="no such name"):
        make_disc([bad], disc)
    (tmp_path / "a").mkdir()
    (tmp_path / "Setup.exe").touch()
    (tmp_path / "a" / "setup.EXE").touch()
    with pytest.raises(DiscError, match="two things"):
        make_disc([tmp_path / "Setup.exe", tmp_path / "a" / "setup.EXE"], disc)
    (tmp_path / "a" / "up").symlink_to(tmp_path)
    with pytest.raises(DiscError, match="link to a folder"):
        make_disc([tmp_path / "a"], disc)
    assert not disc.exists()


def test_a_file_that_grows_meanwhile_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "log.txt"
    file.write_text("one")
    real = os.fstat

    def grown(number: int) -> os.stat_result:
        with file.open("a") as more:
            more.write("more")
        return real(number)

    monkeypatch.setattr(os, "fstat", grown)
    with pytest.raises(DiscError, match="changes while"):
        make_disc([file], tmp_path / "out.iso")
