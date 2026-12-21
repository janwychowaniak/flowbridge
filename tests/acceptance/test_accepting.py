"""Accepting an event (section 4)."""

import socket
import time
import uuid

import pytest
import requests

from tests.acceptance.conftest import MAX_BODY_BYTES
from tests.conftest import StartService
from tests.support.client import JSON, Answer, send, send_raw
from tests.support.service import Service, free_port, settings
from tests.support.stand_in import StandIn

EVENT = b'{"type": "task.one"}'


def post(service: Service, *fields: tuple[str, str], body: bytes = EVENT) -> Answer:
    return send(service.port, "POST", "/webhook", fields, body)


def outcome(answer: Answer) -> tuple[int, str | None]:
    return answer.status, answer.json().get("error")


@pytest.mark.parametrize(
    "media_type",
    [
        "application/json",
        "Application/JSON",
        "application/json; charset=utf-8",
        'application/json ;a="b;c"',
        "application/json;",
        "application/cloudevents+json",
        "application/vnd.a-b.c+d+JSON; version=1",
    ],
)
def test_acc_1_json_media_types_are_accepted(
    service: Service, stand_in: StandIn, media_type: str
) -> None:
    assert post(service, ("Content-Type", media_type)).status == 200
    assert stand_in.only_request().all("Content-Type") == [media_type]


@pytest.mark.parametrize(
    "media_type",
    [
        None,
        "",
        "text/plain",
        "text/json",
        "application/jsonp",
        "application/x-json",
        "application/+json",
        "application/a+json+xml",
        "application/a b+json",
        "json",
        "application/x-www-form-urlencoded",
        "text/plain; a=application/json",
        "application/json, text/plain",
    ],
)
def test_acc_1_other_media_types_are_refused(
    service: Service, stand_in: StandIn, media_type: str | None
) -> None:
    fields = [] if media_type is None else [("Content-Type", media_type)]
    assert outcome(post(service, *fields)) == (415, "unsupported_media_type")
    assert stand_in.requests == []


@pytest.mark.parametrize("coding", ["gzip", "GZIP", "deflate", "br", "identity, gzip", "x"])
def test_acc_2_a_coded_body_is_refused(service: Service, stand_in: StandIn, coding: str) -> None:
    refused = outcome(post(service, JSON, ("Content-Encoding", coding)))
    assert refused == (415, "unsupported_media_type")
    assert stand_in.requests == []


@pytest.mark.parametrize("coding", ["identity", "Identity"])
def test_acc_2_identity_is_no_coding(service: Service, stand_in: StandIn, coding: str) -> None:
    assert post(service, JSON, ("Content-Encoding", coding)).status == 200
    assert stand_in.only_request().all("Content-Encoding") == [coding]


def padded(size: int) -> bytes:
    return EVENT[:-1] + b" " * (size - len(EVENT)) + b"}"


def chunked(*chunks: bytes) -> bytes:
    return b"".join(b"%x\r\n%s\r\n" % (len(chunk), chunk) for chunk in chunks)


def test_acc_3_a_body_of_the_largest_size_is_accepted(service: Service, stand_in: StandIn) -> None:
    body = padded(MAX_BODY_BYTES)
    assert post(service, JSON, body=body).status == 200
    in_chunks = chunked(body[:70_000], body[70_000:]) + b"0\r\n\r\n"
    assert post(service, JSON, ("Transfer-Encoding", "chunked"), body=in_chunks).status == 200
    assert [request.body for request in stand_in.requests] == [body, body]


def test_acc_3_a_larger_body_is_refused(service: Service, stand_in: StandIn) -> None:
    body = padded(MAX_BODY_BYTES + 1)
    assert outcome(post(service, JSON, body=body)) == (413, "payload_too_large")
    in_chunks = chunked(body) + b"0\r\n\r\n"
    answer = post(service, JSON, ("Transfer-Encoding", "chunked"), body=in_chunks)
    assert outcome(answer) == (413, "payload_too_large")
    assert stand_in.requests == []


def head(service: Service, *fields: str) -> bytes:
    lines = [
        "POST /webhook HTTP/1.1",
        f"Host: localhost:{service.port}",
        "Content-Type: application/json",
        *fields,
    ]
    return "\r\n".join([*lines, "", ""]).encode()


@pytest.mark.parametrize("framing", ["length", "chunks"])
def test_acc_3_the_refusal_does_not_wait_for_the_rest(service: Service, framing: str) -> None:
    if framing == "length":
        started = head(service, f"Content-Length: {10**9}") + b"{"
    else:
        started = head(service, "Transfer-Encoding: chunked") + chunked(b" " * (MAX_BODY_BYTES + 1))
    with socket.create_connection(("127.0.0.1", service.port), timeout=5) as connection:
        connection.sendall(started)
        began = time.monotonic()
        assert connection.recv(65536).startswith(b"HTTP/1.1 413 ")
        assert time.monotonic() - began < 1


def test_acc_3_a_client_that_sends_everything_first_still_gets_the_answer(
    service: Service,
) -> None:
    url = f"http://localhost:{service.port}/webhook"
    for _ in range(5):
        answer = requests.post(url, data=b" " * 3_000_000, headers=dict([JSON]), timeout=5)
        assert answer.status_code == 413


def test_acc_4_a_request_that_has_passed_flowbridge_is_refused(
    service: Service, stand_in: StandIn
) -> None:
    answer = post(service, JSON, ("Via", "1.0 a"), ("Via", "1.1 flowbridge, 1.1 b"))
    assert outcome(answer) == (508, "loop_detected")
    assert stand_in.requests == []


def test_acc_4_a_route_back_to_flowbridge_ends_at_once(start_service: StartService) -> None:
    port = free_port()
    mappings = {"task.one": f"http://localhost:{port}/webhook"}
    service = start_service(settings(mappings, server={"port": port}))
    assert outcome(service.post({"type": "task.one"})) == (508, "loop_detected")
    stats = service.stats()
    assert (stats["route_passed"], stats["incoming_rejected"]) == (1, 1)


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{",
        b'{"type": "task.one",}',
        b'{"type": "task.one", "a": NaN}',
        b'{"type": "task.one", "type": "task.one"}',
        b'{"type": "task.one", "a": ' + b"[" * 64 + b"]" * 64 + b"}",
        b'{"type": "task.one", "a": ' + b"9" * 4301 + b"}",
        b'{"type": "task.one", "a": "\xff"}',
    ],
    ids=["empty", "open", "comma", "nan", "repeated", "deep", "long", "not utf-8"],
)
def test_acc_5_a_body_that_is_not_strict_json_is_refused(
    service: Service, stand_in: StandIn, body: bytes
) -> None:
    assert outcome(post(service, JSON, body=body)) == (400, "invalid_request")
    assert stand_in.requests == []


@pytest.mark.parametrize(
    "rest",
    [
        ("Content-Length: 100", EVENT),
        ("Transfer-Encoding: chunked", chunked(EVENT)),
        ("Transfer-Encoding: chunked", chunked(EVENT) + b"zz\r\n"),
    ],
    ids=["length", "no last chunk", "bad chunk"],
)
def test_acc_5_a_body_that_breaks_off_is_refused(
    service: Service, stand_in: StandIn, rest: tuple[str, bytes]
) -> None:
    field, body = rest
    assert send_raw(service.port, head(service, field) + body).startswith(b"HTTP/1.1 400 ")
    assert stand_in.requests == []


@pytest.mark.parametrize("body", [b'[{"type": "task.one"}]', b'"task.one"', b"1", b"null"])
def test_acc_6_json_that_is_not_an_object_is_refused(
    service: Service, stand_in: StandIn, body: bytes
) -> None:
    assert outcome(post(service, JSON, body=body)) == (400, "invalid_request")
    assert stand_in.requests == []


def test_acc_7_every_request_gets_a_new_random_id(service: Service) -> None:
    answers = [service.get("/health"), service.get("/nothing"), service.post({}), service.post({})]
    ids = [uuid.UUID(answer.one("X-Request-ID")) for answer in answers]
    assert len(set(ids)) == len(ids)
    assert {request_id.version for request_id in ids} == {4}


def test_acc_8_other_fields_are_ignored(service: Service, stand_in: StandIn) -> None:
    event = {"type": "task.one", "anything": [{"nested": {"type": 5}}], "": None, "a.b": 1}
    assert service.post(event).status == 200
    assert len(stand_in.requests) == 1
