"""A stand-in destination: a small HTTP server on raw sockets, so that tests see and send bytes.

    python stand_in.py

runs it on port 8080 of every address, for a container of its own. It answers every request at
once, except those for /silent, which it never answers.
"""

import contextlib
import signal
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

DEFAULT_ANSWER = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}"

type Answer = bytes | Callable[[socket.socket], None]


@dataclass
class Received:
    """One request as it stood on the wire."""

    request_line: str
    fields: list[tuple[str, str]]
    body: bytes
    at: float = field(default_factory=time.monotonic)
    hung_up_at: float | None = None

    @property
    def target(self) -> str:
        return self.request_line.split(" ")[1]

    def all(self, name: str) -> list[str]:
        return [value for key, value in self.fields if key.lower() == name.lower()]

    def names(self) -> set[str]:
        return {name.lower() for name, _ in self.fields}


class StandIn:
    """Records every request and answers by its path."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.answers: dict[str, Answer] = {}
        self.requests: list[Received] = []
        self.connections = 0
        self._listener = socket.create_server((host, port))
        self.port: int = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def url(self, target: str = "/") -> str:
        return f"http://127.0.0.1:{self.port}{target}"

    def reset(self) -> None:
        self.answers.clear()
        self.requests.clear()
        self.connections = 0

    def only_request(self) -> Received:
        assert len(self.requests) == 1, self.requests
        return self.requests[0]

    def close(self) -> None:
        # Closing alone would leave accept() waiting in its thread.
        with contextlib.suppress(OSError):
            self._listener.shutdown(socket.SHUT_RDWR)
        self._listener.close()

    def _accept(self) -> None:
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection: socket.socket) -> None:
        with connection, contextlib.suppress(OSError):
            while received := read_request(connection):
                self.requests.append(received)
                answer = self.answers.get(received.target.partition("?")[0], DEFAULT_ANSWER)
                try:
                    if isinstance(answer, bytes):
                        connection.sendall(answer)
                    else:
                        answer(connection)
                        wait_for_hang_up(connection)
                        return
                finally:
                    received.hung_up_at = time.monotonic()


def read_request(connection: socket.socket) -> Received | None:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = connection.recv(65536)
        if not chunk:
            return None
        data += chunk
        if data.startswith(b"\x16\x03"):  # a TLS handshake
            connection.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            return None
    head, _, body = data.partition(b"\r\n\r\n")
    request_line, *lines = head.decode("latin-1").split("\r\n")
    pairs = [line.partition(":") for line in lines]
    fields = [(name, value.strip(" ")) for name, _, value in pairs]
    length = next((int(value) for name, value in fields if name.lower() == "content-length"), 0)
    while len(body) < length:
        chunk = connection.recv(65536)
        if not chunk:
            return None
        body += chunk
    return Received(request_line, fields, body)


def wait_for_hang_up(connection: socket.socket) -> None:
    """Returns when the other side closes the connection."""
    while connection.recv(65536):
        pass


def response(
    status: str = "200 OK",
    fields: list[tuple[str, str]] | None = None,
    body: bytes = b"",
    *,
    with_length: bool = True,
) -> bytes:
    """The bytes of a response; `with_length` adds the Content-Length that suits the body."""
    lines = [f"HTTP/1.1 {status}", *(f"{name}: {value}" for name, value in fields or [])]
    if with_length:
        lines.append(f"Content-Length: {len(body)}")
    return "\r\n".join([*lines, "", ""]).encode("latin-1") + body


def after(seconds: float, answer: bytes = DEFAULT_ANSWER) -> Answer:
    """Answers late."""

    def answer_late(connection: socket.socket) -> None:
        time.sleep(seconds)
        connection.sendall(answer)

    return answer_late


def in_pieces(answer: bytes, pause: float) -> Answer:
    """Sends one byte at a time, so that no single read takes long."""

    def drip(connection: socket.socket) -> None:
        for byte in answer:
            connection.sendall(bytes([byte]))
            time.sleep(pause)

    return drip


def never(connection: socket.socket) -> None:
    """Never answers; ends when the other side hangs up."""
    wait_for_hang_up(connection)


def cut_off(partial: bytes) -> Answer:
    """Closes the connection after sending only a part of a response."""

    def cut(connection: socket.socket) -> None:
        connection.sendall(partial)
        connection.shutdown(socket.SHUT_WR)

    return cut


if __name__ == "__main__":
    StandIn("", 8080).answers["/silent"] = never
    signal.pause()
