"""What the application does when it breaks down itself, and its table of errors (RSP-2)."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from flask.testing import FlaskClient

from flowbridge import app, filtering, logs, stats
from flowbridge.config import Config
from tests.support.entries import written

SPEC = Path(__file__).parents[2] / "docs" / "spec.md"


@pytest.fixture
def client() -> FlaskClient:
    config = {
        "general": {"route_timeout": 1},
        "filtering": {"default_action": "pass", "conditions": {"logic": "AND", "rules": []}},
        "routes": [{"field": "type", "mappings": {"a": "http://worker-a.example.net/canary"}}],
    }
    return app.create_app(Config.model_validate(config)).test_client()


def break_down(*_: object) -> None:
    raise LookupError("canary")


def post(client: FlaskClient) -> Any:
    return client.post("/webhook", json={"type": "a"})


def test_rsp_2_the_errors_are_those_of_the_specification() -> None:
    table = SPEC.read_text(encoding="utf-8").partition("**RSP-2**")[2].partition("Any other")[0]
    rows = re.findall(r"^  \| (\d{3}) \| `(\w+)` \|", table, re.MULTILINE)
    assert {code: int(status) for status, code in rows} == dict(app.STATUS_OF_ERROR)


def test_rsp_2_an_unexpected_error_gets_500(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app, "forward", break_down)
    response = post(client)
    assert response.status_code == 500
    assert response.json == {
        "error": "internal_error",
        "message": "FlowBridge failed; its log says where",
        "request_id": response.headers["X-Request-ID"],
    }


def test_log_4_an_unexpected_error_is_logged_with_its_place_and_without_its_text(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    logs.set_up("debug")
    monkeypatch.setattr(app, "forward", break_down)
    request_id = post(client).json["request_id"]
    error, request = written(capsys)
    assert (error["event"], error["level"]) == ("internal_error", "error")
    assert (request["event"], request["level"]) == ("request", "info")
    assert (request["outcome"], request["status"]) == ("error", 500)
    for entry in (error, request):
        assert entry["request_id"] == request_id
        assert (entry["category"], entry["error_class"]) == ("INTERNAL_ERROR", "LookupError")
        assert "canary" not in json.dumps(entry)
    assert error["traceback"][-1].endswith("in break_down")


def test_sta_2_an_error_while_forwarding_is_counted_on_top_of_the_decisions(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app, "forward", break_down)
    post(client)
    counters = client.get("/stats").json
    assert counters
    assert counters.pop("started_at")
    assert {name for name, count in counters.items() if count == 1} == {
        "incoming_json",
        "filter_passed",
        "route_passed",
        "internal_error",
    }


def test_sta_2_an_error_while_filtering_leaves_an_event_without_an_outcome(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(filtering, "passes", break_down)
    assert post(client).status_code == 500
    counters = client.get("/stats").json
    assert counters
    assert counters.pop("started_at")
    assert {name for name, count in counters.items() if count == 1} == {
        "incoming_json",
        "internal_error",
    }


def test_log_4_an_error_on_another_path_is_logged_without_a_request_entry(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    logs.set_up("debug")
    monkeypatch.setattr(stats.Stats, "snapshot", break_down)
    assert client.get("/stats").status_code == 500
    assert [entry["event"] for entry in written(capsys)] == ["internal_error"]


@pytest.mark.parametrize("content", [b"{", b"{}"])
def test_acc_5_a_body_shorter_than_its_length_is_refused(
    client: FlaskClient, content: bytes
) -> None:
    response = client.post(
        "/webhook",
        data=content,
        content_type="application/json",
        environ_overrides={"CONTENT_LENGTH": "10"},
    )
    assert response.status_code == 400
