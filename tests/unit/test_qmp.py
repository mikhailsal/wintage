"""The QMP client against a scripted fake QEMU on a Unix socket."""

from __future__ import annotations

import json
import socket
import threading
from typing import TYPE_CHECKING

import pytest

from wintage.qmp import QmpClient, QmpClosedError, QmpError

if TYPE_CHECKING:
    from pathlib import Path

GREETING: dict[str, object] = {"QMP": {"version": {}, "capabilities": []}}
Script = list[tuple[str, list[dict[str, object]]]]


def serve(server: socket.socket, script: Script, seen: list[dict[str, object]]) -> None:
    """Accept one client; for each expected command send the scripted messages."""
    conn, _ = server.accept()
    with conn, conn.makefile("rwb") as stream:
        stream.write(json.dumps(GREETING).encode() + b"\r\n")
        stream.flush()
        for expected, replies in script:
            line = stream.readline()
            if not line:
                return
            request = json.loads(line)
            seen.append(request)
            assert request["execute"] == expected
            for reply in replies:
                stream.write(json.dumps(reply).encode() + b"\r\n")
            stream.flush()


def start_server(path: Path, script: Script, seen: list[dict[str, object]]) -> threading.Thread:
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen(1)
    thread = threading.Thread(target=serve, args=(server, script, seen), daemon=True)
    thread.start()
    return thread


def test_command_returns_its_value_and_keeps_events(tmp_path: Path) -> None:
    path = tmp_path / "qmp.sock"
    seen: list[dict[str, object]] = []
    event: dict[str, object] = {
        "event": "RESET",
        "data": {},
        "timestamp": {"seconds": 1, "microseconds": 0},
    }
    script: Script = [
        ("qmp_capabilities", [{"return": {}}]),
        ("query-status", [event, {"return": {"status": "running", "running": True}}]),
    ]
    thread = start_server(path, script, seen)
    with QmpClient(path, timeout=5) as qmp:
        assert qmp.execute("query-status") == {"status": "running", "running": True}
        assert qmp.events == [event]
    thread.join(5)
    assert seen[1] == {"execute": "query-status"}


def test_arguments_are_sent(tmp_path: Path) -> None:
    path = tmp_path / "qmp.sock"
    seen: list[dict[str, object]] = []
    script: Script = [
        ("qmp_capabilities", [{"return": {}}]),
        ("human-monitor-command", [{"return": ""}]),
    ]
    thread = start_server(path, script, seen)
    with QmpClient(path, timeout=5) as qmp:
        assert qmp.hmp("savevm clean") == ""
    thread.join(5)
    assert seen[1] == {
        "execute": "human-monitor-command",
        "arguments": {"command-line": "savevm clean"},
    }


def test_errors_raise(tmp_path: Path) -> None:
    path = tmp_path / "qmp.sock"
    error: dict[str, object] = {"error": {"class": "GenericError", "desc": "no such device"}}
    script: Script = [("qmp_capabilities", [{"return": {}}]), ("eject", [error])]
    start_server(path, script, [])
    with QmpClient(path, timeout=5) as qmp, pytest.raises(QmpError, match="no such device"):
        qmp.execute("eject", {"device": "cd9"})
    assert not qmp.unanswered  # an error is an answer


def test_a_message_that_is_no_answer_leaves_the_command_unanswered(tmp_path: Path) -> None:
    path = tmp_path / "qmp.sock"
    script: Script = [("qmp_capabilities", [{"return": {}}]), ("query-status", [{"id": 1}])]
    start_server(path, script, [])
    with QmpClient(path, timeout=5) as qmp, pytest.raises(QmpError, match="unexpected message"):
        qmp.execute("query-status")
    assert qmp.unanswered


def test_closed_connection_raises(tmp_path: Path) -> None:
    path = tmp_path / "qmp.sock"
    script: Script = [("qmp_capabilities", [{"return": {}}]), ("query-status", [])]
    start_server(path, script, [])  # reads the command, then hangs up without an answer
    with QmpClient(path, timeout=5) as qmp, pytest.raises(QmpClosedError, match="closed"):
        qmp.execute("query-status")
    assert qmp.unanswered


def test_a_busy_monitor_is_explained(tmp_path: Path) -> None:
    # QEMU accepts a second connection but greets it only when the first one leaves.
    path = tmp_path / "qmp.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen(2)
    with server, pytest.raises(QmpError, match="one client at a time"):
        QmpClient(path, timeout=0.2).connect()


def test_unused_client_refuses_commands(tmp_path: Path) -> None:
    with pytest.raises(QmpError, match="not connected"):
        QmpClient(tmp_path / "none.sock").execute("query-status")


def test_after_a_silence_nothing_more_is_sent(tmp_path: Path) -> None:
    """QEMU would press the key all the same, and whoever sees an error presses it again."""
    path = tmp_path / "qmp.sock"
    seen: list[dict[str, object]] = []
    script: Script = [
        ("qmp_capabilities", [{"return": {}}]),
        ("screendump", []),
        ("input-send-event", [{"return": {}}]),
    ]
    thread = start_server(path, script, seen)
    with QmpClient(path, timeout=0.2) as qmp:
        with pytest.raises(TimeoutError):
            qmp.execute("screendump")
        with pytest.raises(TimeoutError, match="was not sent"):
            qmp.execute("input-send-event")
    thread.join(5)
    assert [each["execute"] for each in seen] == ["qmp_capabilities", "screendump"]
    path.rename(tmp_path / "away.sock")
    with pytest.raises(FileNotFoundError):
        qmp.connect()
    with pytest.raises(QmpError, match="not connected"):  # nor over the old connection
        qmp.execute("input-send-event")
    again = tmp_path / "again.sock"
    start_server(again, [("qmp_capabilities", [{"return": {}}]), ("stop", [{"return": {}}])], [])
    again.rename(path)
    qmp.connect()  # a new connection begins anew
    assert qmp.execute("stop") == {}
    qmp.close()


def test_a_request_that_was_cut_off_is_a_silence_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def cut_off(_client: QmpClient, _message: object) -> None:
        raise TimeoutError("timed out")

    path = tmp_path / "qmp.sock"
    start_server(path, [("qmp_capabilities", [{"return": {}}])], [])
    with QmpClient(path) as qmp:
        monkeypatch.setattr(QmpClient, "_send", cut_off)
        with pytest.raises(TimeoutError, match="timed out"):
            qmp.execute("stop")
        with pytest.raises(TimeoutError, match="was not sent"):
            qmp.execute("stop")
