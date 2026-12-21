"""One FlowBridge process that most acceptance tests share."""

from collections.abc import Iterator

import pytest

from tests.support.service import Service, free_port, settings
from tests.support.stand_in import StandIn

ROUTE_TIMEOUT = 1
MAX_BODY_BYTES = 100_000


@pytest.fixture(scope="session")
def _service(_stand_in: StandIn, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Service]:
    content = settings(
        {
            "task.one": _stand_in.url("/one"),
            "task.two": _stand_in.url("/two/%7Epath;a=b?kept=yes&x"),
            "task.refused": f"http://127.0.0.1:{free_port()}/canary?canary",
            "404": _stand_in.url("/by-number"),
        },
        general={"route_timeout": ROUTE_TIMEOUT},
        server={
            "log_level": "debug",
            "allowed_hosts": ["flowbridge"],
            "max_body_bytes": MAX_BODY_BYTES,
        },
        filtering={
            "conditions": {
                "logic": "AND",
                "rules": [{"field": "type", "operator": "not_equals", "value": "task.scratch"}],
            }
        },
    )
    service = Service(tmp_path_factory.mktemp("shared"), content)
    yield service
    service.process.kill()
    service.process.wait()


@pytest.fixture
def service(_service: Service, stand_in: StandIn) -> Service:
    """The shared FlowBridge, whose destination has forgotten the test before."""
    return _service
