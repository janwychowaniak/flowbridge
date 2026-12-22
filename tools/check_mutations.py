"""Checks that the tests catch defects: every deliberate one below has to make its test fail.

    python -m tools.check_mutations [WORD...]

Each defect is put into a copy of the project, and the test that should notice it runs there. The
same tests first run in an unchanged copy, where they have to pass. Words select the defects whose
requirement or file contains one of them.

A defect counts as caught whenever its test fails, also because of a slip in the defect itself,
such as a misspelt name. So look once at why the test of a new defect fails.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).parents[1]
COPIED = ("flowbridge", "tests", "tools", "docs", "pyproject.toml")
TESTS_FAILED = 1  # pytest's exit code; the others mean that the tests did not run


@dataclass(frozen=True)
class Defect:
    """A wrong piece of code, the requirement it breaks and the test that notices it."""

    requirement: str
    file: str
    right: str
    wrong: str
    test: str


UNIT = "tests/unit/test_"
ACCEPTANCE = "tests/acceptance/test_"

DEFECTS = [
    # Filtering
    Defect(
        "FLT-1",
        "filtering.py",
        'all if filtering.conditions.logic == "AND" else any',
        'any if filtering.conditions.logic == "AND" else all',
        UNIT + "filtering.py::test_flt_1_and_needs_every_rule_and_or_needs_one",
    ),
    Defect(
        "FLT-2",
        "filtering.py",
        'rule_set_passes or filtering.default_action == "pass"',
        "rule_set_passes",
        UNIT
        + "filtering.py::test_flt_2_the_default_action_decides_when_the_rule_set_does_not_pass",
    ),
    Defect(
        "FLT-3",
        "filtering.py",
        "bool(rules) and combine(",
        "combine(",
        UNIT + "filtering.py::test_flt_3_an_empty_rule_list_applies_the_default_action",
    ),
    Defect(
        "FLT-4",
        "filtering.py",
        'FieldNote(rule.field, "missing"))\n        return False',
        'FieldNote(rule.field, "missing"))\n        return rule.operator == "not_equals"',
        UNIT + "filtering.py::test_flt_4_flt_6_a_missing_field_makes_every_rule_false",
    ),
    Defect(
        "FLT-5",
        "events.py",
        "key not in value:",
        "value.get(key) is None:",
        UNIT + "filtering.py::test_flt_5_null_is_a_value",
    ),
    Defect(
        "FLT-7",
        "app.py",
        "if not passes:",
        "if False:",
        ACCEPTANCE + "deciding.py::test_flt_7_a_dropped_event_is_not_forwarded",
    ),
    Defect(
        "FLT-8",
        "filtering.py",
        "json_type(value) == json_type(other) and value == other",
        "value == other",
        UNIT + "filtering.py::test_flt_8_different_values",
    ),
    Defect(
        "FLT-8",
        "filtering.py",
        "json_type(value) == json_type(other) and value == other",
        "str(value) == str(other)",
        UNIT + "filtering.py::test_flt_8_different_values",
    ),
    Defect(
        "FLT-9",
        "filtering.py",
        "value < rule.value",
        "value <= rule.value",
        UNIT + "filtering.py::test_flt_9_the_order_operators_compare_numbers",
    ),
    Defect(
        "FLT-9",
        "filtering.py",
        "value > rule.value",
        "value >= rule.value",
        UNIT + "filtering.py::test_flt_9_the_order_operators_compare_numbers",
    ),
    Defect(
        "FLT-9",
        "filtering.py",
        "item in value for item in wanted",
        "item == value for item in wanted",
        UNIT + "filtering.py::test_flt_9_contains_any_looks_for_text_in_text",
    ),
    # Routing
    Defect(
        "RTE-1",
        "routing.py",
        "in enumerate(routes):",
        "in reversed(list(enumerate(routes))):",
        UNIT + "routing.py::test_rte_1_the_first_route_that_yields_a_destination_wins",
    ),
    Defect(
        "RTE-2",
        "routing.py",
        "elif key in route.mappings:",
        "elif (key := key.strip().lower()) in route.mappings:",
        UNIT + "routing.py::test_rte_2_text_is_looked_up_exactly",
    ),
    Defect(
        "RTE-2",
        "routing.py",
        "isinstance(value, int) and not isinstance(value, bool)",
        "isinstance(value, int)",
        UNIT + "routing.py::test_rte_2_any_other_value_yields_no_destination",
    ),
    Defect(
        "RTE-2",
        "routing.py",
        "isinstance(value, int) and not isinstance(value, bool)",
        "isinstance(value, float)",
        UNIT + "routing.py::test_rte_2_any_other_value_yields_no_destination",
    ),
    Defect(
        "RTE-3",
        "app.py",
        'jsonify({"result": "unrouted", "request_id": visit.request_id})',
        'jsonify({"result": "unrouted", "request_id": visit.request_id}), 404',
        ACCEPTANCE + "deciding.py::test_rte_3_an_unrouted_event_is_counted_and_logged_as_a_warning",
    ),
    # Accepting
    Defect(
        "ACC-1",
        "app.py",
        "if not _JSON_MEDIA_TYPE.fullmatch(media_type):",
        "if False:",
        ACCEPTANCE + "accepting.py::test_acc_1_other_media_types_are_refused",
    ),
    Defect(
        "ACC-3",
        "app.py",
        "    if len(body) > limit:\n        raise too_large\n",
        "",
        ACCEPTANCE + "accepting.py::test_acc_3_a_larger_body_is_refused",
    ),
    Defect(
        "ACC-4",
        "app.py",
        'headers.has_passed_flowbridge(environ.get("HTTP_VIA", ""))',
        "False",
        ACCEPTANCE + "accepting.py::test_acc_4_a_request_that_has_passed_flowbridge_is_refused",
    ),
    Defect(
        "ACC-5",
        "events.py",
        "depth > MAX_DEPTH",
        "depth > MAX_DEPTH + 1",
        UNIT + "events.py::test_acc_5_nesting_ends_at_64_levels",
    ),
    Defect(
        "ACC-5",
        "events.py",
        "if len(result) != len(members):",
        "if False:",
        UNIT + "events.py::test_acc_5_a_repeated_member_name_is_refused",
    ),
    Defect(
        "HTTP-2",
        "server.py",
        '"worker_class": Worker',
        '"worker_class": "gthread"',
        ACCEPTANCE + "http.py::test_http_2_health_answers_within_100_ms_beside_callers_that_dawdle",
    ),
    Defect(
        "HTTP-8",
        "app.py",
        "if host not in hosts:",
        "if False:",
        ACCEPTANCE + "http.py::test_http_8_other_hosts_are_misdirected_on_every_path",
    ),
    # Forwarding
    Defect(
        "FWD-1",
        "app.py",
        "forward(destination.url, fields, body,",
        'forward(destination.url, fields, __import__("json").dumps(event).encode(),',
        ACCEPTANCE + "forwarding.py::test_fwd_1_the_body_arrives_byte_for_byte",
    ),
    Defect(
        "FWD-2",
        "forwarding.py",
        '{"User-Agent": SKIP_HEADER, "Accept-Encoding": SKIP_HEADER}',
        "{}",
        ACCEPTANCE + "forwarding.py::test_fwd_2_nothing_but_the_listed_fields_is_added",
    ),
    Defect(
        "FWD-2",
        "headers.py",
        "not in HOP_BY_HOP | named",
        "not in HOP_BY_HOP",
        UNIT + "headers.py::test_fwd_2_fields_that_connection_names_are_removed",
    ),
    Defect(
        "FWD-2",
        "headers.py",
        '", ".join([*passed_through, VIA])',
        "VIA",
        UNIT + "headers.py::test_fwd_2_via_gets_flowbridge_last",
    ),
    Defect(
        "FWD-3",
        "app.py",
        'return f"{self.caller_request_id}.{self.request_id}"',
        "return self.caller_request_id",
        ACCEPTANCE + "forwarding.py::test_fwd_3_the_callers_id_goes_before_it",
    ),
    Defect(
        "FWD-6",
        "forwarding.py",
        "exchange.join(timeout)",
        "exchange.join()",
        UNIT + "forwarding.py::test_fwd_6_a_destination_that_answers_byte_by_byte",
    ),
    Defect(
        "FWD-6",
        "forwarding.py",
        "        exchange.hang_up()\n",
        "",
        UNIT + "forwarding.py::test_fwd_6_a_destination_that_answers_byte_by_byte",
    ),
    Defect(
        "FWD-6",
        "forwarding.py",
        "            if self._is_over:\n",
        "            if False:\n",
        UNIT + "forwarding.py::test_fwd_6_a_name_that_takes_too_long_to_resolve",
    ),
    Defect(
        "FWD-6",
        "app.py",
        "timed_out = isinstance(error, DestinationTimeout)",
        "timed_out = False",
        ACCEPTANCE + "forwarding.py::test_fwd_6_a_destination_that_takes_too_long_gives_504",
    ),
    Defect(
        "FWD-7",
        "forwarding.py",
        "if self._lines.has_ended:",
        "if False:",
        UNIT + "forwarding.py::test_fwd_7_a_connection_that_closes_before_a_full_response",
    ),
    Defect(
        "FWD-8",
        "forwarding.py",
        "adapter = _Adapter()",
        "adapter = _Adapter(max_retries=urllib3.Retry(1, allowed_methods=None))",
        UNIT + "forwarding.py::test_fwd_8_every_exchange_is_a_single_attempt_on_its_own_connection",
    ),
    # Responses
    Defect(
        "RSP-1",
        "app.py",
        'status = f"{reply.status} ',
        'status = f"200 ',
        ACCEPTANCE + "responses.py::test_rsp_1_any_status_comes_back_with_its_body",
    ),
    Defect(
        "RSP-1",
        "forwarding.py",
        "raw.read(decode_content=False)",
        "raw.read(decode_content=True)",
        ACCEPTANCE + "responses.py::test_rsp_1_a_coded_body_comes_back_undecoded",
    ),
    Defect(
        "RSP-1",
        "app.py",
        "Headers(headers.for_the_caller(reply.fields, request_id))",
        "Headers(dict(headers.for_the_caller(reply.fields, request_id)))",
        ACCEPTANCE + "responses.py::test_rsp_1_the_fields_come_back_with_repeated_ones",
    ),
    Defect(
        "RSP-1",
        "app.py",
        "    def get_wsgi_headers(self, environ: dict[str, Any]) -> Headers:\n"
        "        return self.headers\n",
        "",
        ACCEPTANCE + "responses.py::test_rsp_1_a_status_without_a_body_comes_back",
    ),
    # Statistics and the log
    Defect(
        "STA-2",
        "app.py",
        "stats.count(*counters)",
        "[stats.count(name) for name in counters if not __import__('time').sleep(0.01)]",
        ACCEPTANCE + "statistics.py::test_sta_2_the_counters_add_up_at_every_moment",
    ),
    Defect(
        "LOG-5",
        "forwarding.py",
        "_describe(root))",
        "str(error))",
        ACCEPTANCE + "logging.py::test_log_5_nothing_secret_is_logged_even_at_debug",
    ),
]


def main(words: list[str]) -> int:
    chosen = [
        defect
        for defect in DEFECTS
        if not words or any(word in f"{defect.requirement} {defect.file}" for word in words)
    ]
    with tempfile.TemporaryDirectory() as folder:
        control = run(Path(folder) / "control", sorted({defect.test for defect in chosen}))
        if control.returncode != 0:
            print("the tests do not pass without any defect:\n", control.stdout)
            return 1
        with ThreadPoolExecutor(os.cpu_count()) as pool:
            places = [Path(folder) / str(number) for number in range(len(chosen))]
            verdicts = list(pool.map(judge, chosen, places))
    for defect, verdict in zip(chosen, verdicts, strict=True):
        print(f"{verdict:9} {defect.requirement:7} {defect.file}: {defect.wrong.strip()[:60]!r}")
    caught = verdicts.count("caught")
    print(f"{caught} of {len(chosen)} defects caught")
    return 0 if caught == len(chosen) else 1


def judge(defect: Defect, place: Path) -> str:
    result = run(place, [defect.test], defect)
    if result.returncode == TESTS_FAILED:
        return "caught"
    return "SURVIVED" if result.returncode == 0 else "NOT RUN"


def run(
    place: Path, tests: list[str], defect: Defect | None = None
) -> subprocess.CompletedProcess[str]:
    """Runs tests in a copy of the project, with the defect if there is one."""
    place.mkdir()
    for name in COPIED:
        source = ROOT / name
        if source.is_dir():
            ignored = shutil.ignore_patterns("__pycache__")
            shutil.copytree(source, place / name, ignore=ignored)
        else:
            shutil.copy(source, place / name)
    if defect:
        file = place / "flowbridge" / defect.file
        code = file.read_text(encoding="utf-8")
        if code.count(defect.right) != 1:
            raise SystemExit(f"{defect.file} does not hold {defect.right!r} exactly once")
        file.write_text(code.replace(defect.right, defect.wrong), encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *tests],
        cwd=place,
        # The installed package is the original, and the copy has to come before it. The tests
        # must not test an image either, because it holds no defect.
        env={
            **{name: value for name, value in os.environ.items() if name != "FLOWBRIDGE_IMAGE"},
            "PYTHONPATH": str(place),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        check=False,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
