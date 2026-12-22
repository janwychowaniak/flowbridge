"""What one small container can do (section 13), and HTTP-2 under that load.

Every load takes five minutes, as the requirements say. FLOWBRIDGE_LOAD_SECONDS shortens it for
the pushes between releases.
"""

import json
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial

import pytest

from tests.support import containers, stand_in
from tests.support.client import JSON, send
from tests.support.load import Shot, fire, longest, median, summary
from tests.support.service import free_port, wait_until, write

SECONDS = float(os.environ.get("FLOWBRIDGE_LOAD_SECONDS", "300"))
EVENTS_PER_SECOND = 10
DESTINATION = "http://destination:8080"


def event(kind: str) -> bytes:
    """An event of 2 KB."""
    task = {"id": 7, "queue": "reports", "output": ""}
    task["output"] = "x" * (2048 - len(json.dumps({"type": kind, "task": task})))
    return json.dumps({"type": kind, "task": task}).encode()


@pytest.fixture(scope="module")
def port(image: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[int]:
    """A FlowBridge with default settings in a container with 1 CPU and 256 MB."""
    network, destination, flowbridge = map(containers.unique, ("network", "destination", "load"))
    content = {
        "general": {"route_timeout": 2},
        "server": {"host": "0.0.0.0"},
        "filtering": {
            "conditions": {
                "logic": "AND",
                "rules": [{"field": "task.queue", "operator": "not_equals", "value": "scratch"}],
            }
        },
        "routes": [
            {"field": "type", "mappings": {"task.completed": f"{DESTINATION}/"}},
            {"field": "type", "mappings": {"task.failed": f"{DESTINATION}/silent"}},
        ],
    }
    path = write(tmp_path_factory.mktemp("load") / "config.yaml", content)
    published = free_port()
    containers.docker("network", "create", network)
    try:
        containers.docker(
            *("run", "--detach", f"--name={destination}", f"--network={network}"),
            *("--network-alias=destination", f"--volume={stand_in.__file__}:/stand_in.py:ro"),
            *("--entrypoint=python", image, "/stand_in.py"),
        )
        containers.docker(
            *("run", "--detach", f"--name={flowbridge}", f"--network={network}"),
            *("--cpus=1", "--memory=256m", *containers.HARDENING),
            *(f"--publish=127.0.0.1:{published}:8000", f"--volume={path}:{containers.CONFIG}:ro"),
            image,
        )
        wait_until(lambda: '"event": "start"' in containers.docker("logs", flowbridge), 30)
        yield published
        state = containers.inspect(flowbridge)["State"]
        assert (state["Running"], state["OOMKilled"]) == (True, False)
    finally:
        containers.remove(flowbridge, destination)
        containers.docker("network", "rm", network)


@dataclass(frozen=True)
class Load:
    events: list[Shot]
    beside: list[Shot]


def run(port: int, beside: partial[list[Shot]]) -> Load:
    """The load of PERF-1, with one more request a second beside it."""
    post = partial(send, port, "POST", "/webhook", [JSON], event("task.completed"))
    with ThreadPoolExecutor() as pool:
        events = pool.submit(fire, post, EVENTS_PER_SECOND, SECONDS)
        others = pool.submit(beside, 1, SECONDS)
        return Load(events.result(), others.result())


@pytest.fixture(scope="module")
def load_with_health(port: int) -> Load:
    result = run(port, partial(fire, partial(send, port, "GET", "/health")))
    print(summary("events", result.events), summary("/health", result.beside), sep="\n")
    return result


def test_perf_1_every_event_gets_its_response_in_time(load_with_health: Load) -> None:
    statuses = {shot.status for shot in load_with_health.events}
    assert statuses == {200}
    assert median(load_with_health.events) < 0.1


def test_http_2_perf_1_health_answers_within_100_ms_under_the_load(load_with_health: Load) -> None:
    assert {shot.status for shot in load_with_health.beside} == {200}
    assert longest(load_with_health.beside) < 0.1


def test_perf_2_a_destination_that_does_not_answer_holds_up_no_other(port: int) -> None:
    post = partial(send, port, "POST", "/webhook", [JSON], event("task.failed"))
    result = run(port, partial(fire, post))
    print(summary("events", result.events), summary("unanswered", result.beside), sep="\n")
    assert {shot.status for shot in result.beside} == {504}
    assert {shot.status for shot in result.events} == {200}
    assert median(result.events) < 0.1
