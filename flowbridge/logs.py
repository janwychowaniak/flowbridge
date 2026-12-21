"""Structured logging: one JSON object per line on stdout (section 10 of the spec)."""

import json
import logging
import sys
import traceback
from datetime import UTC, datetime
from typing import Literal

type Level = Literal["debug", "info", "warning", "error"]
type Category = Literal["CONFIG_ERROR", "PAYLOAD_ERROR", "NETWORK_ERROR", "INTERNAL_ERROR"]

_LEVELS: dict[Level, int] = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}
_logger = logging.getLogger("flowbridge")


def set_up(level: Level) -> None:
    """Sends FlowBridge's entries of this level and above to stdout."""
    _logger.setLevel(_LEVELS[level])
    _logger.propagate = False
    _logger.handlers = [handler()]
    # Its messages hold full destination URLs (LOG-5); what they report also comes as exceptions.
    library = logging.getLogger("urllib3")
    library.propagate = False
    library.handlers = [logging.NullHandler()]


def handler() -> logging.Handler:
    """A handler that writes to stdout and flushes after every entry (LOG-1)."""
    result = logging.StreamHandler(sys.stdout)
    result.setFormatter(_JsonFormatter())
    return result


def log(level: Level, event: str, message: str, **fields: object) -> None:
    """Writes one entry. `fields` follow the common ones; those that are None are left out."""
    if _logger.isEnabledFor(_LEVELS[level]):
        present = {name: value for name, value in fields.items() if value is not None}
        _logger.log(_LEVELS[level], message, extra={"event": event, "fields": present})


def failure_fields(error: BaseException) -> dict[str, object]:
    """Describes an unexpected error by its class and its place in the code.

    Its text is left out, because it may quote an event or a URL (LOG-5).
    """
    frames = traceback.extract_tb(error.__traceback__)
    return {
        "category": "INTERNAL_ERROR",
        "error_class": type(error).__name__,
        "traceback": [f"{frame.filename}:{frame.lineno} in {frame.name}" for frame in frames],
    }


class _JsonFormatter(logging.Formatter):
    """Formats FlowBridge's entries and the HTTP server's own messages alike (LOG-6)."""

    def format(self, record: logging.LogRecord) -> str:
        level = min(record.levelno, logging.ERROR)  # the spec knows nothing above error
        fields = dict(getattr(record, "fields", {}))
        if record.exc_info and record.exc_info[1]:
            fields |= failure_fields(record.exc_info[1])
        elif level == logging.ERROR:
            fields.setdefault("category", "INTERNAL_ERROR")
        entry = {
            "timestamp": _timestamp(record.created),
            "level": logging.getLevelName(level).lower(),
            "event": getattr(record, "event", "server"),
            "message": record.getMessage(),
            **fields,
        }
        return json.dumps(entry, allow_nan=False)


def _timestamp(seconds: float) -> str:
    moment = datetime.fromtimestamp(seconds, UTC)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
