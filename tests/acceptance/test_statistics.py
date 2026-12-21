"""The counters (section 9)."""

import datetime
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from tests.conftest import StartService
from tests.support.client import JSON, send
from tests.support.service import Service, settings
from tests.support.stand_in import StandIn


def test_sta_1_the_counters_start_at_zero_with_the_service(
    stand_in: StandIn, start_service: StartService
) -> None:
    content = settings({"task.one": stand_in.url()})
    before = datetime.datetime.now(datetime.UTC).replace(microsecond=0)
    service = start_service(content)
    stats = service.stats()
    after = datetime.datetime.now(datetime.UTC)
    started_at = datetime.datetime.strptime(stats["started_at"], "%Y-%m-%dT%H:%M:%S%z")
    assert before <= started_at <= after
    assert list(stats.items())[1:] == [
        ("incoming_json", 0),
        ("incoming_rejected", 0),
        ("filter_passed", 0),
        ("filter_dropped", 0),
        ("route_passed", 0),
        ("route_dropped", 0),
        ("forward_failed", 0),
        ("internal_error", 0),
    ]
    service.post({"type": "task.one"})
    assert service.stats()["incoming_json"] == 1
    assert service.stats()["started_at"] == stats["started_at"]
    service.stop()
    restarted = start_service(content, service.config_path.parent)
    assert restarted.stats()["incoming_json"] == 0


ONE = b'{"type": "task.one"}'


@pytest.mark.parametrize(
    ("send_it", "counted"),
    [
        (
            lambda s: s.post({"type": "task.one"}),
            {"incoming_json", "filter_passed", "route_passed"},
        ),
        (
            lambda s: s.post({"type": "task.refused"}),
            {"incoming_json", "filter_passed", "route_passed", "forward_failed"},
        ),
        (
            lambda s: s.post({"type": "task.other"}),
            {"incoming_json", "filter_passed", "route_dropped"},
        ),
        (lambda s: s.post({"type": "task.scratch"}), {"incoming_json", "filter_dropped"}),
        (lambda s: s.post([]), {"incoming_rejected"}),
        (lambda s: s.post(b"{"), {"incoming_rejected"}),
        (lambda s: s.post(b" " * 100_001), {"incoming_rejected"}),
        (lambda s: send(s.port, "POST", "/webhook", [], ONE), {"incoming_rejected"}),
        (lambda s: s.post(ONE, [("Content-Encoding", "gzip")]), {"incoming_rejected"}),
        (lambda s: s.post(ONE, [("Via", "1.1 flowbridge")]), {"incoming_rejected"}),
        (lambda s: s.post(ONE, [("Origin", "null")]), {"incoming_rejected"}),
        (lambda s: s.post(ONE, [("Host", "a.example.net")]), {"incoming_rejected"}),
        (lambda s: s.get("/webhook"), set()),
        (lambda s: s.get("/health", [("Host", "a.example.net")]), set()),
        (lambda s: send(s.port, "POST", "/nothing", [JSON], ONE), set()),
    ],
    ids=[
        "forwarded",
        "failed",
        "unrouted",
        "dropped",
        "not an object",
        "not json",
        "too large",
        "no type",
        "coded",
        "loop",
        "origin",
        "host",
        "GET webhook",
        "another path with a bad host",
        "another path",
    ],
)
def test_sta_2_what_each_request_counts_as(
    service: Service, send_it: Callable[[Service], Any], counted: set[str]
) -> None:
    before = service.stats()
    send_it(service)
    after = service.stats()
    changes = {name: after[name] - before[name] for name in after if name != "started_at"}
    assert {name for name, change in changes.items() if change} == counted
    assert all(change in {0, 1} for change in changes.values())


def test_sta_2_the_counters_add_up_at_every_moment(service: Service, stand_in: StandIn) -> None:
    kinds = ["task.one", "task.refused", "task.other", "task.scratch"]
    before = service.stats()
    snapshots = []
    with ThreadPoolExecutor(6) as pool:
        posts = [pool.submit(service.post, {"type": kinds[n % 4]}) for n in range(80)]
        while not all(post.done() for post in posts):
            snapshots.append(service.stats())
    snapshots.append(service.stats())
    assert len(snapshots) > 3
    for stats in snapshots:
        assert stats["incoming_json"] == stats["filter_passed"] + stats["filter_dropped"]
        assert stats["filter_passed"] == stats["route_passed"] + stats["route_dropped"]
        assert stats["forward_failed"] <= stats["route_passed"]
    assert snapshots[-1]["incoming_json"] - before["incoming_json"] == 80
    assert snapshots[-1]["forward_failed"] - before["forward_failed"] == 20
