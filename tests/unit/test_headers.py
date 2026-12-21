"""Header fields on their way through (FWD-2, FWD-3, ACC-4, RSP-1)."""

import pytest

from flowbridge import headers

ID = "caller.0001"


def outgoing(*fields: tuple[str, str]) -> dict[str, str]:
    return headers.for_the_destination(fields, ID)


ADDED = {"Via": "1.1 flowbridge", "X-Request-ID": ID}


def test_fwd_2_the_callers_fields_pass_unchanged() -> None:
    fields = [
        ("Authorization", "Bearer abc"),
        ("Content-Type", 'application/json; charset="utf-8"'),
        ("Cookie", "a=1; b=2"),
        ("Forwarded", "for=192.0.2.1"),
        ("X-Forwarded-For", "192.0.2.1, 192.0.2.2"),
        ("User-Agent", "caller/1"),
        ("X-Empty", ""),
    ]
    assert outgoing(*fields) == dict(fields) | ADDED


@pytest.mark.parametrize(
    "name",
    [
        "Connection",
        "Keep-Alive",
        "Proxy-Connection",
        "Proxy-Authenticate",
        "Proxy-Authorization",
        "TE",
        "Trailer",
        "Transfer-Encoding",
        "Upgrade",
        "Expect",
        "Host",
        "Content-Length",
    ],
)
@pytest.mark.parametrize("change", [str, str.lower, str.upper])
def test_fwd_2_fields_about_one_connection_are_removed(name: str, change: type[str]) -> None:
    assert outgoing((change(name), "x"), ("X-Kept", "1")) == {"X-Kept": "1"} | ADDED


def test_fwd_2_fields_that_connection_names_are_removed() -> None:
    fields = [("Connection", "close, X-Hop ,x-other"), ("x-hop", "1"), ("X-Other", "2")]
    assert outgoing(*fields, ("X-Hopping", "3")) == {"X-Hopping": "3"} | ADDED


def test_fwd_2_connection_cannot_remove_what_flowbridge_sets() -> None:
    assert outgoing(("Connection", "via, x-request-id"), ("Via", "1.0 a")) == ADDED


def test_fwd_2_via_gets_flowbridge_last() -> None:
    assert outgoing(("Via", "1.0 a, 1.1 b (c)"))["Via"] == "1.0 a, 1.1 b (c), 1.1 flowbridge"
    assert outgoing(("Via", ""))["Via"] == "1.1 flowbridge"


def test_fwd_3_the_callers_request_id_is_replaced() -> None:
    assert outgoing(("X-Request-Id", "caller")) == ADDED


@pytest.mark.parametrize("value", ["a", "a" * 128, "!\"#$%&'()*+,-./:;<=>?@[]^_`{|}~"])
def test_fwd_3_a_request_id_of_visible_ascii_is_usable(value: str) -> None:
    assert headers.caller_request_id(value) == value


@pytest.mark.parametrize("value", [None, "", "a" * 129, "a b", "a\tb", "\xbf", "a\x7f"])
def test_fwd_3_any_other_request_id_is_ignored(value: str | None) -> None:
    assert headers.caller_request_id(value) is None


@pytest.mark.parametrize(
    "via", ["1.1 flowbridge", "1.0 a, 1.1 flowbridge, 1.1 b", "1.1  FlowBridge (again)"]
)
def test_acc_4_flowbridges_entry_is_recognised(via: str) -> None:
    assert headers.has_passed_flowbridge(via)


@pytest.mark.parametrize(
    "via", ["", "1.1 a", "1.1 flowbridge2", "1.1 flowbridge:80", "1.0 flowbridge", "flowbridge"]
)
def test_acc_4_other_entries_are_not(via: str) -> None:
    assert not headers.has_passed_flowbridge(via)


def incoming(*fields: tuple[str, str]) -> list[tuple[str, str]]:
    return headers.for_the_caller(fields, ID)


def test_rsp_1_the_destinations_fields_pass_in_order_and_repeated() -> None:
    fields = [
        ("Set-Cookie", "a=1"),
        ("Location", "/ż".encode().decode("latin-1")),
        ("Set-Cookie", "b=2"),
        ("Via", "1.1 b"),
        ("x-request-id", "theirs"),
    ]
    assert incoming(*fields) == fields


def test_rsp_1_a_request_id_is_added_when_there_is_none() -> None:
    assert incoming(("A", "1")) == [("A", "1"), ("X-Request-ID", ID)]


def test_rsp_1_fields_about_one_connection_and_the_server_are_removed() -> None:
    fields = [
        ("Connection", "X-Hop"),
        ("Keep-Alive", "timeout=5"),
        ("X-Hop", "1"),
        ("Transfer-Encoding", "chunked"),
        ("Date", "Thu, 01 Jan 2026 00:00:00 GMT"),
        ("server", "stand-in"),
        ("X-Request-ID", "theirs"),
    ]
    assert incoming(*fields) == [("X-Request-ID", "theirs")]


def test_rsp_1_what_no_field_can_hold_does_not_break_the_response() -> None:
    fields = [("A", "b\x01c\x7fd\te\xff"), ("Bad(Name)", "x"), ("X-Request-ID", "theirs")]
    assert incoming(*fields) == [("A", "b c d\te\xff"), ("X-Request-ID", "theirs")]
