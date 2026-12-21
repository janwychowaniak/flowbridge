"""Fixtures: a stand-in destination, and FlowBridge as a running process."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.support.service import Service, Settings
from tests.support.stand_in import StandIn

type StartService = Callable[..., Service]


@pytest.fixture(scope="session")
def _stand_in() -> Iterator[StandIn]:
    destination = StandIn()
    yield destination
    destination.close()


@pytest.fixture
def stand_in(_stand_in: StandIn) -> StandIn:
    """The stand-in destination, without what the test before left in it."""
    _stand_in.reset()
    return _stand_in


@pytest.fixture(scope="module")
def start_service(tmp_path_factory: pytest.TempPathFactory) -> Iterator[StartService]:
    """Starts FlowBridge processes and stops them at the end of the module."""
    started: list[Service] = []

    def start(content: Settings, folder: Path | None = None, **options: object) -> Service:
        place = folder or tmp_path_factory.mktemp("service")
        service = Service(place, content, **options)  # type: ignore[arg-type]
        started.append(service)
        return service

    yield start
    for service in started:
        if service.process.poll() is None:
            service.process.kill()
            service.process.wait()
