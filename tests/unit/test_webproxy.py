"""The proxy for old browsers, with real sockets on this computer."""

from __future__ import annotations

import http.client
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, cast

import pytest

from wintage.webproxy import Exchange, WebProxy, read_hosts

if TYPE_CHECKING:
    from collections.abc import Iterator

Headers = dict[str, str]


class Site(BaseHTTPRequestHandler):
    """Tells what it was asked; some addresses answer in their own way."""

    def do_GET(self) -> None:
        size = int(self.headers.get("Content-Length") or 0)
        sent = self.rfile.read(size).decode()
        words = f"{self.command} {self.headers['Host']} {self.path} {self.headers['Cookie']} {sent}"
        status, kind = (
            {"/none": 404, "/same?x=1": 302, "/old": 304}.get(self.path, 200),
            "text/html",
        )
        if self.path == "/picture":
            kind = "image/gif"
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Set-Cookie", "a=1; Secure; path=/")
        self.send_header("Set-Cookie", "b=2")
        if self.path == "/packed":
            self.send_header("Content-Encoding", "gzip")
        if self.path == "/moved":
            self.send_header("Location", "https://other.ru/there")
        if status == 302:
            self.send_header("Location", f"https://{self.headers['Host']}{self.path}")
        if self.path == "/short":
            self.send_header("Content-Length", "9999")
        if self.path == "/own":
            self.send_header("Connection", "X-Local")
            self.send_header("X-Local", "1")
        self.end_headers()
        if status == 304:
            return
        self.wfile.write(f"<html>{words} https://safe.ru/".encode())

    def do_POST(self) -> None:
        self.do_GET()

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def site() -> Iterator[str]:
    with ThreadingHTTPServer(("127.0.0.1", 0), Site) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        yield f"127.0.0.1:{server.server_address[1]}"
        server.shutdown()


@pytest.fixture
def proxy(site: str) -> Iterator[WebProxy]:
    with WebProxy(hosts={"Site.ru": site}) as running:
        yield running


def ask(
    proxy: WebProxy, url: str, method: str = "GET", body: str = "", **headers: str
) -> tuple[int, list[tuple[str, str]], str]:
    connection = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=10)
    connection.request(method, url, body or None, headers)
    answer = connection.getresponse()
    text = answer.read().decode("latin-1")
    connection.close()
    return answer.status, answer.getheaders(), text


def test_a_site_under_test_keeps_its_name(proxy: WebProxy) -> None:
    status, headers, text = ask(proxy, "http://site.ru/a?b=1", Cookie="c=3")
    assert status == 200
    assert "GET site.ru /a?b=1 c=3 " in text
    cookies = [value for name, value in headers if name == "Set-Cookie"]
    assert cookies == ["a=1; path=/", "b=2"]  # over plain http a secure cookie would be dropped
    assert "http://safe.ru/" in text
    assert "window.onerror=" in text
    (seen,) = proxy.requests("site.ru/a")
    assert (seen.status, seen.cookies, seen.kind) == (200, "c=3", "text/html")
    assert seen.set_cookies == ("a=1; Secure; path=/", "b=2")


def test_a_form_is_sent_on(proxy: WebProxy) -> None:
    _status, _headers, text = ask(proxy, "http://site.ru/form", "POST", "x=1&y=2")
    assert "POST site.ru /form None x=1&y=2" in text
    assert proxy.log[0].method == "POST"


def test_this_computer_is_reached_by_the_address_the_guest_knows(
    proxy: WebProxy, site: str
) -> None:
    port = site.rpartition(":")[2]
    _status, _headers, text = ask(proxy, f"http://10.0.2.2:{port}/x")
    assert f"GET 10.0.2.2:{port} /x" in text


def test_only_pages_are_changed(proxy: WebProxy) -> None:
    for path in ("picture", "packed"):
        text = ask(proxy, f"http://site.ru/{path}")[2]
        assert "onerror" not in text
        assert "https://safe.ru/" in text


def test_statuses_and_redirects_go_through(proxy: WebProxy) -> None:
    assert ask(proxy, "http://site.ru/none")[0] == 404
    headers = dict(ask(proxy, "http://site.ru/moved")[1])
    assert headers["Location"] == "http://other.ru/there"


def test_script_errors_come_back_as_text(proxy: WebProxy) -> None:
    report = "http://wintage.invalid/error?l=3&m=oops&u=http%3A//site.ru/&p=http%3A//site.ru/"
    assert ask(proxy, report)[0] == 204
    assert [str(error) for error in proxy.errors] == ["SCRIPT ERROR http://site.ru/, line 3: oops"]
    assert proxy.log == []


def test_failures_are_told_to_the_browser_and_written_down(proxy: WebProxy) -> None:
    status, _headers, text = ask(proxy, "http://10.0.2.2:9/")
    assert status == 502
    assert "<title>HTTP 502 " in text  # the recipe `ie-open` knows such a title
    assert "refused" in proxy.log[0].note
    assert ask(proxy, "/page")[0] == 502
    assert "whole http:// address" in proxy.log[1].note
    connection = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=10)
    connection.set_tunnel("bank.ru", 443)
    with pytest.raises(OSError, match="501"):
        connection.request("GET", "/")
    connection.close()
    assert proxy.log[2].method == "CONNECT"


class Elsewhere(WebProxy):
    """A proxy for which every name is the test's own site; it notes who was asked, and how."""

    def __init__(self, site: str) -> None:
        super().__init__()
        self.site = site
        self.asked: list[str] = []

    def _connect(self, address: str, *, secure: bool) -> http.client.HTTPConnection:
        self.asked.append(f"{'https' if secure else 'http'} {address}")
        return http.client.HTTPConnection(self.site, timeout=10)


def test_an_https_site_is_asked_over_https(site: str) -> None:
    proxy = Elsewhere(site)
    with proxy:
        # It sends the browser to the same address with https, always: here that is asked at once.
        assert ask(proxy, "http://only.ru/same?x=1")[0] == 302
        assert proxy.asked == ["http only.ru", "https only.ru"]
        assert proxy.log[0].note == "over https"
        ask(proxy, "http://only.ru/next")  # it is known by now
        ask(proxy, "http://safe.ru/")  # linked with https on the pages before
        ask(proxy, "http://plain.ru/")
    assert proxy.asked[2:] == ["https only.ru", "https safe.ru", "http plain.ru"]


def test_cookies_of_a_redirect_the_browser_does_not_see_are_kept(site: str) -> None:
    with Elsewhere(site) as proxy:
        _status, headers, text = ask(proxy, "http://only.ru/same?x=1", Cookie="a=0; z=9")
    assert "/same?x=1 z=9; a=1; b=2 " in text  # the second request already has the new ones
    assert [value for name, value in headers if name == "Set-Cookie"][:2] == ["a=1; path=/", "b=2"]


def test_a_form_is_never_sent_twice(site: str) -> None:
    with Elsewhere(site) as proxy:
        status, headers, _text = ask(proxy, "http://only.ru/same?x=1", "POST", "pay=1")
        assert proxy.asked == ["http only.ru"]
    assert (status, dict(headers)["Location"]) == (302, "http://only.ru/same?x=1")


def test_a_server_under_test_that_insists_on_https_is_told_of(proxy: WebProxy) -> None:
    for _ in range(2):
        status, _headers, text = ask(proxy, "http://site.ru/same?x=1")
        assert status == 502
        assert "sends the browser to https://site.ru" in text


def test_half_an_answer_is_a_failure(proxy: WebProxy) -> None:
    assert ask(proxy, "http://site.ru/short")[0] == 502
    assert "bytes missing" in proxy.log[0].note


def test_an_answer_without_a_body_has_no_length(proxy: WebProxy) -> None:
    status, headers, text = ask(proxy, "http://site.ru/old")
    assert (status, text) == (304, "")
    assert "Content-Length" not in dict(headers)


def test_headers_of_one_connection_stay_there(proxy: WebProxy) -> None:
    assert "X-Local" not in dict(ask(proxy, "http://site.ru/own")[1])


def send(proxy: WebProxy, words: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=10) as browser:
        browser.sendall(words)
        browser.shutdown(socket.SHUT_WR)
        return b"".join(iter(lambda: browser.recv(9999), b""))


@pytest.mark.parametrize(
    "rest",
    [
        b"Content-Length: 10\r\n\r\nabc",
        b"Content-Length: -1\r\n\r\nabc",
        b"Content-Length: 3\r\nContent-Length: 4\r\n\r\nabc",
        b"Content-Length: 99999999999999999999\r\n\r\nabc",
        b"Transfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n",
    ],
)
def test_a_form_that_is_not_whole_is_not_sent_on(proxy: WebProxy, rest: bytes) -> None:
    assert b" 502 " in send(proxy, b"POST http://site.ru/form HTTP/1.0\r\n" + rest)
    assert not proxy.log[0].note.startswith("from ")


def test_a_browser_that_asks_before_it_sends_is_told_to_go_on(proxy: WebProxy) -> None:
    head = b"POST http://site.ru/form HTTP/1.1\r\nExpect: 100-continue\r\nContent-Length: 3\r\n"
    answer = send(proxy, head + b"Cookie: a=1\r\nCookie: b=2\r\n\r\nabc")
    assert answer.startswith(b"HTTP/1.0 100 ")
    assert b"abc https" not in answer
    assert b"abc http://" in answer
    assert proxy.log[0].cookies == "a=1; b=2"


def test_what_is_told_may_ask_the_proxy(site: str) -> None:
    seen = []
    asking = WebProxy({"site.ru": site})
    asking.tell = lambda _: seen.append(len(asking.requests("")))
    with asking:
        assert ask(asking, "http://site.ru/")[0] == 200
    assert seen == [1]


def test_a_test_can_wait_for_a_request_and_for_an_error(proxy: WebProxy) -> None:
    with pytest.raises(TimeoutError, match="/late"):
        proxy.wait_for_request("/late", timeout=0.01)
    with pytest.raises(TimeoutError, match="no script error"):
        proxy.wait_for_error(timeout=0.01)
    threading.Timer(0.1, ask, (proxy, "http://site.ru/late")).start()
    assert proxy.wait_for_request("/late").status == 200
    ask(proxy, "http://wintage.invalid/error?l=3&m=oops&u=x&p=x")
    assert proxy.wait_for_error().message == "oops"


def test_a_page_tells_its_text_at_an_address_of_its_own_site(proxy: WebProxy) -> None:
    told = "s=1000.5&n=1&d=page%091%090%090%09T%09http%3A//site.ru/%0Atext%091%091%0950%0920%09Hi"
    assert ask(proxy, "http://site.ru/wintage.invalid/page", "POST", told)[0] == 204
    assert [piece.text for piece in proxy.page.pieces()] == ["Hi"]
    assert ask(proxy, "http://site.ru/wintage.invalid/page", "POST", "\u00ff")[0] == 204
    assert proxy.log == [], "the site is not asked"


def test_with_only_other_sites_are_left_out(proxy: WebProxy, site: str) -> None:
    proxy.hosts["test.other"] = site
    proxy.only = ("Example.ru",)
    for host in ("ads.test", "notexample.ru", "example.ru.ads.test"):
        assert ask(proxy, f"http://{host}/x.js")[::2] == (403, "")
    assert {each.note for each in proxy.log} == {"left out"}
    assert ask(proxy, "http://test.other/")[0] == 200, "one of `hosts`"
    assert not proxy.leaves_out("http://example.ru/")
    assert not proxy.leaves_out("http://www.EXAMPLE.ru:81/")
    assert not proxy.leaves_out("http://www.example.ru./")


@pytest.mark.parametrize("name", ["http://site.ru", "site.ru:8000", "site.ru/", "", ".", "a b"])
def test_a_site_that_would_leave_everything_out_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="site alone"):
        WebProxy(only=("ok.ru", name))


def test_a_name_in_the_place_of_the_sites_is_refused() -> None:
    with pytest.raises(TypeError, match="tuple"):
        WebProxy(only=cast("tuple[str, ...]", "site.ru"))


def test_an_error_in_the_script_of_the_proxy_is_told_but_is_not_one_of_the_page(site: str) -> None:
    told: list[object] = []
    with WebProxy({"site.ru": site}, tell=told.append) as proxy:
        page = "http%3A//site.ru/"
        ask(proxy, f"http://wintage.invalid/error?l=3&o=1&m=oops&u={page}&p={page}")
        assert proxy.errors == []
    assert str(told[0]) == "SCRIPT ERROR of wintage itself on http://site.ru/, line 3: oops"


def test_nothing_is_written_down_after_the_end(site: str) -> None:
    with WebProxy({"site.ru": site}) as proxy:
        pass
    proxy.note(Exchange("GET", "http://site.ru/", 200))
    assert proxy.log == []


def test_addresses_are_checked() -> None:
    assert dict(read_hosts(["a.ru=127.0.0.1:80"])) == {"a.ru": "127.0.0.1:80"}
    for bad in ("a.ru", "a.ru=x", "=x:1", "a.ru=http://x:1", "http://a.ru/=x:1"):
        with pytest.raises(ValueError, match=r"site\.ru=127\.0\.0\.1:8000"):
            dict(read_hosts([bad]))
