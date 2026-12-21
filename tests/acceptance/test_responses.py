"""The destination's response on its way back to the caller (section 8)."""

import gzip
import re

import pytest

from tests.support import stand_in as answers
from tests.support.service import Service
from tests.support.stand_in import StandIn

ONE = {"type": "task.one"}
# What FlowBridge's own server writes on every response.
SERVERS = {"server", "date", "connection"}


@pytest.mark.parametrize(
    "status",
    [
        "200 OK",
        "201 Created",
        "202 Accepted",
        "299 Something Else",
        "400 Bad Request",
        "401 Unauthorized",
        "404 Not Found",
        "422 Unprocessable Content",
        "429 Too Many Requests",
        "500 Internal Server Error",
        "502 Bad Gateway",
        "503 Service Unavailable",
        "504 Gateway Timeout",
        "799 Own",
    ],
)
def test_rsp_1_any_status_comes_back_with_its_body(
    service: Service, stand_in: StandIn, status: str
) -> None:
    stand_in.answers["/one"] = answers.response(status, [("Content-Type", "a/b")], b"\x00\xffx")
    answer = service.post(ONE)
    assert f"{answer.status} {answer.reason}" == status
    assert (answer.one("Content-Type"), answer.body) == ("a/b", b"\x00\xffx")
    assert answer.all("Content-Length") == ["3"]


@pytest.mark.parametrize("status", ["204 No Content", "304 Not Modified"])
def test_rsp_1_a_status_without_a_body_comes_back(
    service: Service, stand_in: StandIn, status: str
) -> None:
    fields = [("ETag", '"a"'), ("Content-Type", "a/b"), ("X-A", "1")]
    stand_in.answers["/one"] = answers.response(status, fields, with_length=False)
    answer = service.post(ONE)
    assert f"{answer.status} {answer.reason}" == status
    assert answer.body == b""
    assert [answer.one(name) for name, _ in fields] == ['"a"', "a/b", "1"]
    assert answer.all("Content-Length") == []


def test_rsp_1_a_coded_body_comes_back_undecoded(service: Service, stand_in: StandIn) -> None:
    body = gzip.compress(b"plain" * 100)
    fields = [("Content-Encoding", "gzip"), ("Location", "/elsewhere")]
    for status in ("200 OK", "302 Found"):  # requests decodes a redirect by itself
        stand_in.answers["/one"] = answers.response(status, fields, body)
        answer = service.post(ONE)
        assert answer.body == body
        assert answer.one("Content-Encoding") == "gzip"


def test_rsp_1_the_fields_come_back_with_repeated_ones(service: Service, stand_in: StandIn) -> None:
    fields = [
        ("Set-Cookie", "a=1; Path=/"),
        ("X-A", "1"),
        ("Set-Cookie", "b=2"),
        ("Location", "relative/ż".encode().decode("latin-1")),
        ("Retry-After", "7"),
    ]
    stand_in.answers["/one"] = answers.response("201 Created", fields)
    answer = service.post(ONE)
    for name in {name for name, _ in fields}:
        assert answer.all(name) == [value for key, value in fields if key == name]
    own = SERVERS | {"content-length", "x-request-id"}
    assert {name.lower() for name, _ in answer.fields} == own | {name.lower() for name, _ in fields}


def test_rsp_1_fields_about_the_connection_do_not_come_back(
    service: Service, stand_in: StandIn
) -> None:
    fields = [
        ("Connection", "close, X-Hop"),
        ("X-Hop", "1"),
        ("Keep-Alive", "timeout=5"),
        ("Proxy-Authenticate", "Basic"),
        ("Trailer", "X-A"),
        ("Upgrade", "h2c"),
    ]
    stand_in.answers["/one"] = answers.response(fields=fields, body=b"x")
    names = {name.lower() for name, _ in service.post(ONE).fields}
    assert names == SERVERS | {"content-length", "x-request-id"}


def test_rsp_1_date_and_server_are_flowbridges(service: Service, stand_in: StandIn) -> None:
    fields = [("Date", "Thu, 01 Jan 1970 00:00:00 GMT"), ("Server", "stand-in")]
    stand_in.answers["/one"] = answers.response(fields=fields)
    answer = service.post(ONE)
    assert answer.one("Server") == service.get("/health").one("Server") != "stand-in"
    assert re.fullmatch(r"\w{3}, \d\d \w{3} 20\d\d \d\d:\d\d:\d\d GMT", answer.one("Date"))


def test_rsp_1_a_chunked_response_comes_back_whole(service: Service, stand_in: StandIn) -> None:
    head = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
    stand_in.answers["/one"] = head + b"3\r\nabc\r\n2;x=y\r\nde\r\n0\r\nX-Trailer: 1\r\n\r\n"
    answer = service.post(ONE)
    assert (answer.body, answer.all("Content-Length")) == (b"abcde", ["5"])
    assert answer.all("Transfer-Encoding") == []


def test_rsp_1_a_response_that_ends_with_the_connection_comes_back(
    service: Service, stand_in: StandIn
) -> None:
    stand_in.answers["/one"] = answers.cut_off(b"HTTP/1.0 200 OK\r\nX-A: 1\r\n\r\nto the end")
    answer = service.post(ONE)
    assert (answer.status, answer.body, answer.one("X-A")) == (200, b"to the end", "1")


def test_rsp_1_the_request_id_is_added_only_when_the_destination_sent_none(
    service: Service, stand_in: StandIn
) -> None:
    answer = service.post(ONE)
    assert stand_in.only_request().all("X-Request-ID") == answer.all("X-Request-ID")
    stand_in.answers["/one"] = answers.response(fields=[("X-Request-ID", "theirs")])
    assert service.post(ONE).all("X-Request-ID") == ["theirs"]


def test_rsp_1_fields_that_http_does_not_allow_do_not_break_the_response(
    service: Service, stand_in: StandIn
) -> None:
    stand_in.answers["/one"] = (
        b"HTTP/1.1 200 O\x01K\r\nX-Folded: a\r\n  b\r\nX-Bad: a\x02b\r\nBad(Name): 1\r\n"
        b"Content-Length: 2\r\n\r\n{}"
    )
    answer = service.post(ONE)
    assert (answer.status, answer.body) == (200, b"{}")
    assert (answer.one("X-Folded"), answer.one("X-Bad")) == ("a b", "a b")


def test_rsp_2_a_destinations_own_error_is_not_mistaken_for_flowbridges(
    service: Service, stand_in: StandIn
) -> None:
    for status in ("502 Bad Gateway", "504 Gateway Timeout"):
        stand_in.answers["/one"] = answers.response(status, body=b"theirs")
        assert service.post(ONE).body == b"theirs"
    entries = [e for e in service.entries("request", outcome="forwarded") if e["status"] >= 502]
    assert {entry["status"] for entry in entries} >= {502, 504}
