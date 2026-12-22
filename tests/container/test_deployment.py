"""The Compose example, running (section 12)."""

import json
import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from flowbridge import config
from tests.support import containers
from tests.support.client import JSON, send
from tests.support.service import free_port, write

EXAMPLES = Path(__file__).parents[2] / "examples"

# A caller in a container of its own: it posts an event and prints the answer.
CALLER = """
import http.client, sys
connection = http.client.HTTPConnection("flowbridge", 8000, timeout=10)
connection.request("POST", "/webhook", sys.argv[1], {"Content-Type": "application/json"})
print(connection.getresponse().read().decode())
"""

# Runs a health check beside a server that gives /health this status, and exits as the check does.
SERVER_AND_CHECK = """
import http.server, subprocess, sys, threading
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(int(sys.argv[1]) if self.path == "/health" else 404)
        self.end_headers()
server = http.server.HTTPServer(("127.0.0.1", 8000), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
sys.exit(subprocess.run(sys.argv[2:]).returncode)
"""


class Example:
    """The Compose example with the image under test, as a project with a name of its own."""

    def __init__(self, folder: Path, image: str, *files: str) -> None:
        self.image = image
        self.project = containers.unique("example")
        self.port = free_port()
        services = {name: {"image": image} for name in ("flowbridge", "worker")}
        override = write(folder / "image.yaml", {"services": services})
        self._files = [
            f"--file={path}" for path in (*(EXAMPLES / name for name in files), override)
        ]

    def compose(self, *arguments: str) -> str:
        return containers.docker(
            *("compose", f"--project-name={self.project}", *self._files, *arguments),
            environment={"FLOWBRIDGE_PORT": str(self.port)},
        )

    def start(self) -> None:
        try:
            self.compose("up", "--detach", "--wait", "--wait-timeout=30")
        except AssertionError:
            print(self.compose("logs"))
            raise

    def container(self, service: str) -> str:
        return f"{self.project}-{service}-1"

    @property
    def flowbridge(self) -> dict[str, Any]:
        found: dict[str, Any] = containers.inspect(self.container("flowbridge"))
        return found

    def post_from_a_container(self, event: object) -> Any:
        """Posts an event from the callers' network and returns the answer."""
        network = f"--network={self.project}_callers"
        arguments = (self.image, "-c", CALLER, json.dumps(event))
        return json.loads(
            containers.docker("run", "--rm", network, "--entrypoint=python", *arguments)
        )


def running(example: Example) -> Iterator[Example]:
    try:
        example.start()
        yield example
    finally:
        example.compose("down", "--volumes")


@pytest.fixture(scope="module")
def example(image: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Example]:
    """For callers that run as containers."""
    yield from running(Example(tmp_path_factory.mktemp("example"), image, "compose.yaml"))


@pytest.fixture(scope="module")
def host_example(image: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Example]:
    """For callers on the host as well."""
    files = ("compose.yaml", "compose.host.yaml")
    yield from running(Example(tmp_path_factory.mktemp("example"), image, *files))


def test_dep_1_it_joins_the_networks_of_its_callers_and_destinations_only(example: Example) -> None:
    networks = example.flowbridge["NetworkSettings"]["Networks"]
    assert set(networks) == {f"{example.project}_callers", f"{example.project}_destinations"}


def test_dep_1_it_publishes_no_port(example: Example) -> None:
    assert not example.flowbridge["HostConfig"]["PortBindings"]
    assert not example.flowbridge["HostConfig"]["PublishAllPorts"]
    assert not any(example.flowbridge["NetworkSettings"]["Ports"].values())


def test_dep_1_a_container_on_its_network_reaches_it(example: Example) -> None:
    event = {"type": "task.completed", "task": {"id": 7}}
    received = example.post_from_a_container(event)
    assert received["path"] == "/hooks/completed"
    assert received["fields"]["Via"] == "1.1 flowbridge"
    assert json.loads(received["body"]) == event
    assert example.post_from_a_container({"type": "task.started"})["result"] == "dropped"


def test_dep_2_the_port_is_published_on_the_loopback_only(host_example: Example) -> None:
    port = host_example.port
    bindings = host_example.flowbridge["HostConfig"]["PortBindings"]
    assert bindings == {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(port)}]}
    answer = send(port, "POST", "/webhook", [JSON], b'{"type": "task.failed"}')
    assert (answer.status, answer.json()["path"]) == (200, "/hooks/failed")
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.2", port), timeout=5)


def test_dep_3_it_listens_on_every_address_of_its_own_network_namespace(
    host_example: Example,
) -> None:
    shown = send(host_example.port, "GET", "/config").json()
    assert shown["server"]["host"] == "0.0.0.0"
    assert host_example.flowbridge["HostConfig"]["NetworkMode"] != "host"
    # Outside a container, where nothing sets it:
    assert config.Server().host == "127.0.0.1"


def test_dep_4_the_log_rotates(example: Example) -> None:
    log = example.flowbridge["HostConfig"]["LogConfig"]
    limits = set(log["Config"])
    assert log["Type"] == "local" or (
        log["Type"] == "json-file" and limits >= {"max-size", "max-file"}
    )
    assert '"event": "start"' in containers.docker("logs", example.container("flowbridge"))


def test_dep_5_the_requests_in_progress_have_time_to_finish(example: Example) -> None:
    route_timeout = config.load(EXAMPLES / "config.yaml").general.route_timeout
    assert example.flowbridge["Config"]["StopTimeout"] >= route_timeout + 10


def test_dep_6_it_runs_without_privileges(example: Example) -> None:
    container = example.flowbridge
    assert container["HostConfig"]["ReadonlyRootfs"] is True
    # The kernel's own view of the process.
    status = Path(f"/proc/{container['State']['Pid']}/status").read_text()
    values = dict(line.split(":", 1) for line in status.splitlines())
    capabilities = {name: int(value, 16) for name, value in values.items() if name[:3] == "Cap"}
    assert len(capabilities) == 5
    assert not any(capabilities.values())
    assert values["NoNewPrivs"].strip() == "1"


def health_check(example: Example) -> list[str]:
    test: list[str] = example.flowbridge["Config"]["Healthcheck"]["Test"]
    assert test[0] == "CMD"
    return test[1:]


def test_dep_6_the_health_check_uses_python(example: Example) -> None:
    assert health_check(example)[0] == "python"
    assert example.flowbridge["State"]["Health"]["Status"] == "healthy"


@pytest.mark.parametrize(("status", "exit_code"), [("200", 0), ("404", 1), ("503", 1)])
def test_dep_6_the_health_check_goes_by_the_status_of_health(
    example: Example, status: str, exit_code: int
) -> None:
    result = subprocess.run(
        [
            *("docker", "run", "--rm", "--network=none", "--entrypoint=python", example.image),
            *("-c", SERVER_AND_CHECK, status, *health_check(example)),
        ],
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == exit_code


def test_dep_6_the_health_check_fails_when_nothing_listens(example: Example) -> None:
    elsewhere = ["docker", "exec", example.container("worker"), *health_check(example)]
    result = subprocess.run(elsewhere, capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 1
    assert "ConnectionRefusedError" in result.stderr
