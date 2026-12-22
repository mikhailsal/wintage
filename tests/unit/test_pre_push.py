"""hooks/pre-push refuses a commit the leak check cannot see. The gates themselves are stubbed."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / "hooks" / "pre-push"


def git(repo: Path, *args: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    return subprocess.run(
        ["git", *who, *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    git(tmp_path, "init", "-q", "-b", "main")
    checks = tmp_path / "tools" / "quality" / "check.sh"
    checks.parent.mkdir(parents=True)
    checks.write_text("echo gates ran\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "first")
    return tmp_path


def push(repo: Path, *oids: str) -> subprocess.CompletedProcess[str]:
    lines = "".join(f"refs/heads/x {oid} refs/heads/x {'0' * 40}\n" for oid in oids)
    return subprocess.run(
        [str(HOOK)], cwd=repo, input=lines, check=False, capture_output=True, text=True
    )


def test_commits_the_leak_check_sees_reach_the_gates(repo: Path) -> None:
    git(repo, "tag", "-a", "v1", "-m", "v1")
    git(repo, "switch", "-q", "--detach")
    git(repo, "commit", "-q", "--allow-empty", "-m", "detached")
    seen = [git(repo, "rev-parse", name) for name in ("main", "v1", "HEAD")]
    done = push(repo, *seen, "0" * 40)
    assert (done.returncode, done.stdout) == (0, "gates ran\n")


def test_a_commit_on_no_branch_is_refused(repo: Path) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", "lost")
    lost = git(repo, "rev-parse", "HEAD")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    done = push(repo, git(repo, "rev-parse", "main"), lost)
    assert done.returncode == 1
    assert f"{lost} (for refs/heads/x) is on no branch or tag" in done.stdout
    assert "gates ran" not in done.stdout
