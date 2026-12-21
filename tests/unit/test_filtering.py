"""Filtering (section 5): how rules combine and what every operator means."""

import itertools
from typing import Any

import pytest

from flowbridge import filtering
from flowbridge.config import Filtering
from flowbridge.events import FieldNote


def passes(event: dict[str, Any], rules: list[dict[str, Any]], **options: str) -> bool:
    return decide(event, rules, **options)[0]


def decide(
    event: dict[str, Any],
    rules: list[dict[str, Any]],
    logic: str = "AND",
    default_action: str = "drop",
) -> tuple[bool, list[FieldNote]]:
    conditions = {"logic": logic, "rules": rules}
    configured = Filtering.model_validate(
        {"default_action": default_action, "conditions": conditions}
    )
    return filtering.passes(configured, event)


def is_true(value: Any, operator: str, operand: Any) -> bool:
    """Whether a single rule is true for a field with this value."""
    return passes({"f": value}, [{"field": "f", "operator": operator, "value": operand}])


TRUE = {"field": "a", "operator": "equals", "value": 1}
FALSE = {"field": "a", "operator": "equals", "value": 2}


@pytest.mark.parametrize("rules", list(itertools.product([TRUE, FALSE], repeat=3)))
def test_flt_1_and_needs_every_rule_and_or_needs_one(rules: tuple[dict[str, Any], ...]) -> None:
    results = [rule is TRUE for rule in rules]
    assert passes({"a": 1}, list(rules), logic="AND") is all(results)
    assert passes({"a": 1}, list(rules), logic="OR") is any(results)


@pytest.mark.parametrize("logic", ["AND", "OR"])
def test_flt_2_the_default_action_decides_when_the_rule_set_does_not_pass(logic: str) -> None:
    assert not passes({"a": 1}, [FALSE], logic=logic, default_action="drop")
    assert passes({"a": 1}, [FALSE], logic=logic, default_action="pass")
    assert passes({"a": 1}, [TRUE], logic=logic, default_action="drop")


@pytest.mark.parametrize("logic", ["AND", "OR"])
def test_flt_3_an_empty_rule_list_applies_the_default_action(logic: str) -> None:
    assert not passes({"a": 1}, [], logic=logic, default_action="drop")
    assert passes({"a": 1}, [], logic=logic, default_action="pass")


OPERANDS = {
    "equals": None,
    "not_equals": "x",
    "in": ["x", None],
    "contains_any": ["x", None],
    "less_than": 1,
    "greater_than": 1,
}


@pytest.mark.parametrize("operator", OPERANDS)
@pytest.mark.parametrize("path", ["missing", "a.missing", "a.b.c"])
def test_flt_4_flt_6_a_missing_field_makes_every_rule_false(operator: str, path: str) -> None:
    rule = {"field": path, "operator": operator, "value": OPERANDS[operator]}
    assert not passes({"a": {"b": None}}, [rule])


def test_flt_4_other_rules_still_count_when_a_field_is_missing() -> None:
    missing = {"field": "missing", "operator": "not_equals", "value": 1}
    assert passes({"a": 1}, [missing, TRUE], logic="OR")
    assert not passes({"a": 1}, [missing, TRUE], logic="AND")


def test_flt_5_null_is_a_value() -> None:
    assert is_true(None, "not_equals", "x")
    assert is_true(None, "equals", None)
    assert is_true(None, "in", ["x", None])
    assert not is_true(None, "not_equals", None)
    assert not is_true(None, "equals", "x")
    assert not is_true(None, "in", ["x", "null", 0, False])


@pytest.mark.parametrize(
    ("value", "operand"),
    [
        ("a", "a"),
        ("", ""),
        ("ż", "ż"),
        (5, 5),
        (5, 5.0),
        (2.0, 2),
        (0, -0.0),
        (2**53 + 1, 2**53 + 1),
        (True, True),
        (False, False),
        (None, None),
    ],
    ids=repr,
)
def test_flt_8_equal_values(value: Any, operand: Any) -> None:
    assert is_true(value, "equals", operand)
    assert is_true(value, "in", ["other", operand])
    assert is_true([value], "contains_any", ["other", operand])
    assert not is_true(value, "not_equals", operand)


@pytest.mark.parametrize(
    ("value", "operand"),
    [
        ("a", "A"),
        ("a", "a "),
        ("a", "ab"),
        ("5", 5),
        (5, "5"),
        ("5", 5.0),
        (True, 1),
        (1, True),
        (False, 0),
        (0, False),
        (1.0, True),
        ("true", True),
        (None, 0),
        (None, False),
        (None, ""),
        ("null", None),
        (2**53 + 1, 2.0**53),
        ([], ""),
        ([5], 5),
        ({}, None),
        ({"a": 1}, "a"),
    ],
    ids=repr,
)
def test_flt_8_different_values(value: Any, operand: Any) -> None:
    assert not is_true(value, "equals", operand)
    assert not is_true(value, "in", ["other", operand])
    assert is_true(value, "not_equals", operand)


def test_flt_9_contains_any_looks_for_text_in_text() -> None:
    assert is_true("task.completed", "contains_any", ["failed", "comp"])
    assert is_true("task", "contains_any", ["task"])
    assert not is_true("task.completed", "contains_any", ["Task", "completed."])
    assert not is_true("task 5", "contains_any", [5])
    assert not is_true("true", "contains_any", [True, None])


def test_flt_9_contains_any_looks_for_elements_in_a_list() -> None:
    assert is_true(["a", 5, None, True], "contains_any", ["x", 5])
    assert is_true(["a", 5, None, True], "contains_any", [None])
    assert not is_true(["ab"], "contains_any", ["a"])
    assert not is_true([["a"], {"a": 1}], "contains_any", ["a", 1])
    assert not is_true([1], "contains_any", [True, "1"])
    assert not is_true([], "contains_any", ["a", None])


def test_flt_9_the_order_operators_compare_numbers() -> None:
    assert is_true(3, "less_than", 5)
    assert is_true(3, "less_than", 3.5)
    assert is_true(-1.5, "less_than", 0)
    assert not is_true(5, "less_than", 5)
    assert not is_true(6, "less_than", 5)
    assert is_true(6, "greater_than", 5)
    assert is_true(5.01, "greater_than", 5)
    assert not is_true(5, "greater_than", 5)
    assert not is_true(4, "greater_than", 5)


@pytest.mark.parametrize("value", ["3", "", True, False, None, [3], [], {"a": 3}, {}])
def test_flt_9_the_order_operators_are_false_for_other_types(value: Any) -> None:
    assert not is_true(value, "less_than", 5)
    assert not is_true(value, "greater_than", -5)


@pytest.mark.parametrize("value", [5, 5.5, True, None, {"a": 1}])
def test_flt_9_contains_any_is_false_for_other_types(value: Any) -> None:
    assert not is_true(value, "contains_any", ["a", 1, 5, 5.5, True, None])


@pytest.mark.parametrize(
    ("event", "operator", "operand", "note"),
    [
        ({}, "equals", 1, FieldNote("f", "missing")),
        ({"f": "5"}, "equals", 5, FieldNote("f", "type_mismatch", "5")),
        ({"f": "5"}, "not_equals", 5, FieldNote("f", "type_mismatch", "5")),
        ({"f": 5}, "in", ["5", True], FieldNote("f", "type_mismatch", 5)),
        ({"f": 5}, "contains_any", ["5"], FieldNote("f", "type_mismatch", 5)),
        ({"f": "5"}, "less_than", 6, FieldNote("f", "type_mismatch", "5")),
        ({"f": None}, "greater_than", 6, FieldNote("f", "type_mismatch", None)),
        ({"f": 5}, "equals", 6, None),
        ({"f": None}, "equals", 6, None),
        ({"f": "x"}, "not_equals", None, None),
        ({"f": "x"}, "in", [1, "y"], None),
        ({"f": "x"}, "contains_any", ["y"], None),
    ],
)
def test_log_4_missing_fields_and_type_mismatches_are_noted(
    event: dict[str, Any], operator: str, operand: Any, note: FieldNote | None
) -> None:
    _, notes = decide(event, [{"field": "f", "operator": operator, "value": operand}])
    assert notes == ([note] if note else [])
