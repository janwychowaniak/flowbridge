"""Checks that every requirement of the specification has a passing test that names it.

    pytest --junitxml=report.xml
    python -m tools.check_requirements report.xml

A test names requirements at the start of its name: `test_flt_4_flt_6_a_missing_field` names FLT-4
and FLT-6. Several reports can be given when the tests ran in parts.
"""

import re
import sys
from collections.abc import Iterable
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).parents[1]
SPECIFICATION = ROOT / "docs" / "spec.md"
DEFERRED = ROOT / "tests" / "deferred_requirements.txt"
# The tests of these tools have no requirement to name.
EXEMPT = "tests.tools."


def main(reports: list[str]) -> int:
    if not reports:
        print("usage: python -m tools.check_requirements REPORT.xml...", file=sys.stderr)
        return 2
    tests = [test for report in reports for test in passed_tests(Path(report).read_text())]
    required = requirements(SPECIFICATION.read_text(encoding="utf-8"))
    deferred = listed(DEFERRED.read_text(encoding="utf-8"))
    problems = check(required, deferred, tests)
    for problem in problems:
        print(problem)
    if not problems:
        done = len(set(required) - set(deferred))
        print(f"{done} requirements have a passing test, {len(deferred)} are deferred")
    return 1 if problems else 0


def requirements(specification: str) -> list[str]:
    return re.findall(r"^- \*\*([A-Z]+-\d+)\*\*", specification, re.MULTILINE)


def listed(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip() and line[0] != "#"]


def passed_tests(report: str) -> list[tuple[str, str]]:
    """The module and the name of every test that ran and passed, from pytest's XML report."""
    return [
        (case.get("classname", ""), case.get("name", ""))
        for case in ElementTree.fromstring(report).iter("testcase")
        if not any(child.tag in {"failure", "error", "skipped"} for child in case)
    ]


def named_requirements(test: str) -> list[str]:
    prefix = re.match(r"test_((?:[a-z]+_\d+_)+)", test)
    return [
        f"{section.upper()}-{number}"
        for section, number in re.findall(r"([a-z]+)_(\d+)_", prefix[1] if prefix else "")
    ]


def check(required: list[str], deferred: list[str], tests: Iterable[tuple[str, str]]) -> list[str]:
    """Returns everything that is wrong, one line each."""
    problems = []
    named: dict[str, str] = {}
    for module, test in tests:
        if module.startswith(EXEMPT):
            continue
        names = named_requirements(test)
        if not names:
            problems.append(f"{module}::{test} names no requirement")
        named |= dict.fromkeys(names, f"{module}::{test}")
    if len(set(required)) != len(required):
        problems.append("the specification uses an identifier twice")
    problems += [
        f"{name} has no passing test" for name in required if name not in {*named, *deferred}
    ]
    problems += [
        f"{name} is deferred but has a test: {named[name]}" for name in deferred if name in named
    ]
    problems += [
        f"{test} names {name}, which is not in the specification"
        for name, test in named.items()
        if name not in required
    ]
    problems += [
        f"{name} is deferred but not in the specification"
        for name in deferred
        if name not in required
    ]
    return problems


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
