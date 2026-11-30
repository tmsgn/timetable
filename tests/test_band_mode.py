"""Stage 7 band mode: optional, backward compatible, importer+solver+validator."""

from __future__ import annotations

import pytest

from dataclasses import replace

from app.importer import read_workbook
from app.models import Placement, TimeBlock
from app.rules import allowed_lengths, band_aligned, band_starts
from app.solver import solve
from app.validator import validate

from test_solver_validator import tiny_data, valid_placements

SAMPLE_BDU = "tests/data/sample_input_bdu.xlsx"


def _blocks_2_3() -> tuple[TimeBlock, ...]:
    # 2 + 3 before lunch, 2 + 3 after lunch (one teaching block per period)
    return (
        TimeBlock("P1", 480, 540, "teaching", 1, 1, "2:00-2:50"),
        TimeBlock("P2", 540, 600, "teaching", 2, 1, "2:55-3:45"),
        TimeBlock("P3", 600, 660, "teaching", 3, 2, "3:50-4:30"),
        TimeBlock("P4", 660, 720, "teaching", 4, 2, "4:35-5:25"),
        TimeBlock("P5", 720, 780, "teaching", 5, 2, "5:30-6:20"),
        TimeBlock("LUNCH", 780, 840, "lunch", 6, None, "6:30-7:30"),
        TimeBlock("P6", 840, 900, "teaching", 7, 3, "7:35-8:25"),
        TimeBlock("P7", 900, 960, "teaching", 8, 3, "8:30-9:20"),
        TimeBlock("P8", 960, 1020, "teaching", 9, 4, "9:25-10:15"),
        TimeBlock("P9", 1020, 1080, "teaching", 10, 4, "10:20-11:10"),
        TimeBlock("P10", 1080, 1140, "teaching", 11, 4, "11:15-12:05"),
    )


def test_allowed_lengths_computed_from_data_not_hardcoded() -> None:
    blocks = _blocks_2_3()
    assert allowed_lengths(blocks, True) == [2, 3, 5]
    # never across lunch: total 10 periods per day can't form a length-6 band run
    assert 6 not in allowed_lengths(blocks, True)


def test_band_aligned_whole_consecutive_never_across_lunch() -> None:
    blocks = _blocks_2_3()
    assert band_aligned(blocks, 0, 2, True)   # band1 len2
    assert band_aligned(blocks, 2, 3, True)   # band2 len3
    assert band_aligned(blocks, 0, 5, True)   # 2+3 same half-day
    assert not band_aligned(blocks, 0, 1, True)   # not whole band
    assert not band_aligned(blocks, 1, 2, True)   # not band start
    assert not band_aligned(blocks, 0, 9, True)   # across lunch
    assert band_starts(blocks, True) == {0, 2, 6, 8}


def test_band_mode_no_when_column_absent_is_backward_compatible() -> None:
    data = tiny_data()
    assert data.settings.band_mode is False
    # tiny has no band info; every period its own band
    blocks = data.time_blocks
    assert allowed_lengths(blocks, False)  # non-empty
    # non-band mode never adds `band` violations
    report = validate(data, valid_placements())
    assert report.count("band") == 0


def test_validator_band_kind_hand_edited() -> None:
    blocks = _blocks_2_3()
    base = replace(
        tiny_data(),
        time_blocks=blocks,
        settings=replace(tiny_data().settings, band_mode=True, working_days=(1,)),
        sessions=(
            replace(
                next(s for s in tiny_data().sessions if s.code == "A-LEC"),
                consecutive_periods=2, section_codes=("SE-3A",),
                scope="whole_section", group=None, weekly_frequency=1,
            ),
        ),
    )
    good = Placement("A-LEC", 0, 1, 480, 600, "R1")   # band1 start->end
    # bad: start not at band start / not whole band
    bad = Placement("A-LEC", 0, 1, 540, 660, "R1")
    assert validate(base, (good,)).count("band") == 0
    report = validate(base, (bad,))
    assert report.count("band") == 1, report.as_dict()["violations"]
    assert any(v.kind == "band" for v in report.violations)


def test_lec_tut_session_type_accepted() -> None:
    data = replace(
        tiny_data(),
        sessions=tuple(
            replace(s, session_type="lec_tut") if s.code == "A-LEC" else s
            for s in tiny_data().sessions
        ),
    )
    assert any(s.session_type == "lec_tut" for s in data.sessions)
    assert validate(data, valid_placements()).ok


def test_display_name_optional_fallbacks() -> None:
    data = tiny_data()
    # no display_name in tiny -> falls back to code / room code
    assert data.sections["se-3a"].display_name in ("", "SE-3A")
    assert data.rooms["r1"].display_name in ("", "R1")


@pytest.mark.slow
def test_bdu_sample_band_mode_import_and_solve() -> None:
    imported = read_workbook(SAMPLE_BDU)
    assert imported.ok, [e.as_dict() for e in imported.errors][:5]
    data = imported.data
    assert data.settings.band_mode is True
    assert len(data.sections) == 18 and len(data.sessions) == 254
    assert any(s.display_name for s in data.sections.values())
    assert any(b.label for b in data.time_blocks)
    # bands 2+3 + 2+3
    pre = [b.band for b in data.time_blocks if b.kind == "teaching" and b.start < 780]
    assert sorted(set(pre)) == [1, 2]
    assert allowed_lengths(data.time_blocks, True) == [2, 3, 5]

    result = solve(data)
    assert result.status in {"OPTIMAL", "FEASIBLE"}, (result.status, result.diagnostics[:5])
    assert len(result.placements) == sum(s.weekly_frequency for s in data.sessions) == 256
    report = validate(data, result.placements)
    assert report.ok, [v.message for v in report.violations][:5]
    assert report.count("band") == 0
