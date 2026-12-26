"""CD images made of files of this computer."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from wintage.discmaking import DiscError, make_disc
from wintage.iso9660 import SECTOR, open_iso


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


def test_a_folder_and_a_file_are_never_alike_for_dos(tmp_path: Path) -> None:
    (tmp_path / "long name").mkdir()
    (tmp_path / "long_nam").write_text("file")
    disc = tmp_path / "out.iso"
    make_disc([tmp_path / "long name", tmp_path / "long_nam"], disc)
    with open_iso(disc) as image:
        assert image.find("LONG_N_1").is_folder
        assert image.read(image.find("LONG_NAM")) == b"file"


def path_table(data: bytes, volume: int, order: str) -> list[tuple[int, int, bytes]]:
    """Read a path table: the sector of each folder, the number of its parent, its name."""
    size = struct.unpack_from(f"{order}I", data, volume + (132 if order == "<" else 136))[0]
    start = struct.unpack_from(f"{order}I", data, volume + (140 if order == "<" else 148))[0]
    at, end, found = start * SECTOR, start * SECTOR + size, []
    while at < end:
        length, _, sector, parent = struct.unpack_from(f"{order}BBIH", data, at)
        found.append((sector, parent, data[at + 8 : at + 8 + length]))
        at += 8 + length + length % 2
    return found


def test_the_path_tables_lead_to_the_folders(tmp_path: Path) -> None:
    (tmp_path / "in" / "b" / "deep").mkdir(parents=True)
    (tmp_path / "in" / "a").mkdir()
    disc = tmp_path / "out.iso"
    make_disc([tmp_path / "in"], disc)
    data = disc.read_bytes()
    for volume, letters in ((16 * SECTOR, "ascii"), (17 * SECTOR, "utf-16-be")):
        table = path_table(data, volume, "<")
        assert table == path_table(data, volume, ">")
        names = [name.decode(letters).lower() for _, _, name in table[1:]]
        assert names == ["in", "a", "b", "deep"]
        assert [parent for _, parent, _ in table] == [1, 1, 2, 2, 4]
        for sector, parent, _ in table:
            here = data[sector * SECTOR :]  # its first record is its own, the second its parent's
            assert struct.unpack_from("<I", here, 2)[0] == sector
            assert struct.unpack_from(">I", here, 6)[0] == sector
            assert struct.unpack_from("<I", here, here[0] + 2)[0] == table[parent - 1][0]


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
    (tmp_path / "a" / "up").unlink()
    (tmp_path / "a" / "lost").symlink_to(tmp_path / "none")
    with pytest.raises(DiscError, match="broken link"):
        make_disc([tmp_path / "a"], disc)
    with pytest.raises(DiscError, match="no text"):
        make_disc([Path(os.fsdecode(bytes(tmp_path) + b"/bad\xff.txt"))], disc)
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
