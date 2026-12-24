from __future__ import annotations

import io
import os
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
ZERO = "0" * 40


def git(repo: Path, *args: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    return subprocess.run(
        ["git", *who, *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def commit_and_remove(repo: Path, *names: str) -> None:
    git(repo, "add", "--force", *names)
    git(repo, "commit", "-q", "-m", "oops")
    git(repo, "rm", "-q", "-r", *names)
    git(repo, "commit", "-q", "-m", "remove it")


@pytest.fixture(autouse=True)
def _plain_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """No settings of this computer, and no GIT_DIR of a hook that runs the tests."""
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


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


def staged_problems(repo: Path, known: check_leaks.Secrets | None = None) -> list[str]:
    known = known or check_leaks.Secrets({})
    return check_leaks.check_entries(repo, check_leaks.staged_entries(repo), known)


def history_problems(
    repo: Path,
    known: check_leaks.Secrets | None = None,
    push: check_leaks.Push | None = None,
) -> list[str]:
    known = known or check_leaks.Secrets({})
    tracked = check_leaks.index_entries(repo)
    return check_leaks.check_history(repo, tracked, known, push or check_leaks.Push())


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
    "around",
    [
        "win98-{}",
        "cd-key-{}-1",
        "<!--{}-->",
        "_{}_",
        "ABCDE-{}",
        "A{}B",
        "a" + "QQQQQ-" * 4 + "QQQQ{}",  # with the first letter of the key: a placeholder
    ],
)
def test_key_is_found_whatever_is_around_it(around: str) -> None:
    assert check_leaks.key_shaped(around.format(FAKE_KEY)) == 1


def test_oem_is_no_placeholder_inside_a_group() -> None:
    assert check_leaks.key_shaped("-".join(["XXOEM", *["XXXXX"] * 4])) == 1


@pytest.mark.parametrize(
    "text",
    [
        "-".join(["XXXXX"] * 5),
        "00000-OEM-0000000-00000",
        "-".join(GROUPS[:4]),
        " ".join(GROUPS),
        "about which there those would",
    ],
)
def test_not_key_shaped(text: str) -> None:
    assert check_leaks.key_shaped(text) == 0


def test_placeholders_are_not_secrets(tmp_path: Path) -> None:
    path = tmp_path / "local.toml"
    path.write_text(
        f'[secrets]\nplaceholder = "XXXXX-XXXXX"\nempty = ""\nreal = "{FAKE_KEY}"\n',
        encoding="utf-8",
    )
    assert sorted(check_leaks.load_secrets(path).values) == ["real"]
    assert check_leaks.load_secrets(tmp_path / "missing.toml").values == {}


@pytest.mark.parametrize(
    "text",
    [
        '[secrets]\nshort = "ab-12"\n',
        '[secrets]\nmarks = "!?!?!?!?!?"\n',
        "[secrets]\nnumber = 12345678\n",
        f'[secrets.win98]\nkey = "{FAKE_KEY}"\n',
        f'secrets = "{FAKE_KEY}"\n',
        f"[secrets]\nkey = {FAKE_KEY}\n",
    ],
    ids=["short", "marks", "number", "nested", "not-a-table", "not-toml"],
)
def test_a_secret_that_cannot_be_searched_for_fails(
    repo: Path, text: str, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "local.toml").write_text(text, encoding="utf-8")
    assert check_leaks.main([], root=repo) == 1
    out = capsys.readouterr().out
    assert "the leak check could not run: local.toml" in out
    assert FAKE_KEY not in out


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
    binary = "binary file (not in tools/quality/binary_allowlist.txt)"
    assert check_leaks.check_file("a.md", "текст\n".encode(), set(), none) == []
    assert check_leaks.check_file("a.png", b"\x89PNG\0", {"a.png"}, none) == []
    for data in (b"\x89PNG\0", b"\xff" * 512, b"x" * 9000 + b"\0"):
        assert check_leaks.check_file("a.dat", data, set(), none) == [binary]
    big = b"x" * (check_leaks.SIZE_LIMIT + 1)
    assert check_leaks.check_file("big.txt", big, set(), none) == [
        f"{len(big)} bytes (limit {check_leaks.SIZE_LIMIT})"
    ]
    words = f"name\0{FAKE_KEY}\0value"
    encodings = ("utf-8", "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be")
    for data in (f"「{FAKE_KEY}」".encode("utf-16"), *map(words.encode, encodings)):
        assert check_leaks.check_file("a.reg", data, {"a.reg"}, none) == [
            "1 string(s) shaped like a product key"
        ]


def test_staged_media_and_secret_are_caught(repo: Path) -> None:
    (repo / "cd.iso").write_bytes(b"CD001")
    (repo / "notes.md").write_text(f"key {FAKE_KEY.lower()}\n", encoding="utf-8")
    git(repo, "add", "cd.iso", "notes.md")
    assert staged_problems(repo, secrets(repo)) == [
        "cd.iso: media file extension",
        "notes.md: contains secret 'win-key'",
        "notes.md: 1 string(s) shaped like a product key",
    ]


def test_clean_repository_passes(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_leaks.main([], root=repo) == 0
    assert "leaks ok (index and history; 1 secret(s) from local.toml)" in capsys.readouterr().out


def test_secret_removed_from_files_is_still_found_in_history(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "notes.md").write_text(f"{FAKE_KEY}\n", encoding="utf-8")
    commit_and_remove(repo, "notes.md")
    assert check_leaks.main([], root=repo) == 1
    out = capsys.readouterr().out
    assert "notes.md in the git history: contains secret 'win-key'" in out
    assert "rewrite before pushing" in out
    assert check_leaks.normalize(FAKE_KEY) not in check_leaks.normalize(out)


def test_files_removed_from_git_are_still_found_in_history(repo: Path) -> None:
    (repo / ".gitattributes").write_text("*.dat diff\n", encoding="utf-8")
    (repo / "boot.img").write_bytes(b"\xeb\x3c\x90")
    (repo / "dump.dat").write_bytes(b"\0" * 9)
    (repo / "big.txt").write_bytes(b"x" * (check_leaks.SIZE_LIMIT + 1))
    (repo / "notes.md").write_text(f"{FAKE_KEY}\n", encoding="utf-8")
    commit_and_remove(repo, ".gitattributes", "boot.img", "dump.dat", "big.txt", "notes.md")
    assert history_problems(repo) == [
        f"big.txt in the git history: {check_leaks.SIZE_LIMIT + 1} bytes "
        f"(limit {check_leaks.SIZE_LIMIT})",
        "boot.img in the git history: media file extension",
        "dump.dat in the git history: binary file (not in tools/quality/binary_allowlist.txt)",
        "notes.md in the git history: 1 string(s) shaped like a product key",
    ]


def test_every_version_in_the_history_is_read_whole(repo: Path) -> None:
    """No patch holds this secret: it is whole only in the version between two commits."""
    half, rest = FAKE_KEY[:14], FAKE_KEY[14:]
    for middle in ("a comment\n", "", "a comment\n"):
        (repo / "notes.md").write_text(f"{half}\n{middle}{rest}\n", encoding="utf-8")
        git(repo, "add", "notes.md")
        git(repo, "commit", "-q", "-m", "edit")
    assert history_problems(repo, secrets(repo)) == [
        "notes.md in the git history: contains secret 'win-key'"
    ]


@pytest.mark.parametrize("staged", [True, False])
def test_a_path_with_a_key_is_found_and_hidden(
    repo: Path, capsys: pytest.CaptureFixture[str], *, staged: bool
) -> None:
    (repo / f"win98-{FAKE_KEY}.iso").write_bytes(b"CD001")
    if staged:
        git(repo, "add", "--force", "--all")
    else:
        commit_and_remove(repo, f"win98-{FAKE_KEY}.iso")
    assert check_leaks.main(["--staged"] if staged else [], root=repo) == 1
    out = capsys.readouterr().out
    assert "the path contains secret 'win-key'" in out
    assert "media file extension" in out
    assert check_leaks.normalize(FAKE_KEY) not in check_leaks.normalize(out)


def test_only_a_staged_allowlist_counts(repo: Path) -> None:
    (repo / "shot.png").write_bytes(b"\x89PNG\0")
    listed = repo / "tools" / "quality" / "binary_allowlist.txt"
    listed.parent.mkdir(parents=True)
    listed.write_text("# comment\n\nshot.png  # the owner agreed\n", encoding="utf-8")
    git(repo, "add", "shot.png")
    assert staged_problems(repo) == [
        "shot.png: binary file (not in tools/quality/binary_allowlist.txt)"
    ]
    git(repo, "add", "tools")
    assert staged_problems(repo) == []
    commit_and_remove(repo, "shot.png", "tools")
    git(repo, "checkout", "-q", "HEAD~1", "--", "tools")
    assert history_problems(repo) == []


def test_deleted_files_links_and_submodules_are_not_misread(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "disk.raw"
    outside.write_bytes(b"\0" * 9)
    (repo / "disk").symlink_to(outside)
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "add", "disk")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
    git(repo, "rm", "-q", "README.md")
    assert staged_problems(repo) == []
    git(repo, "commit", "-q", "-m", "a link and a submodule")
    assert check_leaks.main([], root=repo) == 0


def test_a_key_in_a_submodule_path_is_found(repo: Path) -> None:
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},sub-{FAKE_KEY}")
    problem = "the path 1 string(s) shaped like a product key"
    assert staged_problems(repo) == [f"(path hidden, object of a submodule): {problem}"]
    git(repo, "commit", "-q", "-m", "submodule")
    git(repo, "rm", "-q", "--cached", f"sub-{FAKE_KEY}")
    git(repo, "commit", "-q", "-m", "remove it")
    assert history_problems(repo) == [
        f"(path hidden, object of a submodule) in the git history: {problem}"
    ]


def test_without_local_toml_only_media_is_checked(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "local.toml").unlink()
    assert check_leaks.main(["--staged"], root=repo) == 0
    assert "leaks ok (staged files; no secrets)" in capsys.readouterr().out


def test_content_added_by_a_merge_is_found_in_history(repo: Path) -> None:
    git(repo, "config", "log.diffMerges", "off")
    git(repo, "config", "log.showRoot", "false")
    git(repo, "switch", "-q", "-c", "side")
    git(repo, "commit", "-q", "--allow-empty", "-m", "side")
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "side")
    (repo / "notes.md").write_text(f"{FAKE_KEY}\n", encoding="utf-8")
    (repo / "shot.png").write_bytes(b"\x89PNG\0")
    git(repo, "add", "notes.md", "shot.png")
    git(repo, "commit", "-q", "-m", "merge side")
    git(repo, "rm", "-q", "notes.md", "shot.png")
    git(repo, "commit", "-q", "-m", "remove it")
    assert history_problems(repo) == [
        "notes.md in the git history: 1 string(s) shaped like a product key",
        "shot.png in the git history: binary file (not in tools/quality/binary_allowlist.txt)",
    ]


@pytest.mark.parametrize(
    ("command", "place"),
    [
        (("commit", "-q", "--allow-empty", "-m", f"the key is {FAKE_KEY}"), "commit"),
        (("tag", "-a", "v1", "-m", f"the key is {FAKE_KEY}"), "tag"),
        (("branch", FAKE_KEY), "ref names"),
        (("commit", "-q", "--allow-empty", "-m", "x", "--author", f"{FAKE_KEY} <a@b>"), "commit"),
    ],
    ids=["commit", "tag", "branch", "author"],
)
def test_key_outside_the_files_is_found(repo: Path, command: tuple[str, ...], place: str) -> None:
    git(repo, *command)
    if place != "ref names":
        place += (
            f" {git(repo, 'rev-parse', 'v1' if place == 'tag' else 'HEAD')[:12]} in the git history"
        )
    assert history_problems(repo, secrets(repo)) == [
        f"{place}: contains secret 'win-key'",
        f"{place}: 1 string(s) shaped like a product key",
    ]


def test_a_key_in_a_commit_with_an_old_encoding_is_found(repo: Path) -> None:
    git(repo, "config", "i18n.commitEncoding", "Shift_JIS")
    (repo / "message").write_bytes(f"【{FAKE_KEY}】".encode("shift_jis"))
    git(repo, "commit", "-q", "--allow-empty", "-F", "message")
    oid = git(repo, "rev-parse", "HEAD")
    assert history_problems(repo) == [
        f"commit {oid[:12]} in the git history: 1 string(s) shaped like a product key"
    ]


def test_a_tag_kept_inside_a_merge_commit_is_found(repo: Path) -> None:
    head, tree = (git(repo, "rev-parse", name) for name in ("HEAD", "HEAD^{tree}"))
    who = "t <t@example.invalid> 0 +0000"
    (repo / "merge").write_text(
        f"tree {tree}\nparent {head}\nauthor {who}\ncommitter {who}\n"
        f"mergetag object {head}\n type commit\n tag v1\n tagger {who}\n \n {FAKE_KEY}\n\nmerge\n",
        encoding="utf-8",
    )
    oid = git(repo, "hash-object", "-t", "commit", "-w", "merge")
    assert history_problems(repo, push=check_leaks.Push((oid,))) == [
        f"commit {oid[:12]} in the git history: 1 string(s) shaped like a product key"
    ]


def test_staged_file_turned_into_a_link_is_checked(repo: Path) -> None:
    (repo / "README.md").unlink()
    (repo / "README.md").symlink_to(FAKE_KEY)
    git(repo, "add", "README.md")
    assert staged_problems(repo) == ["README.md: 1 string(s) shaped like a product key"]


@pytest.mark.parametrize("args", [[], ["--staged"]])
def test_a_failing_git_is_not_a_clean_result(
    repo: Path, args: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / ".git" / "HEAD").write_text("broken\n", encoding="utf-8")
    assert check_leaks.main(args, root=repo) == 1
    out = capsys.readouterr().out
    assert "the leak check could not run: git" in out
    assert "leaks ok" not in out


def test_a_shallow_history_is_not_a_clean_result(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", "second")
    shallow = tmp_path / "shallow"
    git(repo, "clone", "-q", "--depth", "1", repo.as_uri(), str(shallow))
    assert check_leaks.main([], root=shallow) == 1
    assert "run git fetch --unshallow" in capsys.readouterr().out


def test_a_missing_object_is_not_a_clean_result(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (entry,) = check_leaks.index_entries(repo, "README.md")
    (repo / ".git" / "objects" / entry.oid[:2] / entry.oid[2:]).unlink()
    assert check_leaks.main([], root=repo) == 1
    assert f"git has no content for object {entry.oid}" in capsys.readouterr().out


def test_an_object_that_goes_away_is_not_a_clean_result(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """git listed the object, and does not have it when it is asked for the content."""
    fake = tmp_path / "fake-git"
    fake.write_text(
        '#!/bin/sh\ncase "$*" in *"cat-file --batch") read -r oid; echo "$oid missing";; '
        '*) exec git "$@";; esac\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setattr(check_leaks, "GIT", (str(fake),))
    with pytest.raises(check_leaks.CannotCheckError, match="git could not read object"):
        list(check_leaks.contents(repo, check_leaks.index_entries(repo)))
    with pytest.raises(check_leaks.CannotCheckError, match="git could not read object"):
        list(check_leaks.commits_and_tags(repo, check_leaks.Push()))


@pytest.mark.parametrize(
    "ending",
    [
        "{oid} commit 9\ntoo short",
        "{oid} commit 520",
        "{oid} commit invalid\n\n",
        "",
        "{oid} commit 4\nmore\nthan that\n",
    ],
)
def test_a_malformed_answer_is_not_a_clean_result(
    repo: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", "second")
    last = git(repo, "rev-list", "HEAD").split()[-1]
    real = check_leaks.git

    def broken(root: Path, *args: str, stdin: bytes = b"") -> bytes:
        output = real(root, *args, stdin=stdin)
        if args != ("cat-file", "--batch"):
            return output
        return output[: output.rindex(last.encode())] + ending.format(oid=last).encode()

    monkeypatch.setattr(check_leaks, "git", broken)
    with pytest.raises(check_leaks.CannotCheckError, match=r"could not read object|more than it"):
        list(check_leaks.commits_and_tags(repo, check_leaks.Push()))


def test_a_replaced_commit_is_checked_as_it_is_pushed(repo: Path) -> None:
    clean = git(repo, "rev-parse", "HEAD")
    (repo / "notes.md").write_text(f"{FAKE_KEY}\n", encoding="utf-8")
    git(repo, "add", "notes.md")
    git(repo, "commit", "-q", "-m", "oops")
    git(repo, "replace", "HEAD", clean)
    git(repo, "rm", "-q", "--cached", "notes.md")
    assert history_problems(repo) == [
        "notes.md in the git history: 1 string(s) shaped like a product key"
    ]


def push(repo: Path, monkeypatch: pytest.MonkeyPatch, *lines: str) -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO("".join(f"{line}\n" for line in lines)))
    return check_leaks.main(["--push"], root=repo)


def test_a_push_is_checked_by_object_and_not_by_branch(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A commit and a tag that no ref leads to are pushed by their ids."""
    clean = git(repo, "rev-parse", "HEAD")
    git(repo, "tag", "-a", "inner", "-m", f"the key is {FAKE_KEY}")
    git(repo, "tag", "-a", "outer", "-m", "a tag of a tag", "inner")
    tag = git(repo, "rev-parse", "outer")
    git(repo, "tag", "-d", "inner", "outer")
    (repo / "boot.iso").write_bytes(b"CD001")
    commit_and_remove(repo, "boot.iso")
    lost = git(repo, "rev-parse", "HEAD")
    git(repo, "reset", "-q", "--hard", clean)
    assert push(repo, monkeypatch, f"HEAD {clean} refs/heads/x {ZERO}") == 0
    capsys.readouterr()
    assert push(repo, monkeypatch, f"{lost} {lost} refs/heads/x {ZERO}") == 1
    assert "boot.iso in the git history: media file extension" in capsys.readouterr().out
    assert push(repo, monkeypatch, f"{tag} {tag} refs/tags/v1 {ZERO}") == 1
    assert "in the git history: contains secret 'win-key'" in capsys.readouterr().out


def test_the_name_on_the_remote_is_checked(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    head = git(repo, "rev-parse", "HEAD")
    for name in (FAKE_KEY, f"release\N{NO-BREAK SPACE}{FAKE_KEY}"):
        assert push(repo, monkeypatch, f"HEAD@{{1 day ago}} {head} refs/heads/{name} {ZERO}") == 1
        out = capsys.readouterr().out
        assert "ref names: contains secret 'win-key'" in out
        assert check_leaks.normalize(FAKE_KEY) not in check_leaks.normalize(out)
    # Deleting such a branch is how one repairs it.
    assert push(repo, monkeypatch, f"(delete) {ZERO} refs/heads/{FAKE_KEY} {head}") == 0
    unknown = (f"HEAD {oid} refs/heads/x {ZERO}" for oid in ("0", "HEAD", head[:12], ZERO))
    for line in ("something else", "", f"(delete) {head} refs/heads/x {ZERO}", *unknown):
        assert push(repo, monkeypatch, line) == 1


def test_a_ref_to_a_file_is_not_a_clean_result(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    blob = git(repo, "rev-parse", "HEAD:README.md")
    assert push(repo, monkeypatch, f"{blob} {blob} refs/tags/v1 {ZERO}") == 1
    git(repo, "tag", "file", blob)
    assert check_leaks.main([], root=repo) == 1
    assert capsys.readouterr().out.count("not a commit") == 2
