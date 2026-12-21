from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

import check_leaks

if TYPE_CHECKING:
    from pathlib import Path

# Not a real key: letters in keyboard order. Built at run time, because the leak check would
# rightly refuse a key-shaped string in this file.
GROUPS = ("QWERT", "YUIOP", "ASDFG", "HJKLZ", "XCVBN")
FAKE_KEY = "-".join(GROUPS)


def git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "local.toml").write_text(f'[secrets]\nwin-key = "{FAKE_KEY}"\n', encoding="utf-8")
    (tmp_path / "README.md").write_text("hello\n", encoding="utf-8")
    git(tmp_path, "add", "README.md")
    git(tmp_path, "commit", "-q", "-m", "first")
    return tmp_path


def secrets(repo: Path) -> check_leaks.Secrets:
    return check_leaks.load_secrets(repo / "local.toml")


def test_secret_found_whatever_the_separators_and_case() -> None:
    found = check_leaks.Secrets({"k": check_leaks.normalize(FAKE_KEY)})
    assert found.found_in(f"key: {' '.join(GROUPS).lower()}.") == ["k"]
    assert found.found_in("".join(GROUPS)) == ["k"]
    assert found.found_in("-".join(GROUPS[:4])) == []


def test_key_shaped_strings() -> None:
    digits = "1234567"
    oem = f"{digits[:5]}-OEM-{digits}-{digits[:5]}"
    assert check_leaks.key_shaped(f"a {FAKE_KEY} b {FAKE_KEY.lower()} c {oem}.") == 3


@pytest.mark.parametrize(
    "text",
    [
        "-".join(["XXXXX"] * 5),
        "00000-OEM-0000000-00000",
        "-".join(GROUPS[:4]),
        "-".join((*GROUPS, "ABCDE")),
        " ".join(GROUPS),
        "about which there those would",
    ],
)
def test_not_key_shaped(text: str) -> None:
    assert check_leaks.key_shaped(text) == 0


def test_placeholders_and_short_values_are_not_secrets(tmp_path: Path) -> None:
    path = tmp_path / "local.toml"
    path.write_text(
        '[secrets]\nplaceholder = "XXXXX-XXXXX"\nshort = "ab-12"\nnumber = 12345678\n'
        f'real = "{FAKE_KEY}"\n',
        encoding="utf-8",
    )
    assert sorted(check_leaks.load_secrets(path).values) == ["real"]
    assert check_leaks.load_secrets(tmp_path / "missing.toml").values == {}


@pytest.mark.parametrize(
    ("path", "media"),
    [
        ("media/win98se.ISO", True),
        ("var/win98se/disk.qcow2", True),
        ("drivers/pcnet.inf", True),
        ("setup.exe", True),
        ("docs/win98se-install.md", False),
        ("machines/win98se.toml", False),
        ("hooks/pre-push", False),
    ],
)
def test_media_paths(path: str, *, media: bool) -> None:
    assert check_leaks.is_media_path(path) is media


def test_file_problems() -> None:
    none = check_leaks.Secrets({})
    assert check_leaks.check_file("a.md", b"text\n", set(), none) == []
    assert check_leaks.check_file("a.png", b"\x89PNG\0", set(), none) == [
        "a.png: binary file (not in tools/quality/binary_allowlist.txt)"
    ]
    assert check_leaks.check_file("a.png", b"\x89PNG\0", {"a.png"}, none) == []
    big = b"x" * (check_leaks.SIZE_LIMIT + 1)
    assert check_leaks.check_file("big.txt", big, set(), none) == [
        f"big.txt: {len(big)} bytes (limit {check_leaks.SIZE_LIMIT})"
    ]


def test_staged_media_and_secret_are_caught(repo: Path) -> None:
    (repo / "cd.iso").write_bytes(b"CD001")
    (repo / "notes.md").write_text(f"key {FAKE_KEY.lower()}\n", encoding="utf-8")
    git(repo, "add", "cd.iso", "notes.md")
    assert check_leaks.check_staged(repo, secrets(repo)) == [
        "cd.iso: media file extension",
        "notes.md: contains secret 'win-key'",
        "notes.md: 1 string(s) shaped like a product key",
    ]


def test_clean_repository_passes(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_leaks.main([], root=repo) == 0
    assert (
        "leaks ok (tracked files and history; 1 secret(s) from local.toml)"
        in capsys.readouterr().out
    )


def test_secret_removed_from_files_is_still_found_in_history(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "notes.md").write_text(f"{FAKE_KEY}\n", encoding="utf-8")
    git(repo, "add", "notes.md")
    git(repo, "commit", "-q", "-m", "oops")
    git(repo, "rm", "-q", "notes.md")
    git(repo, "commit", "-q", "-m", "remove it")
    assert check_leaks.main([], root=repo) == 1
    out = capsys.readouterr().out
    assert "secret 'win-key' is in the git history" in out
    assert check_leaks.normalize(FAKE_KEY) not in check_leaks.normalize(out)


def test_media_and_binaries_removed_from_files_are_still_found_in_history(repo: Path) -> None:
    (repo / "boot.img").write_bytes(b"\xeb\x3c\x90")
    (repo / "shot.png").write_bytes(b"\x89PNG\0")
    (repo / "notes.md").write_text(f"{FAKE_KEY}\n", encoding="utf-8")
    git(repo, "add", "boot.img", "shot.png", "notes.md")
    git(repo, "commit", "-q", "-m", "oops")
    git(repo, "rm", "-q", "boot.img", "shot.png", "notes.md")
    git(repo, "commit", "-q", "-m", "remove it")
    assert check_leaks.check_history(repo, check_leaks.Secrets({})) == [
        "boot.img: media file extension in the git history",
        "shot.png: binary file in the git history (not in tools/quality/binary_allowlist.txt)",
        "1 string(s) shaped like a product key in the git history",
    ]


def test_without_local_toml_only_media_is_checked(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "local.toml").unlink()
    assert check_leaks.main(["--staged"], root=repo) == 0
    assert "leaks ok (staged files; no local.toml)" in capsys.readouterr().out
