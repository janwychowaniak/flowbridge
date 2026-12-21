"""Reads YAML strictly (CFG-5, CFG-7) and remembers where every value stands.

PyYAML follows YAML 1.1, where `no` is a boolean and `010` is eight, and it accepts repeated keys
without a word. This reader takes only PyYAML's node tree and gives plain scalars the meaning they
have in YAML 1.2. In the places the caller names, and in keys, it refuses a plain scalar that only
YAML 1.1 reads as a boolean or a number, because its author may have meant either.
"""

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

import yaml

type Path = tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class Problem:
    """What is wrong in the file, and where: a key path, and a line and a column from 1."""

    message: str
    path: Path = ()
    line: int | None = None
    column: int | None = None


@dataclass(frozen=True, slots=True)
class Document:
    data: object
    positions: dict[Path, tuple[int, int]]

    def problem(self, message: str, path: Path) -> Problem:
        """A problem at `path`, positioned at the nearest ancestor that stands in the file."""
        known = path
        while known and known not in self.positions:
            known = known[:-1]
        return Problem(message, path, *self.positions.get(known, (None, None)))


class InvalidYaml(Exception):
    def __init__(self, *problems: Problem) -> None:
        super().__init__(*problems)
        self.problems = problems


def render_path(path: Path) -> str:
    """Renders ("routes", 0, "mappings", "a.b") as `routes[0].mappings["a.b"]`."""
    rendered = ""
    for part in path:
        if isinstance(part, int):
            rendered += f"[{part}]"
        elif re.fullmatch(r"\w+", part):
            rendered += f".{part}" if rendered else part
        else:
            rendered += f"[{json.dumps(part, ensure_ascii=False)}]"
    return rendered


def read(text: str, *, is_strict: Callable[[Path], bool]) -> Document:
    """Reads one document; `is_strict` names the paths where YAML 1.1 and 1.2 have to agree."""
    try:
        node = yaml.compose(text, Loader=_Loader)
    except yaml.reader.ReaderError as error:
        message = f"the character U+{ord(text[error.position]):04X} is not allowed"
        line, column = _line_and_column(text, error.position)
        raise InvalidYaml(Problem(message, line=line, column=column)) from None
    except yaml.MarkedYAMLError as error:
        message = ", ".join(part for part in (error.context, error.problem) if part)
        mark = error.problem_mark or error.context_mark
        if mark is None:
            raise InvalidYaml(Problem(message)) from None
        raise InvalidYaml(Problem(message, line=mark.line + 1, column=mark.column + 1)) from None
    except RecursionError:
        raise InvalidYaml(Problem("the document is nested too deeply")) from None
    reader = _NodeReader(is_strict)
    data = reader.read(node, ()) if node else None
    if reader.problems:
        raise InvalidYaml(*reader.problems)
    return Document(data, reader.positions)


def _line_and_column(text: str, position: int) -> tuple[int, int]:
    before = text[:position]
    return before.count("\n") + 1, position - before.rfind("\n")


_TEXT = "tag:yaml.org,2002:str"
_YAML_1_1_ONLY = "!flowbridge/yaml-1.1-only"


def _finite(text: str) -> float:
    number = float(text.lower().replace(".inf", "inf").replace(".nan", "nan"))
    if not math.isfinite(number):
        raise ValueError("the number is not finite")
    return number


# The scalars of the YAML 1.2 core schema (section 10.3.2 of the YAML 1.2.2 specification).
_CORE_SCHEMA: dict[str, tuple[re.Pattern[str], Callable[[str], object]]] = {
    "tag:yaml.org,2002:null": (re.compile(r"null|Null|NULL|~|"), lambda _: None),
    "tag:yaml.org,2002:bool": (
        re.compile(r"true|True|TRUE|false|False|FALSE"),
        lambda text: text.lower() == "true",
    ),
    "tag:yaml.org,2002:int": (
        re.compile(r"[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+"),
        lambda text: int(text, 0 if text[1:2] in {"o", "x"} else 10),
    ),
    "tag:yaml.org,2002:float": (
        re.compile(
            r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
            r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)"
        ),
        _finite,
    ),
}
# YAML 1.1 lists these letters as booleans, although PyYAML reads them as text.
_YAML_1_1_LETTERS = frozenset("yYnN")
# `010` is eight in YAML 1.1 and ten in YAML 1.2.
_LEADING_ZERO = re.compile(r"[-+]?0[0-9]+")


class _Loader(yaml.SafeLoader):
    """Tags plain scalars by the YAML 1.2 core schema."""

    def resolve(
        self, kind: type[yaml.Node], value: str | None, implicit: bool | tuple[bool, bool]
    ) -> str:
        yaml_1_1_tag: str = super().resolve(kind, value, implicit)  # type: ignore[no-untyped-call]
        is_plain = kind is yaml.ScalarNode and isinstance(implicit, tuple) and implicit[0]
        if not is_plain or value is None:
            return yaml_1_1_tag
        if value in _YAML_1_1_LETTERS or _LEADING_ZERO.fullmatch(value):
            return _YAML_1_1_ONLY
        for tag, (form, _) in _CORE_SCHEMA.items():
            if form.fullmatch(value):
                return tag
        # What is left is text in YAML 1.2, and maybe a boolean or a number in YAML 1.1.
        return _YAML_1_1_ONLY if yaml_1_1_tag in _CORE_SCHEMA else _TEXT


@dataclass(slots=True)
class _NodeReader:
    """Turns a node tree into plain data, collecting every problem on the way."""

    is_strict: Callable[[Path], bool]
    problems: list[Problem] = field(default_factory=list)
    positions: dict[Path, tuple[int, int]] = field(default_factory=dict)
    _open: set[int] = field(default_factory=set)

    def read(self, node: yaml.Node, path: Path) -> object:
        self.positions[path] = _position(node)
        if isinstance(node, yaml.ScalarNode):
            return self._scalar(node, path)
        if id(node) in self._open:
            self._refuse(node, path, "the value contains itself through an alias")
            return None
        self._open.add(id(node))
        try:
            if isinstance(node, yaml.MappingNode):
                return self._mapping(node, path)
            return [self.read(item, (*path, index)) for index, item in enumerate(node.value)]
        finally:
            self._open.remove(id(node))

    def _mapping(self, node: yaml.MappingNode, path: Path) -> dict[str, object]:
        mapping: dict[str, object] = {}
        for key_node, value_node in node.value:
            key = key_node.value
            if key_node.tag != _TEXT:
                self._refuse(key_node, path, "a key is not text; put it in quotes")
            elif not _is_unicode(key):
                self._refuse(key_node, path, _HALF_A_CHARACTER)
            elif key in mapping:
                self._refuse(key_node, (*path, key), "the key is repeated")
            else:
                mapping[key] = self.read(value_node, (*path, key))
        return mapping

    def _scalar(self, node: yaml.ScalarNode, path: Path) -> object:
        text: str = node.value
        if node.tag == _YAML_1_1_ONLY and self.is_strict(path):
            self._refuse(
                node,
                path,
                f"YAML 1.1 and YAML 1.2 read {text} differently; put it in quotes if it is text,"
                " or else write true, false or a decimal number",
            )
            return None
        if node.tag in {_TEXT, _YAML_1_1_ONLY}:
            if not _is_unicode(text):
                self._refuse(node, path, _HALF_A_CHARACTER)
            return text
        if node.tag not in _CORE_SCHEMA:
            self._refuse(node, path, f"the tag {node.tag} is not supported")
            return None
        form, convert = _CORE_SCHEMA[node.tag]
        try:
            if form.fullmatch(text):
                return convert(text)
            message = f"the value does not suit its tag {node.tag}"
        except ValueError as error:
            message = str(error)
        self._refuse(node, path, message)
        return None

    def _refuse(self, node: yaml.Node, path: Path, message: str) -> None:
        self.problems.append(Problem(message, path, *_position(node)))


# "\ud83d\ude00" is one character in JSON and two halves of one in YAML, which match nothing.
_HALF_A_CHARACTER = r"\u writes half of a surrogate pair; write the character itself or use \U"


def _is_unicode(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def _position(node: yaml.Node) -> tuple[int, int]:
    return node.start_mark.line + 1, node.start_mark.column + 1
