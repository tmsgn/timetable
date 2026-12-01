"""Stage 12 importer checks + Settings parsing."""

from __future__ import annotations

from io import BytesIO

from openpyxl import load_workbook

from app.importer import read_workbook

from test_stage8 import _workbook


def _lab_sessions(count: int) -> list[dict]:
    return [
        {
            "code": f"LAB-{i}",
            "course_code": "C1",
            "name": "Lab",
            "session_type": "lab",
            "weekly_frequency": 1,
            "consecutive_periods": 1,
            "scope": "group",
            "section_codes": "SE-3A",
            "group": "G1",
            "teachers": "Alice",
            "min_capacity": 1,
            "required_room_type": "project_lab",
            "pair_key": "",
        }
        for i in range(count)
    ]


def test_default_one_lab_per_half_day_yes():
    result = read_workbook(_workbook([]))
    assert result.ok, [i.as_dict() for i in result.errors]
    assert result.data.settings.one_lab_per_half_day is True


def test_too_many_lab_blocks_error_exact_numbers():
    # _workbook: 3 working days x 2 = 6 half-days; 7 lab blocks -> error
    result = read_workbook(_workbook(_lab_sessions(7)))
    assert not result.ok
    assert result.data is None
    messages = [e.message for e in result.errors]
    assert any("SE-3A" in m and "7" in m and "6" in m and "3 working day(s) x 2" in m for m in messages), messages


def test_over_70_percent_lab_blocks_warning():
    result = read_workbook(_workbook(_lab_sessions(5)))  # 5/6 > 70%
    assert result.ok, [e.as_dict() for e in result.errors]
    assert any("SE-3A" in w.message and "5" in w.message and "6" in w.message and "70%" in w.message for w in result.warnings), [w.as_dict() for w in result.warnings]


def test_clear_error_for_invalid_one_lab_per_half_day():
    buf = _workbook([])
    wb = load_workbook(buf, read_only=False, data_only=True)
    wb["Settings"].append(["one_lab_per_half_day", "maybe"])
    out = BytesIO(); wb.save(out); out.seek(0)
    result = read_workbook(out)
    assert not result.ok
    assert any("one_lab_per_half_day" in e.message and "yes or no" in e.message for e in result.errors), [e.as_dict() for e in result.errors]


def test_flag_no_before_solving_keeps_previous_behaviour():
    buf = _workbook(_lab_sessions(7))
    wb = load_workbook(buf, read_only=False, data_only=True)
    wb["Settings"].append(["one_lab_per_half_day", "no"])
    out = BytesIO(); wb.save(out); out.seek(0)
    result = read_workbook(out)
    assert result.ok, [e.as_dict() for e in result.errors]
    assert result.data.settings.one_lab_per_half_day is False
    assert not any("lab block" in w.message for w in result.warnings)
