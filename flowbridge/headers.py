"""What happens to header fields on their way through (FWD-2, FWD-3, ACC-4, RSP-1)."""

import re
from collections.abc import Iterable

type Fields = list[tuple[str, str]]

HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
VIA = "1.1 flowbridge"

_TOKEN = re.compile(r"[\w!#$%&'*+.^`|~-]+", re.ASCII)
# Visible characters, spaces, tabs and the bytes above ASCII (RFC 9110, section 5.5).
_NOT_IN_A_VALUE = re.compile(r"[^\t\x20-\x7e\x80-\xff]")
_USABLE_REQUEST_ID = re.compile(r"[\x21-\x7e]{1,128}")


def caller_request_id(value: str | None) -> str | None:
    """The caller's X-Request-ID, unless it is absent or unusable (FWD-3)."""
    return value if value and _USABLE_REQUEST_ID.fullmatch(value) else None


def has_passed_flowbridge(via: str) -> bool:
    """Tells whether a Via field holds FlowBridge's own entry, comments aside (ACC-4)."""
    entries = (entry.lower().split() for entry in via.split(","))
    return any(entry[:2] == VIA.split() for entry in entries)


def for_the_destination(fields: Iterable[tuple[str, str]], request_id: str) -> dict[str, str]:
    """The caller's fields as the destination gets them, without Host and Content-Length.

    Those two describe the new request, so the HTTP client writes them. `request_id` is the value
    for X-Request-ID. The names are unique, because WSGI combines repeated fields.
    """
    kept = _end_to_end(fields)
    changed = {"expect", "host", "content-length", "via", "x-request-id"}
    result = {name: value for name, value in kept if name.lower() not in changed}
    passed_through = [value for name, value in kept if name.lower() == "via" and value]
    result["Via"] = ", ".join([*passed_through, VIA])
    result["X-Request-ID"] = request_id
    return result


def for_the_caller(fields: Iterable[tuple[str, str]], request_id: str) -> Fields:
    """The destination's fields as the caller gets them, repeated ones included (RSP-1).

    Date and Server are left out, because FlowBridge's server writes its own.
    """
    kept = [
        (name, clean_value(value))
        for name, value in _end_to_end(fields)
        if name.lower() not in {"date", "server"} and _TOKEN.fullmatch(name)
    ]
    if not any(name.lower() == "x-request-id" for name, _ in kept):
        kept.append(("X-Request-ID", request_id))
    return kept


def clean_value(value: str) -> str:
    """Puts a space for every character that a field value cannot hold.

    Python's HTTP client lets such characters through, and its server side refuses to send them.
    """
    return _NOT_IN_A_VALUE.sub(" ", value)


def _end_to_end(fields: Iterable[tuple[str, str]]) -> Fields:
    """Drops the hop-by-hop fields and those that Connection names."""
    everything = list(fields)
    named = {
        option.strip().lower()
        for name, value in everything
        if name.lower() == "connection"
        for option in value.split(",")
    }
    return [(name, value) for name, value in everything if name.lower() not in HOP_BY_HOP | named]
