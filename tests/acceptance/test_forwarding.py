"""Forwarding (section 7), as the destination sees it."""

import time
from pathlib import Path

import pytest

from tests.acceptance.conftest import ROUTE_TIMEOUT
from tests.conftest import StartService
from tests.support import stand_in as answers
from tests.support.client import JSON, Answer, send, send_raw
from tests.support.service import Service, settings
from tests.support.stand_in import StandIn

ONE = {"type": "task.one"}


def test_fwd_1_the_body_arrives_byte_for_byte(service: Service, stand_in: StandIn) -> None:
    body = '\r\n{ "type":"task.one",\t"b" : 1.10, "a": "\\u017c ż", "n": 1E2 }\n '.encode()
    service.post(body)
    request = stand_in.only_request()
    assert request.request_line == "POST /one HTTP/1.1"
    assert request.body == body


def test_fwd_1_a_chunked_body_arrives_whole(service: Service, stand_in: StandIn) -> None:
    chunks = b'9\r\n{"type": \r\nb\r\n"task.one"}\r\n0\r\nX-Trailer: 1\r\n\r\n'
    send(service.port, "POST", "/webhook", [JSON, ("Transfer-Encoding", "chunked")], chunks)
    request = stand_in.only_request()
    assert request.body == b'{"type": "task.one"}'
    assert request.all("Content-Length") == ["20"]
    assert not request.names() & {"transfer-encoding", "trailer", "x-trailer"}


def test_fwd_2_nothing_but_the_listed_fields_is_added(service: Service, stand_in: StandIn) -> None:
    service.post(ONE)
    request = stand_in.only_request()
    assert request.names() == {"host", "content-type", "content-length", "via", "x-request-id"}
    assert request.all("Host") == [f"127.0.0.1:{stand_in.port}"]
    assert request.all("Content-Length") == [str(len(request.body))]
    assert request.all("Via") == ["1.1 flowbridge"]


def test_fwd_2_the_callers_fields_pass_except_those_about_the_connection(
    service: Service, stand_in: StandIn
) -> None:
    passing = [
        ("Accept", "text/plain"),
        ("Accept-Encoding", "gzip"),
        ("Authorization", "Bearer abc"),
        ("Cookie", "a=1"),
        ("Forwarded", "for=192.0.2.1"),
        ("User-Agent", "caller/1.0"),
        ("X-Forwarded-For", "192.0.2.1"),
        ("X-Latin", "\xbf\xe9"),
    ]
    stopping = [
        ("Connection", "keep-alive, X-Hop, Upgrade"),
        ("Keep-Alive", "timeout=5"),
        ("Proxy-Authenticate", "Basic"),
        ("Proxy-Authorization", "Basic abc"),
        ("Proxy-Connection", "keep-alive"),
        ("TE", "trailers"),
        ("Trailer", "X-A"),
        ("Upgrade", "websocket"),
        ("X-Hop", "1"),
        ("X_Under_Score", "1"),
        ("SCRIPT_NAME", "/webhook"),
    ]
    assert service.post(ONE, [*passing, *stopping]).status == 200
    request = stand_in.only_request()
    for name, value in passing:
        assert request.all(name) == [value]
    allowed = {"host", "content-type", "content-length", "via", "x-request-id"}
    assert request.names() == allowed | {name.lower() for name, _ in passing}


def test_fwd_2_expect_ends_at_flowbridge(service: Service, stand_in: StandIn) -> None:
    fields = [("Expect", "100-continue")]
    assert service.post(ONE, fields).status == 200
    assert "expect" not in stand_in.only_request().names()


def test_fwd_2_repeated_fields_and_via_arrive_combined(service: Service, stand_in: StandIn) -> None:
    service.post(ONE, [("X-A", "1"), ("X-A", "2"), ("Via", "1.0 a"), ("Via", "1.1 b")])
    request = stand_in.only_request()
    combined = [part.strip() for part in ",".join(request.all("X-A")).split(",")]
    assert combined == ["1", "2"]
    vias = [part.strip() for part in ",".join(request.all("Via")).split(",")]
    assert vias == ["1.0 a", "1.1 b", "1.1 flowbridge"]


def test_fwd_2_the_environment_changes_nothing(
    stand_in: StandIn, start_service: StartService, tmp_path: Path
) -> None:
    credentials = tmp_path / "netrc"
    credentials.write_text("machine 127.0.0.1 login a password b\n")
    nowhere = "http://127.0.0.1:1"
    environment = {
        "HTTP_PROXY": nowhere,
        "http_proxy": nowhere,
        "ALL_PROXY": nowhere,
        "NO_PROXY": "",
        "no_proxy": "",
        "NETRC": str(credentials),
        "HOME": str(tmp_path),
        "REQUESTS_CA_BUNDLE": "/nowhere",
        "CURL_CA_BUNDLE": "/nowhere",
    }
    service = start_service(settings({"task.one": stand_in.url()}), environment=environment)
    assert service.post(ONE).status == 200
    assert "authorization" not in stand_in.only_request().names()


def test_fwd_2_a_cookie_of_one_response_does_not_go_out_with_the_next_event(
    service: Service, stand_in: StandIn
) -> None:
    stand_in.answers["/one"] = answers.response(fields=[("Set-Cookie", "a=1; Path=/")])
    service.post(ONE)
    service.post(ONE)
    assert all("cookie" not in request.names() for request in stand_in.requests)


def request_ids(
    service: Service, stand_in: StandIn, *fields: tuple[str, str]
) -> tuple[Answer, list[str]]:
    answer = service.post(ONE, fields)
    return answer, stand_in.only_request().all("X-Request-ID")


def test_fwd_3_the_destination_gets_the_request_id(service: Service, stand_in: StandIn) -> None:
    answer, sent = request_ids(service, stand_in)
    assert sent == [answer.one("X-Request-ID")]


@pytest.mark.parametrize("theirs", ["caller-1", "a" * 128, '!"~'])
def test_fwd_3_the_callers_id_goes_before_it(
    service: Service, stand_in: StandIn, theirs: str
) -> None:
    answer, sent = request_ids(service, stand_in, ("X-Request-ID", theirs))
    assert sent == [f"{theirs}.{answer.one('X-Request-ID')}"]


@pytest.mark.parametrize("theirs", ["a" * 129, "a b", "\xe9", ""])
def test_fwd_3_an_unusable_id_is_ignored(service: Service, stand_in: StandIn, theirs: str) -> None:
    answer, sent = request_ids(service, stand_in, ("X-Request-ID", theirs))
    assert sent == [answer.one("X-Request-ID")]


def test_fwd_4_the_destination_url_is_used_as_configured(
    service: Service, stand_in: StandIn
) -> None:
    send(service.port, "POST", "/webhook?from=caller", [JSON], b'{"type": "task.two"}')
    assert stand_in.only_request().target == "/two/%7Epath;a=b?kept=yes&x"


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_fwd_5_a_redirect_goes_back_to_the_caller(
    service: Service, stand_in: StandIn, status: int
) -> None:
    fields = [("Location", stand_in.url("/elsewhere"))]
    stand_in.answers["/one"] = answers.response(f"{status} Moved", fields, b"moved")
    answer = service.post(ONE)
    assert (answer.status, answer.body) == (status, b"moved")
    assert answer.all("Location") == [stand_in.url("/elsewhere")]
    assert stand_in.only_request().target == "/one"


@pytest.mark.parametrize("kind", ["never", "late", "drip"])
def test_fwd_6_a_destination_that_takes_too_long_gives_504(
    service: Service, stand_in: StandIn, kind: str
) -> None:
    stand_in.answers["/one"] = {
        "never": answers.never,
        "late": answers.after(ROUTE_TIMEOUT + 0.3),
        "drip": answers.in_pieces(answers.response(body=b"x" * 50), 0.1),
    }[kind]
    started = time.monotonic()
    answer = service.post(ONE)
    assert ROUTE_TIMEOUT <= time.monotonic() - started < ROUTE_TIMEOUT + 0.5
    assert (answer.status, answer.json()["error"]) == (504, "destination_timeout")


def test_fwd_7_a_refused_connection_gives_502(service: Service) -> None:
    answer = service.post({"type": "task.refused"})
    assert (answer.status, answer.json()["error"]) == (502, "destination_unreachable")


def test_fwd_7_a_host_without_an_address_gives_502(start_service: StartService) -> None:
    # Too long a name for DNS, so that the resolver refuses it without asking any server.
    host = ".".join(["a" * 60] * 5)
    service = start_service(settings({"task.one": f"http://{host}/"}))
    answer = service.post(ONE)
    assert (answer.status, answer.json()["error"]) == (502, "destination_unreachable")
    assert "does not resolve" in answer.json()["message"]


@pytest.mark.parametrize(
    "partial", [b"", b"HTTP/1.1 200 OK\r\n", b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n1234"]
)
def test_fwd_7_a_response_that_breaks_off_gives_502(
    service: Service, stand_in: StandIn, partial: bytes
) -> None:
    stand_in.answers["/one"] = answers.cut_off(partial)
    answer = service.post(ONE)
    assert (answer.status, answer.json()["error"]) == (502, "destination_unreachable")


def test_fwd_8_a_failed_forward_is_not_repeated(service: Service, stand_in: StandIn) -> None:
    stand_in.answers["/one"] = answers.cut_off(b"")
    service.post(ONE)
    fields = [("Retry-After", "0")]
    stand_in.answers["/one"] = answers.response("503 Service Unavailable", fields)
    service.post(ONE)
    time.sleep(0.2)
    assert len(stand_in.requests) == 2


def test_fwd_2_a_request_smuggled_in_a_body_is_not_forwarded(
    service: Service, stand_in: StandIn
) -> None:
    """Two lengths make the end of the body ambiguous, so the server refuses the request."""
    head = f"POST /webhook HTTP/1.1\r\nHost: localhost:{service.port}\r\n"
    head += "Content-Type: application/json\r\nContent-Length: 20\r\n"
    for second in ("Content-Length: 5", "Transfer-Encoding: chunked"):
        raw = f'{head}{second}\r\n\r\n{{"type": "task.one"}}'
        assert send_raw(service.port, raw.encode()).startswith(b"HTTP/1.1 400 ")
    assert stand_in.requests == []
