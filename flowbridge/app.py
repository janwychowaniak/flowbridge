"""The HTTP application: its endpoints and the way of an event through them (sections 3 to 10)."""

import math
import re
import time
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from flask import Flask, Response, g, jsonify, request
from flask.json.provider import DefaultJSONProvider
from werkzeug.datastructures import Headers
from werkzeug.exceptions import HTTPException, MethodNotAllowed

from flowbridge import __version__, events, filtering, headers, logs, routing
from flowbridge.config import Config
from flowbridge.events import FieldNote, Json
from flowbridge.forwarding import DestinationTimeout, ForwardFailed, Reply, forward
from flowbridge.stats import CounterName, Stats

type ErrorCode = Literal[
    "invalid_request",
    "forbidden_origin",
    "not_found",
    "method_not_allowed",
    "payload_too_large",
    "unsupported_media_type",
    "misdirected_request",
    "internal_error",
    "destination_unreachable",
    "destination_timeout",
    "loop_detected",
]
STATUS_OF_ERROR: Mapping[ErrorCode, int] = {
    "invalid_request": 400,
    "forbidden_origin": 403,
    "not_found": 404,
    "method_not_allowed": 405,
    "payload_too_large": 413,
    "unsupported_media_type": 415,
    "misdirected_request": 421,
    "internal_error": 500,
    "destination_unreachable": 502,
    "destination_timeout": 504,
    "loop_detected": 508,
}
type Outcome = Literal["forwarded", "dropped", "unrouted", "rejected", "failed", "error"]


class Refusal(Exception):
    """A request that FlowBridge answers with an error before it looks into any event."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(slots=True)
class Visit:
    """One request, from its arrival to its log entry."""

    is_event: bool  # a POST /webhook request, which is counted and logged
    caller_request_id: str | None
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    arrived: float = field(default_factory=time.perf_counter)
    outcome: Outcome = "rejected"
    details: dict[str, object] = field(default_factory=dict)

    @property
    def forwarded_request_id(self) -> str:
        """The X-Request-ID that the destination gets (FWD-3)."""
        if self.caller_request_id is None:
            return self.request_id
        return f"{self.caller_request_id}.{self.request_id}"

    def log(self, level: logs.Level, event: str, message: str, **fields: object) -> None:
        logs.log(
            level,
            event,
            message,
            request_id=self.request_id,
            caller_request_id=self.caller_request_id,
            **fields,
        )

    def end_badly(self, outcome: Outcome, category: logs.Category, error_class: str) -> None:
        self.outcome = outcome
        self.details |= {"category": category, "error_class": error_class}


class _ReadableJson(DefaultJSONProvider):
    """Keeps the order of keys and the letters of the configuration as they were written."""

    ensure_ascii = False
    sort_keys = False


class _App(Flask):
    json_provider_class = _ReadableJson

    def wsgi_app(self, environ: dict[str, Any], start_response: Any) -> Iterable[bytes]:
        # Werkzeug answers a WebSocket handshake with an error of its own. FlowBridge ignores the
        # request to upgrade, as RFC 9110 allows (section 7.8), and takes the request as it is.
        environ.pop("HTTP_UPGRADE", None)
        return super().wsgi_app(environ, start_response)


class _Relayed(Response):
    """A destination's response; Werkzeug neither adds nor corrects any field in it (RSP-1)."""

    default_mimetype = None
    automatically_set_content_length = False

    def get_wsgi_headers(self, environ: dict[str, Any]) -> Headers:
        return self.headers


def create_app(config: Config) -> Flask:
    """Builds the application. Its counters start with it (STA-1)."""
    app = _App("flowbridge", static_folder=None)
    app.config["PROVIDE_AUTOMATIC_OPTIONS"] = False
    stats = Stats()
    hosts = {"localhost", "127.0.0.1", "[::1]", *config.server.allowed_hosts}

    @app.before_request
    def receive() -> None:
        path = request.environ["PATH_INFO"]
        g.visit = Visit(
            is_event=(request.method, path) == ("POST", "/webhook"),
            caller_request_id=headers.caller_request_id(request.headers.get("X-Request-ID")),
        )
        _check_the_caller(request.environ, hosts)
        # Flask would take //webhook for /webhook.
        if path not in paths:
            raise Refusal("not_found", "there is nothing at this path")

    @app.get("/health")
    def health() -> Response:
        return jsonify({"status": "ok", "version": __version__})

    @app.get("/config")
    def show_config() -> Response:
        return jsonify(config.model_dump(mode="json"))

    @app.get("/stats")
    def show_stats() -> Response:
        return jsonify(stats.snapshot())

    @app.post("/webhook")
    def webhook() -> Response:
        visit = _visit()
        _check_the_fields(request.environ)
        body = _read_body(request.environ, config.server.max_body_bytes)
        try:
            event = events.parse(body)
        except events.InvalidEvent as error:
            raise Refusal("invalid_request", str(error)) from None

        counters: list[CounterName] = ["incoming_json"]
        destination = None
        try:
            passes, notes = filtering.passes(config.filtering, event)
            counters.append("filter_passed" if passes else "filter_dropped")
            if passes:
                destination, more_notes = routing.find_destination(config.routes, event)
                counters.append("route_passed" if destination else "route_dropped")
                notes += more_notes
        finally:
            stats.count(*counters)
        for note in notes:
            _log_note(visit, note)

        if not passes:
            visit.outcome = "dropped"
            return jsonify({"result": "dropped", "request_id": visit.request_id})
        if destination is None:
            visit.outcome = "unrouted"
            visit.log("warning", "unrouted", "no route has a destination for the event")
            return jsonify({"result": "unrouted", "request_id": visit.request_id})
        visit.details |= {
            "route": destination.route,
            "key": destination.key,
            "destination_host": destination.host,
        }
        fields = headers.for_the_destination(request.headers.items(), visit.forwarded_request_id)
        reply = forward(destination.url, fields, body, config.general.route_timeout)
        visit.outcome = "forwarded"
        return _relay(reply, visit.request_id)

    @app.errorhandler(Refusal)
    def refuse(error: Refusal) -> Response:
        visit = _visit()
        if visit.is_event:
            visit.end_badly("rejected", "PAYLOAD_ERROR", error.code)
            visit.log("warning", "rejected", error.message, **visit.details)
            stats.count("incoming_rejected")
        return _own_error(error.code, error.message)

    @app.errorhandler(ForwardFailed)
    def fail(error: ForwardFailed) -> Response:
        visit = _visit()
        visit.end_badly("failed", "NETWORK_ERROR", error.error_class)
        visit.log("debug", "network_error", error.cause, **visit.details)
        stats.count("forward_failed")
        timed_out = isinstance(error, DestinationTimeout)
        code: ErrorCode = "destination_timeout" if timed_out else "destination_unreachable"
        return _own_error(code, error.cause)

    @app.errorhandler(MethodNotAllowed)
    def refuse_the_method(error: MethodNotAllowed) -> Response:
        response = _own_error("method_not_allowed", "the path does not take this method")
        response.allow.update(error.valid_methods or ())
        return response

    @app.errorhandler(HTTPException)
    @app.errorhandler(Exception)
    def break_down(error: Exception) -> Response:
        visit = _visit()
        cause = getattr(error, "original_exception", None) or error
        visit.end_badly("error", "INTERNAL_ERROR", type(cause).__name__)
        visit.log("error", "internal_error", "unexpected error", **logs.failure_fields(cause))
        stats.count("internal_error")
        return _own_error("internal_error", "FlowBridge failed; its log says where")

    @app.after_request
    def close(response: Response) -> Response:
        visit = _visit()
        response.headers.setdefault("X-Request-ID", visit.request_id)
        if visit.is_event:
            visit.log(
                "info",
                "request",
                f"POST /webhook: {visit.outcome}",
                outcome=visit.outcome,
                status=response.status_code,
                duration_ms=round(1000 * (time.perf_counter() - visit.arrived), 1),
                **visit.details,
            )
        return response

    paths = {rule.rule for rule in app.url_map.iter_rules()}
    return app


def _visit() -> Visit:
    return cast(Visit, g.visit)


def _own_error(code: ErrorCode, message: str) -> Response:
    """An error in the shape of HTTP-7."""
    response = jsonify({"error": code, "message": message, "request_id": _visit().request_id})
    response.status_code = STATUS_OF_ERROR[code]
    return response


def _relay(reply: Reply, request_id: str) -> Response:
    """The destination's response as the caller gets it (RSP-1)."""
    status = f"{reply.status} {headers.clean_value(reply.reason)}"
    fields = Headers(headers.for_the_caller(reply.fields, request_id))
    if reply.status not in {204, 304}:  # these have no body, so their fields stay as they are
        fields["Content-Length"] = str(len(reply.body))
    return _Relayed(reply.body, status, fields)


def _check_the_caller(environ: Mapping[str, Any], hosts: set[str]) -> None:
    """Keeps web pages in a browser on the same machine out (HTTP-8)."""
    host = re.sub(r":[0-9]*$", "", environ.get("HTTP_HOST", "")).lower()
    if host not in hosts:
        raise Refusal("misdirected_request", "the Host header names another host")
    if "HTTP_ORIGIN" in environ:
        raise Refusal("forbidden_origin", "requests from web pages are not accepted")


_JSON_MEDIA_TYPE = re.compile(
    r"application/(?:json|[\w!#$%&'*+.^`|~-]+\+json)", re.ASCII | re.IGNORECASE
)


def _check_the_fields(environ: Mapping[str, Any]) -> None:
    """Checks what the header fields say about the event (ACC-1, ACC-2, ACC-4)."""
    if headers.has_passed_flowbridge(environ.get("HTTP_VIA", "")):
        raise Refusal("loop_detected", "the request has already passed through FlowBridge")
    media_type = environ.get("CONTENT_TYPE", "").partition(";")[0].strip()
    if not _JSON_MEDIA_TYPE.fullmatch(media_type):
        raise Refusal("unsupported_media_type", "Content-Type must be a JSON media type")
    codings = environ.get("HTTP_CONTENT_ENCODING", "").lower().split(",")
    if any(coding.strip() not in {"", "identity"} for coding in codings):
        raise Refusal("unsupported_media_type", "Content-Encoding is not supported")


def _read_body(environ: Mapping[str, Any], limit: int) -> bytes:
    """Reads the whole body, but not more than it takes to see that it is too large (ACC-3)."""
    too_large = Refusal("payload_too_large", f"the body is larger than {limit} bytes")
    length = int(environ.get("CONTENT_LENGTH") or 0)
    if length > limit:
        raise too_large
    try:
        body: bytes = environ["wsgi.input"].read(limit + 1)
    except Exception:  # noqa: BLE001 - whatever the server raises, the body is not whole
        raise Refusal("invalid_request", "the body broke off") from None
    if len(body) > limit:
        raise too_large
    if len(body) < length:
        raise Refusal("invalid_request", "the body broke off")
    return body


def _log_note(visit: Visit, note: FieldNote) -> None:
    if note.problem == "missing":
        visit.log("debug", "field", "the event does not have the field", field=note.field)
        return
    visit.log(
        "debug",
        "field",
        "the field has a type that cannot match",
        field=note.field,
        type=events.json_type(note.value),
        value=_loggable(note.value),
    )


def _loggable(value: Json) -> str | int | float | None:
    """A field's value for a log entry: not a big one, and nothing that JSON cannot write."""
    match value:
        case str():
            return value[:200]
        case float() if not math.isfinite(value):
            return str(value)
        case dict() | list():
            return None
        case _:
            return value
