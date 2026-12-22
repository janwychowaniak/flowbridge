"""Runs FlowBridge as a process of its own, the way it runs in production.

With FLOWBRIDGE_IMAGE that process is a container of the image (`tests/support/containers.py`).
"""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from tests.support import containers
from tests.support.client import JSON, Answer, Fields, send, send_raw

COMMAND = str(Path(sys.executable).with_name("flowbridge"))
# A request that leaves an entry of its own kind in the log: no test sends this version of HTTP.
MARK, MARK_IN_THE_LOG = b"GET / HTTP/9.9\r\n\r\n", '"error_class": "InvalidHTTPVersion"'

type Settings = dict[str, Any]


def settings(
    mappings: Mapping[str, str],
    *,
    general: Settings | None = None,
    server: Settings | None = None,
    filtering: Settings | None = None,
) -> Settings:
    """A configuration that lets every event with a `type` through and routes on it."""
    return {
        "general": {"route_timeout": 2, **(general or {})},
        "server": {"port": free_port(), **(server or {})},
        "filtering": filtering
        or {"default_action": "pass", "conditions": {"logic": "AND", "rules": []}},
        "routes": [{"field": "type", "mappings": dict(mappings)}],
    }


def write(path: Path, content: Settings) -> Path:
    """Writes a configuration as JSON, which YAML 1.2 includes."""
    path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return path


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port: int = probe.getsockname()[1]
        return port


def wait_until(condition: Callable[[], object], seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the condition did not come true"
        time.sleep(0.01)


def command(
    config: Path,
    *options: str,
    container: str = "",
    environment: Mapping[str, str] | None = None,
) -> list[str | Path]:
    """The command line that runs FlowBridge with this configuration file.

    A container shares the host's network, so that everything is on one loopback, as it is without
    containers.
    """
    if not containers.IMAGE:
        return [COMMAND, "--config", config, *options]
    return [
        *("docker", "run", "--rm", "--network=host", *containers.HARDENING),
        f"--name={container or containers.unique('command')}",
        f"--volume={config}:{containers.CONFIG}:ro",
        *(f"--env={name}={value}" for name, value in (environment or {}).items()),
        *(containers.IMAGE, *options),
    ]


class Service:
    """A running FlowBridge."""

    def __init__(
        self, folder: Path, content: Settings, environment: Mapping[str, str] | None = None
    ) -> None:
        self.settings = content
        self.port: int = content["server"]["port"]
        self.config_path = write(folder / "flowbridge.yaml", content)
        self.container = containers.unique("service") if containers.IMAGE else ""
        self._marks = 0
        self._log_path = folder / "stdout.log"
        self._error_path = folder / "stderr.log"
        with self._log_path.open("wb") as log, self._error_path.open("wb") as errors:
            self.process = subprocess.Popen(
                command(self.config_path, container=self.container, environment=environment),
                stdout=log,
                stderr=errors,
                env={**os.environ, **(environment or {})},
            )
        try:
            self._wait_until_ready()
        except BaseException:
            self.kill()
            raise

    def _wait_until_ready(self) -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            try:
                if self.get("/health").status == 200:
                    return
            except OSError:
                time.sleep(0.05)
        raise AssertionError(f"not ready: {self.log_text()} {self.error_text()}")

    def get(self, target: str, fields: Fields = ()) -> Answer:
        return send(self.port, "GET", target, fields)

    def post(self, event: object, fields: Fields = ()) -> Answer:
        """Posts an event; bytes go as they are and anything else as JSON."""
        body = event if isinstance(event, bytes) else json.dumps(event).encode()
        return send(self.port, "POST", "/webhook", [JSON, *fields], body)

    def stats(self) -> dict[str, Any]:
        counters: dict[str, Any] = self.get("/stats").json()
        return counters

    def log_text(self) -> str:
        """What FlowBridge has logged so far.

        A container's output comes through Docker, a little later than the response to a request.
        So a mark follows it, and once the mark is in the log, everything before it is as well.
        """
        if self.container and self.process.poll() is None:
            self._marks += 1
            send_raw(self.port, MARK)
            wait_until(lambda: self._written().count(MARK_IN_THE_LOG) == self._marks)
        lines = self._written().splitlines(keepends=True)
        return "".join(line for line in lines if MARK_IN_THE_LOG not in line)

    def _written(self) -> str:
        return self._log_path.read_text(encoding="utf-8")

    def error_text(self) -> str:
        return self._error_path.read_text(encoding="utf-8")

    def entries(self, event: str | None = None, **expected: object) -> list[dict[str, Any]]:
        """The log entries with this `event` value and these fields."""
        entries = [json.loads(line) for line in self.log_text().splitlines()]
        if event is not None:
            expected["event"] = event
        return [
            entry
            for entry in entries
            if all(name in entry and entry[name] == value for name, value in expected.items())
        ]

    def entry(self, event: str, **expected: object) -> dict[str, Any]:
        entries = self.entries(event, **expected)
        assert len(entries) == 1, (event, expected, entries)
        return entries[0]

    def stop(self, *, within: float = 20) -> int:
        """Stops the service as `docker stop` does and returns its exit code."""
        # The docker command passes the signal on; it and the container's removal take a moment.
        self.process.send_signal(signal.SIGTERM)
        return self.process.wait(within + 2 if self.container else within)

    def kill(self) -> None:
        """Ends the service at once, if it still runs."""
        if self.container:
            containers.remove(self.container)
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()

    def main_pid(self) -> int:
        """The process that gets the signals, by its number on the host."""
        if not self.container:
            return self.process.pid
        pid: int = containers.inspect(self.container)["State"]["Pid"]
        return pid
