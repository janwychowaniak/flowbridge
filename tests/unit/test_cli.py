"""The command line (RUN-2, RUN-3, RUN-5) and the server's settings (RUN-1, RUN-6)."""

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from flowbridge import cli, server
from flowbridge.config import Config
from flowbridge.worker import Worker
from tests.support.entries import written
from tests.support.service import settings, write


class Serving(Exception):
    """Raised instead of serving."""


@pytest.fixture(autouse=True)
def _do_not_serve(monkeypatch: pytest.MonkeyPatch) -> None:
    def serve(_: Config) -> None:
        raise Serving

    monkeypatch.setattr(server, "serve", serve)


@pytest.fixture
def valid(tmp_path: Path) -> Path:
    return write(tmp_path / "valid.yaml", settings({"a": "http://worker-a.example.net/"}))


def exit_code(*arguments: object) -> int:
    with pytest.raises(SystemExit) as caught:
        cli.main([str(argument) for argument in arguments])
    assert isinstance(caught.value.code, int)
    return caught.value.code


def only_entry(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    (entry,) = written(capsys)
    return entry


def test_run_1_a_valid_configuration_is_served(valid: Path) -> None:
    with pytest.raises(Serving):
        cli.main(["--config", str(valid)])


def test_run_2_log_4_validate_only_reports_a_valid_configuration(
    valid: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["--config", str(valid), "--validate-only"])
    entry = only_entry(capsys)
    assert (entry["level"], entry["event"]) == ("info", "config_valid")


def test_run_2_validate_only_fails_on_an_invalid_configuration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert exit_code("--validate-only", "--config", tmp_path / "missing.yaml") == 1
    assert only_entry(capsys)["event"] == "config_error"


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--validate-only"],
        ["--config"],
        ["--config", "VALID", "extra"],
        ["VALID"],
        ["--config", "VALID", "--log-level", "debug"],
        ["--config", "VALID", "--version"],
        ["--conf", "VALID"],
        ["-h"],
    ],
    ids=" ".join,
)
def test_run_3_wrong_usage_exits_with_2(
    arguments: list[str], valid: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    given = [str(valid) if argument == "VALID" else argument for argument in arguments]
    assert exit_code(*given) == 2
    assert "usage: flowbridge" in capsys.readouterr().err


def test_run_3_help_lists_every_option(capsys: pytest.CaptureFixture[str]) -> None:
    assert exit_code("--help") == 0
    text = capsys.readouterr().out
    assert {word for word in text.split() if word.startswith("--")} == {
        "--help",
        "--config",
        "--validate-only",
    }


def test_run_3_the_module_is_the_same_command() -> None:
    command = [sys.executable, "-m", "flowbridge", "--help"]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    assert result.stdout.startswith("usage: flowbridge ")


def test_run_5_log_4_an_invalid_configuration_is_reported_and_not_served(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    content = settings({}, general={"route_timeout": 11})
    assert exit_code("--config", write(tmp_path / "config.yaml", content)) == 1
    entry = only_entry(capsys)
    assert (entry["level"], entry["event"]) == ("error", "config_error")
    assert entry["category"] == "CONFIG_ERROR"
    assert "general.route_timeout" in entry["message"]
    assert [problem["path"] for problem in entry["problems"]] == [
        "general.route_timeout",
        "routes[0].mappings",
    ]


def test_run_5_a_yaml_error_is_reported_with_its_line_and_column(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("general:\n  route_timeout: [1\nserver:\n")
    assert exit_code("--config", path) == 1
    (problem,) = only_entry(capsys)["problems"]
    assert (problem["line"], problem["column"]) == (3, 7)


def server_settings(**options: dict[str, Any]) -> dict[str, Any]:
    content = settings({"a": "http://worker-a.example.net/"}, **options)
    return server.settings(Config.model_validate(content))


def test_run_1_the_server_has_one_worker_with_threads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    chosen = server_settings(server={"port": 8123, "threads": 3})
    assert chosen["bind"] == "127.0.0.1:8123"
    assert (chosen["workers"], chosen["worker_class"], chosen["threads"]) == (1, Worker, 3)
    assert server_settings(server={"host": "::1", "port": 8123})["bind"] == "[::1]:8123"


@pytest.mark.parametrize(("timeout", "grace"), [(0.5, 5), (2, 7), (2.9, 7), (10, 15)])
def test_run_6_requests_get_the_timeout_and_five_seconds_to_finish(
    timeout: float, grace: int
) -> None:
    assert server_settings(general={"route_timeout": timeout})["graceful_timeout"] == grace
