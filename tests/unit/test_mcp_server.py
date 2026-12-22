"""The protocol of ``wintage mcp``: both kinds of clients, order of calls, cancelling."""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Any

import pytest

from wintage.mcp_server import (
    MAX_LINES,
    META,
    MODERN,
    Cancel,
    JsonObject,
    Lines,
    Server,
    Tool,
    text,
)

if TYPE_CHECKING:
    from collections.abc import Callable

MODERN_META = {f"{META}protocolVersion": MODERN[0], f"{META}clientCapabilities": {}}
PROPERTIES: dict[str, JsonObject] = {
    "machine": {"type": "string"},
    "count": {"type": "integer"},
    "params": {"type": "object", "additionalProperties": {"type": "string"}},
    "seconds": {"type": "number", "minimum": 0},
    "show": {"type": "array", "items": {"type": "string", "enum": ["text", "image"]}},
}


class Client:
    """Sends to a server with one tool ``t`` and keeps the answers."""

    def __init__(self, run: Callable[[JsonObject, Cancel], list[JsonObject]] | None = None) -> None:
        self.answers: list[dict[str, Any]] = []
        self.arrived = threading.Condition()
        tool = Tool("t", "a tool", PROPERTIES, ("machine",), run or (lambda _a, _c: [text("ok")]))
        self.server = Server([tool], "how to", self._take)

    def _take(self, message: JsonObject) -> None:
        with self.arrived:
            self.answers.append(json.loads(json.dumps(message)))
            self.arrived.notify_all()

    def send(self, method: str, params: JsonObject | None = None, key: object = 1) -> None:
        message: JsonObject = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if key is not None:
            message["id"] = key
        self.server.receive(json.dumps(message).encode())

    def call(self, key: int, **arguments: object) -> None:
        self.send("tools/call", {"name": "t", "arguments": arguments, "_meta": MODERN_META}, key)

    def answer(self, key: object = 1) -> dict[str, Any]:
        with self.arrived:
            assert self.arrived.wait_for(lambda: self._find(key), timeout=5), self.answers
            return self._find(key)[0]

    def _find(self, key: object) -> list[dict[str, Any]]:
        return [answer for answer in self.answers if answer["id"] == key]


def test_a_modern_client_discovers_lists_and_calls() -> None:
    client = Client()
    client.send("server/discover", {"_meta": MODERN_META}, 1)
    client.send("tools/list", {"_meta": MODERN_META}, "two")
    client.call(3, machine="m")
    found = client.answer(1)["result"]
    assert found["supportedVersions"] == ["2026-07-28"]
    assert (found["instructions"], found["capabilities"]) == ("how to", {"tools": {}})
    listed = client.answer("two")["result"]
    assert [tool["name"] for tool in listed["tools"]] == ["t"]
    assert listed["tools"][0]["inputSchema"]["required"] == ["machine"]
    called = client.answer(3)["result"]
    assert (called["content"], called["isError"]) == ([{"type": "text", "text": "ok"}], False)
    for result in (found, listed, called):
        assert result["resultType"] == "complete"
        assert result["_meta"][f"{META}serverInfo"]["name"] == "wintage"
    for result in (found, listed):
        assert (result["ttlMs"], result["cacheScope"]) == (3_600_000, "public")


@pytest.mark.parametrize(
    ("asked", "given"), [("2025-06-18", "2025-06-18"), ("2023-01-01", "2025-11-25")]
)
def test_an_older_client_begins_with_a_handshake(asked: str, given: str) -> None:
    client = Client()
    client.send("initialize", {"protocolVersion": asked, "capabilities": {}}, 0)
    client.send("notifications/initialized", key=None)
    client.send("ping", key=1)
    client.send("tools/list", key=2)
    assert client.answer(0)["result"]["protocolVersion"] == given
    assert client.answer(0)["result"]["serverInfo"]["name"] == "wintage"
    assert client.answer(1)["result"] == {}
    assert set(client.answer(2)["result"]) == {"tools"}
    assert len(client.answers) == 3


@pytest.mark.parametrize(
    ("line", "code"),
    [
        (b"{", -32700),
        (b"\xff\xfe", -32700),
        (b"[]", -32600),
        (b'{"id": 1}', -32600),
        (b'{"jsonrpc": "2.0", "id": null, "method": "ping"}', -32600),
        (
            b'{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}',
            -32602,
        ),  # neither a version nor a handshake
        (b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": []}', -32602),
        (b'{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"_meta": 5}}', -32602),
        (b'{"id": 1, "method": "ping"}', -32600),
        (b'{"jsonrpc": "1.0", "id": 1, "method": "ping"}', -32600),
        (b"[" * 200_000, -32700),
    ],
)
def test_malformed_messages_are_answered_with_errors(line: bytes, code: int) -> None:
    client = Client()
    client.server.receive(line)
    assert client.answers[0]["error"]["code"] == code


def test_requests_that_do_not_fit_the_protocol_are_refused() -> None:
    client = Client()
    client.send("tools/list", {"_meta": {f"{META}protocolVersion": "2030-01-01"}}, 1)
    client.send("tools/list", {"_meta": {f"{META}protocolVersion": MODERN[0]}}, 2)
    client.send("ping", {"_meta": MODERN_META}, 3)  # gone from the protocol
    client.send("tools/call", {"name": "nope", "_meta": MODERN_META}, 4)
    codes = [client.answer(key)["error"]["code"] for key in (1, 2, 3, 4)]
    assert codes == [-32022, -32602, -32601, -32602]
    data = {"supported": ["2026-07-28"], "requested": "2030-01-01"}
    assert client.answer(1)["error"]["data"] == data


@pytest.mark.parametrize(
    ("arguments", "words"),
    [
        ({}, "give machine"),
        (
            {"machine": "m", "kyes": []},
            "no parameter 'kyes' (there are: machine, count, params, seconds, show)",
        ),
        ({"machine": 5}, "must be of type string"),
        ({"machine": "m", "params": {"a": 5}}, "params: a must be of type string"),
        ({"machine": "m", "count": True}, "must be of type integer"),
        ({"machine": "m", "seconds": float("nan")}, "a number of a sane size"),
        ({"machine": "m", "seconds": float("inf")}, "a number of a sane size"),
        ({"machine": "m", "seconds": -1}, "must be at least 0"),
        ({"machine": "m", "show": ["sound"]}, "must be one of text, image"),
    ],
)
def test_wrong_arguments_are_explained_to_the_agent(arguments: JsonObject, words: str) -> None:
    client = Client()
    client.call(1, **arguments)
    result = client.answer()["result"]
    assert result["isError"]
    assert words in result["content"][0]["text"]


def test_a_failure_of_a_tool_is_a_result(caplog: pytest.LogCaptureFixture) -> None:
    def fail(arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        raise (ValueError if arguments["machine"] == "known" else KeyError)("why")

    client = Client(fail)
    client.call(1, machine="known")
    client.call(2, machine="bug")
    assert client.answer(1)["result"] | {"_meta": 0} == {
        "resultType": "complete",
        "content": [text("why")],
        "isError": True,
        "_meta": 0,
    }
    assert "internal error: KeyError" in client.answer(2)["result"]["content"][0]["text"]
    assert [record.message for record in caplog.records] == ["t failed"]  # only the bug


def test_calls_of_one_machine_keep_their_order_and_do_not_block_another() -> None:
    gate = threading.Event()
    order: list[object] = []

    def run(arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        if arguments.get("count") == 1:
            assert gate.wait(5)
        order.append(arguments.get("count"))
        return []

    client = Client(run)
    client.call(1, machine="a", count=1)
    client.call(2, machine="a", count=2)
    client.call(3, machine="b", count=3)
    client.answer(3)
    assert order == [3]
    gate.set()
    client.answer(2)
    assert order == [3, 1, 2]


def test_cancelled_calls_stop_and_are_not_answered() -> None:
    begun = threading.Event()
    ran: list[object] = []

    def run(arguments: JsonObject, cancel: Cancel) -> list[JsonObject]:
        ran.append(arguments["count"])
        begun.set()
        if arguments["count"] != 3:
            cancel.sleep(30)
        return []

    client = Client(run)
    for key in (1, 2, 3):
        client.call(key, machine="a", count=key)
    assert begun.wait(5)
    client.send("notifications/cancelled", {"requestId": 2}, None)  # still in the line
    client.send("notifications/cancelled", {"requestId": 1}, None)
    client.send("notifications/cancelled", {"requestId": 99}, None)
    client.send("notifications/cancelled", {"requestId": [1]}, None)  # no id at all
    client.answer(3)
    assert ran == [1, 3]
    assert [answer["id"] for answer in client.answers] == [3]


def test_an_id_that_still_runs_is_refused() -> None:
    gate = threading.Event()

    def run(_arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        assert gate.wait(5)
        return [text("first")]

    client = Client(run)
    client.call(1, machine="a")
    client.call(1, machine="b")
    assert "still runs" in client.answers[0]["error"]["message"]
    client.answers.clear()
    gate.set()
    assert client.answer(1)["result"]["content"] == [text("first")]


def test_a_call_without_a_thread_is_answered_and_forgotten() -> None:
    gate = threading.Event()

    def run(_arguments: JsonObject, _cancel: Cancel) -> list[JsonObject]:
        assert gate.wait(5)
        return []

    client = Client(run)
    for key in range(MAX_LINES):
        client.call(key, machine=f"m@{key}")
    client.call(100, machine="m@more")
    client.call(101, machine="m@0")  # no new thread is needed for this one
    assert "was not begun" in client.answer(100)["error"]["message"]
    gate.set()
    client.answer(101)
    client.answers.clear()
    client.server.serve([])  # waits until the lines are empty
    client.call(100, machine="m@more")
    assert "result" in client.answer(100)


def test_a_line_outlives_a_lost_answer_and_has_no_thread_without_work(
    caplog: pytest.LogCaptureFixture,
) -> None:
    lines = Lines()
    done: list[str] = []

    def lose() -> None:
        raise BrokenPipeError

    for number in range(20):
        lines.submit(f"m@{number}", lose)
        lines.submit(f"m@{number}", lambda: done.append("next"))
    lines.join()
    assert len(done) == 20
    assert not [thread for thread in threading.enumerate() if thread.name.startswith("line m@")]
    lines.submit("m@1", lambda: done.append("later"))
    lines.join()
    assert done[-1] == "later"
    assert {record.message for record in caplog.records} == {"a call was lost"}


def test_the_end_of_the_input_gives_up_what_runs() -> None:
    def run(_arguments: JsonObject, cancel: Cancel) -> list[JsonObject]:
        cancel.sleep(30)
        return []

    client = Client(run)
    params = {"name": "t", "arguments": {"machine": "a"}, "_meta": MODERN_META}
    line = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    ).encode()
    server = threading.Thread(target=client.server.serve, args=([b"\n", line + b"\n"],))
    server.start()
    server.join(5)
    assert not server.is_alive()
    assert client.answers == []
