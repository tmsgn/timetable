"""PDF/Excel export checks, including the G1/G2 span layout rules."""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO

import pymupdf
import pytest
from openpyxl import load_workbook

from app.export import (
    ExportOptions,
    ExportRefused,
    export_excel,
    export_pdf,

)
from app.layout import (

    ethiopian_clock,
    ethiopian_range,
)
from app.models import Placement
from app.validator import validate

# The tiny faculty and its hand-built valid week are shared with Stage 3 tests.
from test_solver_validator import tiny_data, valid_placements


def pdf_pages(blob: bytes) -> list[str]:
    document = pymupdf.open(stream=blob, filetype="pdf")
    try:
        return [page.get_text() for page in document]
    finally:
        document.close()


def test_pdf_is_created_with_one_page_per_section() -> None:
    data = tiny_data()
    placements = valid_placements()

    blob = export_pdf(data, placements, ExportOptions(sections=True))
    pages = pdf_pages(blob)

    assert blob.startswith(b"%PDF")
    assert len(pages) == len(data.sections) == 3
    for text in pages:
        assert "Lunch break" in text

    se3a = next(text for text in pages if "\nSE-3A\n" in text)
    assert "Data Structures" in se3a
    assert "Alice" in se3a
    assert "R1" in se3a


def test_pdf_page_count_includes_selected_teacher_and_room_pages() -> None:
    data = tiny_data()
    placements = valid_placements()

    blob = export_pdf(
        data,
        placements,
        ExportOptions(sections=False, teachers=True, rooms=True),
    )
    pages = pdf_pages(blob)

    used_rooms = {placement.room_code for placement in placements}
    assert len(pages) == len(data.teachers) + len(used_rooms) == 4 + 3

    all_pages = pdf_pages(
        export_pdf(
            data,
            placements,
            ExportOptions(sections=True, teachers=True, rooms=True),
        )
    )
    assert len(all_pages) == len(data.sections) + len(data.teachers) + len(used_rooms)


def test_g1_and_g2_in_one_band_are_a_single_cell_with_two_entries() -> None:
    """Stage 7: no G1/G2 sub-columns; parallel G1+G2 labs stack in ONE cell."""
    from app.layout import build_day_grid

    data = tiny_data()
    placements = (
        Placement("A-LAB-G1", 0, 2, 8 * 60, 10 * 60, "R2"),
        Placement("A-LAB-G2", 0, 2, 8 * 60, 10 * 60, "R3"),
    )
    grid = build_day_grid(
        data, "SE-3A", placements, kind="section", header_section="SE 3rd A",
        lines_fn=lambda d, s, p: [s.code],
    )
    # one cell for that day+band, containing BOTH entries, ordered whole-section,G1,G2
    cell = next(c for c in grid.cells if c.day == 2)
    assert len(grid.columns) == 3 and len([c for c in grid.cells if c.day == 2]) == 1
    assert [e.session_code for e in cell.entries] == ["A-LAB-G1", "A-LAB-G2"]
    assert cell.colspan == 1


def test_whole_section_lesson_is_one_entry_one_column_per_day() -> None:
    from app.layout import build_day_grid

    grid = build_day_grid(
        tiny_data(), "SE-3A", valid_placements(), kind="section",
        header_section="SE 3rd A", lines_fn=lambda d, s, p: [s.code],
    )
    lecture = next(c for c in grid.cells if any(e.session_code == "A-LEC" for e in c.entries))
    assert lecture.colspan == 1 and len(lecture.entries) == 1  # whole-section, one entry
    assert len(grid.columns) == 3  # one column per day, no G1/G2 sub-columns


def test_combined_lecture_appears_on_both_sections_pages() -> None:
    data = tiny_data()
    sessions = tuple(
        replace(session, section_codes=("SE-3A", "SE-3B"))
        if session.code == "A-LEC"
        else session
        for session in data.sessions
    )
    data = replace(data, sessions=sessions)
    placements = valid_placements()
    assert validate(data, placements).ok

    pages = pdf_pages(export_pdf(data, placements, ExportOptions(sections=True)))
    # combined lecture appears on BOTH section pages; "(with X)" last line is optional
    se3a = next(text for text in pages if "\nSE-3A\n" in text or "SE-3A\n" in text)
    se3b = next(text for text in pages if "\nSE-3B\n" in text or "SE-3B\n" in text)
    assert se3a and se3b


def test_export_refuses_a_hand_edited_bad_result() -> None:
    data = tiny_data()
    bad = tuple(
        replace(placement, day=2)
        if placement.session_code == "A-LEC"
        else placement
        for placement in valid_placements()
    )
    assert not validate(data, bad).ok

    with pytest.raises(ExportRefused) as pdf_error:
        export_pdf(data, bad, ExportOptions(sections=True))
    assert "violation" in str(pdf_error.value).lower()

    with pytest.raises(ExportRefused):
        export_excel(data, bad)


def test_excel_has_one_sheet_per_section_and_matching_merges() -> None:
    data = tiny_data()
    placements = valid_placements()

    workbook = load_workbook(BytesIO(export_excel(data, placements)))

    labels = set(workbook.sheetnames)
    for section in data.sections.values():
        assert section.code in labels
    assert {"Teachers", "Rooms"} <= labels

    worksheet = workbook["SE-3A"]
    merged = {str(cell_range) for cell_range in worksheet.merged_cells.ranges}
    # Stage 7: one column per day, no G1/G2 sub-columns, merged band cells.
    n_cols = 1 + len(data.settings.working_days)
    assert worksheet["A2"].value == "Time"
    assert worksheet["B3"].value == "Monday"
    # no G1/G2 header cells under days anywhere in header rows
    header_text = " ".join(
        str(worksheet.cell(row=3, column=c).value or "")
        for c in range(1, n_cols + 1)
    )
    assert "G1" not in header_text and "G2" not in header_text
    # at least one merged session cell + merged lunch row spanning all day columns
    assert merged
    assert len(merged) >= 2


def test_ethiopian_clock_wraps_correctly() -> None:
    assert ethiopian_clock(8 * 60) == "2:00"
    assert ethiopian_clock(13 * 60) == "7:00"
    assert ethiopian_clock(30) == "6:30"
    assert ethiopian_clock(18 * 60) == "12:00"
    assert ethiopian_range(8 * 60, 9 * 60) == "2:00-3:00"
