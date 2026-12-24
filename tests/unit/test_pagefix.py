"""What the proxy changes in a page, and the reports of script errors that come back."""

from __future__ import annotations

import pytest

from wintage.pagefix import ScriptError, plain_links, read_report, with_reporter


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"<html><HEAD lang=x>", b"<title>"),
        (b"<!-- header --><!DOCTYPE html PUBLIC 'x'>\n<html>", b"<body>"),
        (b"", b"just words"),
        (b"\xef\xbb\xbf<html><!-- <head> --> <head>", b"<title>"),
        (b"", b"<script>var h='<head>'</script>"),
        (b"<!doctype html>", b"<header><script>x()</script>"),
    ],
)
def test_the_reporter_comes_before_every_other_script(before: bytes, after: bytes) -> None:
    page = with_reporter(before + after, "wintage.invalid")
    assert page.startswith(before + b"<script")
    assert page.endswith(b"</script>" + after)
    assert b"\n" not in page[len(before) : -len(after)]  # the page's lines keep their numbers
    assert b"http://wintage.invalid/error?" in page


def test_links_lose_their_encryption_and_the_hosts_are_told() -> None:
    page = b'<a href="HTTPS://A.ru/x?y=https">, url(https://b.ru:444/i.gif) https:, https://'
    plain, hosts = plain_links(page)
    assert plain == b'<a href="http://A.ru/x?y=https">, url(http://b.ru:444/i.gif) https:, https://'
    assert hosts == ["A.ru", "b.ru:444"]


def test_an_address_in_the_query_of_another_one_stays() -> None:
    page = b"<a href=https://a.ru/go?to=https://b.ru/&amp;u=https://c.ru/> https://[::1]:8/"
    plain, hosts = plain_links(page)
    assert plain == page.replace(b"href=https", b"href=http").replace(b"https://[", b"http://[")
    assert hosts == ["a.ru", "[::1]:8"]


def test_letters_beyond_16_bits_and_letters_cut_in_two_are_read() -> None:
    error = read_report("http://wintage.invalid/error?l=1&m=%uD83D%uDE00%uD83D&u=ab%u04&p=c%2")
    assert error == ScriptError("c", "ab", 1, "\U0001f600\ufffd")


def test_a_report_is_read_as_the_browser_escaped_it() -> None:
    url = (
        "http://wintage.invalid/error?n=1&t=5&l=12&m=%u041D%u0435%u0442%20%27x%27%26%3D%E9"
        "&u=http%3A//site.ru/a.js&p=http%3A//site.ru/%3Fa%3D1%26b%3D%2525"
    )
    error = read_report(url)
    assert error == ScriptError(
        "http://site.ru/?a=1&b=%25", "http://site.ru/a.js", 12, "Нет 'x'&=é"
    )
    assert str(error) == (
        "SCRIPT ERROR http://site.ru/a.js on http://site.ru/?a=1&b=%25, line 12: Нет 'x'&=é"
    )


def test_other_addresses_are_no_reports() -> None:
    assert read_report("http://wintage.invalid/favicon.ico") is None
    assert read_report("http://wintage.invalid/error?l=x") == ScriptError("", "", 0, "")
