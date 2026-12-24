"""The command that runs the proxy, without a guest."""

from __future__ import annotations

import http.client
import signal
from typing import TYPE_CHECKING

import pytest

from wintage import cli
from wintage.cli_wait import EXIT_USAGE

if TYPE_CHECKING:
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


def test_a_host_without_a_port_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["proxy", "--port", "0", "--host", "site.test=127.0.0.1"]) == EXIT_USAGE
    assert "site.ru=127.0.0.1:8000" in capsys.readouterr().err


@pytest.mark.parametrize("port", ["-1", "65536", "x"])
def test_a_port_that_cannot_be_is_refused(port: str) -> None:
    with pytest.raises(SystemExit) as told:
        cli.main(["proxy", "--port", port])
    assert told.value.code == EXIT_USAGE


def test_the_fixture_is_a_running_proxy(wintage_proxy: WebProxy) -> None:
    assert wintage_proxy.port
    assert wintage_proxy.address == f"10.0.2.2:{wintage_proxy.port}"
