"""Running the command (section 1)."""

import json
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.conftest import StartService
from tests.support import stand_in as answers
from tests.support.service import COMMAND, Service, settings, write
from tests.support.stand_in import DEFAULT_ANSWER, StandIn

EVENT = {"type": "task.one"}


def wait_until(condition: Callable[[], object], seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the condition did not come true"
        time.sleep(0.01)


def children(service: Service) -> list[str]:
    pid = service.process.pid
    return Path(f"/proc/{pid}/task/{pid}/children").read_text().split()


def test_run_1_one_process_handles_as_many_requests_at_once_as_it_has_threads(
    stand_in: StandIn, start_service: StartService
) -> None:
    service = start_service(
        settings({"task.one": stand_in.url()}, general={"route_timeout": 9}, server={"threads": 3})
    )
    gate = threading.Event()

    def wait_at_the_gate(connection: socket.socket) -> None:
        gate.wait(8)
        connection.sendall(DEFAULT_ANSWER)

    stand_in.answers["/"] = wait_at_the_gate
    with ThreadPoolExecutor(5) as pool:
        posts = [pool.submit(service.post, EVENT) for _ in range(5)]
        wait_until(lambda: len(stand_in.requests) == 3)
        time.sleep(0.3)
        assert len(stand_in.requests) == 3
        gate.set()
        assert [post.result().status for post in posts] == [200] * 5
    assert service.stats()["route_passed"] == 5
    assert len(children(service)) == 1


def test_run_1_it_listens_on_the_configured_address_only(service: Service) -> None:
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.2", service.port), timeout=5)


def test_run_4_a_change_takes_effect_after_a_restart(
    stand_in: StandIn, start_service: StartService
) -> None:
    content = settings({"task.one": stand_in.url()})
    service = start_service(content)
    shown = service.get("/config").json()
    content["general"]["route_timeout"] = 3
    write(service.config_path, content)
    assert service.get("/config").json() == shown
    assert service.stop() == 0
    restarted = start_service(content, service.config_path.parent)
    assert restarted.get("/config").json()["general"] == {"route_timeout": 3}


@pytest.mark.parametrize("option", [[], ["--validate-only"]], ids=["serve", "validate"])
def test_run_5_an_invalid_configuration_ends_the_command(tmp_path: Path, option: list[str]) -> None:
    path = write(tmp_path / "config.yaml", settings({"a": "not a URL"}))
    result = subprocess.run(
        [COMMAND, "--config", path, *option], capture_output=True, timeout=30, check=False
    )
    assert result.returncode == 1
    (line,) = result.stdout.splitlines()
    entry = json.loads(line)
    assert (entry["event"], entry["category"]) == ("config_error", "CONFIG_ERROR")
    assert entry["problems"][0]["path"] == "routes[0].mappings.a"
    assert result.stderr == b""


def test_run_2_validate_only_ends_the_command_with_0(tmp_path: Path) -> None:
    path = write(tmp_path / "config.yaml", settings({"a": "http://worker-a.example.net/"}))
    subprocess.run([COMMAND, "--config", path, "--validate-only"], timeout=30, check=True)


def test_run_6_sigterm_lets_the_requests_in_progress_finish(
    stand_in: StandIn, start_service: StartService
) -> None:
    service = start_service(settings({"task.one": stand_in.url(), "task.two": stand_in.url("/2")}))
    stand_in.answers["/"] = answers.after(1)
    with ThreadPoolExecutor() as pool:
        post = pool.submit(service.post, EVENT)
        wait_until(lambda: stand_in.requests)
        exit_code = pool.submit(service.stop, within=2 + 5)
        time.sleep(0.4)
        # A connection that comes now is not accepted, so its event is not forwarded.
        with pytest.raises(OSError, match="refused|reset|closed"):
            service.post({"type": "task.two"})
        assert post.result().status == 200
        assert exit_code.result() == 0
    assert [request.target for request in stand_in.requests] == ["/"]
    assert service.error_text() == ""


def test_run_6_a_destination_that_hangs_does_not_hold_up_the_end(
    stand_in: StandIn, start_service: StartService
) -> None:
    service = start_service(settings({"task.one": stand_in.url()}, general={"route_timeout": 1}))
    stand_in.answers["/"] = answers.never
    with ThreadPoolExecutor() as pool:
        post = pool.submit(service.post, EVENT)
        wait_until(lambda: stand_in.requests)
        assert service.stop(within=1 + 5) == 0
        assert post.result().status == 504


def test_run_6_a_caller_that_stalls_does_not_hold_up_the_end(
    stand_in: StandIn, start_service: StartService
) -> None:
    service = start_service(settings({"task.one": stand_in.url()}, general={"route_timeout": 0.5}))
    head = f"POST /webhook HTTP/1.1\r\nHost: localhost:{service.port}\r\n"
    body = "Content-Type: application/json\r\nContent-Length: 100\r\n\r\n{"
    address = ("127.0.0.1", service.port)
    with (
        socket.create_connection(address),  # it says nothing at all
        socket.create_connection(address) as in_the_head,
        socket.create_connection(address) as in_the_body,
    ):
        in_the_head.sendall(head.encode())
        in_the_body.sendall((head + body).encode())
        time.sleep(0.2)
        assert service.stop(within=0.5 + 5) == 0
        assert in_the_body.recv(65536).startswith(b"HTTP/1.1 400 ")
    assert "SIGKILL" not in service.log_text()
    (stalled,) = service.entries("server", level="warning")
    assert (stalled["category"], stalled["error_class"]) == ("PAYLOAD_ERROR", "TimeoutError")


def test_run_3_the_environment_changes_nothing(
    stand_in: StandIn, start_service: StartService
) -> None:
    environment = {
        "GUNICORN_CMD_ARGS": "--workers=3 --bind=127.0.0.1:1",
        "WEB_CONCURRENCY": "3",
        "PORT": "1",
        "SCRIPT_NAME": "/prefix",
        "FLASK_DEBUG": "1",
    }
    service = start_service(settings({"task.one": stand_in.url()}), environment=environment)
    assert service.post(EVENT).status == 200
    assert len(children(service)) == 1
