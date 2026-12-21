"""The requirement check itself: it has to notice what it is for."""

from tools.check_requirements import (
    check,
    listed,
    named_requirements,
    passed_tests,
    requirements,
)

SPECIFICATION = """\
- **ABC-1** One.
- **ABC-2** Two; see ABC-9.
- **XYZ-1** Three.
"""
REPORT = """\
<testsuites><testsuite>
  <testcase classname="tests.unit.test_a" name="test_abc_1_abc_2_both[x]"/>
  <testcase classname="tests.unit.test_a" name="test_xyz_1_skipped"><skipped/></testcase>
  <testcase classname="tests.unit.test_a" name="test_xyz_1_failed"><failure/></testcase>
  <testcase classname="tests.unit.test_a" name="test_xyz_1_broken"><error/></testcase>
</testsuite></testsuites>
"""
REQUIRED = ["ABC-1", "ABC-2", "XYZ-1"]
TESTS = [("tests.unit.test_a", "test_abc_1_abc_2_both[x]")]


def test_requirements_are_read_from_the_specification() -> None:
    assert requirements(SPECIFICATION) == REQUIRED


def test_the_list_of_deferred_requirements_can_have_comments() -> None:
    assert listed("# why\n\nABC-1\n XYZ-1\n") == ["ABC-1", "XYZ-1"]


def test_only_tests_that_passed_count() -> None:
    assert passed_tests(REPORT) == TESTS


def test_a_test_names_requirements_at_the_start_of_its_name() -> None:
    assert named_requirements("test_abc_1_abc_2_both[x_3_]") == ["ABC-1", "ABC-2"]
    assert named_requirements("test_something_with_64_levels") == []


def test_everything_covered_or_deferred_is_fine() -> None:
    assert check(REQUIRED, ["XYZ-1"], TESTS) == []


def test_every_kind_of_gap_is_reported() -> None:
    assert check(REQUIRED, [], TESTS) == ["XYZ-1 has no passing test"]
    (stale,) = check(REQUIRED, ["XYZ-1", "ABC-1"], TESTS)
    assert stale.startswith("ABC-1 is deferred but has a test")
    assert check(["ABC-1", "ABC-2"], ["XYZ-1"], TESTS) == [
        "XYZ-1 is deferred but not in the specification"
    ]
    (unknown,) = check(["ABC-1"], [], TESTS)
    assert unknown.endswith("names ABC-2, which is not in the specification")
    assert check([*REQUIRED, "ABC-1"], ["XYZ-1"], TESTS) == [
        "the specification uses an identifier twice"
    ]


def test_a_test_without_a_requirement_is_reported_unless_it_is_about_the_tools() -> None:
    nameless = [("tests.unit.test_a", "test_x"), ("tests.tools.test_b", "test_y")]
    assert check(REQUIRED, ["XYZ-1"], [*TESTS, *nameless]) == [
        "tests.unit.test_a::test_x names no requirement"
    ]
