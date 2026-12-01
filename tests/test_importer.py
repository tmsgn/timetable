"""Importer tests: one good workbook, then one test per validation rule."""

from __future__ import annotations

from datetime import datetime, time
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.importer import read_workbook
from app.template import build_template_workbook, template_bytes


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "input.xlsx"
    build_template_workbook().save(path)
    return path


def edit(path, sheet: str, row: int, header: str, value) -> None:
    workbook = load_workbook(path)
    worksheet = workbook[sheet]
    columns = {
        str(cell.value).strip().casefold(): cell.column
        for cell in worksheet[1]
        if cell.value is not None
    }
    worksheet.cell(
        row=row, column=columns[header.casefold()], value="" if value is None else value
    )
    workbook.save(path)


def edit_header(path, sheet: str, header: str, value) -> None:
    workbook = load_workbook(path)
    worksheet = workbook[sheet]
    for cell in worksheet[1]:
        if cell.value is not None and str(cell.value).strip().casefold() == header.casefold():
            cell.value = value
            break
    workbook.save(path)


def read(path):
    return read_workbook(path)


def assert_issue(issues, sheet: str, row: int, column: str):
    matches = [
        issue
        for issue in issues
        if (issue.sheet, issue.row, issue.column) == (sheet, row, column)
    ]
    assert matches, [
        (issue.sheet, issue.row, issue.column, issue.message) for issue in issues
    ]
    return matches[0]


def append_session(worksheet, values: list[object]) -> None:
    worksheet.append(values)


# --------------------------------------------------------------------------- good


def test_good_template_imports(book):
    result = read(book)

    assert result.ok, [issue.as_dict() for issue in result.errors]
    data = result.data
    assert data.settings.title == "BDU Faculty of Computing - Semester 1"
    assert data.settings.working_days == (1, 2, 3, 4, 5)
    assert data.settings.solver_time_limit_seconds == 120
    assert data.settings.ethiopian_time_labels is False
    assert len(data.time_blocks) == 11
    assert len(data.teaching_blocks) == 10
    assert len(data.teachers) == 3
    assert len(data.rooms) == 3
    assert len(data.sections) == 2
    assert len(data.courses) == 2
    assert len(data.sessions) == 3
    assert set(data.group_keys) == {
        "SE-3A G1",
        "SE-3A G2",
        "CS-3A G1",
        "CS-3A G2",
    }
    lecture = data.sessions[0]
    assert lecture.possible_starts == ("P1", "P2", "P3", "P4", "P6", "P7", "P8", "P9")
    assert lecture.duration_minutes == 120
    assert lecture.occupied_groups() == ("SE-3A G1", "SE-3A G2")


def test_template_has_all_sheets_and_readme():
    workbook = load_workbook(BytesIO(template_bytes()))
    assert workbook.sheetnames == [
        "README",
        "Settings",
        "TimeBlocks",
        "Teachers",
        "Rooms",
        "Sections",
        "Courses",
        "Sessions",
    ]
    for name in ("Settings", "TimeBlocks", "Teachers", "Rooms", "Sections", "Courses", "Sessions"):
        assert workbook[name].max_row >= 2


# ------------------------------------------------------------------ structural


def test_missing_sheet(book):
    workbook = load_workbook(book)
    workbook.remove(workbook["Rooms"])
    workbook.save(book)

    result = read(book)

    assert result.data is None
    assert_issue(result.errors, "Rooms", 0, "")
    assert result.errors[0].message == "Sheet 'Rooms' is missing."


def test_missing_column(book):
    edit_header(book, "Teachers", "max_minutes_per_week", "weekly_cap")

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "Teachers", 1, "max_minutes_per_week")
    assert "missing" in issue.message


# ------------------------------------------------------------------- references


def test_unknown_teacher(book):
    edit(book, "Sessions", 2, "teachers", "Nobody")

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "Sessions", 2, "teachers")
    assert "Unknown teacher 'Nobody'" in issue.message


def test_unknown_section(book):
    edit(book, "Sessions", 2, "section_codes", "XX-1A")

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "Sessions", 2, "section_codes")
    assert "Unknown section 'XX-1A'" in issue.message


def test_unknown_course(book):
    edit(book, "Sessions", 2, "course_code", "NOPE")

    result = read(book)

    assert result.data is None
    assert_issue(result.errors, "Sessions", 2, "course_code")


def test_unknown_room_type(book):
    edit(book, "Sessions", 2, "required_room_type", "studio")

    result = read(book)

    assert result.data is None
    assert_issue(result.errors, "Sessions", 2, "required_room_type")


def test_unknown_room_feature(book):
    edit(book, "Sessions", 2, "required_features", "HOLOGRAM")

    result = read(book)

    assert result.data is None
    assert_issue(result.errors, "Sessions", 2, "required_features")


# ----------------------------------------------------------------------- values


def test_bad_time(book):
    edit(book, "TimeBlocks", 2, "start", "25:99")

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "TimeBlocks", 2, "start")
    assert "Invalid time" in issue.message


def test_time_formats_are_normalised(book):
    edit(book, "TimeBlocks", 2, "start", time(8, 0))
    edit(book, "TimeBlocks", 3, "start", datetime(2026, 1, 1, 9, 0))
    edit(book, "TimeBlocks", 4, "start", "10:00:00")
    edit(book, "TimeBlocks", 5, "start", 11 / 24)

    result = read(book)

    assert result.ok, [issue.as_dict() for issue in result.errors]
    assert [block.start for block in result.data.time_blocks[:4]] == [480, 540, 600, 660]


def test_duplicate_session_code(book):
    edit(book, "Sessions", 3, "code", "SE301-LEC")

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "Sessions", 3, "code")
    assert "Duplicate session code" in issue.message


def test_duplicate_time_block_code(book):
    edit(book, "TimeBlocks", 3, "code", "P1")

    result = read(book)

    assert result.data is None
    assert_issue(result.errors, "TimeBlocks", 3, "code")


def test_overlapping_time_blocks(book):
    edit(book, "TimeBlocks", 3, "start", "08:30")

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "TimeBlocks", 3, "start")
    assert "overlaps" in issue.message


def test_missing_setting_title(book):
    edit(book, "Settings", 2, "key", "heading")

    result = read(book)

    assert result.data is None
    assert_issue(result.errors, "Settings", 0, "title")


def test_weekly_frequency_above_working_days(book):
    edit(book, "Sessions", 2, "weekly_frequency", 7)

    result = read(book)

    assert result.data is None
    assert_issue(result.errors, "Sessions", 2, "weekly_frequency")


# ----------------------------------------------------------------- session shape


def test_group_missing_for_group_scope(book):
    edit(book, "Sessions", 3, "group", None)

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "Sessions", 3, "group")
    assert "Group is required" in issue.message


def test_group_present_for_whole_section(book):
    edit(book, "Sessions", 2, "group", "G1")

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "Sessions", 2, "group")
    assert "whole_section" in issue.message


def test_invalid_group_value(book):
    edit(book, "Sessions", 3, "group", "G3")

    result = read(book)

    assert result.data is None
    assert_issue(result.errors, "Sessions", 3, "group")


# --------------------------------------------------------------------- room fit


def test_no_room_fits_capacity(book):
    edit(book, "Sessions", 2, "min_capacity", 500)

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "Sessions", 2, "min_capacity")
    assert "capacity >= 500" in issue.message


def test_no_room_fits_features(book):
    edit(book, "Rooms", 3, "features", "")  # LAB-1 loses GPU
    edit(book, "Rooms", 4, "capacity", 30)  # LAB-2 keeps GPU but is too small

    result = read(book)

    assert result.data is None
    assert_issue(result.errors, "Sessions", 3, "required_features")


# ------------------------------------------------------------------------ window


def test_consecutive_window_missing(book):
    edit(book, "Sessions", 2, "consecutive_periods", 6)

    result = read(book)

    assert result.data is None
    issue = assert_issue(result.errors, "Sessions", 2, "consecutive_periods")
    assert "possible starts: none" in issue.message


# ---------------------------------------------------------------------- warnings


def test_teacher_name_case_and_space_warning(book):
    workbook = load_workbook(book)
    workbook["Teachers"].append(
        ["dr. abebe kebede", None, None, None, None, None, None]
    )
    workbook.save(book)

    result = read(book)

    assert result.ok, [issue.as_dict() for issue in result.errors]
    assert len(result.data.teachers) == 3
    issue = assert_issue_warning(result.warnings, "Teachers", 5, "name")
    assert "differs only by case/spacing" in issue.message


def test_teacher_weekly_workload_warning(book):
    edit(book, "Teachers", 2, "max_minutes_per_week", 60)

    result = read(book)

    assert result.ok, [issue.as_dict() for issue in result.errors]
    issue = assert_issue_warning(result.warnings, "Teachers", 2, "max_minutes_per_week")
    assert "is assigned 120 minutes per week" in issue.message


def test_group_weekly_periods_warning(book):
    edit(book, "Settings", 3, "value", "1")
    workbook = load_workbook(book)
    worksheet = workbook["Sessions"]
    append_session(
        worksheet,
        [
            "SE301-LAB-X1",
            "SE301",
            "Extra Lab X1",
            "lab",
            1,
            5,
            "group",
            "SE-3A",
            "G1",
            "Sara Tesfaye",
            40,
            "project_lab",
            "GPU",
        ],
    )
    append_session(
        worksheet,
        [
            "SE301-LAB-X2",
            "SE301",
            "Extra Lab X2",
            "lab",
            1,
            5,
            "group",
            "SE-3A",
            "G1",
            "Sara Tesfaye",
            40,
            "project_lab",
            "GPU",
        ],
    )
    # Stage 12: isolate the existing group-weekly warning from lab-block checks.
    settings_ws = workbook["Settings"]
    for row in settings_ws.iter_rows(min_col=1, max_col=2):
        if str(row[0].value or "").strip().casefold() == "one_lab_per_half_day":
            row[1].value = "no"
            break
    workbook.save(book)

    result = read(book)

    assert result.ok, [issue.as_dict() for issue in result.errors]
    issue = assert_issue_warning(result.warnings, "Sections", 2, "code")
    assert "needs 14 periods" in issue.message
    assert "only 10 teaching periods exist" in issue.message


def assert_issue_warning(issues, sheet: str, row: int, column: str):
    matches = [
        issue
        for issue in issues
        if (issue.sheet, issue.row, issue.column) == (sheet, row, column)
    ]
    assert matches, [
        (issue.sheet, issue.row, issue.column, issue.message) for issue in issues
    ]
    return matches[0]


# ------------------------------------------------------------------- tolerance


def test_blank_rows_and_extra_columns_are_ignored(book):
    workbook = load_workbook(book)
    worksheet = workbook["Sessions"]
    extra = worksheet.max_column + 1
    worksheet.cell(row=1, column=extra, value="notes")
    worksheet.cell(row=2, column=extra, value="ignored")
    worksheet.append([])
    workbook.save(book)

    result = read(book)

    assert result.ok, [issue.as_dict() for issue in result.errors]
    assert len(result.data.sessions) == 3


def test_setting_defaults(book):
    workbook = load_workbook(book)
    workbook["Settings"].delete_rows(4, 2)
    workbook.save(book)

    result = read(book)

    assert result.ok, [issue.as_dict() for issue in result.errors]
    assert result.data.settings.solver_time_limit_seconds == 120
    assert result.data.settings.ethiopian_time_labels is False


def test_unreadable_file_returns_error_not_exception(tmp_path):
    path = tmp_path / "broken.xlsx"
    path.write_text("not a workbook")

    result = read(path)

    assert result.data is None
    assert len(result.errors) == 1
    assert result.errors[0].sheet == ""
    assert "Could not read the Excel file" in result.errors[0].message
