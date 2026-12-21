"""What becomes of an event (sections 5 and 6)."""

import pytest

from tests.conftest import StartService
from tests.support.client import Answer
from tests.support.service import Service, settings
from tests.support.stand_in import StandIn


def result(answer: Answer) -> object:
    assert answer.json()["request_id"] == answer.one("X-Request-ID")
    return answer.status, answer.json()["result"]


def test_flt_7_a_dropped_event_is_not_forwarded(service: Service, stand_in: StandIn) -> None:
    assert result(service.post({"type": "task.scratch"})) == (200, "dropped")
    assert stand_in.requests == []


def test_flt_4_an_event_without_the_field_is_dropped(service: Service, stand_in: StandIn) -> None:
    assert result(service.post({"kind": "task.one"})) == (200, "dropped")
    assert stand_in.requests == []


@pytest.mark.parametrize("default_action", ["drop", "pass"])
def test_flt_2_flt_3_the_default_action_without_a_passing_rule(
    stand_in: StandIn, start_service: StartService, default_action: str
) -> None:
    never_true = {"field": "a", "operator": "equals", "value": 1}
    for rules in ([], [never_true]):
        filtering = {
            "default_action": default_action,
            "conditions": {"logic": "AND", "rules": rules},
        }
        service = start_service(settings({"task.one": stand_in.url()}, filtering=filtering))
        answer = service.post({"type": "task.one"})
        if default_action == "drop":
            assert result(answer) == (200, "dropped")
        else:
            assert answer.body == b"{}"  # the destination's
        service.stop()
    assert len(stand_in.requests) == (2 if default_action == "pass" else 0)


def test_rte_1_the_first_route_with_a_destination_wins(
    stand_in: StandIn, start_service: StartService
) -> None:
    content = settings({})
    content["routes"] = [
        {"field": "type", "mappings": {"a": stand_in.url("/type-a")}},
        {"field": "task.queue", "mappings": {"q": stand_in.url("/queue-q")}},
        {"field": "type", "mappings": {"a": stand_in.url("/late"), "b": stand_in.url("/type-b")}},
    ]
    service = start_service(content)
    events = [
        {"type": "a", "task": {"queue": "q"}},
        {"type": "b", "task": {"queue": "q"}},
        {"type": "b", "task": {"queue": "other"}},
        {"type": "b"},
    ]
    for event in events:
        assert service.post(event).status == 200
    targets = [request.target for request in stand_in.requests]
    assert targets == ["/type-a", "/queue-q", "/type-b", "/type-b"]


@pytest.mark.parametrize("value", [b'"404"', b"404"])
def test_rte_2_text_and_an_integer_find_the_same_key(
    service: Service, stand_in: StandIn, value: bytes
) -> None:
    assert service.post(b'{"type": %s}' % value).status == 200
    assert stand_in.only_request().target == "/by-number"


@pytest.mark.parametrize("value", [b"404.0", b"4.04e2", b"true", b"null", b'["404"]', b'" 404"'])
def test_rte_2_rte_3_other_values_are_unrouted(
    service: Service, stand_in: StandIn, value: bytes
) -> None:
    assert result(service.post(b'{"type": %s}' % value)) == (200, "unrouted")
    assert stand_in.requests == []


def test_rte_3_an_unrouted_event_is_counted_and_logged_as_a_warning(
    service: Service, stand_in: StandIn
) -> None:
    before = service.stats()["route_dropped"]
    answer = service.post({"type": "task.unknown"})
    assert result(answer) == (200, "unrouted")
    assert stand_in.requests == []
    assert service.stats()["route_dropped"] == before + 1
    entry = service.entry("unrouted", request_id=answer.one("X-Request-ID"))
    assert entry["level"] == "warning"
