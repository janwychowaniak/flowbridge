"""The configuration file (section 2): every rule, and the place each problem is reported at."""

import re
import textwrap
from pathlib import Path

import pytest

from flowbridge import config
from flowbridge.config import Config, InvalidConfig
from flowbridge.strictyaml import render_path

SPEC = Path(__file__).parents[2] / "docs" / "spec.md"

VALID = """\
general:
  route_timeout: 2
server:
  port: 8001
filtering:
  default_action: drop
  conditions:
    logic: AND
    rules:
      - field: type
        operator: equals
        value: task.completed
routes:
  - field: type
    mappings:
      task.completed: http://worker-a.example.net/hooks/completed
"""


def load(tmp_path: Path, text: str | bytes) -> Config:
    path = tmp_path / "config.yaml"
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return config.load(path)


def problems(tmp_path: Path, text: str | bytes) -> list[tuple[str, str]]:
    """Loads an invalid configuration and returns the place and the text of every problem."""
    with pytest.raises(InvalidConfig) as caught:
        load(tmp_path, text)
    return [(render_path(problem.path), problem.message) for problem in caught.value.problems]


def places(tmp_path: Path, text: str | bytes) -> list[str]:
    return [place for place, _ in problems(tmp_path, text)]


def with_line(old: str, new: str) -> str:
    assert VALID.count(old) == 1, old
    return VALID.replace(old, new)


def with_rule(operator: str, value: str) -> str:
    return with_line(
        "        operator: equals\n        value: task.completed\n",
        f"        operator: {operator}\n        value: {value}\n",
    )


def with_mapping(key: str, url: str = "http://worker-a.example.net/") -> str:
    return with_line(
        "      task.completed: http://worker-a.example.net/hooks/completed\n",
        f"      {key}: {url}\n",
    )


RULE_VALUE = "filtering.conditions.rules[0].value"


def test_cfg_3_the_example_in_the_specification_is_valid(tmp_path: Path) -> None:
    example = re.search(r"```yaml\n(.*?)```", SPEC.read_text(encoding="utf-8"), re.DOTALL)
    assert example
    loaded = load(tmp_path, example[1])
    assert loaded.server.allowed_hosts == ["flowbridge"]
    assert [rule.operator for rule in loaded.filtering.conditions.rules] == ["in", "not_equals"]


def test_cfg_1_a_configuration_without_optional_keys_gets_the_defaults(tmp_path: Path) -> None:
    loaded = load(
        tmp_path,
        """\
        general: {route_timeout: 0.5}
        filtering: {conditions: {logic: OR, rules: []}}
        routes: [{field: a, mappings: {b: "http://worker-a.example.net"}}]
        """,
    )
    assert loaded.model_dump()["server"] == {
        "host": "127.0.0.1",
        "port": 8000,
        "threads": 8,
        "log_level": "info",
        "allowed_hosts": [],
        "max_body_bytes": 1048576,
    }
    assert loaded.filtering.default_action == "drop"


@pytest.mark.parametrize("section", ["general", "filtering", "routes"])
def test_cfg_1_a_missing_section_is_an_error(tmp_path: Path, section: str) -> None:
    without = re.sub(rf"^{section}:\n(?:[ -].*\n)+", "", VALID, flags=re.MULTILINE)
    assert without != VALID
    assert problems(tmp_path, without) == [(section, "a required key is missing")]


@pytest.mark.parametrize(
    ("line", "place"),
    [
        ("    logic: AND\n", "filtering.conditions.logic"),
        ("        operator: equals\n", "filtering.conditions.rules[0].operator"),
        ("        value: task.completed\n", RULE_VALUE),
    ],
)
def test_cfg_1_a_missing_required_key_is_an_error(tmp_path: Path, line: str, place: str) -> None:
    assert problems(tmp_path, with_line(line, "")) == [(place, "a required key is missing")]


def test_cfg_1_the_timeout_is_required(tmp_path: Path) -> None:
    text = with_line("general:\n  route_timeout: 2\n", "general: {}\n")
    assert places(tmp_path, text) == ["general.route_timeout"]


@pytest.mark.parametrize(
    ("old", "new", "place"),
    [
        ("general:\n", "extra: 1\ngeneral:\n", "extra"),
        ("general:\n", "general:\n  log_rotation: 1\n", "general.log_rotation"),
        ("server:\n", "server:\n  workers: 2\n", "server.workers"),
        (
            "  default_action:",
            "  default_acton: pass\n  default_action:",
            "filtering.default_acton",
        ),
        ("    logic:", "    not: 1\n    logic:", "filtering.conditions.not"),
        (
            "        operator:",
            "        op: 1\n        operator:",
            "filtering.conditions.rules[0].op",
        ),
        ("    mappings:\n", "    name: a\n    mappings:\n", "routes[0].name"),
    ],
)
def test_cfg_2_an_unknown_key_is_an_error_at_every_level(
    tmp_path: Path, old: str, new: str, place: str
) -> None:
    assert problems(tmp_path, with_line(old, new)) == [(place, "the key is unknown")]


def test_cfg_2_mapping_keys_are_data(tmp_path: Path) -> None:
    loaded = load(tmp_path, with_mapping('"any key: at all, ąę"'))
    assert list(loaded.routes[0].mappings) == ["any key: at all, ąę"]


@pytest.mark.parametrize(
    ("old", "new", "place"),
    [
        ("route_timeout: 2", "route_timeout: 0", "general.route_timeout"),
        ("route_timeout: 2", "route_timeout: 10.1", "general.route_timeout"),
        ("route_timeout: 2", "route_timeout: '2'", "general.route_timeout"),
        ("route_timeout: 2", "route_timeout: true", "general.route_timeout"),
        ("port: 8001", "port: 0", "server.port"),
        ("port: 8001", "port: 65536", "server.port"),
        ("port: 8001", "port: 80.0", "server.port"),
        ("port: 8001", "port: true", "server.port"),
        ("port: 8001", "threads: 0", "server.threads"),
        ("port: 8001", "log_level: INFO", "server.log_level"),
        ("port: 8001", "log_level: critical", "server.log_level"),
        ("port: 8001", "max_body_bytes: 0", "server.max_body_bytes"),
        ("port: 8001", "host: http://a", "server.host"),
        ("port: 8001", "host: ''", "server.host"),
        ("port: 8001", "allowed_hosts: flowbridge", "server.allowed_hosts"),
        ("port: 8001", "allowed_hosts: ['flowbridge:8000']", "server.allowed_hosts[0]"),
        ("port: 8001", "allowed_hosts: [a, '*']", "server.allowed_hosts[1]"),
        ("  port: 8001\n", "", "server"),
        ("default_action: drop", "default_action: forward", "filtering.default_action"),
        ("logic: AND", "logic: and", "filtering.conditions.logic"),
        ("operator: equals", "operator: matches", "filtering.conditions.rules[0].operator"),
        ("- field: type\n        operator", "- field: 5\n        operator", "filtering.conditions.rules[0].field"),
    ],
)  # fmt: skip
def test_cfg_3_a_value_outside_the_table_is_an_error(
    tmp_path: Path, old: str, new: str, place: str
) -> None:
    assert places(tmp_path, with_line(old, new)) == [place]


def test_cfg_3_values_at_the_edges_of_the_table_are_valid(tmp_path: Path) -> None:
    server = "port: 65535\n  host: '::1'\n  threads: 1\n  allowed_hosts: ['fd00::1', '[FD00::2]', My_Host, 192.0.2.7]"
    text = with_line("port: 8001", server).replace("route_timeout: 2", "route_timeout: 10")
    loaded = load(tmp_path, text)
    assert loaded.general.route_timeout == 10
    assert loaded.server.allowed_hosts == ["[fd00::1]", "[fd00::2]", "my_host", "192.0.2.7"]


@pytest.mark.parametrize("empty", ["routes: []\n", "routes: [{field: a, mappings: {}}]\n"])
def test_cfg_3_empty_routes_and_mappings_are_errors(tmp_path: Path, empty: str) -> None:
    text = re.sub(r"^routes:\n(?:[ -].*\n)+", empty, VALID, flags=re.MULTILINE)
    assert [message for _, message in problems(tmp_path, text)] == ["must not be empty"]


@pytest.mark.parametrize("operator", ["equals", "not_equals"])
@pytest.mark.parametrize(
    ("value", "read_as"),
    [("a", "a"), ("5", 5), ("2.5", 2.5), ("true", True), ("null", None), ("''", "")],
)
def test_cfg_3_an_equality_takes_any_single_value(
    tmp_path: Path, operator: str, value: str, read_as: object
) -> None:
    rule = load(tmp_path, with_rule(operator, value)).filtering.conditions.rules[0]
    assert rule.value == read_as
    assert type(rule.value) is type(read_as)


@pytest.mark.parametrize("operator", ["in", "contains_any"])
def test_cfg_3_a_list_operator_takes_a_list_of_single_values(tmp_path: Path, operator: str) -> None:
    rule = load(tmp_path, with_rule(operator, "[a, 5, 2.5, false, null]"))
    assert rule.filtering.conditions.rules[0].value == ["a", 5, 2.5, False, None]


@pytest.mark.parametrize("operator", ["less_than", "greater_than"])
def test_cfg_3_an_order_operator_takes_a_number(tmp_path: Path, operator: str) -> None:
    assert load(tmp_path, with_rule(operator, "-2.5")).filtering.conditions.rules[0].value == -2.5


@pytest.mark.parametrize(
    ("operator", "value"),
    [
        ("equals", "[a]"),
        ("not_equals", "{a: 1}"),
        ("in", "a"),
        ("in", "[]"),
        ("in", "[a, [b]]"),
        ("contains_any", "a"),
        ("contains_any", "[]"),
        ("contains_any", "[{a: 1}]"),
        ("less_than", "'5'"),
        ("less_than", "null"),
        ("greater_than", "true"),
        ("greater_than", "[5]"),
    ],
)
def test_cfg_3_a_value_that_does_not_suit_its_operator_is_an_error(
    tmp_path: Path, operator: str, value: str
) -> None:
    assert places(tmp_path, with_rule(operator, value)) == [RULE_VALUE]


@pytest.mark.parametrize("path", ["a", "a.b.c", "a-b.c d", "0.1x", "ż._", '"*"'])
def test_cfg_4_a_field_path_is_keys_joined_by_dots(tmp_path: Path, path: str) -> None:
    loaded = load(tmp_path, with_line("  - field: type\n    mapp", f"  - field: {path}\n    mapp"))
    assert loaded.routes[0].field == path.strip('"')


@pytest.mark.parametrize("path", ["''", ".", ".a", "a.", "a..b"])
def test_cfg_4_a_field_path_with_an_empty_key_is_an_error(tmp_path: Path, path: str) -> None:
    text = with_line("  - field: type\n    mapp", f"  - field: {path}\n    mapp")
    assert places(tmp_path, text) == ["routes[0].field"]


@pytest.mark.parametrize("key", ["404", "true", "null", "~", "1.5", "yes", "010", "1:30", "[a]"])
def test_cfg_5_a_mapping_key_that_is_not_text_is_an_error(tmp_path: Path, key: str) -> None:
    assert places(tmp_path, with_mapping(key)) == ["routes[0].mappings"]


@pytest.mark.parametrize("key", ["404", "true", "yes"])
def test_cfg_5_a_quoted_mapping_key_is_text(tmp_path: Path, key: str) -> None:
    assert list(load(tmp_path, with_mapping(f"'{key}'")).routes[0].mappings) == [key]


@pytest.mark.parametrize(
    "url",
    [
        "http://worker-a",
        "https://worker-a.example.net:8443/a/b?c=d&e",
        "HTTP://worker_a/%7Ea",
        "http://203.0.113.9/",
        "http://[2001:db8::1]:8080/",
        "http://worker-a/@user:x",
    ],
)
def test_cfg_6_absolute_http_urls_are_valid(tmp_path: Path, url: str) -> None:
    assert load(tmp_path, with_mapping("a", url)).routes[0].mappings == {"a": url}


@pytest.mark.parametrize(
    "url",
    [
        "worker-a.example.net/hook",
        "//worker-a/hook",
        "/hook",
        "ftp://worker-a/",
        "http:/worker-a/",
        "http://",
        "http:///hook",
        "http://:8080/",
        "http://worker-a:0/",
        "http://worker-a:70000/",
        "http://worker-a:x/",
        "http://worker..a/",
        "http://[2001:db8::1/",
        "'http://worker-a/a b'",
        "'http://worker-a/#part'",
        "http://worker-a/%zz",
        "http://worker-ą/",
        "''",
        "5",
        "[http://worker-a/]",
    ],
)
def test_cfg_6_anything_else_is_an_error(tmp_path: Path, url: str) -> None:
    assert places(tmp_path, with_mapping("a", url)) == ["routes[0].mappings.a"]


@pytest.mark.parametrize("user", ["user:canary", "canary", "", ":"])
def test_cfg_6_a_url_with_user_information_is_an_error(tmp_path: Path, user: str) -> None:
    ((place, message),) = problems(tmp_path, with_mapping("a", f"http://{user}@worker-a/"))
    assert place == "routes[0].mappings.a"
    assert "user information" in message


@pytest.mark.parametrize("scheme", ["http", "ftp"])
def test_cfg_6_the_message_does_not_repeat_the_url(tmp_path: Path, scheme: str) -> None:
    ((_, message),) = problems(tmp_path, with_mapping("a", f"{scheme}://user:canary@worker-a/"))
    assert "canary" not in message


@pytest.mark.parametrize(
    ("old", "new", "place"),
    [
        ("general:\n", "general: {}\ngeneral:\n", "general"),
        ("  port: 8001\n", "  port: 8001\n  port: 8001\n", "server.port"),
        ("    mappings:\n", "    mappings:\n      task.completed: http://b/\n", 'routes[0].mappings["task.completed"]'),
    ],
)  # fmt: skip
def test_cfg_7_a_repeated_key_is_an_error(tmp_path: Path, old: str, new: str, place: str) -> None:
    assert problems(tmp_path, with_line(old, new)) == [(place, "the key is repeated")]


@pytest.mark.parametrize("number", [".nan", ".inf", "-.INF", "1e999"])
def test_cfg_7_a_number_that_is_not_finite_is_an_error(tmp_path: Path, number: str) -> None:
    expected = "the number is not finite"
    assert problems(tmp_path, with_rule("equals", number)) == [(RULE_VALUE, expected)]
    timeout = with_line("route_timeout: 2", f"route_timeout: {number}")
    assert problems(tmp_path, timeout) == [("general.route_timeout", expected)]


YAML_1_1_ONLY = [
    *("yes", "Yes", "YES", "no", "NO", "on", "On", "off", "OFF", "y", "N"),
    *("010", "-010", "08", "1:30", "1:30.5", "1_000", "0b11", "-0x1F"),
]


@pytest.mark.parametrize("scalar", YAML_1_1_ONLY)
def test_cfg_7_a_rule_value_that_only_yaml_1_1_takes_for_another_type_is_an_error(
    tmp_path: Path, scalar: str
) -> None:
    assert places(tmp_path, with_rule("equals", scalar)) == [RULE_VALUE]
    assert places(tmp_path, with_rule("in", f"[a, {scalar}]")) == [f"{RULE_VALUE}[1]"]


@pytest.mark.parametrize("scalar", YAML_1_1_ONLY)
def test_cfg_7_the_same_value_in_quotes_is_text(tmp_path: Path, scalar: str) -> None:
    rule = load(tmp_path, with_rule("equals", f'"{scalar}"')).filtering.conditions.rules[0]
    assert rule.value == scalar


@pytest.mark.parametrize(
    ("scalar", "read_as"),
    [("1e3", 1000.0), ("0x1F", 31), ("0o17", 15), ("+12", 12), ("2026-01-01", "2026-01-01")],
)
def test_cfg_7_other_rule_values_mean_what_they_do_in_yaml_1_2(
    tmp_path: Path, scalar: str, read_as: object
) -> None:
    rule = load(tmp_path, with_rule("equals", scalar)).filtering.conditions.rules[0]
    assert rule.value == read_as


def test_cfg_7_outside_rule_values_such_a_word_is_text(tmp_path: Path) -> None:
    text = with_line("port: 8001", "allowed_hosts: [no, on]")
    text = text.replace("  - field: type\n    mapp", "  - field: y\n    mapp")
    loaded = load(tmp_path, text)
    assert loaded.server.allowed_hosts == ["no", "on"]
    assert loaded.routes[0].field == "y"


def test_run_5_every_problem_is_reported_at_once_with_its_line_and_column(tmp_path: Path) -> None:
    text = with_line("route_timeout: 2", "route_timeout: 20").replace("8001", "99999")
    with pytest.raises(InvalidConfig) as caught:
        load(tmp_path, text)
    found = [(render_path(p.path), p.line, p.column) for p in caught.value.problems]
    assert found == [("general.route_timeout", 2, 18), ("server.port", 4, 9)]


@pytest.mark.parametrize(
    ("text", "line", "column"),
    [
        ("a: [1,\n b: }", 2, 5),
        ("a: 1\n b: 2", 2, 3),
        ("a: 1\n\tb: 2", 2, 1),
        ("a: 1\n---\nb: 2", 2, 1),
        ("a: *nothing", 1, 4),
        ("ab: 1\nc: \x07", 2, 4),
        ("ab: 1\nc: ż".encode("cp1250"), 2, 4),
    ],
)
def test_run_5_a_file_that_is_not_yaml_is_reported_with_its_line_and_column(
    tmp_path: Path, text: str | bytes, line: int, column: int
) -> None:
    with pytest.raises(InvalidConfig) as caught:
        load(tmp_path, text)
    problem = caught.value.problems[0]
    assert (problem.path, problem.line, problem.column) == ((), line, column)


@pytest.mark.parametrize("text", ["", "# nothing\n", "[]", "text", "null"])
def test_run_5_a_document_that_is_not_a_mapping_is_an_error(tmp_path: Path, text: str) -> None:
    assert problems(tmp_path, text) == [("", "must be a mapping")]


def test_run_5_a_file_that_cannot_be_read_is_an_error(tmp_path: Path) -> None:
    for path, reason in [(tmp_path / "none.yaml", "No such file"), (tmp_path, "Is a directory")]:
        with pytest.raises(InvalidConfig, match=reason):
            config.load(path)


def test_run_7_environment_variables_are_not_expanded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUEUE", "expanded")
    rule = load(tmp_path, with_rule("in", "['$QUEUE', '${QUEUE}']")).filtering.conditions.rules[0]
    assert rule.value == ["$QUEUE", "${QUEUE}"]


def test_cfg_7_an_escape_that_writes_half_a_character_is_an_error(tmp_path: Path) -> None:
    assert places(tmp_path, with_rule("equals", r'"\ud83d\ude00"')) == [RULE_VALUE]
    assert places(tmp_path, with_mapping(r'"\ud83d"')) == ["routes[0].mappings"]


@pytest.mark.parametrize("value", ["!!binary aGk=", "!custom x", "!!bool yes", "!!int x"])
def test_cfg_7_a_tag_that_the_value_does_not_suit_is_an_error(tmp_path: Path, value: str) -> None:
    assert places(tmp_path, with_rule("equals", value)) == [RULE_VALUE]


def test_run_5_an_alias_to_a_value_that_contains_it_is_an_error(tmp_path: Path) -> None:
    assert places(tmp_path, "general: &x\n  - *x") == ["general[0]"]


def test_cfg_7_aliases_are_followed(tmp_path: Path) -> None:
    text = textwrap.dedent(
        """\
        general: {route_timeout: 1}
        filtering:
          conditions:
            logic: OR
            rules:
              - {field: &path a.b, operator: equals, value: 1}
              - {field: *path, operator: equals, value: 2}
        routes: [{field: *path, mappings: {c: "http://worker-a/"}}]
        """
    )
    assert load(tmp_path, text).routes[0].field == "a.b"
