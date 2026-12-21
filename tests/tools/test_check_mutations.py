"""The mutation check itself: it has to tell a caught defect from one that nobody notices."""

from dataclasses import replace
from pathlib import Path

import pytest

from tools.check_mutations import Defect, judge

CAUGHT = Defect(
    "FLT-3",
    "filtering.py",
    "bool(rules) and combine(",
    "combine(",
    "tests/unit/test_filtering.py::test_flt_3_an_empty_rule_list_applies_the_default_action",
)


@pytest.mark.parametrize(
    ("defect", "verdict"),
    [
        (CAUGHT, "caught"),
        (replace(CAUGHT, wrong="bool(len(rules)) and combine("), "SURVIVED"),
        (replace(CAUGHT, test="tests/unit/test_filtering.py::test_gone"), "NOT RUN"),
    ],
    ids=["a defect", "no defect", "no such test"],
)
def test_the_verdict(tmp_path: Path, defect: Defect, verdict: str) -> None:
    assert judge(defect, tmp_path / "copy") == verdict


def test_a_defect_that_no_longer_fits_the_code_stops_the_check(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="exactly once"):
        judge(replace(CAUGHT, right="gone"), tmp_path / "copy")
