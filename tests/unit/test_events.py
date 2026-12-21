"""Events: strict JSON (ACC-5, ACC-6) and field paths (FLT-4 to FLT-6)."""

import json

import pytest

from flowbridge import events
from flowbridge.events import MISSING, InvalidEvent, Json, parse, read_field


def test_acc_5_an_event_is_parsed_with_its_json_types() -> None:
    body = '{"a": {"b": [1, 2.0, -0, 1e2, "ż\\n", true, false, null]}, "": {}}'.encode()
    assert parse(body) == {"a": {"b": [1, 2.0, 0, 100.0, "ż\n", True, False, None]}, "": {}}


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b" ",
        b"{",
        b'{"a": 1,}',
        b"{'a': 1}",
        b'{"a": 01}',
        b'{"a": .5}',
        b'{"a": 1.}',
        b'{"a": +1}',
        b'{"a": 0x1}',
        b'{"a": "x\ny"}',
        b'{"a": "\\x41"}',
        b'{"a": 1} {"b": 2}',
        b'{"a": 1} // no',
        b"\xef\xbb\xbf{}",
        "{}".encode("utf-16"),
        b'{"a": "\xff"}',
        b'{"a": NaN}',
        b'{"a": Infinity}',
        b'{"a": -Infinity}',
    ],
)
def test_acc_5_a_body_that_is_not_json_is_refused(body: bytes) -> None:
    with pytest.raises(InvalidEvent):
        parse(body)


def nested(depth: int, opening: str = "[", closing: str = "]") -> bytes:
    """An object nested `depth` levels deep, counting the object itself."""
    return f'{{"a": {opening * (depth - 1)}{closing * (depth - 1)}}}'.encode()


def test_acc_5_nesting_ends_at_64_levels() -> None:
    parse(nested(64))
    with pytest.raises(InvalidEvent, match="64 levels"):
        parse(nested(65))
    objects = nested(65, '{"b": ', "}").replace(b": }", b": 1}")
    json.loads(objects)  # it is valid JSON apart from its depth
    with pytest.raises(InvalidEvent, match="64 levels"):
        parse(objects)
    with pytest.raises(InvalidEvent, match="64 levels"):
        parse(nested(100_000))


def test_acc_5_brackets_side_by_side_or_in_text_are_not_nesting() -> None:
    parse(b'{"a": [' + b",".join([b"[{}]"] * 100) + b"]}")
    parse(json.dumps({"a": "[{" * 100, '\\"[[': "\\" + "[" * 100}).encode())


@pytest.mark.parametrize("sign", ["", "-"])
def test_acc_5_an_integer_has_at_most_4300_digits(sign: str) -> None:
    parse(f'{{"a": {sign}{"9" * 4300}}}'.encode())
    with pytest.raises(InvalidEvent, match="4300 digits"):
        parse(f'{{"a": {sign}{"9" * 4301}}}'.encode())


@pytest.mark.parametrize(
    "body", ['{"a": 1, "a": 1}', '{"b": [{"a": 1, "c": 2, "a": 3}]}', '{"a": 1, "\\u0061": 2}']
)
def test_acc_5_a_repeated_member_name_is_refused(body: str) -> None:
    with pytest.raises(InvalidEvent, match="repeats a member name"):
        parse(body.encode())


def test_acc_5_the_same_name_in_different_objects_is_fine() -> None:
    assert parse(b'{"a": {"a": 1}, "b": {"a": 2}}') == {"a": {"a": 1}, "b": {"a": 2}}


@pytest.mark.parametrize("body", [b"[]", b'[{"a": 1}]', b'"text"', b"5", b"true", b"null"])
def test_acc_6_json_that_is_not_an_object_is_refused(body: bytes) -> None:
    with pytest.raises(InvalidEvent, match="not an object"):
        parse(body)


def test_log_5_no_refusal_quotes_the_body() -> None:
    bodies = ['{"canary": canary}', '{"canary": 1, "canary": 2}', '["canary"]', '{"a": "\\canary"}']
    for body in bodies:
        with pytest.raises(InvalidEvent) as caught:
            parse(body.encode())
        assert "canary" not in str(caught.value)


EVENT: events.Event = {
    "a": {"b": {"c": "deep"}, "null": None, "text": "b", "list": [{"b": 1}], "": "no name"},
    "a.b": "a key with a dot",
    "0": "zero",
}


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("a.b.c", "deep"),
        ("a.b", {"c": "deep"}),
        ("a.null", None),
        ("a.list", [{"b": 1}]),
        ("0", "zero"),
    ],
)
def test_flt_5_a_field_that_is_there_is_read_even_when_it_is_null(path: str, value: Json) -> None:
    assert read_field(EVENT, path) == value


@pytest.mark.parametrize("path", ["b", "a.x", "a.b.x", "A.b", "a.B"])
def test_flt_4_a_field_that_is_not_there_is_missing(path: str) -> None:
    assert read_field(EVENT, path) is MISSING


@pytest.mark.parametrize("path", ["a.null.b", "a.text.b", "a.list.0", "a.list.b", "a.b.c.d"])
def test_flt_6_a_path_through_something_else_than_an_object_is_missing(path: str) -> None:
    assert read_field(EVENT, path) is MISSING
