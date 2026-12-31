from __future__ import annotations

import io
import struct
from typing import TYPE_CHECKING

import pytest
from cdimage import FLOPPY_SECTOR, make_cd

from wintage.iso9660 import SECTOR, IsoError, IsoImage, open_iso

if TYPE_CHECKING:
    from pathlib import Path

FLOPPY = b"\xeb\x3c\x90floppy".ljust(1440 * 1024, b"\0")


def test_files_are_found_by_their_paths_in_any_case() -> None:
    iso = IsoImage(io.BytesIO(make_cd({"README.TXT": b"hi", "WIN98/SETUP.EXE": b"MZ" * 2000})))
    assert iso.read(iso.find("win98/setup.exe")) == b"MZ" * 2000
    assert iso.read(iso.find("/README.TXT")) == b"hi"


def test_a_folder_longer_than_a_sector_is_read_whole_and_without_subfolders() -> None:
    names = [f"FILE{number:03}.CAB" for number in range(100)]
    files = {f"WIN98/{name}": name.encode() for name in names}
    iso = IsoImage(io.BytesIO(make_cd({**files, "WIN98/OLS/AOL.EXE": b"no"})))
    assert [entry.name for entry in iso.files("WIN98")] == names
    assert iso.read(iso.files("WIN98")[-1]) == b"FILE099.CAB"


def test_the_root_of_the_cd_is_a_folder_too() -> None:
    iso = IsoImage(io.BytesIO(make_cd({"SETUP.EXE": b"MZ", "WIN98/README.TXT": b"no"})))
    assert [entry.name for entry in iso.files("/")] == ["SETUP.EXE"]


@pytest.mark.parametrize("path", ["WIN95", "WIN98/NONE.EXE", "README.TXT/X", ""])
def test_what_is_not_there_is_told(path: str) -> None:
    iso = IsoImage(io.BytesIO(make_cd({"README.TXT": b"hi", "WIN98/SETUP.EXE": b"MZ"})))
    with pytest.raises(IsoError, match="on the CD"):
        iso.find(path)


def test_a_file_is_not_a_folder() -> None:
    iso = IsoImage(io.BytesIO(make_cd({"README.TXT": b"hi"})))
    with pytest.raises(IsoError, match="not a folder"):
        iso.files("README.TXT")


def test_the_boot_floppy_is_what_the_cd_boots_from() -> None:
    iso = IsoImage(io.BytesIO(make_cd({"A.TXT": b""}, floppy=FLOPPY)))
    assert iso.boot_floppy() == FLOPPY


def test_a_cd_with_no_boot_floppy_is_told() -> None:
    with pytest.raises(IsoError, match="not bootable"):
        IsoImage(io.BytesIO(make_cd({"A.TXT": b""}))).boot_floppy()
    other = bytearray(make_cd({"A.TXT": b""}, floppy=FLOPPY))
    catalog = struct.unpack_from("<I", other, 17 * SECTOR + 0x47)[0] * SECTOR
    other[catalog + 33] = 0  # no emulation: as on the CDs of Windows 2000
    with pytest.raises(IsoError, match="does not boot from a floppy"):
        IsoImage(io.BytesIO(other)).boot_floppy()


def test_a_wrong_or_cut_off_image_is_told_with_its_name(tmp_path: Path) -> None:
    whole = make_cd({"A.TXT": b""}, floppy=FLOPPY)
    image = tmp_path / "cd"
    for data, message in ((b"\0" * 40000, "not a CD image"), (whole[:3000], "cut off")):
        image.write_bytes(data)
        with pytest.raises(IsoError, match=f"cd: .*{message}"), open_iso(image):
            pass
    image.write_bytes(whole[: (FLOPPY_SECTOR + 1) * SECTOR])
    with pytest.raises(IsoError, match="cut off"), open_iso(image) as iso:
        iso.boot_floppy()


def test_a_file_in_pieces_is_not_read_by_half() -> None:
    data = bytearray(make_cd({"BIG.DAT": b"part"}))
    at = data.index(b"BIG.DAT")
    data[at - 33 + 25] |= 0x80
    iso = IsoImage(io.BytesIO(data))
    with pytest.raises(IsoError, match="several pieces"):
        iso.read(iso.find("BIG.DAT"))


def test_damaged_sizes_are_told_and_not_believed() -> None:
    image = make_cd({"README.TXT": b"hi"})
    at = image.index(b"README.TXT;1") - 33
    huge = bytearray(image)
    struct.pack_into("<I", huge, at + 10, 0xFFFFFFFF)

    class Strict(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            assert size is not None
            assert 0 <= size <= len(image), "this much memory is asked for"
            return super().read(size)

    iso = IsoImage(Strict(huge))
    with pytest.raises(IsoError, match="cut off"):
        iso.read(iso.find("README.TXT"))
    root = struct.unpack_from("<I", image, 16 * SECTOR + 156 + 2)[0] * SECTOR
    short = bytearray(image)
    struct.pack_into("<I", short, 16 * SECTOR + 156 + 10, at - root + 3)
    with pytest.raises(IsoError, match="damaged folder"):
        IsoImage(io.BytesIO(short)).find("README.TXT")
