"""The log's format (LOG-1 to LOG-3, LOG-6)."""

import json
import logging
import re
import subprocess
import sys

import pytest
from gunicorn.config import Config as ServerConfig
from gunicorn.http.errors import InvalidHeader

from flowbridge import logs, server
from tests.support.entries import written


def test_log_2_an_entry_has_the_common_fields_first(capsys: pytest.CaptureFixture[str]) -> None:
    logs.set_up("info")
    logs.log("info", "request", "line\nbreak, 100 %s, ż", status=200, key="ż", absent=None)
    (entry,) = written(capsys)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", entry.pop("timestamp"))
    assert list(entry.items()) == [
        ("level", "info"),
        ("event", "request"),
        ("message", "line\nbreak, 100 %s, ż"),
        ("status", 200),
        ("key", "ż"),
    ]


@pytest.mark.parametrize("lowest", ["debug", "info", "warning", "error"])
def test_log_3_entries_below_the_level_are_not_written(
    capsys: pytest.CaptureFixture[str], lowest: logs.Level
) -> None:
    levels: list[logs.Level] = ["debug", "info", "warning", "error"]
    logs.set_up(lowest)
    for level in levels:
        logs.log(level, "event", "message")
    expected = levels[levels.index(lowest) :]
    assert [entry["level"] for entry in written(capsys)] == expected


def test_log_1_entries_are_flushed_at_once() -> None:
    """The process dies without cleaning up, and its entry has already left it."""
    code = "from flowbridge import logs; import os; logs.set_up('info');"
    code += "logs.log('info', 'start', 'here'); os._exit(0)"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, check=True)
    assert json.loads(result.stdout)["message"] == "here"


def server_log(level: logs.Level) -> server._ServerLog:
    settings = ServerConfig()
    settings.set("loglevel", level)
    return server._ServerLog(settings)


def test_log_6_the_servers_messages_have_the_same_format(
    capsys: pytest.CaptureFixture[str],
) -> None:
    log = server_log("info")
    log.info("Listening at: %s", "http://127.0.0.1:8000")
    log.critical("WORKER TIMEOUT (pid:%s)", 7)
    listening, timeout = written(capsys)
    assert (listening["level"], listening["event"]) == ("info", "server")
    assert listening["message"] == "Listening at: http://127.0.0.1:8000"
    assert (timeout["level"], timeout["category"]) == ("error", "INTERNAL_ERROR")


def test_log_5_the_server_does_not_quote_a_request_it_refuses(
    capsys: pytest.CaptureFixture[str],
) -> None:
    log = server_log("debug")
    try:
        raise InvalidHeader("Authorization canary")
    except InvalidHeader as error:
        log.debug("Ignored premature client disconnection. %s", error)
        log.warning(f"Invalid request from ip=127.0.0.1: {error}")
        log.exception("Error handling request")
    refused, failed = written(capsys)
    assert (refused["category"], refused["error_class"]) == ("PAYLOAD_ERROR", "InvalidHeader")
    assert failed["error_class"] == "InvalidHeader"
    assert "canary" not in json.dumps([refused, failed])


def test_log_5_the_http_client_does_not_log_urls(capsys: pytest.CaptureFixture[str]) -> None:
    logs.set_up("debug")
    logging.getLogger("urllib3.connectionpool").warning("Failed to parse headers (url=canary)")
    assert written(capsys) == []
