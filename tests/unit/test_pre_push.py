"""hooks/pre-push gives the leak check what git says about the push, then runs the gates."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / "hooks" / "pre-push"


@pytest.mark.parametrize("leaks", [0, 1])
def test_the_leak_check_gets_the_push_and_can_stop_it(tmp_path: Path, leaks: int) -> None:
    environ = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, env=environ)
    uv = tmp_path / "bin" / "uv"
    uv.parent.mkdir()
    uv.write_text(f'#!/bin/sh\necho "$*"\ncat\nexit {leaks}\n', encoding="utf-8")
    uv.chmod(0o755)
    gates = tmp_path / "tools" / "quality" / "check.sh"
    gates.parent.mkdir(parents=True)
    gates.write_text("echo gates ran\n", encoding="utf-8")
    environ["PATH"] = f"{uv.parent}{os.pathsep}{environ['PATH']}"
    sent = "refs/heads/x 1 refs/heads/x 0\n"
    done = subprocess.run(
        [str(HOOK)],
        cwd=tmp_path,
        env=environ,
        input=sent,
        check=False,
        capture_output=True,
        text=True,
    )
    said = f"run --locked python tools/quality/check_leaks.py --push\n{sent}"
    assert done.returncode == leaks
    assert done.stdout == (said if leaks else f"{said}gates ran\n")
