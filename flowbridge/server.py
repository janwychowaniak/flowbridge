"""Runs the application in gunicorn: one worker process with threads (RUN-1)."""

import logging
import math
import os
import sys
from typing import Any

from gunicorn import glogging
from gunicorn.app.base import BaseApplication

from flowbridge import __version__, logs
from flowbridge.app import create_app
from flowbridge.config import Config
from flowbridge.worker import Worker

# Longer than HTTP clients usually keep an idle connection, so that they close it, not FlowBridge
# just as the next request arrives.
KEEP_ALIVE_SECONDS = 75
IDLE_CONNECTIONS = 1000


def serve(config: Config) -> None:
    """Serves until a signal stops it, and then exits the process."""
    # gunicorn would take a path prefix from it, and settings come from the file only (RUN-3).
    os.environ.pop("SCRIPT_NAME", None)
    _Server(config).run()


class _Server(BaseApplication):
    def __init__(self, config: Config) -> None:
        self._config = config
        super().__init__()

    def load_config(self) -> None:
        for name, value in settings(self._config).items():
            self.cfg.set(name, value)

    def load(self) -> Any:
        return create_app(self._config)


def settings(config: Config) -> dict[str, Any]:
    """gunicorn's settings; the ones that it would otherwise take from the environment included."""
    server = config.server
    host = f"[{server.host}]" if ":" in server.host else server.host
    return {
        "bind": f"{host}:{server.port}",
        "workers": 1,
        "worker_class": Worker,
        "threads": server.threads,
        "worker_connections": server.threads + IDLE_CONNECTIONS,
        "keepalive": KEEP_ALIVE_SECONDS,
        # A request takes at most route_timeout, so rounding this down cuts none off (RUN-6).
        "graceful_timeout": math.floor(config.general.route_timeout) + 5,
        # A container's root file system is read-only, and /dev/shm is in memory anyway.
        "worker_tmp_dir": "/dev/shm" if os.access("/dev/shm", os.W_OK) else None,
        "control_socket_disable": True,
        # No proxy is trusted to set the scheme, the path or the caller's address.
        "forwarded_allow_ips": "",
        "secure_scheme_headers": {},
        "forwarder_headers": "",
        "logger_class": _ServerLog,
        "loglevel": server.log_level,
        "when_ready": lambda _: _log_start(config),
    }


def _log_start(config: Config) -> None:
    rules = config.filtering.conditions.rules
    logs.log(
        "info",
        "start",
        "FlowBridge is listening",
        version=__version__,
        rules=len(rules),
        routes=len(config.routes),
        threads=config.server.threads,
        port=config.server.port,
    )
    if not rules and config.filtering.default_action == "drop":
        logs.log(
            "warning",
            "all_dropped",
            "every event will be dropped: there are no rules and default_action is drop",
        )


class _ServerLog(glogging.Logger):
    """Writes gunicorn's messages as FlowBridge's entries (LOG-6).

    gunicorn quotes a request that it cannot read: in a warning, and in debug messages, which also
    repeat its whole configuration. So the debug messages are left out, and the warnings name the
    error's class instead (LOG-5).
    """

    def setup(self, cfg: Any) -> None:
        super().setup(cfg)
        self.error_log.handlers = [logs.handler()]
        self.error_log.setLevel(max(self.error_log.level, logging.INFO))

    def warning(self, msg: object, *args: object, **kwargs: Any) -> None:
        if sys.exception():
            self._log_the_caller("a request that is not valid HTTP was refused")
        else:
            super().warning(msg, *args, **kwargs)

    def exception(self, msg: object, *args: object, **kwargs: Any) -> None:
        if isinstance(sys.exception(), TimeoutError):
            self._log_the_caller("a caller stalled in the middle of a request")
        else:
            super().exception(msg, *args, **kwargs)

    def _log_the_caller(self, message: str) -> None:
        fields = {"category": "PAYLOAD_ERROR", "error_class": type(sys.exception()).__name__}
        super().warning(message, extra={"fields": fields})
