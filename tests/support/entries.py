"""Reads what a test made FlowBridge log in the test's own process."""

import json
from typing import Any

import pytest


def written(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    """The entries on stdout so far.

    Call `logs.set_up` in the test itself: pytest changes stdout between fixtures and the test.
    """
    captured = capsys.readouterr()
    assert captured.err == ""
    return [json.loads(line) for line in captured.out.splitlines()]
