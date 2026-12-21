"""Sends an event to its destination within one deadline (section 7 of the spec).

Neither requests nor a socket timeout bounds a whole exchange: name resolution has no timeout at
all, and a read timeout starts again with every byte. So every exchange runs in a thread of its
own, and the thread that serves the caller waits for it until the deadline (FWD-6) and then hangs
up. Every exchange also has a connection of its own. A kept one could be closed by the destination
just as the next event is sent on it, and since nothing is retried (FWD-8), that event would fail
for no reason of the destination's.
"""

import http.client
import io
import os
import socket
import ssl
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import urllib3
from requests import PreparedRequest, RequestException, Timeout
from requests.adapters import HTTPAdapter
from requests.structures import CaseInsensitiveDict
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.util import SKIP_HEADER

from flowbridge.headers import Fields


@dataclass(frozen=True, slots=True)
class Reply:
    """A destination's response: its body is as it came, undecoded."""

    status: int
    reason: str
    fields: Fields
    body: bytes


class ForwardFailed(Exception):
    """The destination gave no response. The cause is safe to log: it never holds a URL."""

    def __init__(self, error_class: str, cause: str) -> None:
        super().__init__(cause)
        self.error_class = error_class
        self.cause = cause


class DestinationTimeout(ForwardFailed):
    """The deadline passed (FWD-6)."""


class DestinationUnreachable(ForwardFailed):
    """The connection failed or ended before a full response (FWD-7)."""


def forward(url: str, fields: Mapping[str, str], body: bytes, timeout: float) -> Reply:
    """Posts the body to the URL and returns the response, or raises ForwardFailed."""
    exchange = _Exchange(url, fields, body, timeout)
    exchange.start()
    exchange.join(timeout)
    if exchange.is_alive():
        exchange.hang_up()
        raise DestinationTimeout("TimeoutError", f"no full response within {timeout:g} s")
    return exchange.result()


class _Exchange(threading.Thread):
    """One request and its response, in a thread that can be left behind."""

    def __init__(self, url: str, fields: Mapping[str, str], body: bytes, timeout: float) -> None:
        super().__init__(name="forward", daemon=True)
        self._url = url
        self._fields = fields
        self._body = body
        self._timeout = timeout
        self._reply: Reply | None = None
        self._error: Exception | None = None
        self._lock = threading.Lock()
        self._line: socket.socket | None = None
        self._is_over = False

    def run(self) -> None:
        try:
            self._reply = self._post()
        except Exception as error:  # noqa: BLE001 - the waiting thread raises it
            self._error = error
        finally:
            self.hang_up()

    def result(self) -> Reply:
        """The reply of a finished exchange, or its error in FlowBridge's terms."""
        if self._reply is not None:
            return self._reply
        error = self._error or RuntimeError("the exchange ended without a result")
        root = _root_cause(error)
        if isinstance(error, Timeout) or isinstance(root, TimeoutError):
            raise DestinationTimeout("TimeoutError", f"no answer within {self._timeout:g} s")
        if isinstance(error, _NETWORK_ERRORS):
            raise DestinationUnreachable(type(root).__name__, _describe(root))
        raise error

    def attach(self, connection: socket.socket) -> None:
        """Keeps a handle on the connection, so that the exchange can be ended from outside."""
        with self._lock:
            if self._is_over:
                # The deadline passed while the name was being resolved: send nothing.
                connection.close()
                raise TimeoutError
            self._line = connection.dup()

    def hang_up(self) -> None:
        """Ends the exchange; a thread that still reads or writes gets an error at once."""
        with self._lock:
            self._is_over = True
            if self._line is None:
                return
            try:
                self._line.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # the destination has already closed it
            self._line.close()
            self._line = None

    def _post(self) -> Reply:
        request = PreparedRequest()
        request.method = "POST"
        request.url = self._url
        request.body = self._body
        # Without these, urllib3 would introduce itself and ask for no encoding (FWD-2).
        request.headers = CaseInsensitiveDict(
            {"User-Agent": SKIP_HEADER, "Accept-Encoding": SKIP_HEADER}
        )
        request.headers.update(self._fields)
        request.headers["Content-Length"] = str(len(self._body))
        # A session would add headers, cookies and settings from the environment, and it would
        # decode the body of a redirect; the adapter alone does none of it.
        adapter = _Adapter()
        try:
            with adapter.send(request, stream=True, timeout=self._timeout) as response:
                raw = response.raw
                if raw.status < 200:
                    raise http.client.BadStatusLine(str(raw.status))
                body = raw.read(decode_content=False)
                return Reply(raw.status, raw.reason or "", list(raw.headers.items()), body)
        finally:
            adapter.close()


class _Lines(io.BufferedReader):
    """Remembers that the stream ended where a line was expected."""

    has_ended = False

    def readline(self, size: int | None = -1, /) -> bytes:
        line = super().readline(size)
        self.has_ended = self.has_ended or not line
        return line


class _Response(http.client.HTTPResponse):
    """Refuses a head that breaks off.

    Python takes a connection that closes inside the head for the end of the head, so that a
    destination that crashed would seem to have answered (FWD-7).
    """

    def __init__(self, sock: socket.socket, *args: Any, **kwargs: Any) -> None:
        super().__init__(sock, *args, **kwargs)
        self.fp.close()
        self._lines = _Lines(sock.makefile("rb", buffering=0))
        self.fp = self._lines

    def begin(self) -> None:
        super().begin()
        if self._lines.has_ended:
            raise http.client.IncompleteRead(b"")


class _Connection(HTTPConnection):
    response_class = _Response

    def _new_conn(self) -> socket.socket:
        return _attached(super()._new_conn())


class _TLSConnection(HTTPSConnection):
    response_class = _Response

    def _new_conn(self) -> socket.socket:
        return _attached(super()._new_conn())


def _attached(connection: socket.socket) -> socket.socket:
    exchange = threading.current_thread()
    if isinstance(exchange, _Exchange):
        exchange.attach(connection)
    return connection


class _Pool(HTTPConnectionPool):
    ConnectionCls = _Connection


class _TLSPool(HTTPSConnectionPool):
    ConnectionCls = _TLSConnection


class _Adapter(HTTPAdapter):
    def init_poolmanager(self, *args: object, **kwargs: object) -> None:
        super().init_poolmanager(*args, **kwargs)  # type: ignore[arg-type]
        self.poolmanager.pool_classes_by_scheme = {"http": _Pool, "https": _TLSPool}


_NETWORK_ERRORS = (
    RequestException,
    urllib3.exceptions.HTTPError,
    http.client.HTTPException,
    OSError,
)


def _root_cause(error: BaseException) -> BaseException:
    """The innermost network error behind the ones that the libraries wrap around it."""
    root = inner = error
    while inner := inner.__cause__ or inner.__context__:  # type: ignore[assignment]
        if isinstance(inner, OSError | http.client.HTTPException):
            root = inner
    return root


def _describe(error: BaseException) -> str:
    """Says what happened without quoting the error, which may hold a URL or a response."""
    match error:
        case ssl.SSLCertVerificationError():
            return f"TLS failed: {error.verify_message}"
        case ssl.SSLError():
            return f"TLS failed: {error.reason}"
        case socket.gaierror():
            return f"the host name does not resolve: {error.strerror}"
        case OSError(errno=int(number)):
            return os.strerror(number)
        case http.client.RemoteDisconnected() | http.client.IncompleteRead():
            return "the connection ended before a full response"
        case _:
            return "the response is not valid HTTP"
