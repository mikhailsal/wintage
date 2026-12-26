"""The Model Context Protocol over standard input and output: JSON-RPC, one message per line.

Two kinds of clients are served. Those of 2026-07-28 and later send their protocol version with
every request, and there is no session. Older ones begin with ``initialize``. See
https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning

Calls run in threads. Calls that name the same machine run one after another in the order they
came (QEMU serves one client at a time, and the order of keys matters); different machines run
side by side. A cancelled call is not answered. It ends at its next pause; one with no pauses (a
start, a stop, a save), once begun, is done to its end: half of it would be worse.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from wintage import __version__

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from contextlib import AbstractContextManager

JsonObject = dict[str, object]

MODERN = ("2026-07-28",)
LEGACY = ("2025-11-25", "2025-06-18", "2024-11-05")
META = "io.modelcontextprotocol/"
SERVER_INFO: JsonObject = {"name": "wintage", "version": __version__}
CAPABILITIES: JsonObject = {"tools": {}}
CACHE: JsonObject = {"ttlMs": 3_600_000, "cacheScope": "public"}

MAX_NUMBER = 1e9  # beyond it only mistakes; NaN and the infinities, which json reads, fail too
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
UNSUPPORTED_VERSION = -32022

_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


class CancelledCallError(Exception):
    """The client gave the call up."""


class Cancel(threading.Event):
    """Set when the client gives a call up."""

    def sleep(self, seconds: float) -> None:
        """Sleep; end the call if it was given up."""
        if self.wait(seconds):
            raise CancelledCallError


@dataclass(frozen=True)
class Tool:
    """A tool: what the client is told about it, and the function that does it."""

    name: str
    description: str
    properties: Mapping[str, JsonObject]
    required: tuple[str, ...]
    run: Callable[[JsonObject, Cancel], list[JsonObject]]
    hints: JsonObject = field(default_factory=dict)

    def listing(self) -> JsonObject:
        """Return the tool as ``tools/list`` shows it."""
        schema: JsonObject = {"type": "object", "properties": dict(self.properties)}
        schema |= {"required": list(self.required), "additionalProperties": False}
        shown: JsonObject = {"name": self.name, "description": self.description}
        return shown | {"inputSchema": schema, "annotations": self.hints}

    def check(self, arguments: Mapping[str, object]) -> None:
        """Refuse arguments that do not fit the schema, in words the agent can act on."""
        if missing := [name for name in self.required if name not in arguments]:
            raise ValueError(f"{self.name}: give {', '.join(missing)}")
        for name, value in arguments.items():
            if name not in self.properties:
                known = ", ".join(self.properties) or "none"
                raise ValueError(f"{self.name}: no parameter {name!r} (there are: {known})")
            _check_value(f"{self.name}: {name}", value, self.properties[name])


def _check_value(where: str, value: object, schema: Mapping[str, object]) -> None:
    kind = str(schema["type"])
    if not isinstance(value, _TYPES[kind]) or (kind != "boolean" and isinstance(value, bool)):
        raise ValueError(f"{where} must be of type {kind}, not {value!r}")
    if isinstance(value, (int, float)) and not -MAX_NUMBER <= value <= MAX_NUMBER:
        raise ValueError(f"{where} must be a number of a sane size")
    least = schema.get("minimum")
    if isinstance(least, int) and isinstance(value, (int, float)) and value < least:
        raise ValueError(f"{where} must be at least {least}")
    options = schema.get("enum")
    if isinstance(options, list) and value not in options:
        raise ValueError(f"{where} must be one of {', '.join(map(str, options))}, not {value!r}")
    fields = schema.get("additionalProperties")
    if isinstance(value, dict) and isinstance(fields, dict):
        for name, item in value.items():
            _check_value(f"{where}: {name}", item, fields)
    items = schema.get("items")
    if isinstance(value, list) and isinstance(items, dict):
        for item in value:
            _check_value(f"{where}: an item", item, items)


class RpcError(Exception):
    """A request that is answered with a JSON-RPC error."""

    def __init__(self, code: int, message: str, data: JsonObject | None = None) -> None:
        """Keep the parts of the answer."""
        super().__init__(message)
        self.answer: JsonObject = {"code": code, "message": message}
        if data is not None:
            self.answer["data"] = data


def text(value: str) -> JsonObject:
    """Return a piece of a tool's result: text."""
    return {"type": "text", "text": value}


def _object(value: object, what: str) -> JsonObject:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise RpcError(INVALID_PARAMS, f"{what} must be an object")
    return value


def _parse(line: bytes) -> JsonObject:
    try:
        message = json.loads(line)
    except (ValueError, RecursionError) as error:
        raise RpcError(PARSE_ERROR, f"not JSON: {error}") from error
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        raise RpcError(INVALID_REQUEST, "not a request: one JSON object with a method")
    if message.get("jsonrpc") != "2.0":
        raise RpcError(INVALID_REQUEST, 'not a request: "jsonrpc" must be "2.0"')
    return message


def _id(message: JsonObject) -> str | int:
    key = message["id"]
    if isinstance(key, bool) or not isinstance(key, (str, int)):
        raise RpcError(INVALID_REQUEST, "the id must be a string or a number")
    return key


MAX_LINES = 32  # more machines at once than any computer here can run


class Lines:
    """Lines of work: in one line a job follows another, different lines go side by side.

    A line has a thread only while it has work, so names that come once cost nothing later.
    """

    def __init__(self) -> None:
        """Begin with no lines."""
        self._lock = threading.Lock()
        self._waiting: dict[str, deque[Callable[[], None]]] = {}
        self._threads: set[threading.Thread] = set()

    def submit(self, name: str, job: Callable[[], None]) -> None:
        """Put a job at the end of a line; a RuntimeError if there is no thread for a new one."""
        with self._lock:
            if name in self._waiting:
                self._waiting[name].append(job)
                return
            if len(self._waiting) >= MAX_LINES:
                raise RuntimeError(f"calls for {MAX_LINES} machines run already")
            thread = threading.Thread(target=self._work_off, args=(name,), name=f"line {name}")
            thread.start()  # it waits for the lock
            self._waiting[name] = deque([job])
            self._threads.add(thread)

    def _work_off(self, name: str) -> None:
        while True:
            with self._lock:
                if not self._waiting[name]:
                    del self._waiting[name]
                    self._threads.discard(threading.current_thread())
                    return
                job = self._waiting[name].popleft()
            try:
                job()
            except Exception:  # such as an answer to a client that is gone; the next job is due
                logging.getLogger(__name__).exception("a call was lost")

    def join(self) -> None:
        """Wait until all the work is done."""
        with self._lock:
            threads = list(self._threads)
        for thread in threads:
            thread.join()


class Server:
    """Answers messages; ``send`` gets every answer, one at a time."""

    def __init__(
        self,
        tools: Sequence[Tool],
        instructions: str,
        send: Callable[[JsonObject], None],
        expected: tuple[type[Exception], ...] = (ValueError,),
        around: Callable[[str | int], AbstractContextManager[object]] = nullcontext,
    ) -> None:
        """Take the tools; an ``expected`` error of theirs is told without a traceback.

        ``around(its id)`` is asked for as soon as a call is taken on, and the call runs within
        it: its errors are those of the tool.
        """
        self._tools = {tool.name: tool for tool in tools}
        self._instructions = instructions
        self._send = send
        self._expected = expected
        self._around = around
        self._sending = threading.Lock()
        self._initialized = False
        self._calls: dict[str | int, Cancel] = {}
        self._lines = Lines()

    def serve(self, lines: Iterable[bytes]) -> None:
        """Answer messages until the input ends; then give up the calls that still run."""
        try:
            for line in lines:
                if line.strip():
                    self.receive(line)
        finally:
            for cancel in list(self._calls.values()):
                cancel.set()
            self._lines.join()

    def receive(self, line: bytes) -> None:
        """Take one message; a tool call is answered later, from its thread."""
        key: str | int | None = None
        try:
            message = _parse(line)
            if "id" not in message:
                self._notified(message)
                return
            key = _id(message)
            self._request(key, str(message["method"]), _object(message.get("params"), "params"))
        except RpcError as error:
            self._put({"jsonrpc": "2.0", "id": key, "error": error.answer})

    def _put(self, message: JsonObject) -> None:
        with self._sending:
            self._send(message)

    def _notified(self, message: JsonObject) -> None:
        params = message.get("params")
        if message["method"] == "notifications/cancelled" and isinstance(params, dict):
            key = params.get("requestId")
            cancel = self._calls.get(key) if isinstance(key, (str, int)) else None
            if cancel is not None:
                cancel.set()

    def _request(self, key: str | int, method: str, params: JsonObject) -> None:
        modern = self._is_modern(method, params)
        if method == "tools/call":
            self._call(key, params, modern=modern)
            return
        if method == "initialize" and not modern:
            result = self._initialize(params)
        elif method == "ping" and not modern:
            result = {}
        elif method == "server/discover" and modern:
            result = {"supportedVersions": list(MODERN), "capabilities": CAPABILITIES}
            result |= {"instructions": self._instructions, **CACHE}
        elif method == "tools/list":
            result = {"tools": [tool.listing() for tool in self._tools.values()]}
            result |= CACHE if modern else {}
        else:
            raise RpcError(METHOD_NOT_FOUND, f"no method {method!r}")
        self._answer(key, result, modern=modern)

    def _is_modern(self, method: str, params: JsonObject) -> bool:
        """Tell the kind of client by the request; refuse one that is of neither kind."""
        meta = _object(params.get("_meta"), "_meta")
        version = meta.get(f"{META}protocolVersion")
        if version is None:
            if self._initialized or method in ("initialize", "ping"):
                return False
            versions = ", ".join(MODERN + LEGACY)
            message = f"no protocol version in _meta, and no initialize before (known: {versions})"
            raise RpcError(INVALID_PARAMS, message)
        if version not in MODERN:
            data: JsonObject = {"supported": list(MODERN), "requested": version}
            raise RpcError(UNSUPPORTED_VERSION, "Unsupported protocol version", data)
        if not isinstance(meta.get(f"{META}clientCapabilities"), dict):
            raise RpcError(INVALID_PARAMS, f"no {META}clientCapabilities in _meta")
        return True

    def _initialize(self, params: JsonObject) -> JsonObject:
        self._initialized = True
        asked = params.get("protocolVersion")
        return {
            "protocolVersion": asked if asked in LEGACY else LEGACY[0],
            "capabilities": CAPABILITIES,
            "serverInfo": SERVER_INFO,
            "instructions": self._instructions,
        }

    def _answer(self, key: str | int, result: JsonObject, *, modern: bool) -> None:
        if modern:
            result = {
                "resultType": "complete",
                **result,
                "_meta": {f"{META}serverInfo": SERVER_INFO},
            }
        self._put({"jsonrpc": "2.0", "id": key, "result": result})

    def _call(self, key: str | int, params: JsonObject, *, modern: bool) -> None:
        tool = self._tools.get(str(params.get("name")))
        if tool is None:
            raise RpcError(INVALID_PARAMS, f"no tool {params.get('name')!r}")
        arguments = _object(params.get("arguments"), "arguments")
        if key in self._calls:
            raise RpcError(INVALID_REQUEST, f"a call with the id {key!r} still runs")
        cancel = self._calls[key] = Cancel()
        around = self._around(key)

        def work() -> None:
            try:
                result = self._run(tool, arguments, cancel, around)
            except CancelledCallError:
                return
            finally:
                del self._calls[key]
            if not cancel.is_set():
                self._answer(key, result, modern=modern)

        machine = arguments.get("machine")
        try:
            self._lines.submit(machine if isinstance(machine, str) else "", work)
        except RuntimeError as error:
            del self._calls[key]
            with suppress(*self._expected), around:
                pass  # so that it clears up
            raise RpcError(INTERNAL_ERROR, f"the call was not begun: {error}") from error

    def _run(
        self,
        tool: Tool,
        arguments: JsonObject,
        cancel: Cancel,
        around: AbstractContextManager[object],
    ) -> JsonObject:
        """Run a tool; its failure is a result too, for the agent to read."""
        try:
            with around:
                cancel.sleep(0)  # given up while it stood in line
                tool.check(arguments)
                content = tool.run(arguments, cancel)
            return {"content": content, "isError": False}  # noqa: TRY300 - `else` reads worse here
        except CancelledCallError:
            raise
        except self._expected as error:
            return {"content": [text(str(error))], "isError": True}
        except Exception as error:
            logging.getLogger(__name__).exception("%s failed", tool.name)
            return {"content": [text(f"internal error: {error!r}")], "isError": True}
