"""Stage 12: one lab block per section per half-day."""

from __future__ import annotations

from dataclasses import replace

from app.importer import normalize_key
from app.models import (
    Course,
    ImportData,
    Placement,
    Room,
    Section,
    Session,
    Settings,
    Teacher,
    TimeBlock,
)
from app.rules import half_of_block, lab_half_day_metrics
from app.solver import SolveOptions, solve
from app.validator import KINDS, validate

from test_stage8 import _pair_tiny

SE = "SE-3A"


def _flag(data: ImportData, enabled: bool) -> ImportData:
    return replace(data, settings=replace(data.settings, one_lab_per_half_day=enabled))


def _pair_sessions(data: ImportData) -> tuple[Session, ...]:
    return tuple(s for s in data.sessions if s.session_type == "lab")


def _pair_placements(day: int, half: int, room: str = "R2") -> tuple[Placement, ...]:
    # _pair_tiny pair = G1 2 + G2 3 back-to-back = one block
    if half == 0:
        a_start, a_end = 8 * 60, 10 * 60
        b_start, b_end = 10 * 60, 13 * 60
    else:
        a_start, a_end = 14 * 60, 16 * 60
        b_start, b_end = 16 * 60, 19 * 60
    return (
        Placement("A-LAB-G1", 0, day, a_start, a_end, room),
        Placement("A-LAB-G2", 0, day, b_start, b_end, room),
    )


def _lab_mix_count(data: ImportData, placements: tuple[Placement, ...]) -> int:
    return validate(data, placements).as_dict()["counts"]["lab_mix"]


def test_kind_registered():
    assert "lab_mix" in KINDS


def test_same_pair_g1_then_g2_is_one_block_no_lab_mix():
    data = _flag(_pair_tiny(), True)
    placements = _pair_placements(day=1, half=0)
    assert _lab_mix_count(data, placements) == 0
    m = lab_half_day_metrics(data, placements)
    assert m["section_half_days_with_multiple_lab_blocks"] == 0
    assert m["section_half_days_with_lab_block"] == 1


def test_pair_morning_plus_another_pair_afternoon_no_lab_mix():
    data = _flag(_pair_tiny(), True)
    placements = _pair_placements(day=1, half=0) + _pair_placements(day=1, half=1)
    assert _lab_mix_count(data, placements) == 0


def test_two_lab_pairs_different_courses_same_half_day_lab_mix():
    data = _pair_tiny()
    sessions = _pair_sessions(data)
    # second pair, different course, same section
    c2 = Course("C2", "Other Course", 3, 9)
    second = (
        Session("B-LAB-G1", "C2", "Other Lab", "lab", 1, 2, "group", (SE,), "G1", ("Bob",), 25, "project_lab", (), 8, (), "LAB2"),
        Session("B-LAB-G2", "C2", "Other Lab", "lab", 1, 3, "group", (SE,), "G2", ("Bob",), 25, "project_lab", (), 9, (), "LAB2"),
    )
    data = replace(data, sessions=sessions + second, courses={**data.courses, normalize_key("C2"): c2})
    data = _flag(data, True)
    placements = _pair_placements(day=1, half=0) + (
        Placement("B-LAB-G1", 0, 1, 8 * 60, 10 * 60, "R2"),
        Placement("B-LAB-G2", 0, 1, 10 * 60, 13 * 60, "R2"),
    )
    assert _lab_mix_count(data, placements) == 1


def test_whole_section_lab_plus_pair_same_half_day_lab_mix():
    data = _pair_tiny()
    sessions = _pair_sessions(data)
    whole = Session("WS-LAB", "C1", "Whole Lab", "lab", 1, 2, "whole_section", (SE,), None, ("Bob",), 25, "project_lab", (), 8, ())
    data = replace(data, sessions=sessions + (whole,))
    data = _flag(data, True)
    placements = _pair_placements(day=1, half=0) + (Placement("WS-LAB", 0, 1, 8 * 60, 10 * 60, "R2"),)
    assert _lab_mix_count(data, placements) == 1


def test_flag_no_disables_lab_mix():
    data = _pair_tiny()
    sessions = _pair_sessions(data)
    whole = Session("WS-LAB", "C1", "Whole Lab", "lab", 1, 2, "whole_section", (SE,), None, ("Bob",), 25, "project_lab", (), 8, ())
    data = replace(data, sessions=sessions + (whole,))
    data = _flag(data, False)
    placements = _pair_placements(day=1, half=0) + (Placement("WS-LAB", 0, 1, 8 * 60, 10 * 60, "R2"),)
    assert _lab_mix_count(data, placements) == 0


# ---------------------------------------------------------------- tiny solver calendar

def _tiny_two_pairs(flag: bool) -> ImportData:
    settings = Settings("Tiny", (1,), solver_time_limit_seconds=5, band_mode=False, one_lab_per_half_day=flag)
    blocks = (
        TimeBlock("P1", 8 * 60, 9 * 60, "teaching", 1, 1),
        TimeBlock("P2", 9 * 60, 10 * 60, "teaching", 2, 1),
        TimeBlock("P3", 10 * 60, 11 * 60, "teaching", 3, 2),
        TimeBlock("P4", 11 * 60, 12 * 60, "teaching", 4, 2),
        TimeBlock("LUNCH", 12 * 60, 13 * 60, "lunch", 5, None),
        TimeBlock("P5", 13 * 60, 14 * 60, "teaching", 6, 3),
        TimeBlock("P6", 14 * 60, 15 * 60, "teaching", 7, 3),
        TimeBlock("P7", 15 * 60, 16 * 60, "teaching", 8, 4),
        TimeBlock("P8", 16 * 60, 17 * 60, "teaching", 9, 4),
    )
    teachers = {normalize_key("Bob"): Teacher("Bob", "", (1,), None, None, None, None, 1)}
    rooms = {normalize_key("R2"): Room("R2", "", 60, "project_lab", (), 1, "")}
    sections = {normalize_key(SE): Section(SE, "SE", "C", 3, 60, 30, 30, 1, "", "")}
    courses = {normalize_key("C1"): Course("C1", "Course 1", 3, 1), normalize_key("C2"): Course("C2", "Course 2", 3, 2)}
    sessions = (
        Session("A-LAB-G1", "C1", "A Lab", "lab", 1, 1, "group", (SE,), "G1", ("Bob",), 25, "project_lab", (), 1, (), "LAB1"),
        Session("A-LAB-G2", "C1", "A Lab", "lab", 1, 1, "group", (SE,), "G2", ("Bob",), 25, "project_lab", (), 2, (), "LAB1"),
        Session("B-LAB-G1", "C2", "B Lab", "lab", 1, 1, "group", (SE,), "G1", ("Bob",), 25, "project_lab", (), 3, (), "LAB2"),
        Session("B-LAB-G2", "C2", "B Lab", "lab", 1, 1, "group", (SE,), "G2", ("Bob",), 25, "project_lab", (), 4, (), "LAB2"),
    )
    return ImportData(settings, blocks, teachers, rooms, sections, courses, sessions)


def _blocks_by_start(data: ImportData) -> dict[int, int]:
    return {b.start: i for i, b in enumerate(data.time_blocks) if b.kind == "teaching"}


def test_tiny_two_pairs_two_free_half_days_different_half_days():
    data = _tiny_two_pairs(flag=True)
    result = solve(data, SolveOptions(time_limit_seconds=5))
    assert result.status in {"OPTIMAL", "FEASIBLE"}, result.diagnostics
    assert validate(data, result.placements).ok, validate(data, result.placements).as_dict()
    assert lab_half_day_metrics(data, result.placements)["section_half_days_with_multiple_lab_blocks"] == 0
    index = _blocks_by_start(data)
    sessions = {s.code: s for s in data.sessions}
    half_a = {half_of_block(data.time_blocks, index[p.start]) for p in result.placements if sessions[p.session_code].pair_key == "LAB1"}
    half_b = {half_of_block(data.time_blocks, index[p.start]) for p in result.placements if sessions[p.session_code].pair_key == "LAB2"}
    assert half_a != half_b


def test_tiny_two_pairs_one_free_half_day_infeasible_names_section():
    data = _tiny_two_pairs(flag=True)
    # only morning is teaching + only one working day = one free half-day
    data = replace(data, time_blocks=tuple(b for b in data.time_blocks if b.start < 12 * 60 or b.kind == "lunch"))
    result = solve(data, SolveOptions(time_limit_seconds=5))
    assert result.status == "INFEASIBLE", result.diagnostics
    assert any(SE in note for note in result.diagnostics), result.diagnostics


def test_tiny_two_pairs_flag_no_both_fit_one_half_day():
    data = _tiny_two_pairs(flag=False)
    result = solve(data, SolveOptions(time_limit_seconds=5))
    assert result.status in {"OPTIMAL", "FEASIBLE"}, result.diagnostics
    # no hard lab_mix; independent validator also silent when flag no
    assert lab_half_day_metrics(data, result.placements)["section_half_days_with_lab_block"] == 1
    assert lab_half_day_metrics(data, result.placements)["section_half_days_with_multiple_lab_blocks"] == 1
    assert validate(data, result.placements).count("lab_mix") == 0
