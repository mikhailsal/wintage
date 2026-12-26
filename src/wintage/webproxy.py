"""An HTTP proxy between an old browser and today's web, with a record of what went through.

It runs on this computer and listens on 127.0.0.1 only, which the guest sees as 10.0.2.2. The
browser asks it for ``http://`` pages; for each it

- goes to another address where ``hosts`` says so, so that a server under test keeps its own name
  (the server still gets the name asked for as ``Host``);
- asks over HTTPS where a site wants it: the browser itself speaks plain HTTP only. Links to
  ``https://`` in what comes back, and redirects, are turned into ``http://``;
- puts a small script first into every HTML page (see :mod:`wintage.pagefix`). The page's script
  errors, which an old browser only calls "Error on page", come back as requests to ``REPORTS``;
- adds a script that tells the text of the page and its places (see :mod:`wintage.pagetext`);
- with ``only``, leaves all other sites out: counters, videos and advertisements, which an old
  browser chews on for a minute and a test must not depend on;
- writes down each request and each script error (:class:`Exchange`, :class:`ScriptError`).

An encrypted connection of the browser's own (``CONNECT``) is refused, and written down as that.
"""

from __future__ import annotations

import http
import http.client
import re
import ssl
import threading
import time
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Self
from urllib.parse import urlsplit

from wintage.pagefix import ScriptError, plain_links, read_report, with_reporter
from wintage.pagetext import (
    ANSWERS,
    ASK,
    SCRIPT_PATH,
    TOLD_PATH,
    PageText,
    answer_question,
    script,
    script_tag,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from types import TracebackType

REPORTS = "wintage.invalid"  # a name that no site can have (RFC 2606)
GUEST_SEES = "10.0.2.2"  # this computer, in QEMU's user network
TIMEOUT_S = 30.0
POLL_S = 0.05  # how long the end of the proxy may take
LARGEST_BODY = 64 * 1024 * 1024
MOST_REDIRECTS = 5
REDIRECTS = (301, 302, 303, 307, 308)
TEXTS = ("text/html", "text/css", "application/xhtml+xml")
UTF_16 = (b"\xff\xfe", b"\xfe\xff")  # how such a text begins; it is left as it is
NO_BODY = (204, 304)
WITH_BODY = ("POST", "PUT", "PATCH")
# Of one connection only, not of the message (RFC 9110, 7.6.1), or set anew here.
OWN_HEADERS = frozenset(
    (
        "connection",
        "proxy-connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "accept-encoding",
        "host",
        "strict-transport-security",
        "expect",
        "range",  # a part of a page could not be changed
        "if-range",
    )
)


@dataclass(frozen=True)
class Exchange:
    """One request of the browser and the answer it got."""

    method: str
    url: str  # as the browser asked for it
    status: int
    kind: str = ""  # the type of what came back
    size: int = 0  # in bytes, before anything was changed in it
    seconds: float = 0.0
    cookies: str = ""  # sent by the browser
    set_cookies: tuple[str, ...] = ()  # sent by the server, as it sent them
    note: str = ""  # where it went instead, or what went wrong

    def __str__(self) -> str:
        """Return one line for a log."""
        parts = [str(self.status), self.method, self.url]
        parts += [f"{self.kind or '-'}", f"{self.size} bytes", f"{self.seconds:.2f} s"]
        line = " ".join(parts)
        if self.cookies:
            line += f" | cookies: {self.cookies}"
        for cookie in self.set_cookies:
            line += f" | set: {cookie}"
        return line + (f" | {self.note}" if self.note else "")


@dataclass(frozen=True)
class _Answer:
    status: int
    reason: str
    headers: list[tuple[str, str]]
    body: bytes
    note: str = ""

    def header(self, name: str) -> str:
        return next((value for key, value in self.headers if key.lower() == name), "")


@dataclass
class WebProxy:
    """The proxy; use it as a context manager. ``address`` is what the guest's browser is told."""

    hosts: dict[str, str] = field(default_factory=dict)  # "site.ru" -> "127.0.0.1:8000"
    port: int = 0  # 0: any free one
    only: tuple[str, ...] = ()  # these sites, with those under them, and ``hosts``; all if empty
    report_errors: bool = True
    tell: Callable[[Exchange | ScriptError], None] | None = None  # called for each, as it comes
    log: list[Exchange] = field(default_factory=list)
    errors: list[ScriptError] = field(default_factory=list)
    page: PageText = field(default_factory=PageText)  # what the browser shows

    def __post_init__(self) -> None:
        """Check the names and addresses."""
        self.hosts = {name.lower(): _address(name, to) for name, to in self.hosts.items()}
        if isinstance(self.only, str):
            raise TypeError("`only` is a tuple of sites")
        self.only = tuple(_site(name) for name in self.only)
        self._secure: set[str] = set()  # sites that sent us to https://, or were linked so
        self._news = threading.Condition()  # guards all that is written down
        self._closed = False
        self._server: ThreadingHTTPServer | None = None

    def __enter__(self) -> Self:
        """Start to listen."""
        handler = type("Handler", (_Handler,), {"owner": self})
        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, args=(POLL_S,), daemon=True).start()
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _error: BaseException | None,
        _trace: TracebackType | None,
    ) -> None:
        """Stop to listen."""
        with self._news:
            self._closed = True  # a request still under way is written down no more
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    @property
    def address(self) -> str:
        """Return the proxy's address as the guest sees it."""
        return f"{GUEST_SEES}:{self.port}"

    def note(self, what: Exchange | ScriptError, *, keep: bool = True) -> None:
        """Write something down, or only tell it, as an error in our own script."""
        with self._news:
            if self._closed:
                return
            if not keep:
                pass
            elif isinstance(what, Exchange):
                self.log.append(what)
            else:
                self.errors.append(what)
            self._news.notify_all()
        if self.tell is not None:
            self.tell(what)

    def requests(self, part: str) -> list[Exchange]:
        """Return the requests whose address has this text in it."""
        with self._news:
            return [each for each in self.log if part in each.url]

    def wait_for_request(self, part: str, timeout: float = TIMEOUT_S) -> Exchange:
        """Return the first request whose address has this text in it, as soon as there is one."""
        with self._news:
            if not self._news.wait_for(lambda: self.requests(part), timeout):
                raise TimeoutError(f"no request for {part!r} in {timeout:g} s")
            return self.requests(part)[0]

    def wait_for_error(self, timeout: float = TIMEOUT_S) -> ScriptError:
        """Return the first script error, as soon as there is one."""
        with self._news:
            if not self._news.wait_for(lambda: self.errors, timeout):
                raise TimeoutError(f"no script error in {timeout:g} s")
            return self.errors[0]

    def fetch(self, method: str, url: str, headers: list[tuple[str, str]], body: bytes) -> _Answer:
        """Get what the browser asked for, over HTTPS where the site wants that."""
        given: list[tuple[str, str]] = []  # cookies that came with a redirect
        for _ in range(MOST_REDIRECTS):
            answer = self._ask(method, url, _with_cookies(headers, given), body)
            secure = _same_but_https(url, answer.header("location"))
            if secure is None or answer.status not in REDIRECTS or method not in ("GET", "HEAD"):
                break  # any redirect is the browser's to follow, but it cannot tell this one
            if self._target(url):
                raise OSError(
                    f"the server given for {secure} sends the browser to https://{secure}"
                )
            if self._is_secure(url):
                break
            self._remember_secure([secure])
            given += [each for each in answer.headers if each[0].lower() == "set-cookie"]
        return replace(answer, headers=given + answer.headers)

    def for_the_browser(self, answer: _Answer) -> _Answer:
        """Change an answer into one an old browser can use."""
        headers = []
        for name, value in _passed_on(answer.headers):
            changed = value
            if name.lower() == "location":
                changed = self._plain(value.encode("latin-1")).decode("latin-1")
            elif name.lower() == "set-cookie":  # over plain HTTP a browser drops a secure one
                parts = value.split(";")
                changed = ";".join(p for p in parts if p.strip().lower() != "secure")
            headers.append((name, changed))
        body, kind = answer.body, answer.header("content-type").lower()
        packed = answer.header("content-encoding").lower() not in ("", "identity")
        if kind.startswith(TEXTS) and not packed and not body.startswith(UTF_16):
            body = self._plain(body)
            if self.report_errors and body and kind.startswith("text/html"):
                body = with_reporter(body, REPORTS, script_tag(REPORTS))
        return _Answer(answer.status, answer.reason, headers, body, answer.note)

    def _plain(self, text: bytes) -> bytes:
        plain, hosts = plain_links(text)
        self._remember_secure(hosts)
        return plain

    def _remember_secure(self, hosts: list[str]) -> None:
        with self._news:
            self._secure.update(host.lower() for host in hosts)

    def _is_secure(self, url: str) -> bool:
        with self._news:
            return urlsplit(url).netloc.lower() in self._secure

    def _connect(self, address: str, *, secure: bool) -> http.client.HTTPConnection:
        if not secure:
            return http.client.HTTPConnection(address, timeout=TIMEOUT_S)
        context = ssl.create_default_context()
        return http.client.HTTPSConnection(address, timeout=TIMEOUT_S, context=context)

    def leaves_out(self, url: str) -> bool:
        """Tell whether the browser is not to have this address, for ``only`` has other sites."""
        host = (urlsplit(url).hostname or "").rstrip(".")
        sites = [site.lower().rstrip(".") for site in self.only]  # a test may set it later
        known = any(host == site or host.endswith(f".{site}") for site in sites)
        return bool(sites) and not known and self._target(url) is None

    def _target(self, url: str) -> str | None:
        """Tell the server on this computer that stands for the site, if there is one."""
        parts = urlsplit(url)
        target = self.hosts.get(parts.netloc.lower()) or self.hosts.get(parts.hostname or "")
        if target is None and parts.hostname == GUEST_SEES:
            target = f"127.0.0.1:{parts.port or 80}"
        return target

    def _ask(self, method: str, url: str, headers: list[tuple[str, str]], body: bytes) -> _Answer:
        parts = urlsplit(url)
        asked, target = parts.netloc.lower(), self._target(url)
        secure = target is None and self._is_secure(url)
        note = f"from {target}" if target else "over https" if secure else ""
        connection = self._connect(target or asked, secure=secure)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            connection.putheader("Host", parts.netloc)
            for name, value in _passed_on(headers):
                connection.putheader(name, value)
            connection.putheader("Accept-Encoding", "identity")
            connection.putheader("Connection", "close")
            if body or method in WITH_BODY:
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body or None)
            got = connection.getresponse()
            empty = method == "HEAD" or got.status in NO_BODY
            data = b"" if empty else got.read(LARGEST_BODY + 1)
            missing = 0 if empty else got.length
        finally:
            connection.close()
        if len(data) > LARGEST_BODY:
            raise OSError(f"the answer is larger than {LARGEST_BODY} bytes")
        if missing or got.status < http.HTTPStatus.OK:
            raise OSError(f"no whole answer: status {got.status}, {missing or 0} bytes missing")
        return _Answer(got.status, got.reason, got.getheaders(), data, note)


class _Handler(BaseHTTPRequestHandler):
    """One connection of the browser: one request, then it is closed."""

    owner: WebProxy
    timeout = TIMEOUT_S

    def _answer(self) -> None:
        started, url = time.monotonic(), self.path
        host = (urlsplit(url).hostname or "").lower() if url.lower().startswith("http://") else ""
        if host == REPORTS:
            self._take_report(url)
            return
        if self.command == "POST" and urlsplit(url).path == f"/{REPORTS}{TOLD_PATH}":
            self._take_page()
            return
        if url.startswith(ASK):  # `wintage page` asks this proxy itself, not through it
            status, told = answer_question(self.owner.page, url)
            self._send(_Answer(status, "", [(ANSWERS, "page")], told.encode()))
            return
        try:
            answer = self._fetch(url, host)
            changed = self.owner.for_the_browser(answer)
        except (OSError, ValueError, http.client.HTTPException) as error:
            words = f"wintage proxy: {error or type(error).__name__}"
            page = f"<title>HTTP 502 {REPORTS}</title><pre>{_escaped(words)}</pre>".encode()
            kind = [("Content-Type", "text/html; charset=utf-8")]
            changed = answer = _Answer(502, "Bad Gateway", kind, page, words)
        self.owner.note(  # before the browser has it: whoever sees the page finds it in the log
            Exchange(
                self.command,
                url,
                answer.status,
                answer.header("content-type"),
                len(answer.body),
                time.monotonic() - started,
                "; ".join(self.headers.get_all("Cookie", [])),
                tuple(v for k, v in answer.headers if k.lower() == "set-cookie"),
                answer.note,
            )
        )
        self._send(changed)

    def _fetch(self, url: str, host: str) -> _Answer:
        if not host:
            raise ValueError("this is a proxy: ask it for a whole http:// address")
        body = self._body()
        if self.owner.leaves_out(url):
            return _Answer(403, "Left Out", [("Content-Type", "text/plain")], b"", "left out")
        return self.owner.fetch(self.command, url, self.headers.items(), body)

    def _body(self) -> bytes:
        """Read what the browser sends, whole or not at all."""
        lengths = set(self.headers.get_all("Content-Length", ["0"]))
        length = lengths.pop()
        if self.headers.get("Transfer-Encoding") or lengths or not length.isdecimal():
            raise ValueError("the length of what the browser sends is not clear")
        if int(length) > LARGEST_BODY:
            raise ValueError(f"the browser sends more than {LARGEST_BODY} bytes")
        if self.headers.get("Expect"):
            self.send_response_only(http.HTTPStatus.CONTINUE)
            self.end_headers()
        body = self.rfile.read(int(length))
        if len(body) < int(length):
            raise ValueError("the browser went away before it had sent everything")
        return body

    def do_GET(self) -> None:
        """Answer a request."""
        self._answer()

    def do_HEAD(self) -> None:
        """Answer a request."""
        self._answer()

    def do_POST(self) -> None:
        """Answer a request."""
        self._answer()

    def do_PUT(self) -> None:
        """Answer a request."""
        self._answer()

    def do_PATCH(self) -> None:
        """Answer a request."""
        self._answer()

    def do_DELETE(self) -> None:
        """Answer a request."""
        self._answer()

    def do_OPTIONS(self) -> None:
        """Answer a request."""
        self._answer()

    def do_CONNECT(self) -> None:
        """Refuse a tunnel: the browser's own encryption is of no use today."""
        note = "refused: open the page as http://, the proxy asks for it over https"
        self.owner.note(Exchange("CONNECT", self.path, 501, note=note))
        self._send(_Answer(501, "No tunnels, use http", [], b""))

    def _take_report(self, url: str) -> None:
        path = urlsplit(url).path
        if path == SCRIPT_PATH:
            self._send(_Answer(200, "OK", [("Content-Type", "text/javascript")], script(REPORTS)))
            return
        error = read_report(url)
        if error is not None:
            self.owner.note(error, keep=not error.own)
        self._send(_Answer(204, "No Content", [("Cache-Control", "no-cache")], b""))

    def _take_page(self) -> None:
        """Take the text of a page; it comes to an address of the page's own site."""
        try:
            self.owner.page.take(self._body().decode("ascii"))
        except (OSError, ValueError):  # the browser has gone to another page
            self.close_connection = True
        self._send(_Answer(204, "No Content", [], b""))

    def _send(self, answer: _Answer) -> None:
        try:
            self.send_response_only(answer.status, answer.reason)
            for name, value in answer.headers:
                self.send_header(name, value)
            # After HEAD, and with 304, the size would be that of the page, not known here.
            if self.command != "HEAD" and answer.status not in NO_BODY:
                self.send_header("Content-Length", str(len(answer.body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(answer.body)
        except OSError:  # the browser has gone to another page
            self.close_connection = True

    def log_message(self, *_args: object) -> None:
        """Say nothing on stderr: the owner writes it all down."""


def _passed_on(headers: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Leave out what is of one connection only, also what ``Connection`` itself names."""
    named = ",".join(value for name, value in headers if name.lower() == "connection")
    own = OWN_HEADERS | {name.strip().lower() for name in named.split(",")}
    return [each for each in headers if each[0].lower() not in own]


def _with_cookies(
    headers: list[tuple[str, str]], given: list[tuple[str, str]]
) -> list[tuple[str, str]]:
    """Add the cookies that a server has just given, in place of the old ones of that name."""
    new = dict(value.split(";")[0].strip().partition("=")[::2] for _, value in given)
    if not new:
        return headers
    old = "; ".join(value for name, value in headers if name.lower() == "cookie").split("; ")
    kept = [each for each in old if each and each.partition("=")[0] not in new]
    line = "; ".join(kept + [f"{name}={value}" for name, value in new.items()])
    return [each for each in headers if each[0].lower() != "cookie"] + [("Cookie", line)]


def _escaped(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")


def _address(name: str, to: str) -> str:
    host, _, port = to.rpartition(":")
    if not name or "/" in name or not host or "/" in host or not port.isdecimal():
        raise ValueError(f"give a name and an address as site.ru=127.0.0.1:8000, not {name}={to}")
    return to


def _site(name: str) -> str:
    site = name.lower().rstrip(".")
    if not re.fullmatch(r"[\w-]+(\.[\w-]+)*", site):
        raise ValueError(f"give the name of a site alone, as site.ru, not {name!r}")
    return site


def _same_but_https(url: str, location: str) -> str | None:
    """Tell the host if an answer sends the browser to the same page over HTTPS."""
    there, here = urlsplit(location), urlsplit(url)
    same = (there.path or "/", there.query) == (here.path or "/", here.query)
    if there.scheme.lower() != "https" or there.netloc.lower() != here.netloc.lower() or not same:
        return None
    return there.netloc


def read_hosts(pairs: list[str]) -> Iterator[tuple[str, str]]:
    """Read ``site.ru=127.0.0.1:8000`` words."""
    for pair in pairs:
        name, _, to = pair.partition("=")
        yield name, _address(name, to)
