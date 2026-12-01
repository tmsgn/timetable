"""Stage 10 real-shaped sample.

Fast test: the workbook imports with 0 errors.
Slow test (-m slow): solve with a 120 s limit, 0 violations, completeness.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from app.export import ExportOptions, export_pdf
from app.importer import read_workbook
from app.solver import SolveOptions, solve
from app.validator import validate

from test_stage8_completeness import _run_completeness

REAL_SAMPLE = Path(__file__).parent / "data" / "sample_input_real.xlsx"
REAL_README = Path(__file__).parent / "data" / "README_real_data.md"


def test_real_sample_imports_with_zero_errors():
    assert REAL_SAMPLE.exists(), f"missing {REAL_SAMPLE}"
    assert REAL_README.exists(), f"missing {REAL_README}"
    imported = read_workbook(REAL_SAMPLE)
    assert imported.ok, [issue.as_dict() for issue in imported.errors]
    assert imported.errors == ()
    assert imported.data is not None


@pytest.mark.slow
def test_real_sample_solve_120s_zero_violations_and_completeness():
    imported = read_workbook(REAL_SAMPLE)
    assert imported.ok, [issue.as_dict() for issue in imported.errors]
    assert imported.errors == ()
    data = imported.data

    result = solve(data, SolveOptions(time_limit_seconds=120))
    assert result.status in {"OPTIMAL", "FEASIBLE"}, result.diagnostics
    expected = sum(session.weekly_frequency for session in data.sessions)
    assert len(result.placements) == expected, (
        f"placements {len(result.placements)} != expected {expected}; "
        f"diagnostics={result.diagnostics}"
    )

    report = validate(data, result.placements)
    assert report.ok, report.as_dict()
    counts = report.as_dict()["counts"]
    assert all(count == 0 for count in counts.values()), counts
    # hard constraints that must never be loosened
    assert counts["pair"] == 0
    assert counts["band"] == 0

    # Stage 8/10 completeness on every section, teacher and room page.
    pdf = export_pdf(data, result.placements, ExportOptions(sections=True, teachers=True, rooms=True))
    pdf_page_count: int
    document = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        pdf_page_count = document.page_count
        assert pdf_page_count > len(data.sections)
        truncated = [
            page.number + 1
            for page in document
            if "..." in page.get_text() or "\uFFFD" in page.get_text()
        ]
        assert not truncated, f"pages with '...' or \uFFFD: {truncated}"
    finally:
        document.close()

    page_count = _run_completeness(data, result.placements, tmp_pdf_name="real-sample")
    assert page_count == pdf_page_count
