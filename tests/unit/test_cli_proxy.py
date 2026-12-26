"""The command that runs the proxy, without a guest."""

from __future__ import annotations

import http.client
import http.server
import os
import signal
import socket
import subprocess
import sys
import threading
from typing import TYPE_CHECKING

import pytest

from wintage import cli
from wintage.cli_wait import EXIT_TIMEOUT, EXIT_USAGE

if TYPE_CHECKING:
    from pathlib import Path

    from wintage.webproxy import WebProxy

pytest_plugins = ["wintage.pytest_plugin"]


def test_it_tells_the_address_and_each_request_until_ctrl_c(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    told = []

    def a_guest_asks() -> None:
        told.append(capsys.readouterr().out)
        port = int(told[0].rpartition(":")[2])
        browser = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        browser.request("CONNECT", "site.test:443")
        browser.getresponse().read()
        browser.close()
        raise KeyboardInterrupt

    monkeypatch.setattr(signal, "pause", a_guest_asks)
    assert cli.main(["proxy", "--port", "0"]) == 0
    assert told[0].startswith("proxy for the guest's browser: 10.0.2.2:")
    assert "501 CONNECT site.test:443" in capsys.readouterr().out


def test_only_some_sites_are_asked(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def a_guest_asks() -> None:
        port = int(capsys.readouterr().out.rpartition(":")[2])
        browser = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        browser.request("GET", "http://ads.test/")
        browser.getresponse().read()
        browser.close()
        raise KeyboardInterrupt

    monkeypatch.setattr(signal, "pause", a_guest_asks)
    assert cli.main(["proxy", "--port", "0", "--only", "a.test", "--only", "b.test"]) == 0
    assert "403 GET http://ads.test/" in capsys.readouterr().out


def test_a_host_without_a_port_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["proxy", "--port", "0", "--host", "site.test=127.0.0.1"]) == EXIT_USAGE
    assert "site.ru=127.0.0.1:8000" in capsys.readouterr().err
    assert cli.main(["proxy", "--port", "0", "--only", "http://site.test"]) == EXIT_USAGE
    assert "site alone" in capsys.readouterr().err


@pytest.mark.parametrize("port", ["-1", "65536", "x"])
def test_a_port_that_cannot_be_is_refused(port: str) -> None:
    with pytest.raises(SystemExit) as told:
        cli.main(["proxy", "--port", port])
    assert told.value.code == EXIT_USAGE


def test_the_text_of_the_page_is_asked_of_the_running_proxy(
    wintage_proxy: WebProxy, capsys: pytest.CaptureFixture[str]
) -> None:
    port = ["--port", str(wintage_proxy.port)]
    assert cli.main(["page", *port]) == 0
    assert capsys.readouterr().out == ""
    head = "page%091%090%09100%09T%09http%3A//a.test/"
    told = f"{head}%0Atext%0910%09120%0980%0920%09Log%20in%20%u0434%u0430%090%2C10%2C4%2C50"
    wintage_proxy.page.take(f"s=5.1&n=1&d={told}")
    assert cli.main(["page", *port]) == 0
    assert capsys.readouterr().out == "10,120,80,20\ttext\tLog in да\n"
    assert cli.main(["page", "in д.", *port]) == 0
    assert capsys.readouterr().out == "70,130\tLog in да\n"


@pytest.mark.parametrize(("pattern", "code"), [("nothing", EXIT_TIMEOUT), ("(", 1)])
def test_a_text_that_is_not_there_and_a_bad_pattern_are_told_apart(
    wintage_proxy: WebProxy, pattern: str, code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    port = str(wintage_proxy.port)
    assert cli.main(["page", pattern, "--port", port, "--timeout", "0.1"]) == code
    assert capsys.readouterr().err


def test_another_server_is_not_taken_for_the_proxy(capsys: pytest.CaptureFixture[str]) -> None:
    with http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as other:
        asked = threading.Thread(target=other.handle_request)
        asked.start()
        assert cli.main(["page", "--port", str(other.server_port)]) == 1
        asked.join()
    assert "another program" in capsys.readouterr().err


def test_a_page_without_a_running_proxy_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = taken.getsockname()[1]
    assert cli.main(["page", "--port", str(port)]) == 1
    assert "wintage proxy" in capsys.readouterr().err


@pytest.mark.parametrize("wait", ["-1", "nan", "inf", "x"])
def test_a_time_that_cannot_be_is_refused(wait: str) -> None:
    with pytest.raises(SystemExit) as told:
        cli.main(["page", "x", "--timeout", wait])
    assert told.value.code == EXIT_USAGE


def test_the_fixture_is_a_running_proxy(wintage_proxy: WebProxy) -> None:
    assert wintage_proxy.port
    assert wintage_proxy.address == f"10.0.2.2:{wintage_proxy.port}"


@pytest.mark.parametrize("says", ["echo open", "exit 255"])
def test_with_a_host_the_proxy_is_here_and_the_guests_are_there(
    says: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ssh = tmp_path / "ssh"
    ssh.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp_path}/said"\n{says}\n')
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    words = ["--root", str(tmp_path), "--host", "server", "proxy", "--port", "0"]
    command = [sys.executable, "-m", "wintage.cli", *words, "--host", "site.test=127.0.0.1:1"]
    said = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30)
    assert said.returncode == 1
    address, *more = said.stdout.splitlines()
    port = address.rpartition(":")[2]
    assert f"127.0.0.1:{port}:127.0.0.1:{port}" in (tmp_path / "said").read_text().splitlines()
    if says == "echo open":
        assert more == ["the guests of server reach it"]
        assert "the connection to server is lost" in said.stderr
    else:
        assert not more
        assert f"no tunnel from server to port {port} of this computer" in said.stderr
