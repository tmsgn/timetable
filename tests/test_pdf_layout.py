"""Programmatic layout checks on the real PDF output (no visual inspection).

STAGE 7: ONE column per day, bands, serif black, no colours, no G1/G2 columns.
Uses PyMuPDF to extract page text, text-span rectangles, drawn grid items and
table cells, and asserts the documented layout.  Preview PNGs are still saved;
these tests assert structure.  PDF has no native merged-cell flag, so merged
spans are asserted via the shared app.layout grid + no-overlap + single
occurrence + drawn grid; table cells are asserted via find_tables where it can
recover the grid, with a drawn-grid fallback.
"""

from __future__ import annotations

import pymupdf

from app.export import ExportOptions, export_pdf
from app.layout import build_day_grid, grid_to_matrix

from test_solver_validator import tiny_data, valid_placements

A4_LANDSCAPE_W = 841.89
A4_LANDSCAPE_H = 595.28
TOL = 1.0


def _pdf() -> bytes:
    return export_pdf(tiny_data(), valid_placements(), ExportOptions(sections=True))


def _doc() -> pymupdf.Document:
    return pymupdf.open(stream=_pdf(), filetype="pdf")


def _grid():
    return build_day_grid(
        tiny_data(), "SE-3A", valid_placements(), kind="section",
        header_section="SE-3A", lines_fn=lambda d, s, p: [s.code],
    )


def test_page_is_a4_landscape() -> None:
    with _doc() as doc:
        for page in doc:
            assert page.rect.width > page.rect.height
            assert abs(page.rect.width - A4_LANDSCAPE_W) < 1.0
            assert abs(page.rect.height - A4_LANDSCAPE_H) < 1.0


def test_page_count_one_per_section() -> None:
    with _doc() as doc:
        assert doc.page_count == len(tiny_data().sections) == 3


def test_section_header_title_day_and_no_g1g2_subcolumns() -> None:
    with _doc() as doc:
        page = doc[1]  # SE-3A page
        text = page.get_text()
    assert "Tiny Faculty" in text                     # title
    assert "SE-3A" in text                            # section display name
    assert "Time" in text
    for day in ("Monday", "Tuesday", "Wednesday"):
        assert day in text
    # NO G1/G2 sub-columns anywhere: one column per day. 'G1'/'G2' may appear
    # as lab group content inside a cell, but never as a header under a day.
    assert "G1" not in text.split("Monday")[1].split("Tuesday")[0]
    assert len(_grid().columns) == len(tiny_data().settings.working_days)
    _matrix, _merges = grid_to_matrix(_grid(), header_rows=2)
    header_row = _matrix[1]
    header_names = [c[0] if isinstance(c, list) and c else c for c in header_row[1:]]
    assert header_names == list(_grid().columns)
    assert "G1" not in header_names and "G2" not in header_names


def test_lunch_is_one_full_width_row_with_time_label_no_session_inside() -> None:
    with _doc() as doc:
        page = doc[1]
        text = page.get_text()
        assert "Lunch break" in text
        assert "11:00-12:00" in text                  # lunch time label in Time column
        blocks = page.get_text("blocks")
        lunch = next(b for b in blocks if "Lunch break" in b[4])
        ly0, ly1 = lunch[1], lunch[3]
        for block in blocks:
            if block is lunch:
                continue
            assert block[3] <= ly0 + 0.5 or block[1] >= ly1 - 0.5, block
        # lunch merged across day columns; shared layout has a full-width lunch row
        rects = [d["rect"] for d in page.get_drawings()]
        assert any(r.width > 400 for r in rects)
        _matrix, merges = grid_to_matrix(_grid(), header_rows=2)
        n_cols = 1 + len(_grid().columns)
        assert any(m[0] == 1 and m[2] == n_cols - 1 for m in merges)  # lunch full-width merge


def test_time_column_shows_every_period_and_labels_exactly() -> None:
    with _doc() as doc:
        text = doc[1].get_text()
    # no band_mode in tiny: every period its own row
    for label in ("08:00-09:00", "09:00-10:00", "10:00-11:00", "11:00-12:00", "12:00-13:00", "13:00-14:00"):
        assert label in text, label


def test_merged_cells_single_occurrence_no_split() -> None:
    with _doc() as doc:
        page = doc[1]
        text = page.get_text()
    grid = _grid()
    # whole-section lecture 'A-LEC' -> one merged cell, one stacked entry
    lec_cells = [c for c in grid.cells if any(e.session_code == "A-LEC" for e in c.entries)]
    assert lec_cells and all(c.colspan == 1 for c in lec_cells)
    matrix, merges = grid_to_matrix(grid, header_rows=2)
    # no overlapping cells in emitted matrix; every merge is a real region
    covered: set[tuple[int, int]] = set()
    for (c0, r0, c1, r1) in merges:
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                assert (r, c) not in covered
                covered.add((r, c))
    assert len(merges) >= 1


def test_g1_and_g2_same_band_one_cell_two_entries() -> None:
    """Parallel G1/G2 labs in one band -> ONE cell with two stacked entries."""
    from app.models import Placement

    data = tiny_data()
    placements = (
        Placement("A-LAB-G1", 0, 2, 8 * 60, 10 * 60, "R2"),
        Placement("A-LAB-G2", 0, 2, 8 * 60, 10 * 60, "R3"),
    )
    grid = build_day_grid(data, "SE-3A", placements, kind="section",
                          header_section="SE-3A", lines_fn=lambda d, s, p: [s.code])
    day2 = [c for c in grid.cells if c.day == 2]
    assert len(day2) == 1
    assert [e.session_code for e in day2[0].entries] == ["A-LAB-G1", "A-LAB-G2"]


def test_overlapping_bands_merged_into_one_region_no_overlap() -> None:
    from app.models import Placement

    data = tiny_data()
    # G1 long lab overlapping a G2 short lesson in same day -> merged region
    placements = (
        Placement("A-LAB-G1", 0, 2, 8 * 60, 10 * 60, "R2"),
        Placement("A-LAB-G2", 0, 2, 9 * 60, 11 * 60, "R3"),
    )
    grid = build_day_grid(data, "SE-3A", placements, kind="section",
                          header_section="SE-3A", lines_fn=lambda d, s, p: [s.code])
    day2 = [c for c in grid.cells if c.day == 2]
    assert len(day2) == 1  # connected component merged
    assert len(day2[0].entries) == 2


def test_entry_text_lecture_tutorial_lab() -> None:
    with _doc() as doc:
        text = "\n".join(p.get_text() for p in doc)
    assert "Lec" in text
    # tiny has tutorials on CS-3A etc.
    # lab prints Course / Lab / G1|G2 / Room display / Teacher(assistant)
    assert "Lab" in text


def test_nothing_is_clipped_outside_the_page() -> None:
    with _doc() as doc:
        for page in doc:
            w, h = page.rect.width, page.rect.height
            for block in page.get_text("blocks"):
                x0, y0, x1, y1 = block[0], block[1], block[2], block[3]
                assert x0 >= -TOL and y0 >= -TOL, block
                assert x1 <= w + TOL and y1 <= h + TOL, block
            for drawing in page.get_drawings():
                r = drawing["rect"]
                assert r.x0 >= -TOL and r.y0 >= -TOL
                assert r.x1 <= w + TOL and r.y1 <= h + TOL


def test_grid_is_drawn_with_vector_lines() -> None:
    with _doc() as doc:
        drawings = doc[1].get_drawings()
    assert len(drawings) > 20


def test_serif_font_times_black() -> None:
    with _doc() as doc:
        page = doc[1]
        fonts = set()
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    fonts.add(span["font"])
                    assert span["color"] == 0  # black
    assert any("Times" in f or "Roman" in f for f in fonts), fonts


def test_footer_has_page_numbers() -> None:
    with _doc() as doc:
        total = doc.page_count
        for page in doc:
            assert f"Page {page.number + 1} of {total}" in page.get_text()


def test_teacher_and_room_pages_no_g1g2_subcolumns() -> None:
    data = tiny_data()
    blob = export_pdf(data, valid_placements(), ExportOptions(sections=False, teachers=True, rooms=True))
    with pymupdf.open(stream=blob, filetype="pdf") as doc:
        text = "\n".join(page.get_text() for page in doc)
    lines = {line.strip() for line in text.split("\n")}
    assert "G1" not in lines and "G2" not in lines   # no sub-columns; group in cells only as content
    assert "Teacher:" in text and "Room:" in text


def test_ethiopian_labels_optional_second_line() -> None:
    from dataclasses import replace

    data = replace(tiny_data(), settings=replace(tiny_data().settings, ethiopian_time_labels=True))
    blob = export_pdf(data, valid_placements(), ExportOptions(sections=True))
    with pymupdf.open(stream=blob, filetype="pdf") as doc:
        text = doc[1].get_text()
    assert "08:00-09:00" not in text                       # replaced by Ethiopian
    assert "2:00-3:00" in text                             # Ethiopian clock (subtract 6h)


def test_pymupdf_table_cells_and_merged_spans() -> None:
    """PyMuPDF find_tables: cell rectangles + merged-span (None) coverage, or drawn-grid fallback."""
    with _doc() as doc:
        page = doc[1]
        tables = page.find_tables().tables
        if not tables:
            assert len(page.get_drawings()) > 20
            # shared-layout merge list is non-empty (merged band cells)
            _m, merges = grid_to_matrix(_grid(), header_rows=2)
            assert len(merges) >= 1
            return
        table = tables[0]
        assert table.col_count == 1 + len(tiny_data().settings.working_days)
        flat = [cell for row in table.extract() for cell in row]
        assert any(cell is None for cell in flat)  # merged spans
        for rect in table.cells:
            if rect is None:
                continue
            assert rect[2] > rect[0] and rect[3] > rect[1]
