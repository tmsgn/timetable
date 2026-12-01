"""Solver and independent-validator tests on a hand-made tiny faculty."""

from __future__ import annotations

from dataclasses import replace

import pytest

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
from app.solver import solve
from app.validator import validate


def _key(value: str) -> str:
    return normalize_key(value)


def tiny_data() -> ImportData:
    """3 sections, 4 teachers, 3 rooms, 5 teaching blocks split by lunch."""
    settings = Settings("Tiny Faculty", (1, 2, 3), solver_time_limit_seconds=3)
    blocks = (
        TimeBlock("P1", 8 * 60, 9 * 60, "teaching", 2),
        TimeBlock("P2", 9 * 60, 10 * 60, "teaching", 3),
        TimeBlock("P3", 10 * 60, 11 * 60, "teaching", 4),
        TimeBlock("LUNCH", 11 * 60, 12 * 60, "lunch", 5),
        TimeBlock("P4", 12 * 60, 13 * 60, "teaching", 6),
        TimeBlock("P5", 13 * 60, 14 * 60, "teaching", 7),
    )
    teachers = {
        _key("Alice"): Teacher("Alice", "Dr.", (1, 2, 3), None, None, 120, 600, 2),
        _key("Bob"): Teacher("Bob", "Mr.", (1, 2, 3), None, None, 120, 600, 3),
        _key("Carol"): Teacher("Carol", "Ms.", (1, 2, 3), None, None, 120, 600, 4),
        _key("Dave"): Teacher("Dave", "Mr.", (1, 2), None, None, 240, 400, 5),
    }
    rooms = {
        _key("R1"): Room("R1", "Main", 60, "lecture_hall", ("PROJECTOR",), 2),
        _key("R2"): Room("R2", "Lab", 40, "project_lab", ("GPU", "PROJECTOR"), 3),
        _key("R3"): Room("R3", "Lab", 20, "project_lab", ("GPU",), 4),
    }
    sections = {
        _key("SE-3A"): Section("SE-3A", "Software Engineering", "Computing", 3, 60, 30, 30, 2),
        _key("SE-3B"): Section("SE-3B", "Software Engineering", "Computing", 3, 60, 30, 30, 3),
        _key("CS-3A"): Section("CS-3A", "Computer Science", "Computing", 3, 40, 20, 20, 4),
    }
    courses = {
        _key("C1"): Course("C1", "Data Structures", 3, 2),
        _key("C2"): Course("C2", "Networks", 3, 3),
    }
    two_period = ("P1", "P2", "P4")
    one_period = ("P1", "P2", "P3", "P4", "P5")
    sessions = (
        Session("A-LEC", "C1", "Data Structures", "lecture", 1, 2, "whole_section", ("SE-3A",), None, ("Alice",), 50, "lecture_hall", ("PROJECTOR",), 2, two_period),
        Session("A-LAB-G1", "C1", "Data Structures Lab", "lab", 1, 2, "group", ("SE-3A",), "G1", ("Bob",), 25, "project_lab", ("GPU",), 3, two_period),
        Session("A-LAB-G2", "C1", "Data Structures Lab", "lab", 1, 2, "group", ("SE-3A",), "G2", ("Carol",), 20, "project_lab", ("GPU",), 4, two_period),
        Session("B-LEC", "C2", "Networks", "lecture", 1, 2, "whole_section", ("SE-3B",), None, ("Alice",), 50, "lecture_hall", ("PROJECTOR",), 5, two_period),
        Session("C-TUT", "C2", "Networks Tutorial", "tutorial", 1, 1, "whole_section", ("CS-3A",), None, ("Dave",), 20, "project_lab", ("GPU", "PROJECTOR"), 6, one_period),
        Session("B-TUT", "C2", "Networks Tutorial", "tutorial", 2, 1, "whole_section", ("SE-3B",), None, ("Dave",), 20, "lecture_hall", ("PROJECTOR",), 7, one_period),
    )
    return ImportData(settings, blocks, teachers, rooms, sections, courses, sessions)


def valid_placements() -> tuple[Placement, ...]:
    """A hand-built valid week; Stage 12 has at most one lab block per half-day."""
    return (
        Placement("A-LEC", 0, 1, 8 * 60, 10 * 60, "R1"),
        Placement("A-LAB-G1", 0, 2, 8 * 60, 10 * 60, "R2"),
        Placement("A-LAB-G2", 0, 2, 12 * 60, 14 * 60, "R3"),
        Placement("B-LEC", 0, 3, 8 * 60, 10 * 60, "R1"),
        Placement("C-TUT", 0, 1, 12 * 60, 13 * 60, "R2"),
        Placement("B-TUT", 0, 1, 13 * 60, 14 * 60, "R1"),
        Placement("B-TUT", 1, 2, 13 * 60, 14 * 60, "R1"),
    )


def edit(placements, code: str, occurrence: int = 0, **changes):
    return tuple(
        replace(placement, **changes)
        if placement.session_code == code and placement.occurrence == occurrence
        else placement
        for placement in placements
    )


def without(placements, code: str, occurrence: int = 0):
    return tuple(
        placement
        for placement in placements
        if not (
            placement.session_code == code and placement.occurrence == occurrence
        )
    )


def with_teacher(data: ImportData, name: str, **changes) -> ImportData:
    key = _key(name)
    teachers = dict(data.teachers)
    teachers[key] = replace(teachers[key], **changes)
    return replace(data, teachers=teachers)


@pytest.fixture(scope="module")
def solved():
    data = tiny_data()
    return data, solve(data)


# ------------------------------------------------------------------ solver


def test_tiny_case_solves_and_validator_reports_zero(solved):
    data, result = solved

    assert result.status in {"OPTIMAL", "FEASIBLE"}
    assert result.placements
    assert len(result.placements) == 7
    assert result.runtime_ms >= 0
    report = validate(data, result.placements)
    assert report.ok, report.as_dict()

    second_occurrence_days = {
        placement.day for placement in result.placements if placement.session_code == "B-TUT"
    }
    assert len(second_occurrence_days) == 2
    assert result.model_stats["occurrences"] == 7


def test_g1_and_g2_labs_at_the_same_time_are_accepted():
    base = tiny_data()
    data = replace(base, settings=replace(base.settings, one_lab_per_half_day=False))
    placements = edit(valid_placements(), "A-LAB-G2", start=8 * 60, end=10 * 60)
    report = validate(data, placements)

    assert report.ok, report.as_dict()
    g1 = next(item for item in placements if item.session_code == "A-LAB-G1")
    g2 = next(item for item in placements if item.session_code == "A-LAB-G2")
    assert (g1.day, g1.start) == (g2.day, g2.start)


def test_infeasible_case_has_readable_diagnostics():
    data = with_teacher(tiny_data(), "Alice", max_minutes_per_week=60)

    result = solve(data)

    assert result.status == "INFEASIBLE"
    assert result.placements == ()
    assert result.diagnostics
    assert any("Alice" in message and "max_minutes_per_week" in message for message in result.diagnostics)


# -------------------------------------------------------------- violations


def test_teacher_clash():
    data = tiny_data()
    placements = edit(valid_placements(), "B-LEC", day=1, room_code="R2")
    report = validate(data, placements)
    assert report.count("teacher_clash") >= 1, report.as_dict()


def test_room_clash():
    data = tiny_data()
    placements = edit(
        valid_placements(), "C-TUT", day=1, start=8 * 60, end=9 * 60, room_code="R1"
    )
    report = validate(data, placements)
    assert report.count("room_clash") >= 1, report.as_dict()


def test_group_clash():
    data = tiny_data()
    placements = edit(valid_placements(), "A-LEC", day=2)
    report = validate(data, placements)
    assert report.count("group_clash") >= 1, report.as_dict()


def test_lunch_crossing():
    data = tiny_data()
    placements = edit(valid_placements(), "A-LEC", start=10 * 60, end=12 * 60)
    report = validate(data, placements)
    assert report.count("lunch") >= 1, report.as_dict()


def test_non_working_day():
    data = tiny_data()
    placements = edit(valid_placements(), "C-TUT", day=6)
    report = validate(data, placements)
    assert report.count("day") >= 1, report.as_dict()


def test_non_teaching_block():
    data = tiny_data()
    placements = edit(valid_placements(), "C-TUT", start=11 * 60, end=12 * 60)
    report = validate(data, placements)
    assert report.count("block") >= 1, report.as_dict()


def test_room_capacity_violation():
    data = tiny_data()
    placements = edit(valid_placements(), "A-LAB-G1", room_code="R3")
    placements = edit(placements, "A-LAB-G2", room_code="R2")
    report = validate(data, placements)
    assert report.count("room_capacity") >= 1, report.as_dict()


def test_room_type_violation():
    data = tiny_data()
    placements = edit(valid_placements(), "C-TUT", room_code="R1")
    report = validate(data, placements)
    assert report.count("room_type") >= 1, report.as_dict()


def test_room_feature_violation():
    data = tiny_data()
    placements = edit(valid_placements(), "C-TUT", room_code="R3")
    report = validate(data, placements)
    assert report.count("room_feature") >= 1, report.as_dict()


def test_teacher_availability_day_violation():
    data = tiny_data()
    placements = edit(valid_placements(), "C-TUT", day=3)
    report = validate(data, placements)
    assert report.count("availability") >= 1, report.as_dict()


def test_teacher_availability_time_range_violation():
    data = with_teacher(tiny_data(), "Dave", available_to=13 * 60)
    report = validate(data, valid_placements())
    assert report.count("availability") >= 1, report.as_dict()
    assert any("available" in message for message in report.messages("availability"))


def test_daily_workload_violation():
    data = tiny_data()
    placements = edit(
        valid_placements(), "A-LEC", day=3, start=12 * 60, end=14 * 60
    )
    report = validate(data, placements)
    assert any(
        "minutes on" in message for message in report.messages("workload")
    ), report.as_dict()


def test_weekly_workload_violation():
    data = with_teacher(tiny_data(), "Alice", max_minutes_per_week=200)
    report = validate(data, valid_placements())
    assert any(
        "minutes this week" in message for message in report.messages("workload")
    ), report.as_dict()


def test_wrong_number_of_occurrences():
    data = tiny_data()
    placements = without(valid_placements(), "C-TUT")
    report = validate(data, placements)
    assert report.count("occurrence") >= 1, report.as_dict()


def test_repeated_day_for_one_session():
    data = tiny_data()
    placements = edit(valid_placements(), "B-TUT", occurrence=1, day=1, start=10 * 60, end=11 * 60)
    report = validate(data, placements)
    assert report.count("repeated_day") >= 1, report.as_dict()


def test_unknown_session():
    data = tiny_data()
    placements = edit(valid_placements(), "C-TUT", session_code="NOPE")
    report = validate(data, placements)
    assert report.count("unknown_session") >= 1, report.as_dict()
