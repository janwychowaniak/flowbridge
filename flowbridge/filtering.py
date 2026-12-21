"""Decides whether an event goes on to routing (section 5 of the spec)."""

from flowbridge.config import Filtering, Rule
from flowbridge.events import Event, FieldNote, Json, Missing, json_type, read_field


def passes(filtering: Filtering, event: Event) -> tuple[bool, list[FieldNote]]:
    """Tells whether the event passes, with a note for every field that could not be compared."""
    notes: list[FieldNote] = []
    rules = filtering.conditions.rules
    combine = all if filtering.conditions.logic == "AND" else any
    # Without rules there is no rule set to pass, so default_action decides (FLT-3).
    rule_set_passes = bool(rules) and combine(_is_true(rule, event, notes) for rule in rules)
    return rule_set_passes or filtering.default_action == "pass", notes


def _is_true(rule: Rule, event: Event, notes: list[FieldNote]) -> bool:
    value = read_field(event, rule.field)
    if isinstance(value, Missing):
        notes.append(FieldNote(rule.field, "missing"))
        return False
    if not _is_comparable(rule, value):
        notes.append(FieldNote(rule.field, "type_mismatch", value))
    match rule.operator:
        case "equals":
            return _equal(value, rule.value)
        case "not_equals":
            return not _equal(value, rule.value)
        case "in":
            return _is_among(value, rule.value)
        case "contains_any":
            return _contains_any(value, rule.value)
        case "less_than":
            return _is_number(value) and value < rule.value
        case "greater_than":
            return _is_number(value) and value > rule.value


def _is_comparable(rule: Rule, value: Json) -> bool:
    """Tells whether the rule can be about such a value; null may be compared with anything."""
    match rule.operator:
        case "less_than" | "greater_than":
            return _is_number(value)
        case "contains_any":
            return isinstance(value, str | list)
        case "equals" | "not_equals" | "in":
            operands = rule.value if rule.operator == "in" else [rule.value]
            return value is None or any(
                operand is None or json_type(operand) == json_type(value) for operand in operands
            )


def _equal(value: Json, other: Json) -> bool:
    """Compares by JSON type (FLT-8); Python alone would take true for 1."""
    return json_type(value) == json_type(other) and value == other


def _is_among(value: Json, others: list[Json]) -> bool:
    return any(_equal(value, other) for other in others)


def _contains_any(value: Json, wanted: list[Json]) -> bool:
    if isinstance(value, str):
        return any(isinstance(item, str) and item in value for item in wanted)
    if isinstance(value, list):
        return any(_is_among(item, value) for item in wanted)
    return False


def _is_number(value: Json) -> bool:
    return json_type(value) == "number"
