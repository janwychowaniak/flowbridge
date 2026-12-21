"""One exchange with a destination: its deadline and its failures (FWD-6, FWD-7)."""

import contextlib
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import requests

from flowbridge.forwarding import DestinationTimeout, DestinationUnreachable, forward
from tests.support import stand_in as answers
from tests.support.stand_in import StandIn

BODY = b'{"a": 1}'
TIMEOUT = 0.4
TOLERANCE = 0.5


def send(url: str, timeout: float = TIMEOUT) -> Any:
    return forward(url, {"X-A": "1"}, BODY, timeout)


@contextlib.contextmanager
def times_out() -> Iterator[None]:
    """Expects a timeout, not before the deadline and within the tolerance after it."""
    started = time.monotonic()
    with pytest.raises(DestinationTimeout):
        yield
    assert TIMEOUT <= time.monotonic() - started < TIMEOUT + TOLERANCE


def until_hung_up(stand_in: StandIn) -> float:
    """Waits for the end of the only connection and returns how long after the request it came."""
    request = stand_in.only_request()
    deadline = time.monotonic() + 5
    while request.hung_up_at is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert request.hung_up_at
    return request.hung_up_at - request.at


def test_fwd_6_a_destination_that_never_answers(stand_in: StandIn) -> None:
    stand_in.answers["/"] = answers.never
    with times_out():
        send(stand_in.url())
    assert until_hung_up(stand_in) < TIMEOUT + TOLERANCE


@pytest.mark.parametrize("part", ["head", "body"])
def test_fwd_6_a_destination_that_answers_byte_by_byte(stand_in: StandIn, part: str) -> None:
    whole = answers.response(fields=[("X-Long", "x" * 200)], body=b"y" * 200)
    head, _, body = whole.partition(b"\r\n\r\n")
    if part == "head":
        stand_in.answers["/"] = answers.in_pieces(whole, 0.02)
    else:

        def drip_the_body(connection: socket.socket) -> None:
            connection.sendall(head + b"\r\n\r\n")
            answers.in_pieces(body, 0.02)(connection)  # type: ignore[operator]

        stand_in.answers["/"] = drip_the_body
    with times_out():
        send(stand_in.url())
    assert until_hung_up(stand_in) < TIMEOUT + TOLERANCE


def test_fwd_6_a_destination_that_does_not_accept_the_connection() -> None:
    with socket.create_server(("127.0.0.1", 0), backlog=0) as listener:
        address = listener.getsockname()
        waiting = []
        try:
            # A full queue makes the kernel ignore further attempts to connect.
            for _ in range(3):
                connection = socket.socket()
                connection.setblocking(False)
                connection.connect_ex(address)
                waiting.append(connection)
            with times_out():
                send(f"http://127.0.0.1:{address[1]}/")
        finally:
            for connection in waiting:
                connection.close()


def test_fwd_6_a_destination_that_does_not_read_the_body(stand_in: StandIn) -> None:
    with socket.create_server(("127.0.0.1", 0)) as listener, times_out():
        forward(f"http://127.0.0.1:{listener.getsockname()[1]}/", {}, b"x" * 20_000_000, TIMEOUT)


def test_fwd_6_a_name_that_takes_too_long_to_resolve(
    stand_in: StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve = socket.getaddrinfo
    resolved = threading.Event()

    def resolve_slowly(*args: Any, **kwargs: Any) -> Any:
        time.sleep(2 * TIMEOUT)
        try:
            return resolve("127.0.0.1", *args[1:], **kwargs)
        finally:
            resolved.set()

    monkeypatch.setattr(socket, "getaddrinfo", resolve_slowly)
    with times_out():
        send(f"http://slow.example.net:{stand_in.port}/")
    # Nothing is sent afterwards either, when the name resolves at last.
    assert resolved.wait(5)
    time.sleep(0.2)
    assert stand_in.requests == []


def test_fwd_6_an_answer_just_before_the_deadline_counts(stand_in: StandIn) -> None:
    stand_in.answers["/"] = answers.after(TIMEOUT / 2)
    assert send(stand_in.url()).status == 200


def fails(url: str) -> tuple[str, str]:
    """Expects an unreachable destination, well before the deadline."""
    started = time.monotonic()
    with pytest.raises(DestinationUnreachable) as caught:
        send(url, timeout=5)
    assert time.monotonic() - started < 2
    return caught.value.error_class, caught.value.cause


def test_fwd_7_a_refused_connection() -> None:
    with socket.create_server(("127.0.0.1", 0)) as closed:
        port = closed.getsockname()[1]
    refused = ("ConnectionRefusedError", "Connection refused")
    assert fails(f"http://127.0.0.1:{port}/canary?canary") == refused


def test_fwd_7_a_name_that_does_not_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: Any, **__: Any) -> None:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    error_class, cause = fails("http://nowhere.example.net/")
    assert error_class == "gaierror"
    assert "does not resolve" in cause


@pytest.mark.parametrize(
    "partial",
    [
        b"",
        b"HTTP/1.1 200",
        b"HTTP/1.1 200 OK\r\nContent-Le",
        b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n",
        b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\n12345",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\n12345\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\n123",
    ],
    ids=[
        "nothing",
        "half a status line",
        "half a field",
        "no end of the head",
        "half a body",
        "no last chunk",
        "half a chunk",
    ],
)
def test_fwd_7_a_connection_that_closes_before_a_full_response(
    stand_in: StandIn, partial: bytes
) -> None:
    stand_in.answers["/"] = answers.cut_off(partial)
    error_class, cause = fails(stand_in.url())
    assert error_class in {"RemoteDisconnected", "IncompleteRead"}
    assert cause == "the connection ended before a full response"


@pytest.mark.parametrize(
    "answer", [b"canary\r\n\r\n", b"HTTP/1.1 103 Early Hints\r\nLink: </a>\r\n\r\n"]
)
def test_fwd_7_a_response_that_is_not_http(stand_in: StandIn, answer: bytes) -> None:
    stand_in.answers["/"] = answers.cut_off(answer)
    assert fails(stand_in.url()) == ("BadStatusLine", "the response is not valid HTTP")


def test_fwd_7_a_destination_without_tls(stand_in: StandIn) -> None:
    error_class, cause = fails(stand_in.url().replace("http:", "https:"))
    assert error_class == "SSLError"
    assert cause.startswith("TLS failed")


@pytest.fixture(scope="module")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A self-signed certificate for `localhost` together with its key."""
    path = tmp_path_factory.mktemp("tls") / "certificate.pem"
    command = "openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 2"
    names = ["-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"]
    subprocess.run(
        [*command.split(), *names, "-keyout", path, "-out", f"{path}.crt"],
        check=True,
        capture_output=True,
    )
    path.write_bytes(path.read_bytes() + Path(f"{path}.crt").read_bytes())
    return path


@pytest.fixture
def tls_port(certificate: Path) -> Iterator[int]:
    """A destination behind TLS that answers every connection once."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate)
    with socket.create_server(("127.0.0.1", 0)) as listener:

        def serve() -> None:
            with contextlib.suppress(OSError):
                while True:
                    plain, _ = listener.accept()
                    with (
                        contextlib.suppress(OSError),
                        plain,
                        context.wrap_socket(plain, server_side=True) as secure,
                    ):
                        answers.read_request(secure)
                        secure.sendall(answers.response(body=b"secret"))

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        yield listener.getsockname()[1]
        listener.shutdown(socket.SHUT_RDWR)
        thread.join(5)


def test_fwd_7_a_certificate_that_is_not_trusted(tls_port: int) -> None:
    error_class, cause = fails(f"https://localhost:{tls_port}/")
    assert error_class == "SSLCertVerificationError"
    assert "self-signed" in cause


def test_fwd_7_a_certificate_for_another_name(
    tls_port: int, certificate: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(requests.adapters, "DEFAULT_CA_BUNDLE_PATH", str(certificate))
    assert "not valid for '127.0.0.1'" in fails(f"https://127.0.0.1:{tls_port}/")[1]


def test_fwd_1_a_destination_behind_tls_gets_the_event(
    tls_port: int, certificate: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(requests.adapters, "DEFAULT_CA_BUNDLE_PATH", str(certificate))
    assert send(f"https://localhost:{tls_port}/", timeout=5).body == b"secret"


def test_fwd_8_every_exchange_is_a_single_attempt_on_its_own_connection(stand_in: StandIn) -> None:
    for _ in range(3):
        send(stand_in.url())
    assert (stand_in.connections, len(stand_in.requests)) == (3, 3)
    stand_in.reset()
    stand_in.answers["/"] = answers.cut_off(b"")
    fails(stand_in.url())
    assert (stand_in.connections, len(stand_in.requests)) == (1, 1)


def test_fwd_6_no_thread_outlives_its_exchange(stand_in: StandIn) -> None:
    stand_in.answers["/slow"] = answers.never
    for target in ["/", "/slow"]:
        with contextlib.suppress(DestinationTimeout):
            send(stand_in.url(target))
    deadline = time.monotonic() + 2
    while any(thread.name == "forward" for thread in threading.enumerate()):
        assert time.monotonic() < deadline
        time.sleep(0.01)
