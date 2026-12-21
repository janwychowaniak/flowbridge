"""Runs FlowBridge as a process of its own, the way it runs in production."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tests.support.client import JSON, Answer, Fields, send

COMMAND = str(Path(sys.executable).with_name("flowbridge"))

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


class Service:
    """A running FlowBridge."""

    def __init__(
        self, folder: Path, content: Settings, environment: Mapping[str, str] | None = None
    ) -> None:
        self.settings = content
        self.port: int = content["server"]["port"]
        self.config_path = write(folder / "flowbridge.yaml", content)
        self._log_path = folder / "stdout.log"
        self._error_path = folder / "stderr.log"
        with self._log_path.open("wb") as log, self._error_path.open("wb") as errors:
            self.process = subprocess.Popen(
                [COMMAND, "--config", self.config_path],
                stdout=log,
                stderr=errors,
                env={**os.environ, **(environment or {})},
            )
        try:
            self._wait_until_ready()
        except BaseException:
            self.process.kill()
            self.process.wait()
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
        self.process.send_signal(signal.SIGTERM)
        return self.process.wait(within)
