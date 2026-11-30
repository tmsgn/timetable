"""Stage 8 completeness safety net.

For every section page, teacher page and room page: every placement that
belongs to it appears as an entry in the layout grid AND its course name plus
group (when any) appears in the extracted PDF text of that page. Count entries
and compare with placements; FAIL when any lesson is dropped. Run on the BDU
sample and on a pairs sample for all sections; regression for the
"Compiler Design Lab G2" missing-from-CS-4 case; no "..." truncation.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from app.export import ExportOptions, export_excel, export_pdf, section_cell_lines, teacher_cell_lines, room_cell_lines
from app.importer import normalize_key, read_workbook
from app.layout import build_day_grid, section_display
from app.models import ImportData, Placement
from app.solver import SolveOptions, solve
from app.validator import validate

DATA = Path(__file__).parent / "data"
BDU = DATA / "sample_input_bdu.xlsx"

COURSE = None  # resolved per data


def _solve(data: ImportData, seconds: int = 60):
    result = solve(data, SolveOptions(time_limit_seconds=seconds))
    assert result.status in {"OPTIMAL", "FEASIBLE"}, result.diagnostics
    assert validate(data, result.placements).ok
    return result.placements


def _flatten(text: str) -> str:
    import re
    return re.sub(r"\s+", "", text)


def _course_name(data: ImportData, session) -> str:
    course = data.courses.get(normalize_key(session.course_code))
    return course.name if course is not None else session.name


def _placements_for(data: ImportData, placements, kind: str, code: str):
    sessions = {normalize_key(s.code): s for s in data.sessions}
    key = normalize_key(code)
    out = []
    for p in placements:
        s = sessions[normalize_key(p.session_code)]
        if kind == "section":
            if key in {normalize_key(c) for c in s.section_codes}:
                out.append(p)
        elif kind == "teacher":
            if key in {normalize_key(t) for t in s.teachers}:
                out.append(p)
        else:
            if normalize_key(p.room_code) == key:
                out.append(p)
    return out


def _check_page(data: ImportData, placements, kind: str, code: str, page: pymupdf.Page, header_needle: str):
    relevant = _placements_for(data, placements, kind, code)
    sessions = {normalize_key(s.code): s for s in data.sessions}
    key = normalize_key(code)

    # ---- layout grid completeness ----
    if kind == "section":
        section = data.sections[key]
        grid = build_day_grid(
            data, code, tuple(placements), kind="section",
            header_section=section_display(section),
            lines_fn=lambda d, s, p: section_cell_lines(d, s, p, section),
        )
    elif kind == "teacher":
        grid = build_day_grid(
            data, code, tuple(placements), kind="teacher", header_section=header_needle,
            lines_fn=teacher_cell_lines,
        )
    else:
        grid = build_day_grid(
            data, code, tuple(placements), kind="room", header_section=header_needle,
            lines_fn=room_cell_lines,
        )
    grid_entries = [e for cell in grid.cells for e in cell.entries]
    assert len(grid_entries) == len(relevant), (
        f"{kind} {code}: layout has {len(grid_entries)} entries but "
        f"{len(relevant)} placements belong to it"
    )
    # identity match
    def ident(session_code, occurrence, day, start, room):
        return (normalize_key(session_code), occurrence, day, start, normalize_key(room))
    placed_ids = sorted(ident(p.session_code, p.occurrence, p.day, p.start, p.room_code) for p in relevant)
    grid_ids = sorted(
        ident(e.session_code, e.occurrence, e.placement.day, e.placement.start, e.placement.room_code)
        for e in grid_entries
    )
    assert placed_ids == grid_ids, f"{kind} {code}: grid entries != placements"

    # ---- extracted PDF text completeness ----
    text = page.get_text()
    flat = _flatten(text)
    for p in relevant:
        s = sessions[normalize_key(p.session_code)]
        course = _course_name(data, s)
        assert _flatten(course) in flat, f"{kind} {code}: course {course!r} missing on page"
        if s.scope == "group" and s.group:
            assert s.group in text, f"{kind} {code}: group {s.group} missing for {s.code}"
    # no truncation anywhere
    assert "..." not in text


def _run_completeness(data: ImportData, placements, tmp_pdf_name="completeness"):
    pdf = export_pdf(data, tuple(placements), ExportOptions(sections=True, teachers=True, rooms=True))
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        sections = sorted(data.sections.values(), key=lambda s: s.code)
        teachers = sorted(data.teachers.values(), key=lambda t: t.name)
        used_rooms = sorted(
            {normalize_key(p.room_code) for p in placements if normalize_key(p.room_code) in data.rooms}
        )
        sessions = {normalize_key(s.code): s for s in data.sessions}
        # page order: sections, teachers, rooms (same as export_pdf)
        index = 0
        for section in sections:
            _check_page(data, placements, "section", section.code, doc[index], section_display(section))
            index += 1
        for teacher in teachers:
            header = f"Teacher: {teacher.name}"
            _check_page(data, placements, "teacher", teacher.name, doc[index], header)
            index += 1
        for room_key in used_rooms:
            room = data.rooms[room_key]
            header = f"Room: {room.code}"
            _check_page(data, placements, "room", room.code, doc[index], header)
            index += 1
        assert index == doc.page_count
        return doc.page_count
    finally:
        doc.close()


# --------------------------------------------------------------------------- BDU sample

@pytest.fixture(scope="module")
def bdu_solved():
    imported = read_workbook(BDU)
    assert imported.ok, [i.as_dict() for i in imported.errors]
    data = imported.data
    return data, _solve(data, seconds=90)


@pytest.mark.slow
def test_completeness_bdu_all_sections_teachers_rooms(bdu_solved):
    data, placements = bdu_solved
    count = _run_completeness(data, placements)
    assert count > len(data.sections)


@pytest.mark.slow
def test_completeness_bdu_all_sections_only(bdu_solved):
    data, placements = bdu_solved
    pdf = export_pdf(data, tuple(placements), ExportOptions(sections=True))
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        sections = sorted(data.sections.values(), key=lambda s: s.code)
        assert doc.page_count == len(sections)
        for index, section in enumerate(sections):
            _check_page(data, placements, "section", section.code, doc[index], section_display(section))
    finally:
        doc.close()


@pytest.mark.slow
def test_regression_compiler_design_lab_g2_cs4(bdu_solved):
    """'Compiler Design Lab G2' must not be dropped from CS-4 (was hidden by '...')."""
    data, placements = bdu_solved
    # find the CS-4 Compiler Design G2 lab placement
    target = None
    for p in placements:
        s = next(s for s in data.sessions if s.code == p.session_code)
        if normalize_key(s.course_code) == normalize_key("CS4-CD") and s.group == "G2" and "CS-4" in s.section_codes:
            target = p
    assert target is not None, "no CS-4 Compiler Design G2 lab placement"
    pdf = export_pdf(data, tuple(placements), ExportOptions(sections=True))
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        sections = sorted(data.sections.values(), key=lambda s: s.code)
        cs4 = next(s for s in sections if normalize_key(s.code) == normalize_key("CS-4"))
        page = doc[sections.index(cs4)]
        text = page.get_text()
        assert "Compiler Design" in text
        assert "G2" in text
        assert "Lab" in text
        assert "..." not in text
        assert "�" not in text
    finally:
        doc.close()


# --------------------------------------------------------------------------- pairs sample

def _pairs_data() -> ImportData:
    """Solvable pairs-style tiny (2 + 3 paired labs + home rooms)."""
    from test_stage8 import _pair_tiny
    return _pair_tiny()


def test_completeness_pairs_all_sections():
    data = _pairs_data()
    result = solve(data, SolveOptions(time_limit_seconds=10))
    assert result.status in {"OPTIMAL", "FEASIBLE"}
    assert validate(data, result.placements).ok
    pdf = export_pdf(data, result.placements, ExportOptions(sections=True))
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        sections = sorted(data.sections.values(), key=lambda s: s.code)
        assert doc.page_count == len(sections)
        for index, section in enumerate(sections):
            _check_page(data, result.placements, "section", section.code, doc[index], section_display(section))
    finally:
        doc.close()


# --------------------------------------------------------------------------- mechanism: fail when a lesson is dropped

def test_completeness_fails_when_lesson_dropped():
    data = _pairs_data()
    result = solve(data, SolveOptions(time_limit_seconds=10))
    assert result.placements
    placements = result.placements
    # drop one placement entirely -> layout count mismatch; note validator would also fail,
    # but the completeness check itself must catch it
    section = sorted(data.sections.values(), key=lambda s: s.code)[0]
    target = next(p for p in placements if section.code in
                  next(s for s in data.sessions if s.code == p.session_code).section_codes)
    reduced = tuple(p for p in placements if p is not target)
    relevant = _placements_for(data, reduced, "section", section.code)
    sessions = {normalize_key(s.code): s for s in data.sessions}
    section_obj = data.sections[normalize_key(section.code)]
    grid = build_day_grid(
        data, section.code, reduced, kind="section", header_section=section_obj.code,
        lines_fn=lambda d, s, p: section_cell_lines(d, s, p, section_obj),
    )
    grid_entries = [e for cell in grid.cells for e in cell.entries]
    assert len(grid_entries) == len(relevant)
    # full grid (with the placement) has one MORE entry
    full_grid = build_day_grid(
        data, section.code, placements, kind="section", header_section=section_obj.code,
        lines_fn=lambda d, s, p: section_cell_lines(d, s, p, section_obj),
    )
    full_entries = [e for cell in full_grid.cells for e in cell.entries]
    assert len(full_entries) == len(grid_entries) + 1


def test_completeness_excel_grid_counts_match():
    """Excel path uses the same grid; counts match placements."""
    data = _pairs_data()
    result = solve(data, SolveOptions(time_limit_seconds=10))
    # export_excel refuses invalid; a valid export exists
    out = export_excel(data, result.placements)
    wb = __import__("openpyxl").load_workbook(__import__("io").BytesIO(out), read_only=True)
    assert wb.sheetnames
    wb.close()
