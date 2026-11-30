"""Slow integration test: the user's big sample must solve and validate clean."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.importer import read_workbook
from app.solver import SolveOptions, solve
from app.validator import validate

SAMPLE = Path(__file__).parent / "data" / "sample_input.xlsx"


@pytest.mark.slow
def test_sample_solves_and_validator_reports_zero():
    imported = read_workbook(SAMPLE)
    assert imported.ok, [issue.as_dict() for issue in imported.errors]
    data = imported.data
    expected = sum(session.weekly_frequency for session in data.sessions)

    result = solve(data, SolveOptions(time_limit_seconds=60))

    assert result.status in {"OPTIMAL", "FEASIBLE"}, result.diagnostics
    assert len(result.placements) == expected
    report = validate(data, result.placements)
    assert report.ok, report.as_dict()
