"""The configuration file: its shape, its rules and how it is read (section 2 of the spec)."""

import ipaddress
import re
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_serializer,
    field_validator,
)
from pydantic_core import PydanticCustomError

from flowbridge import strictyaml
from flowbridge.strictyaml import Problem


class InvalidConfig(Exception):
    """The configuration cannot be used; `problems` says why (RUN-5)."""

    def __init__(self, *problems: Problem) -> None:
        super().__init__(*problems)
        self.problems = problems


def _refusal(message: str) -> PydanticCustomError:
    return PydanticCustomError("flowbridge", "{message}", {"message": message})


def _field_path(path: str) -> str:
    if not all(path.split(".")):
        raise _refusal("must be one or more keys joined by dots, none of them empty")
    return path


_HOST_NAME = re.compile(r"(?!-)[\w-]{1,63}(?:\.(?!-)[\w-]{1,63})*\.?", re.ASCII)


def _listen_address(host: str) -> str:
    if not (_is_ip_address(host) or _HOST_NAME.fullmatch(host)):
        raise _refusal("must be a host name or an IP address")
    return host


def _allowed_host(host: str) -> str:
    """Normalizes a name to the form it has in a `Host` header, where IPv6 has brackets."""
    bare = host.removeprefix("[").removesuffix("]")
    if _is_ip_address(bare) and ":" in bare:
        return f"[{bare}]".lower()
    if not _HOST_NAME.fullmatch(host):
        raise _refusal("must be a host name or an IP address, without a scheme or a port")
    return host.lower()


def _is_ip_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


# The grammar of RFC 3986, without a fragment, which is never sent.
_PCHAR = r"(?:[\w.~!$&'()*+,;=:@-]|%[0-9A-F]{2})"
_URL = re.compile(
    rf"https?://(?:{_PCHAR}|[\[\]])+(?:/(?:{_PCHAR}|/)*)?(?:\?(?:{_PCHAR}|[/?])*)?",
    re.ASCII | re.IGNORECASE,
)


def _destination_url(url: str) -> str:
    # The messages do not quote the URL, because they are logged (LOG-5).
    if not _URL.fullmatch(url):
        raise _refusal(
            "must be an absolute http or https URL, without a fragment and with every character"
            " that a URL does not allow percent-encoded"
        )
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        host, port = "", None
    if port == 0 or not (_is_ip_address(host) or _HOST_NAME.fullmatch(host)):
        raise _refusal("must be a URL with a valid host and port")
    if "@" in parts.netloc:
        raise _refusal("must not hold user information, because FlowBridge would not send it")
    return url


def mask_url(url: str) -> str:
    """Hides the query of a URL, which may hold a secret (HTTP-3)."""
    address, has_query, _ = url.partition("?")
    return f"{address}?***" if has_query else url


FieldPath = Annotated[str, AfterValidator(_field_path)]


class _Section(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class General(_Section):
    route_timeout: Annotated[float, Field(gt=0, le=10)]


class Server(_Section):
    host: Annotated[str, AfterValidator(_listen_address)] = "127.0.0.1"
    port: Annotated[int, Field(ge=1, le=65535)] = 8000
    threads: Annotated[int, Field(ge=1)] = 8
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    allowed_hosts: list[Annotated[str, AfterValidator(_allowed_host)]] = []
    max_body_bytes: Annotated[int, Field(ge=1)] = 1_048_576


class Rule(_Section):
    field: FieldPath
    operator: Literal["equals", "not_equals", "in", "contains_any", "less_than", "greater_than"]
    value: Any  # what it may be depends on the operator (CFG-3)

    @field_validator("value")
    @classmethod
    def _suits_the_operator(cls, value: object, info: ValidationInfo) -> object:
        match info.data.get("operator"):
            case "equals" | "not_equals" if not _is_scalar(value):
                raise _refusal("must be a string, a number, a boolean or null")
            case "in" | "contains_any" if not (
                isinstance(value, list) and value and all(map(_is_scalar, value))
            ):
                raise _refusal("must be a non-empty list of strings, numbers, booleans or nulls")
            case "less_than" | "greater_than" if not is_number(value):
                raise _refusal("must be a number")
        return value


class Conditions(_Section):
    logic: Literal["AND", "OR"]
    rules: list[Rule]


class Filtering(_Section):
    default_action: Literal["drop", "pass"] = "drop"
    conditions: Conditions


class Route(_Section):
    field: FieldPath
    mappings: Annotated[
        dict[str, Annotated[str, AfterValidator(_destination_url)]], Field(min_length=1)
    ]

    @field_serializer("mappings")
    def _mask_the_urls(self, mappings: dict[str, str]) -> dict[str, str]:
        return {key: mask_url(url) for key, url in mappings.items()}


class Config(_Section):
    general: General
    server: Server = Server()
    filtering: Filtering
    routes: Annotated[list[Route], Field(min_length=1)]


def is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _is_scalar(value: object) -> bool:
    return value is None or isinstance(value, str | int | float)


def load(path: Path) -> Config:
    """Reads and validates the configuration file, or raises InvalidConfig."""
    try:
        text = path.read_bytes().decode()
    except OSError as error:
        reason = error.strerror or type(error).__name__
        raise InvalidConfig(Problem(f"the file cannot be read: {reason}")) from None
    except UnicodeDecodeError as error:
        line = error.object.count(b"\n", 0, error.start) + 1
        column = len(error.object[: error.start].decode().rpartition("\n")[2]) + 1
        problem = Problem("the file is not UTF-8 text", line=line, column=column)
        raise InvalidConfig(problem) from None
    try:
        document = strictyaml.read(text, is_strict=_is_in_a_rule_value)
    except strictyaml.InvalidYaml as error:
        raise InvalidConfig(*error.problems) from None
    try:
        return Config.model_validate(document.data)
    except ValidationError as error:
        problems = [
            document.problem(_MESSAGES.get(detail["type"], detail["msg"]), detail["loc"])
            for detail in error.errors(include_url=False, include_context=False)
        ]
        raise InvalidConfig(*problems) from None


def _is_in_a_rule_value(path: strictyaml.Path) -> bool:
    return path[:3] == ("filtering", "conditions", "rules") and path[4:5] == ("value",)


# Pydantic's messages for people who never meet its models.
_MESSAGES = {
    "missing": "a required key is missing",
    "extra_forbidden": "the key is unknown",
    "model_type": "must be a mapping",
    "dict_type": "must be a mapping",
    "too_short": "must not be empty",
}
