"""Stage 11 start-early soft rule + metrics (Stage 12 lab rule remains on)."""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO

import pytest

from app.importer import normalize_key, read_workbook
from app.models import Course, ImportData, Placement, Room, Section, Session, Settings, Teacher, TimeBlock
from app.rules import group_day_metrics
from app.solver import SolveOptions, solve
from app.validator import validate

from test_stage8 import _workbook

SE = "SE-3A"


def _one_group_settings(flag_start: int, *, days: int = 1, working=(1,), blocks=None) -> Settings:
    return Settings(
        "Tiny", working or (1,), solver_time_limit_seconds=5, band_mode=True,
        w_gap=0, w_day_length=0, w_home_room=0, w_afternoon=0, w_start=flag_start,
        one_lab_per_half_day=True,
    )


def _one_group_data(sessions, blocks, settings) -> ImportData:
    return ImportData(
        settings, tuple(blocks),
        {normalize_key("Alice"): Teacher("Alice", "", settings.working_days, None, None, None, None, 1)},
        {normalize_key("R1"): Room("R1", "", 100, "lecture_hall", (), 1, ""),
         normalize_key("R2"): Room("R2", "", 100, "project_lab", (), 2, "")},
        {normalize_key(SE): Section(SE, "SE", "C", 3, 60, 30, 30, 1, "", "")},
        {normalize_key("C1"): Course("C1", "Course", 3, 1)},
        tuple(sessions),
    )


def _two_day_lecture(w_start: int) -> ImportData:
    blocks = (
        TimeBlock("P1", 8 * 60, 9 * 60, "teaching", 1, 1),
        TimeBlock("P2", 9 * 60, 10 * 60, "teaching", 2, 1),
        TimeBlock("P3", 10 * 60, 11 * 60, "teaching", 3, 2),
        TimeBlock("P4", 11 * 60, 12 * 60, "teaching", 4, 2),
    )
    session = Session("LEC", "C1", "Course", "lecture", 1, 2, "whole_section", (SE,), None, ("Alice",), 1, "lecture_hall", (), 1)
    return _one_group_data((session,), blocks, _one_group_settings(w_start, working=(1, 2)))


def test_tiny_two_free_days_start_early_and_w_start_zero_objective():
    w0 = solve(_two_day_lecture(0), SolveOptions(time_limit_seconds=5))
    w4 = solve(_two_day_lecture(4), SolveOptions(time_limit_seconds=5))
    assert w0.status in {"OPTIMAL", "FEASIBLE"} and w4.status in {"OPTIMAL", "FEASIBLE"}
    assert validate(_two_day_lecture(4), w4.placements).count("lab_mix") == 0
    # w_start=0 reproduces old objective exactly (100 day-spread: 2 groups x 50; no start-early term)
    assert w0.objective_value == 100.0
    # w_start=4 adds 4*L; band-1 placement has L=0, proving no penalty
    assert w4.objective_value == w0.objective_value
    assert min(p.start for p in w4.placements) == 8 * 60


def _pair_blocks() -> tuple[TimeBlock, ...]:
    return (
        TimeBlock("P1", 8 * 60, 9 * 60, "teaching", 1, 1),
        TimeBlock("P2", 9 * 60, 10 * 60, "teaching", 2, 1),
        TimeBlock("P3", 10 * 60, 11 * 60, "teaching", 3, 2),
        TimeBlock("P4", 11 * 60, 12 * 60, "teaching", 4, 2),
        TimeBlock("P5", 12 * 60, 13 * 60, "teaching", 5, 2),
        TimeBlock("LUNCH", 13 * 60, 14 * 60, "lunch", 6, None),
        TimeBlock("P6", 14 * 60, 15 * 60, "teaching", 7, 3),
        TimeBlock("P7", 15 * 60, 16 * 60, "teaching", 8, 3),
        TimeBlock("P8", 16 * 60, 17 * 60, "teaching", 9, 4),
        TimeBlock("P9", 17 * 60, 18 * 60, "teaching", 10, 4),
        TimeBlock("P10", 18 * 60, 19 * 60, "teaching", 11, 4),
    )


def test_afternoon_only_lab_pair_L5_and_moves_morning_lecture():
    sessions = (
        Session("LEC", "C1", "Course", "lecture", 1, 2, "whole_section", (SE,), None, ("Alice",), 1, "lecture_hall", (), 1),
        Session("A-LAB-G1", "C1", "Lab", "lab", 1, 2, "group", (SE,), "G1", ("Alice",), 1, "project_lab", (), 2, (), "LAB"),
        Session("A-LAB-G2", "C1", "Lab", "lab", 1, 3, "group", (SE,), "G2", ("Alice",), 1, "project_lab", (), 3, (), "LAB"),
    )
    data = _one_group_data(sessions, _pair_blocks(), _one_group_settings(4, working=(1,)))
    result = solve(data, SolveOptions(time_limit_seconds=5))
    assert result.status in {"OPTIMAL", "FEASIBLE"}, result.diagnostics
    assert validate(data, result.placements).ok, validate(data, result.placements).as_dict()
    assert validate(data, result.placements).count("lab_mix") == 0
    # lecture in morning + afternoon lab pair: no group has L>0; hard lab rule satisfied
    lec = next(p for p in result.placements if p.session_code == "LEC")
    assert lec.start == 8 * 60
    # metric on afternoon-only result: L=5
    pair_only = tuple(p for p in result.placements if p.session_code != "LEC")
    m = group_day_metrics(data, pair_only)
    assert m["group_days_with_L_5"] >= 1
    assert m["total_leading_empty_periods"] >= 5


def test_metric_hand_built_result():
    data = _two_day_lecture(4)
    placements = (Placement("LEC", 0, 2, 9 * 60, 10 * 60, "R1"),)  # P2 band start on day 2 -> L=1
    m = group_day_metrics(data, placements)
    assert m["total_leading_empty_periods"] == 2  # two groups x L=1
    assert m["group_days_with_L_gt_0"] == 2
    assert m["days_starting_after_first_band"] == 2
    assert m["group_days_with_L_5"] == 0
    assert m["section_half_days_with_multiple_lab_blocks"] == 0


def test_importer_w_start_read_default_and_clear_errors():
    base = read_workbook(_workbook([]))
    assert base.ok
    assert base.data.settings.w_start == 8
    assert base.data.settings.one_lab_per_half_day is True

    buf = _workbook([]); wb = __import__("openpyxl").load_workbook(buf, read_only=False, data_only=True)
    wb["Settings"].append(["w_start", "8"]); out = BytesIO(); wb.save(out); out.seek(0)
    assert read_workbook(out).data.settings.w_start == 8

    for bad in ("-1", "x"):
        buf = _workbook([]); wb = __import__("openpyxl").load_workbook(buf, read_only=False, data_only=True)
        wb["Settings"].append(["w_start", bad]); out = BytesIO(); wb.save(out); out.seek(0)
        result = read_workbook(out)
        assert not result.ok
        assert any("w_start" in e.message and e.sheet == "Settings" and e.column == "value" and e.row >= 1 for e in result.errors), [e.as_dict() for e in result.errors]
