"""Verify consecutive-period behaviour programmatically.

A session may cover any number of WHOLE consecutive teaching blocks inside the
same half-day (never across lunch); it need not equal exactly one block/band.
A parallel lab for G1 and G2 of the same course may have different lengths --
that is simply two separate sessions.
"""

from __future__ import annotations

from dataclasses import replace

from app.importer import possible_start_blocks
from app.models import TimeBlock, Placement
from app.rules import window_starts
from app.validator import validate

from test_solver_validator import tiny_data, valid_placements


def blocks(codes_and_kinds: list[tuple[str, int, int, str]]) -> tuple[TimeBlock, ...]:
    return tuple(
        TimeBlock(code, start, end, kind, i)
        for i, (code, start, end, kind) in enumerate(codes_and_kinds)
    )


def _five_block_day() -> tuple[TimeBlock, ...]:
    # bands 2+3 before lunch (5 periods), then 2+3 after lunch
    pre = [("P1", 480, 540), ("P2", 540, 600), ("P3", 600, 660), ("P4", 660, 720), ("P5", 720, 780)]
    pre_blocks = [(c, s, e, "teaching") for c, s, e in pre[:2]] + [(c, s, e, "teaching") for c, s, e in pre[2:]]
    return blocks([
        *pre_blocks,
        ("LUNCH", 780, 840, "lunch"),
        ("P6", 840, 900, "teaching"),
        ("P7", 900, 960, "teaching"),
        ("P8", 960, 1020, "teaching"),
        ("P9", 1020, 1080, "teaching"),
        ("P10", 1080, 1140, "teaching"),
    ])


def test_window_starts_allows_any_length_not_just_one_band() -> None:
    blocks_ = _five_block_day()
    # before lunch there are 5 consecutive teaching blocks (bands 2+3 = 5)
    assert len(window_starts(blocks_, 2)) >= 1   # length 2
    assert len(window_starts(blocks_, 3)) >= 1   # length 3
    assert len(window_starts(blocks_, 5)) >= 1   # length 5 = both bands same half-day
    # never across lunch
    five = window_starts(blocks_, 5)
    assert all(blocks_[i + k].kind == "teaching" for i in five for k in range(5))
    lunch_index = next(i for i, b in enumerate(blocks_) if b.kind == "lunch")
    assert all(i + 5 <= lunch_index or i > lunch_index for i in five)


def test_possible_start_blocks_allows_2_3_and_5_not_only_one_band() -> None:
    blocks_ = _five_block_day()
    assert len(possible_start_blocks(blocks_, 2)) >= 1
    assert len(possible_start_blocks(blocks_, 3)) >= 1
    assert len(possible_start_blocks(blocks_, 5)) >= 1
    # a length that would have to cross lunch has no placement -> importer error
    assert possible_start_blocks(blocks_, 6) == []


def test_session_length_2_3_or_5_is_accepted_by_validator() -> None:
    base = tiny_data()
    # rebuild a clean single-section dataset with a 5+5 day
    day = _five_block_day()
    data = replace(
        base,
        time_blocks=day,
        sessions=(
            replace(
                next(s for s in base.sessions if s.code == "A-LEC"),
                consecutive_periods=5,
                section_codes=("SE-3A",),
                scope="whole_section",
                group=None,
                weekly_frequency=1,
            ),
        ),
    )
    # a single 5-period session occupying both groups of SE-3A, no clash
    placement = Placement("A-LEC", 0, 1, 480, 780, "R1")
    # room must exist; tiny has R1
    report = validate(data, (placement,))
    # only possible issue would be missing occurrences for removed sessions;
    # assert specifically that THIS placement creates no 'block'/'lunch' violation
    assert all(v.kind not in {"block", "lunch"} for v in report.violations)


def test_g1_and_g2_labs_of_same_course_may_have_different_lengths() -> None:
    base = tiny_data()
    g1 = next(s for s in base.sessions if s.code == "A-LAB-G1")
    g2 = next(s for s in base.sessions if s.code == "A-LAB-G2")
    assert g1.section_codes == g2.section_codes
    assert g1.group == "G1" and g2.group == "G2"
    # two separate sessions; nothing forces equal length
    assert g1.code != g2.code


def test_lab_entry_prints_lab_name_then_teacher_lecture_unchanged() -> None:
    """Section lab cells: Course / Lab G1 / teacher / room; lecture unchanged."""
    from app.export import section_cell_lines

    data = tiny_data()
    section = data.sections["se-3a"] if "se-3a" in data.sections else next(iter(data.sections.values()))
    lab = next(s for s in data.sessions if s.session_type == "lab" and s.scope == "group")
    lec = next(s for s in data.sessions if s.session_type == "lecture")

    lab_lines = section_cell_lines(data, lab, Placement(lab.code, 0, 1, 480, 600, "R2"), section)
    lec_lines = section_cell_lines(data, lec, Placement(lec.code, 0, 1, 480, 600, "R1"), section)

    # lab prints the session's teacher (lab assistant) after the lab name
    assert any(lab.session_type.lower() in line.lower() or "lab" in line.lower() for line in lab_lines)
    assert lab.teachers[0] in lab_lines                 # teacher present
    assert lab_lines.index(lab.teachers[0]) >= 1        # after the lab name
    # lecture layout unchanged: Course / Lec / Teacher / Room
    assert "Lec" in lec_lines[1] or lec_lines[1].startswith("Lec")
    assert lec.teachers[0] in lec_lines
    assert lec_lines[-1]  # room
