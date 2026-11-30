"""The user's large sample workbook must import with no errors."""

from __future__ import annotations

from pathlib import Path

from app.importer import read_workbook

SAMPLE = Path(__file__).parent / "data" / "sample_input.xlsx"


def test_sample_input_imports_without_errors():
    result = read_workbook(SAMPLE)

    assert SAMPLE.exists()
    assert result.ok, [issue.as_dict() for issue in result.errors]
    assert result.errors == ()
    assert result.data is not None
    assert result.data.sessions
