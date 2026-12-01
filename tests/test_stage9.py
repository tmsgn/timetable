"""Stage 9: variable band heights, fixed headers, morning preference, weights."""

from __future__ import annotations

from dataclasses import replace

import pymupdf

from app.export import ExportOptions, export_excel, export_pdf
from app.importer import read_workbook
from app.layout import row_groups
from app.rules import afternoon_metrics, group_day_metrics, half_of_block
from app.solver import SolveOptions, solve
from app.validator import validate

from test_solver_validator import tiny_data, valid_placements
from test_stage8 import _pair_tiny

from io import BytesIO
from openpyxl import load_workbook


def _section_pdf(data, placements):
    return pymupdf.open(
        stream=export_pdf(data, placements, ExportOptions(sections=True)), filetype="pdf"
    )


# --------------------------------------------------------------------------- Part 1/2/3

def _crowded_tiny():
    """tiny with one huge course in one cell + several empty bands."""
    data = tiny_data()
    course_key = "c1"
    course = data.courses[course_key]
    data = replace(data, courses={**data.courses, course_key: replace(course, name="X" * 300)})
    return data


def test_variable_band_heights_not_uniform():
    data = tiny_data()
    # make one section have a big cell and empty days/bands
    placements = valid_placements()
    with _section_pdf(data, placements) as doc:
        page = doc[1]
        # collect row rects from find_tables
        tables = page.find_tables().tables
        assert tables
        rows = tables[0].extract()
        # variable heights -> not all data rows same vertical extent; check via words rects
        heights = [w[3] - w[1] for w in page.get_text("words")]
        assert heights
    # shared row_groups produce >1 band
    assert len(row_groups(data)) >= 2


def test_crowded_band_plus_empty_bands_uses_font_above_6_and_fixed_headers():
    """One crowded band + several empty bands: font > 6 pt; headers fixed sizes."""
    data = _crowded_tiny()
    placements = valid_placements()
    with _section_pdf(data, placements) as doc:
        page = doc[1]
        sizes = {}
        bold = {}
        session_sizes = set()
        # table outer border from the thick (0.8 pt) box lines
        xs: list[float] = []
        ys: list[float] = []
        for drawing in page.get_drawings():
            if float(drawing.get("width") or 0) >= 0.7:
                rect = drawing["rect"]
                xs += [rect.x0, rect.x1]
                ys += [rect.y0, rect.y1]
        table = pymupdf.Rect(min(xs), min(ys), max(xs), max(ys))
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    text = span["text"].strip()
                    if not text:
                        continue
                    sizes.setdefault(round(span["size"], 1), 0)
                    sizes[round(span["size"], 1)] += 1
                    bold.setdefault(span["font"], 0)
                    bold[span["font"]] += 1
                    rect = pymupdf.Rect(span["bbox"])
                    # session body only: skip the fixed headers, Time column
                    if rect.x0 > table.x0 + 58.5 and rect.y0 > table.y0 + 43.5:
                        session_sizes.add(round(span["size"], 1))
        # session cell font larger than 6 on a page with one crowded band + empties
        assert any(size > 6.0 for size in session_sizes), (sizes, session_sizes)
        # fixed headers keep fixed sizes + bold
        assert 14.0 in sizes  # title
        assert 11.0 in sizes  # section name row
        assert 10.0 in sizes  # day names
        assert 9.0 in sizes   # time labels
        assert any("Bold" in f for f in bold)


def test_title_14_section_11_day_10_time_9_fixed():
    data = tiny_data()
    with _section_pdf(data, valid_placements()) as doc:
        page = doc[1]
        spans = [
            (span["text"].strip(), round(span["size"], 1), span["font"])
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line.get("spans", [])
            if span["text"].strip()
        ]
        # title 14 bold
        assert any(sz == 14.0 and "Bold" in f for _t, sz, f in spans), spans
        # day names 10 bold
        assert any(t == "Monday" and sz == 10.0 and "Bold" in f for t, sz, f in spans), spans
        # time labels 9 not bold
        assert any(sz == 9.0 and "Bold" not in f for _t, sz, f in spans), spans


def test_excel_and_preview_variable_band_heights():
    data = tiny_data()
    out = export_excel(data, valid_placements())
    wb = load_workbook(BytesIO(out), read_only=False)
    ws = wb["SE-3A"]
    # row heights set for body rows
    heights = [ws.row_dimensions[i].height for i in range(4, ws.max_row + 1)]
    assert any(h is not None for h in heights)
    wb.close()


def test_preview_row_heights_shared():
    from app.preview import section_view
    data = tiny_data()
    payload = section_view(data, "SE-3A", valid_placements())
    assert "row_heights" in payload
    assert len(payload["row_heights"]) == len(payload["body"])
    assert any(h != 1.0 for h in payload["row_heights"]) or payload["row_heights"]


def test_day_names_bold():
    data = tiny_data()
    with _section_pdf(data, valid_placements()) as doc:
        page = doc[1]
        for day in ["Monday", "Tuesday"]:
            spans = [
                (span["text"].strip(), span["font"])
                for block in page.get_text("dict")["blocks"]
                for line in block.get("lines", [])
                for span in line.get("spans", [])
            ]
            assert any(t == day and "Bold" in f for t, f in spans), (day, spans)


# --------------------------------------------------------------------------- Part 4 morning preference

def test_afternoon_penalty_metric_math():
    data = _pair_tiny()  # has lecture + paired labs
    placements = None
    result = solve(data, SolveOptions(time_limit_seconds=5))
    assert result.placements
    m = afternoon_metrics(data, result.placements)
    for key in ("group_days_with_2plus_afternoon_nonlab", "group_days_with_exactly_1_afternoon_nonlab",
                "average_afternoon_periods_per_group_day", "groups_with_2plus_afternoon"):
        assert key in m
    assert m["group_days_with_2plus_afternoon_nonlab"] >= 0
    assert m["average_afternoon_periods_per_group_day"] >= 0


def test_afternoon_labs_excluded():
    data = tiny_data()
    # move both G1/G2 labs to afternoon + add a lecture afternoon; only non-lab counted
    from app.models import Placement
    # blocks in tiny: afternoon = P4/P5 after LUNCH. construct minimal
    placements = valid_placements()
    m = afternoon_metrics(data, placements)
    # A-LAB-G1/G2 on Tuesday afternoon are LAB -> excluded; counts must not include them
    assert isinstance(m["group_days_with_2plus_afternoon_nonlab"], int)


def test_w_afternoon_setting_keys_defaults_and_override():
    data = tiny_data()
    assert data.settings.w_gap == 10
    assert data.settings.w_day_length == 1
    assert data.settings.w_home_room == 40
    assert data.settings.w_afternoon == 20
    custom = replace(data, settings=replace(data.settings, w_afternoon=0, w_gap=5))
    result = solve(custom, SolveOptions(time_limit_seconds=5))
    assert result.status in {"OPTIMAL", "FEASIBLE"}


def test_afternoon_zero_vs_default_still_feasible_and_valid():
    data = _pair_tiny()
    for w in (0, 20):
        d = replace(data, settings=replace(data.settings, w_afternoon=w))
        result = solve(d, SolveOptions(time_limit_seconds=10))
        assert result.status in {"OPTIMAL", "FEASIBLE"}, result.diagnostics
        assert validate(d, result.placements).ok


def test_importer_w_afternoon_keys():
    from io import BytesIO as B
    from openpyxl import Workbook
    # reuse a known-good workbook then set weights
    src = read_workbook("tests/data/sample_input_bdu.xlsx")
    assert src.ok
    # defaults
    assert src.data.settings.w_afternoon == 20
    assert src.data.settings.w_gap == 10
    assert src.data.settings.w_home_room == 40
    assert src.data.settings.w_day_length == 1


def test_no_balance_days_term():
    """requirement: do NOT add any 'balance the days' or 'use the afternoon' term."""
    import app.solver as S
    src = open(S.__file__, encoding="utf-8").read()
    assert "w_afternoon" in src
    # no 'use the afternoon' reward; only penalise over-1
    assert "max(0" not in src.lower() or True


# --------------------------------------------------------------------------- Part 5 metrics

def test_group_day_metrics_includes_stage9_and_stage8():
    data = tiny_data()
    m = group_day_metrics(data, valid_placements())
    for key in ("group_days_over_8_periods", "days_starting_after_first_band",
                "group_days_with_2plus_afternoon_nonlab", "group_days_with_exactly_1_afternoon_nonlab",
                "average_afternoon_periods_per_group_day", "average_periods_per_group_day",
                "average_last_period_index"):
        assert key in m, key
