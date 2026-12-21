"""The log (section 10), as it comes out of the process."""

import json
import re
from typing import Any

import pytest

from tests.conftest import StartService
from tests.support import stand_in as answers
from tests.support.client import JSON, Answer, send, send_raw
from tests.support.service import Service, settings
from tests.support.stand_in import StandIn


def about(service: Service, answer: Answer) -> list[dict[str, Any]]:
    """The entries about one request, without the fields that differ every time."""
    entries = service.entries(request_id=answer.one("X-Request-ID"))
    for entry in entries:
        assert re.fullmatch(r"20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", entry.pop("timestamp"))
        assert entry.pop("request_id")
        assert entry.pop("message")
        if entry["event"] == "request":
            assert 0 <= entry.pop("duration_ms") < 10_000
    return entries


def test_log_1_every_line_is_one_json_object_on_stdout(service: Service) -> None:
    service.post({"type": "task.one\n"})
    lines = service.log_text().splitlines()
    assert len(lines) > 3
    for line in lines:
        assert isinstance(json.loads(line), dict)
    assert service.error_text() == ""


def test_log_2_entries_about_a_request_name_both_ids(service: Service) -> None:
    answer = service.post({"type": "task.one"}, [("X-Request-ID", "caller-1")])
    entry = service.entry("request", request_id=answer.one("X-Request-ID"))
    assert entry["caller_request_id"] == "caller-1"
    assert list(entry)[:5] == ["timestamp", "level", "event", "message", "request_id"]
    answer = service.post({"type": "task.one"}, [("X-Request-ID", "not usable")])
    entry = service.entry("request", request_id=answer.one("X-Request-ID"))
    assert "caller_request_id" not in entry


def test_log_3_the_level_comes_from_the_configuration(
    stand_in: StandIn, start_service: StartService
) -> None:
    content = settings({"task.one": stand_in.url()}, server={"log_level": "warning"})
    service = start_service(content)
    service.post({"type": "task.one"})
    service.post({"type": "task.other"})
    service.post([])
    assert service.stop() == 0
    assert [entry["event"] for entry in service.entries()] == ["unrouted", "rejected"]


def test_log_4_the_start_is_logged(service: Service) -> None:
    entry = service.entry("start")
    assert entry["level"] == "info"
    assert entry["version"] == service.get("/health").json()["version"]
    assert (entry["rules"], entry["routes"], entry["threads"]) == (1, 1, 8)
    assert entry["port"] == service.port
    assert service.entries("all_dropped") == []


@pytest.mark.parametrize("default_action", ["drop", "pass"])
def test_log_4_a_start_that_drops_every_event_is_a_warning(
    stand_in: StandIn, start_service: StartService, default_action: str
) -> None:
    conditions = {"logic": "AND", "rules": []}
    filtering = {"default_action": default_action, "conditions": conditions}
    service = start_service(settings({"task.one": stand_in.url()}, filtering=filtering))
    levels = [entry["level"] for entry in service.entries("all_dropped")]
    assert levels == (["warning"] if default_action == "drop" else [])


FOUND = {"route": 0, "destination_host": "127.0.0.1"}


def test_log_4_a_forwarded_event(service: Service, stand_in: StandIn) -> None:
    stand_in.answers["/one"] = answers.response("418 Teapot")
    assert about(service, service.post({"type": "task.one"})) == [
        {"level": "info", "event": "request", "outcome": "forwarded", "status": 418}
        | {"key": "task.one"}
        | FOUND
    ]


def test_log_4_a_dropped_event(service: Service) -> None:
    assert about(service, service.post({"type": "task.scratch"})) == [
        {"level": "info", "event": "request", "outcome": "dropped", "status": 200}
    ]


def test_log_4_an_unrouted_event(service: Service) -> None:
    assert about(service, service.post({"type": "task.other"})) == [
        {"level": "warning", "event": "unrouted"},
        {"level": "info", "event": "request", "outcome": "unrouted", "status": 200},
    ]


def test_log_4_a_rejected_request(service: Service) -> None:
    error = {"category": "PAYLOAD_ERROR", "error_class": "unsupported_media_type"}
    answer = send(service.port, "POST", "/webhook", [], b"{}")
    assert about(service, answer) == [
        {"level": "warning", "event": "rejected", **error},
        {"level": "info", "event": "request", "outcome": "rejected", "status": 415, **error},
    ]


@pytest.mark.parametrize(
    ("kind", "status", "error_class"),
    [("task.refused", 502, "ConnectionRefusedError"), ("task.one", 504, "TimeoutError")],
)
def test_log_4_a_failed_forward(
    service: Service, stand_in: StandIn, kind: str, status: int, error_class: str
) -> None:
    stand_in.answers["/one"] = answers.never
    error = {"category": "NETWORK_ERROR", "error_class": error_class, "key": kind, **FOUND}
    assert about(service, service.post({"type": kind})) == [
        {"level": "debug", "event": "network_error", **error},
        {"level": "info", "event": "request", "outcome": "failed", "status": status, **error},
    ]


@pytest.mark.parametrize(
    ("event", "field"),
    [
        (b'{"a": 1}', {"field": "type"}),
        (b'{"type": 5.5}', {"field": "type", "type": "number", "value": 5.5}),
        (b'{"type": 1e999}', {"field": "type", "type": "number", "value": "inf"}),
        (b'{"type": {"a": 1}}', {"field": "type", "type": "object"}),
    ],
)
def test_log_4_missing_fields_and_type_mismatches(
    service: Service, event: bytes, field: dict[str, object]
) -> None:
    notes = [entry for entry in about(service, service.post(event)) if entry["event"] == "field"]
    assert notes
    assert all(note == {"level": "debug", "event": "field", **field} for note in notes)


def test_log_4_only_events_are_logged(service: Service) -> None:
    for answer in (
        service.get("/health"),
        service.get("/webhook"),
        service.get("/nothing"),
        service.get("/config", [("Host", "a.example.net")]),
    ):
        assert about(service, answer) == []


def test_log_5_nothing_secret_is_logged_even_at_debug(
    stand_in: StandIn, start_service: StartService
) -> None:
    url = stand_in.url("/canary?canary")
    content = settings(
        {"task.one": url, "task.refused": "http://127.0.0.1:1/canary?canary"},
        server={"log_level": "debug"},
        filtering={
            "default_action": "pass",
            "conditions": {
                "logic": "AND",
                "rules": [{"field": "size", "operator": "greater_than", "value": 1}],
            },
        },
    )
    service = start_service(content)
    fields = [("Authorization", "canary"), ("X-A", "canary"), ("Cookie", "canary")]
    stand_in.answers["/canary"] = answers.response("200 canary", [("X-A", "canary")], b"canary")
    service.post({"type": "task.one", "a": "canary", "canary": 1}, fields)
    service.post({"type": "task.refused", "a": "canary"}, fields)
    service.post(b'{"canary": 1, "canary": 2}', fields)
    service.post(b'{"a": canary}', fields)
    stand_in.answers["/canary"] = b"canary\r\n\r\n"
    service.post({"type": "task.one"}, fields)
    # What the HTTP server itself refuses, or loses in the middle.
    host = f"Host: localhost:{service.port}\r\n"
    send_raw(service.port, f"GET /health HTTP/1.1\r\n{host}Authorization canary\r\n\r\n".encode())
    send_raw(service.port, b"canary\r\n\r\n")
    send_raw(service.port, f"GET /health HTTP/1.1\r\n{host}Authorization: canary".encode())
    # The control: a value that a rule reads does appear.
    service.post({"type": "task.other", "size": "control"})
    assert service.stop() == 0
    text = service.log_text() + service.error_text()
    assert "canary" not in text
    assert '"value": "control"' in text


def test_log_6_the_servers_messages_are_entries_too(service: Service) -> None:
    messages = [entry["message"] for entry in service.entries("server")]
    assert any("Listening at" in message for message in messages)
    before = len(service.entries())
    assert send_raw(service.port, b"nonsense\r\n\r\n").startswith(b"HTTP/1.1 400 ")
    (refused,) = service.entries()[before:]
    assert (refused["level"], refused["event"]) == ("warning", "server")
    assert refused["category"] == "PAYLOAD_ERROR"


def test_log_6_there_is_no_access_log(service: Service) -> None:
    before = len(service.entries())
    service.get("/health")
    send(service.port, "POST", "/nothing", [JSON], b"{}")
    assert len(service.entries()) == before
