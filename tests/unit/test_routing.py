"""Routing (section 6): the first route that yields a destination wins."""

from typing import Any

import pytest

from flowbridge.config import Route
from flowbridge.events import FieldNote
from flowbridge.routing import Destination, find_destination


def route(field: str, *keys: str, host: str = "worker-a") -> Route:
    mappings = {key: f"http://{host}/{index}" for index, key in enumerate(keys)}
    return Route.model_validate({"field": field, "mappings": mappings})


def find(event: dict[str, Any], *routes: Route) -> Destination | None:
    return find_destination(routes, event)[0]


def test_rte_1_the_first_route_that_yields_a_destination_wins() -> None:
    routes = [route("a", "x"), route("b", "y", host="worker-b"), route("b", "y", "z", host="c")]
    assert find({"a": "x", "b": "y"}, *routes) == Destination(0, "x", "http://worker-a/0")
    assert find({"a": "-", "b": "y"}, *routes) == Destination(1, "y", "http://worker-b/0")
    assert find({"b": "z"}, *routes) == Destination(2, "z", "http://c/1")
    assert find({"a": "y", "b": "x"}, *routes) is None


@pytest.mark.parametrize("value", ["X", "x ", " x", "", "xx"])
def test_rte_2_text_is_looked_up_exactly(value: str) -> None:
    assert find({"a": value}, route("a", "x")) is None


@pytest.mark.parametrize(
    ("value", "key"),
    [("404", "404"), (404, "404"), (-7, "-7"), (0, "0"), ("", ""), ("true", "true"), ("ż", "ż")],
    ids=repr,
)
def test_rte_2_text_and_integers_are_looked_up(value: str | int, key: str) -> None:
    routes = route("a.b", "404", "-7", "0", "", "true", "null", "ż")
    destination = find({"a": {"b": value}}, routes)
    assert destination
    assert destination.key == key


@pytest.mark.parametrize("value", [404.0, 1.5, True, False, None, ["x"], {"x": 1}])
def test_rte_2_any_other_value_yields_no_destination(value: Any) -> None:
    keys = ["404", "404.0", "1.5", "True", "true", "False", "false", "None", "null", "x"]
    assert find({"a": value}, route("a", *keys)) is None


def test_rte_2_a_missing_field_yields_no_destination() -> None:
    assert find({"b": "x"}, route("a", "x"), route("b.c", "x")) is None


def test_log_4_missing_fields_and_type_mismatches_are_noted() -> None:
    routes = [route("missing", "x"), route("flag", "x"), route("a", "y"), route("a", "x")]
    destination, notes = find_destination(routes, {"flag": True, "a": "x"})
    assert destination
    assert destination.route == 3
    assert notes == [FieldNote("missing", "missing"), FieldNote("flag", "type_mismatch", True)]


def test_log_5_a_destination_names_its_host_alone() -> None:
    url = "http://worker-a.example.net:8080/canary?canary"
    assert Destination(0, "x", url).host == "worker-a.example.net"
