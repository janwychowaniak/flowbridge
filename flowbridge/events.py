"""Events: strict JSON parsing (ACC-5, ACC-6), field paths and JSON types."""

import json
import re
from dataclasses import dataclass
from typing import Final, Literal

type Json = str | int | float | bool | list[Json] | dict[str, Json] | None
type Event = dict[str, Json]

MAX_DEPTH = 64
MAX_INTEGER_DIGITS = 4300


class InvalidEvent(ValueError):
    """The body is not an event. The message never quotes the body, because it is logged."""


def parse(body: bytes) -> Event:
    """Parses a body as RFC 8259 defines JSON, which `json.loads` alone does not."""
    try:
        text = body.decode("utf-8")
        _check_depth(text)
        event: Json = _DECODER.decode(text)
    except UnicodeDecodeError:
        raise InvalidEvent("the body is not UTF-8 text") from None
    except json.JSONDecodeError as error:
        where = f"line {error.lineno} column {error.colno}"
        raise InvalidEvent(f"the body is not valid JSON at {where}") from None
    if not isinstance(event, dict):
        raise InvalidEvent("the body is JSON, but not an object")
    return event


# A string, even one that never ends, or a bracket. The possessive quantifier and the optional
# closing quote keep the scan linear whatever the body holds.
_STRING_OR_BRACKET = re.compile(r'"(?:[^"\\]|\\.)*+"?|[\[\]{}]', re.DOTALL)


def _check_depth(text: str) -> None:
    depth = 0
    for match in _STRING_OR_BRACKET.finditer(text):
        token = match.group()
        if token in {"[", "{"}:
            depth += 1
            if depth > MAX_DEPTH:
                raise InvalidEvent(f"the body is nested more than {MAX_DEPTH} levels deep")
        elif token in {"]", "}"}:
            depth -= 1


def _object(members: list[tuple[str, Json]]) -> dict[str, Json]:
    result = dict(members)
    if len(result) != len(members):
        raise InvalidEvent("an object in the body repeats a member name")
    return result


def _integer(text: str) -> int:
    if len(text.removeprefix("-")) > MAX_INTEGER_DIGITS:
        raise InvalidEvent(f"the body holds an integer of more than {MAX_INTEGER_DIGITS} digits")
    return int(text)


def _no_constant(name: str) -> None:
    raise InvalidEvent(f"the body holds {name}, which JSON does not have")


_DECODER = json.JSONDecoder(
    object_pairs_hook=_object, parse_int=_integer, parse_constant=_no_constant
)


class Missing:
    """The type of MISSING, which stands for a field that the event does not have."""


MISSING: Final = Missing()


def read_field(event: Event, path: str) -> Json | Missing:
    """Follows a field path; anything but an object on the way means a missing field (FLT-6)."""
    value: Json = event
    for key in path.split("."):
        if not isinstance(value, dict) or key not in value:
            return MISSING
        value = value[key]
    return value


type JsonType = Literal["null", "boolean", "number", "string", "array", "object"]


def json_type(value: Json) -> JsonType:
    match value:
        case None:
            return "null"
        case bool():
            return "boolean"
        case int() | float():
            return "number"
        case str():
            return "string"
        case list():
            return "array"
        case dict():
            return "object"


@dataclass(frozen=True, slots=True)
class FieldNote:
    """Why a field could not take part in a comparison or a lookup (LOG-4, `field`)."""

    field: str
    problem: Literal["missing", "type_mismatch"]
    value: Json = None
