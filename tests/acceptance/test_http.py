"""The HTTP interface (section 3)."""

import socket
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version

import pytest

from tests.conftest import StartService
from tests.support import stand_in as answers
from tests.support.client import JSON, Answer, send, send_raw
from tests.support.service import Service, settings
from tests.support.stand_in import StandIn


def test_http_1_an_event_posted_to_webhook_reaches_its_destination(
    service: Service, stand_in: StandIn
) -> None:
    assert service.post({"type": "task.one"}).status == 200
    assert stand_in.only_request().target == "/one"


def test_http_2_health_tells_the_version(service: Service) -> None:
    answer = service.get("/health")
    assert answer.status == 200
    assert answer.json() == {"status": "ok", "version": version("flowbridge")}


def test_http_2_health_answers_within_100_ms_while_events_wait(
    service: Service, stand_in: StandIn
) -> None:
    stand_in.answers["/one"] = answers.after(0.8)
    with ThreadPoolExecutor(6) as pool:
        posts = [pool.submit(service.post, {"type": "task.one"}) for _ in range(6)]
        while len(stand_in.requests) < 6:
            time.sleep(0.01)
        for _ in range(5):
            started = time.monotonic()
            assert service.get("/health").status == 200
            assert time.monotonic() - started < 0.1
        assert not any(post.done() for post in posts)


@pytest.mark.parametrize("request_line", ["", "GET /health HTTP/1.1"], ids=["silent", "lazy"])
def test_http_2_health_answers_within_100_ms_beside_callers_that_dawdle(
    service: Service, request_line: str
) -> None:
    """One group never says a word, and the other never closes its side at the end."""
    callers = [socket.create_connection(("127.0.0.1", service.port)) for _ in range(12)]
    try:
        if request_line:
            for caller in callers:
                fields = f"Host: localhost:{service.port}\r\nConnection: close"
                caller.sendall(f"{request_line}\r\n{fields}\r\n\r\n".encode())
                assert caller.recv(65536).startswith(b"HTTP/1.1 200 ")
        time.sleep(0.05)
        for _ in range(5):
            started = time.monotonic()
            assert service.get("/health").status == 200
            assert time.monotonic() - started < 0.1
    finally:
        for caller in callers:
            caller.close()


def test_http_3_config_shows_what_was_understood(
    stand_in: StandIn, start_service: StartService
) -> None:
    content = settings(
        {"zażółć": "https://worker-a.example.net:8443/hooks/a?token=secret&b=c"},
        filtering={
            "conditions": {
                "logic": "OR",
                "rules": [{"field": "a.b", "operator": "in", "value": ["1", 1, 1.5, True, None]}],
            }
        },
    )
    answer = start_service(content).get("/config")
    assert answer.status == 200
    assert answer.json() == {
        "general": {"route_timeout": 2},
        "server": {
            "host": "127.0.0.1",
            "port": content["server"]["port"],
            "threads": 8,
            "log_level": "info",
            "allowed_hosts": [],
            "max_body_bytes": 1048576,
        },
        "filtering": {"default_action": "drop", **content["filtering"]},
        "routes": [
            {
                "field": "type",
                "mappings": {"zażółć": "https://worker-a.example.net:8443/hooks/a?***"},
            }
        ],
    }
    assert "zażółć" in answer.body.decode()


def test_http_4_stats_answers_with_the_counters(service: Service) -> None:
    answer = service.get("/stats")
    assert answer.status == 200
    assert answer.json()["incoming_json"] >= 0


@pytest.mark.parametrize("path", ["/health", "/config", "/stats"])
def test_http_5_head_is_allowed_where_get_is(service: Service, path: str) -> None:
    head = send(service.port, "HEAD", path)
    get = service.get(path)
    assert (head.status, head.body) == (200, b"")
    assert head.one("Content-Type") == get.one("Content-Type")


@pytest.mark.parametrize("method", ["GET", "POST", "HEAD", "OPTIONS"])
@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/nothing",
        "/webhook/",
        "//webhook",
        "/webhook/x",
        "/Webhook",
        "/static/x",
        "/%2Fhealth",
    ],
)
def test_http_5_any_other_path_answers_404(service: Service, method: str, path: str) -> None:
    answer = send(service.port, method, path)
    assert answer.status == 404
    if method != "HEAD":
        assert answer.json()["error"] == "not_found"


@pytest.mark.parametrize(
    ("path", "allowed"),
    [("/webhook", {"POST"}), *[(p, {"GET", "HEAD"}) for p in ("/health", "/config", "/stats")]],
)
def test_http_5_another_method_answers_405_with_allow(
    service: Service, path: str, allowed: set[str]
) -> None:
    methods = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "BREW"}
    for method in methods - allowed:
        answer = send(service.port, method, path)
        assert answer.status == 405, method
        assert {name.strip() for name in answer.one("Allow").split(",")} == allowed
        if method != "HEAD":
            assert answer.json()["error"] == "method_not_allowed"


def own_responses(service: Service) -> dict[str, Answer]:
    port = service.port
    return {
        "health": service.get("/health"),
        "config": service.get("/config"),
        "stats": service.get("/stats"),
        "dropped": service.post({"type": "task.scratch"}),
        "unrouted": service.post({"type": "task.unknown"}),
        "bad request": service.post(b"{"),
        "forbidden": service.post({}, [("Origin", "http://a.example.net")]),
        "not found": service.get("/nothing"),
        "bad method": service.get("/webhook"),
        "too large": service.post(b" " * 100_001),
        "bad type": send(port, "POST", "/webhook", [], b"{}"),
        "bad host": service.get("/health", [("Host", "a.example.net")]),
        "unreachable": service.post({"type": "task.refused"}),
        "loop": service.post({}, [("Via", "1.1 flowbridge")]),
    }


def test_http_6_own_responses_are_json_with_the_request_id(service: Service) -> None:
    for name, answer in own_responses(service).items():
        assert answer.one("Content-Type") == "application/json", name
        request_id = answer.one("X-Request-ID")
        assert str(uuid.UUID(request_id)) == request_id
        if name in {"health", "config", "stats"}:
            assert "request_id" not in answer.json(), name
        else:
            assert answer.json()["request_id"] == request_id, name


def test_http_7_every_error_has_the_same_shape(service: Service) -> None:
    errors = {name: a for name, a in own_responses(service).items() if a.status != 200}
    assert len(errors) == 9
    for name, answer in errors.items():
        body = answer.json()
        assert list(body) == ["error", "message", "request_id"], name
        assert all(isinstance(text, str) and text for text in body.values()), name


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "LocalHost:1",
        "127.0.0.1:8000",
        "[::1]",
        "[::1]:99",
        "flowbridge",
        "FLOWBRIDGE:",
    ],
)
def test_http_8_known_hosts_are_served(service: Service, host: str) -> None:
    assert service.get("/health", [("Host", host)]).status == 200


@pytest.mark.parametrize(
    "host",
    [
        "a.example.net",
        "localhost.a.example.net",
        "localhost:80a",
        "a@localhost",
        "127.0.0.2",
        "::1",
        "flowbridge.",
        "",
    ],
)
@pytest.mark.parametrize("path", ["/webhook", "/config", "/nothing"])
def test_http_8_other_hosts_are_misdirected_on_every_path(
    service: Service, stand_in: StandIn, host: str, path: str
) -> None:
    for method in ("POST", "GET"):
        fields = [("Host", host), JSON]
        answer = send(service.port, method, path, fields, b'{"type": "task.one"}')
        assert (answer.status, answer.json().get("error")) == (421, "misdirected_request")
    assert stand_in.requests == []


@pytest.mark.parametrize("protocol", ["HTTP/1.0", "HTTP/1.1"])
def test_http_8_a_request_without_a_host_is_misdirected(service: Service, protocol: str) -> None:
    answer = send_raw(service.port, f"GET /health {protocol}\r\n\r\n".encode())
    assert answer.split(b"\r\n")[0].split(b" ")[1] == b"421"
    assert b'"misdirected_request"' in answer


@pytest.mark.parametrize("origin", ["http://localhost", "null", ""])
@pytest.mark.parametrize("path", ["/webhook", "/config", "/nothing"])
def test_http_8_a_request_with_an_origin_is_forbidden_on_every_path(
    service: Service, stand_in: StandIn, origin: str, path: str
) -> None:
    for method in ("POST", "GET", "OPTIONS"):
        fields = [("Origin", origin), JSON]
        answer = send(service.port, method, path, fields, b'{"type": "task.one"}')
        assert (answer.status, answer.json().get("error")) == (403, "forbidden_origin")
    assert stand_in.requests == []
