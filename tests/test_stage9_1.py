"""Stage 9.1: per-row time-label floor and overlap-free layouts.

Every period row now has a hard floor (fixed 9 pt time label x 1.2 line height
+ 2 x cell padding).  This module checks the PDF (sections, teachers, rooms),
the Excel row heights and the web preview row heights against that floor, and
asserts that no two Time-column labels overlap or escape the table border.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook

from app.export import (
    CONTENT_WIDTH,
    TIME_COLUMN_WIDTH,
    ExportOptions,
    _cell_need,
    export_excel,
    export_pdf,
    teacher_cell_lines,
)
from app.importer import read_workbook
from app.layout import (
    MAX_ROW_FACTOR,
    ROW_FLOOR_PT,
    build_day_grid,
    row_groups,
)
from app.preview import section_view
from app.solver import SolveOptions, solve
from app.validator import validate

from test_solver_validator import tiny_data, valid_placements

DATA = Path(__file__).parent / "data"
BDU = DATA / "sample_input_bdu.xlsx"
PAIRS = DATA / "sample_input_pairs_fixed.xlsx"


# --------------------------------------------------------------------------- helpers

def _table_bbox(page: pymupdf.Page) -> pymupdf.Rect:
    """Outer table rectangle from the thick (0.8 pt) box lines."""
    xs: list[float] = []
    ys: list[float] = []
    for drawing in page.get_drawings():
        if float(drawing.get("width") or 0) >= 0.7:
            rect = drawing["rect"]
            xs += [rect.x0, rect.x1]
            ys += [rect.y0, rect.y1]
    assert xs and ys, f"page {page.number + 1}: no table border found"
    return pymupdf.Rect(min(xs), min(ys), max(xs), max(ys))


def _time_labels(page: pymupdf.Page, table: pymupdf.Rect) -> list[dict]:
    """All Time-column label spans, including labels that escaped the table."""
    labels: list[dict] = []
    column_right = table.x0 + TIME_COLUMN_WIDTH + 1.5
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                text = span["text"].strip()
                if not text or text == "Time":
                    continue
                rect = pymupdf.Rect(span["bbox"])
                if rect.x0 < table.x0 - 1.5 or rect.x1 > column_right:
                    continue
                # keep labels that hang below the table so they are caught,
                # but stop before the footer
                if rect.y0 < table.y0 - 2 or rect.y1 > page.rect.height - 30:
                    continue
                labels.append(
                    {"rect": rect, "size": float(span["size"]), "text": text}
                )
    labels.sort(key=lambda item: (item["rect"].y0, item["rect"].x0))
    return labels


def _intersection_area(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    width = min(a.x1, b.x1) - max(a.x0, b.x0)
    height = min(a.y1, b.y1) - max(a.y0, b.y0)
    if width <= 0 or height <= 0:
        return 0.0
    return width * height


def _check_pdf_pages(pdf: bytes, name: str):
    """Assert label rules on EVERY page; return (min_clear_gap, page, a, b)."""
    document = pymupdf.open(stream=pdf, filetype="pdf")
    failures: list[str] = []
    minimum: tuple[float, int, str, str] | None = None
    try:
        for page in document:
            table = _table_bbox(page)
            labels = _time_labels(page, table)
            if not labels:
                failures.append(f"{name} page {page.number + 1}: no time labels")
                continue
            # the table itself must stay inside the page
            if table.y1 > page.rect.height - 20 + 0.5:
                failures.append(
                    f"{name} page {page.number + 1}: table bottom {table.y1:.1f} "
                    f"outside page"
                )
            if table.x1 > page.rect.width - 10 + 0.5:
                failures.append(
                    f"{name} page {page.number + 1}: table right {table.x1:.1f} "
                    f"outside page"
                )
            for index, label in enumerate(labels):
                rect = label["rect"]
                # fully inside the table outer rectangle
                if (
                    rect.x0 < table.x0 - 0.5
                    or rect.x1 > table.x1 + 0.5
                    or rect.y0 < table.y0 - 0.5
                    or rect.y1 > table.y1 + 0.5
                ):
                    failures.append(
                        f"{name} page {page.number + 1}: label {label['text']!r} "
                        f"outside table {tuple(round(v, 1) for v in rect)} "
                        f"vs {tuple(round(v, 1) for v in table)}"
                    )
                # no two label boxes intersect
                for other in labels[index + 1:]:
                    if _intersection_area(rect, other["rect"]) > 0.01:
                        failures.append(
                            f"{name} page {page.number + 1}: labels overlap "
                            f"{label['text']!r} / {other['text']!r}"
                        )
                # consecutive labels at least their font height apart
                if index + 1 < len(labels):
                    nxt = labels[index + 1]
                    separation = nxt["rect"].y0 - rect.y0
                    required = max(label["size"], nxt["size"])
                    if separation < required - 0.1:
                        failures.append(
                            f"{name} page {page.number + 1}: labels too close "
                            f"{label['text']!r} / {nxt['text']!r} "
                            f"({separation:.2f} < {required:.2f})"
                        )
                    gap = nxt["rect"].y0 - rect.y1
                    if minimum is None or gap < minimum[0]:
                        minimum = (
                            gap,
                            page.number + 1,
                            label["text"],
                            nxt["text"],
                        )
    finally:
        document.close()
    assert not failures, "\n".join(failures[:12])
    assert minimum is not None, f"{name}: no consecutive time labels found"
    return minimum


def _row_heights(page: pymupdf.Page, table: pymupdf.Rect) -> list[float]:
    """Unique horizontal rule y positions -> row heights (headers + body)."""
    ys = sorted(
        {
            round(drawing["rect"].y0, 2)
            for drawing in page.get_drawings()
            if abs(drawing["rect"].y1 - drawing["rect"].y0) < 0.01
            and table.y0 - 0.5 <= drawing["rect"].y0 <= table.y1 + 0.5
        }
    )
    return [round(b - a, 2) for a, b in zip(ys, ys[1:])]


def _session_font_size(page: pymupdf.Page, table: pymupdf.Rect) -> float:
    sizes: list[float] = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                rect = pymupdf.Rect(span["bbox"])
                if rect.x0 > table.x0 + TIME_COLUMN_WIDTH + 1.5 and rect.y0 > table.y0 + 43.5:
                    if span["text"].strip():
                        sizes.append(float(span["size"]))
    assert sizes, f"page {page.number + 1}: no session text"
    return max(sizes)


def _max_row_cap(data, grid, page_size: float) -> float:
    """Largest allowed per-row height from the same content need as export."""
    groups = row_groups(data)
    lunch_groups = {gi for gi, (kind, _g) in enumerate(groups) if kind == "lunch"}
    block_to_group: dict[int, int] = {}
    for gi, (_kind, members) in enumerate(groups):
        for member in members:
            block_to_group[member] = gi
    row_counts = [
        0 if gi in lunch_groups else len(members)
        for gi, (_kind, members) in enumerate(groups)
    ]
    need = [0.0] * len(groups)
    day_width = (CONTENT_WIDTH - TIME_COLUMN_WIDTH) / max(1, len(grid.columns))
    for cell in grid.cells:
        lines: list[str] = []
        for entry_index, entry in enumerate(cell.entries):
            if entry_index:
                lines.append("")
            lines.extend(entry.lines)
        width = max(8.0, (day_width - 6) * max(1, cell.colspan))
        required = _cell_need(lines, page_size, width, session_cell=True)
        spanned = sorted(
            {
                gi
                for block in range(
                    cell.start_block, max(cell.start_block + 1, cell.end_block)
                )
                if (gi := block_to_group.get(block)) is not None
                and gi not in lunch_groups
            }
        )
        if not spanned:
            continue
        share = required / len(spanned)
        for gi in spanned:
            need[gi] = max(need[gi], share)
    caps = [
        MAX_ROW_FACTOR * max(ROW_FLOOR_PT, need[gi] / row_counts[gi])
        for gi in range(len(groups))
        if gi not in lunch_groups and row_counts[gi] > 0
    ]
    return max(caps) if caps else MAX_ROW_FACTOR * ROW_FLOOR_PT


def _find_page(document: pymupdf.Document, needle: str) -> pymupdf.Page:
    for page in document:
        if needle in page.get_text():
            return page
    raise AssertionError(f"page containing {needle!r} not found")


# --------------------------------------------------------------------------- sample fixtures

@pytest.fixture(scope="module")
def bdu_pdf() -> tuple:
    imported = read_workbook(BDU)
    assert imported.ok, [issue.as_dict() for issue in imported.errors]
    data = imported.data
    result = solve(data, SolveOptions(time_limit_seconds=12))
    assert result.status in {"OPTIMAL", "FEASIBLE"}, result.diagnostics
    report = validate(data, result.placements)
    assert report.ok, report.as_dict()
    pdf = export_pdf(
        data, result.placements, ExportOptions(sections=True, teachers=True, rooms=True)
    )
    return data, result.placements, pdf


@pytest.fixture(scope="module")
def pairs_pdf() -> tuple:
    imported = read_workbook(PAIRS)
    assert imported.ok, [issue.as_dict() for issue in imported.errors]
    data = imported.data
    result = solve(data, SolveOptions(time_limit_seconds=15))
    assert result.status in {"OPTIMAL", "FEASIBLE"}, result.diagnostics
    report = validate(data, result.placements)
    assert report.ok, report.as_dict()
    pdf = export_pdf(
        data, result.placements, ExportOptions(sections=True, teachers=True, rooms=True)
    )
    return data, result.placements, pdf


# --------------------------------------------------------------------------- every page

def test_bdu_sample_all_pages_labels_inside_and_not_overlapping(bdu_pdf):
    _data, _placements, pdf = bdu_pdf
    minimum = _check_pdf_pages(pdf, "BDU")
    assert minimum[0] >= 0.0


def test_pairs_fixed_sample_all_pages_labels_inside_and_not_overlapping(pairs_pdf):
    _data, _placements, pdf = pairs_pdf
    minimum = _check_pdf_pages(pdf, "pairs")
    assert minimum[0] >= 0.0


def test_one_lesson_teacher_page_floor_cap_and_no_overlap():
    data = tiny_data()
    placements = tuple(valid_placements())
    pdf = export_pdf(data, placements, ExportOptions(sections=False, teachers=True))
    document = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        page = _find_page(document, "Teacher: Bob")
        table = _table_bbox(page)
        _check_pdf_pages(pdf, "tiny-teacher")
        heights = _row_heights(page, table)
        assert heights, "no rows detected"
        assert min(heights) >= ROW_FLOOR_PT - 0.5, heights
        assert table.y1 <= page.rect.height - 28 + 0.5
        page_size = _session_font_size(page, table)
        grid = build_day_grid(
            data,
            "Bob",
            placements,
            kind="teacher",
            header_section="Teacher: Bob",
            lines_fn=teacher_cell_lines,
        )
        cap = _max_row_cap(data, grid, page_size)
        assert max(heights) <= cap + 0.5, (max(heights), cap, heights)
    finally:
        document.close()


def test_empty_bands_page_uses_floor_not_giant_rows():
    """A teacher with one short lesson leaves most bands empty: floors, no giants."""
    data = tiny_data()
    placements = tuple(valid_placements())
    pdf = export_pdf(data, placements, ExportOptions(sections=False, teachers=True))
    document = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        page = _find_page(document, "Teacher: Bob")
        table = _table_bbox(page)
        heights = _row_heights(page, table)
        body = [height for height in heights if height >= ROW_FLOOR_PT - 0.5]
        assert body
        assert min(body) >= ROW_FLOOR_PT - 0.5
        page_size = _session_font_size(page, table)
        grid = build_day_grid(
            data,
            "Bob",
            placements,
            kind="teacher",
            header_section="Teacher: Bob",
            lines_fn=teacher_cell_lines,
        )
        cap = _max_row_cap(data, grid, page_size)
        assert max(heights) <= cap + 0.5, (max(heights), cap, heights)
    finally:
        document.close()


# --------------------------------------------------------------------------- Excel + preview

def test_excel_every_body_row_height_at_least_floor():
    data = tiny_data()
    placements = tuple(valid_placements())
    workbook = load_workbook(BytesIO(export_excel(data, placements)), read_only=False)
    try:
        worksheet = workbook["SE-3A"]
        # title row 1, section/day headers rows 2-3, body starts row 4
        heights = [
            worksheet.row_dimensions[row].height
            for row in range(4, worksheet.max_row + 1)
        ]
        assert heights
        assert all(height is not None for height in heights), heights
        assert min(heights) >= ROW_FLOOR_PT - 0.01, heights
    finally:
        workbook.close()


def test_preview_every_row_height_at_least_floor():
    payload = section_view(tiny_data(), "SE-3A", tuple(valid_placements()))
    heights = payload["row_heights"]
    assert heights
    assert min(heights) >= ROW_FLOOR_PT - 0.01, heights
    assert len(heights) == len(payload["body"])
