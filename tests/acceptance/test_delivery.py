"""The delivery contract (section 11)."""

import hashlib
import hmac
import time
from concurrent.futures import ThreadPoolExecutor

from tests.support import stand_in as answers
from tests.support.client import JSON, send
from tests.support.service import Service
from tests.support.stand_in import StandIn


def test_dlv_1_a_retried_event_arrives_twice_with_the_senders_identifier(
    service: Service, stand_in: StandIn
) -> None:
    fields = [("Webhook-Id", "event-1"), ("X-Request-ID", "caller")]
    stand_in.answers["/one"] = answers.never
    assert service.post({"type": "task.one"}, fields).status == 504
    del stand_in.answers["/one"]
    assert service.post({"type": "task.one"}, fields).status == 200
    first, second = stand_in.requests
    assert first.all("Webhook-Id") == second.all("Webhook-Id") == ["event-1"]
    assert first.all("X-Request-ID") != second.all("X-Request-ID")


def test_dlv_2_a_slow_event_does_not_hold_up_the_next(service: Service, stand_in: StandIn) -> None:
    stand_in.answers["/one"] = answers.after(0.6)
    with ThreadPoolExecutor() as pool:
        slow = pool.submit(service.post, {"type": "task.one"})
        while not stand_in.requests:
            time.sleep(0.01)
        assert service.post({"type": "task.two"}).status == 200
        assert not slow.done()
        assert slow.result().status == 200


def test_dlv_3_a_signature_over_body_and_fields_still_verifies(
    service: Service, stand_in: StandIn
) -> None:
    def sign(identifier: str, body: bytes) -> str:
        return hmac.new(b"key", f"{identifier}.".encode() + body, hashlib.sha256).hexdigest()

    body = '{ "type":"task.one", "a": 1.0, "ż": "\\u017c" }'.encode()
    trace = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    fields = [
        JSON,
        ("Webhook-Id", "event-1"),
        ("Webhook-Signature", sign("event-1", body)),
        ("traceparent", trace),
        ("tracestate", "a=1,b=2"),
    ]
    send(service.port, "POST", "/webhook", fields, body)
    request = stand_in.only_request()
    (identifier,) = request.all("Webhook-Id")
    assert request.all("Webhook-Signature") == [sign(identifier, request.body)]
    assert request.all("traceparent") == [trace]
    assert request.all("tracestate") == ["a=1,b=2"]
