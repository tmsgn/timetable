"""PDF and Excel export for validated placements.

The grid itself is built in ``app.layout`` so the PDF and the workbook use the
same spans.  Every public exporter validates first and refuses to produce a
file when the independent validator finds even one violation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Table,
    TableStyle,
)

from .importer import format_minutes, normalize_key
from .layout import (
    ROW_FLOOR_PT,
    band_minimum_heights,
    build_resource_spans,
    distribute_band_heights,
    ethiopian_range,
)
from .models import ImportData, Placement, Section, Session
from .rules import day_name
from .validator import ValidationReport, validate

PAGE = landscape(A4)
PAGE_WIDTH, PAGE_HEIGHT = PAGE
MARGIN_LEFT = 18
MARGIN_RIGHT = 18
MARGIN_TOP = 22
MARGIN_BOTTOM = 28
CONTENT_WIDTH = PAGE_WIDTH - MARGIN_LEFT - MARGIN_RIGHT
CONTENT_HEIGHT = PAGE_HEIGHT - MARGIN_TOP - MARGIN_BOTTOM
TIME_COLUMN_WIDTH = 58.0
PDF_FONT = "Helvetica"
PDF_FONT_BOLD = "Helvetica-Bold"
MAX_CELL_FONT = 8.5
MIN_CELL_FONT = 5.5

HEADER_BG = colors.HexColor("#1F3864")
DAY_BG = colors.HexColor("#D9E2F3")
SUB_BG = colors.HexColor("#EDF2FA")
TIME_BG = colors.HexColor("#F2F2F2")
LUNCH_BG = colors.HexColor("#D9D9D9")
GRID_COLOR = colors.HexColor("#8EA9DB")
TYPE_TINTS = {
    "lecture": colors.HexColor("#DEEAF6"),
    "tutorial": colors.HexColor("#E2EFDA"),
    "lab": colors.HexColor("#FCE4D6"),
}

XLSX_TYPE_TINTS = {
    "lecture": "DEEAF6",
    "tutorial": "E2EFDA",
    "lab": "FCE4D6",
}
XLSX_HEADER_FILL = PatternFill("solid", fgColor="1F3864")
XLSX_DAY_FILL = PatternFill("solid", fgColor="D9E2F3")
XLSX_SUB_FILL = PatternFill("solid", fgColor="EDF2FA")
XLSX_TIME_FILL = PatternFill("solid", fgColor="F2F2F2")
XLSX_LUNCH_FILL = PatternFill("solid", fgColor="D9D9D9")
XLSX_THIN = Side(style="thin", color="8EA9DB")
XLSX_BORDER = Border(left=XLSX_THIN, right=XLSX_THIN, top=XLSX_THIN, bottom=XLSX_THIN)


class ExportRefused(ValueError):
    """The independent validator found problems, so no file was produced."""

    def __init__(self, report: ValidationReport):
        self.report = report
        first = report.violations[0] if report.violations else None
        detail = (
            f" First: [{first.kind}] {first.message}" if first is not None else ""
        )
        super().__init__(
            f"Export refused: the timetable has {len(report.violations)} "
            f"validator violation(s).{detail}"
        )


@dataclass(frozen=True)
class ExportOptions:
    sections: bool = True
    teachers: bool = False
    rooms: bool = False

    @property
    def any_selected(self) -> bool:
        return self.sections or self.teachers or self.rooms


# --------------------------------------------------------------------------- text


def _sessions(data: ImportData) -> dict[str, Session]:
    return {normalize_key(session.code): session for session in data.sessions}


def _course_name(data: ImportData, session: Session) -> str:
    course = data.courses.get(normalize_key(session.course_code))
    return course.name if course is not None else session.name


def _short_type(session: Session) -> str:
    return {
        "lecture": "Lec",
        "tutorial": "Tut",
        "lab": "Lab",
        "lec_tut": "Lec & Tut",
    }.get(session.session_type.casefold(), session.session_type.title())


def _type_tint(session: Session) -> colors.Color:
    return TYPE_TINTS.get(
        session.session_type.casefold(), colors.HexColor("#F2F2F2")
    )


def section_info(section: Section) -> str:
    return (
        f"{section.code} | {section.program} | Year {section.year} | "
        f"{section.enrollment} students"
    )


def _room_display(data: ImportData, code: str) -> str:
    room = data.rooms.get(normalize_key(code))
    if room is not None and room.display_name:
        return room.display_name
    return code


def _section_display_name(data: ImportData, section_code: str) -> str:
    section = data.sections.get(normalize_key(section_code))
    if section is not None and section.display_name:
        return section.display_name
    return section_code


def section_cell_lines(
    data: ImportData, session: Session, placement: Placement, section: Section
) -> list[str]:
    course = _course_name(data, session)
    teacher = ", ".join(session.teachers)
    room_code = placement.room_code
    if session.session_type.casefold() == "lab":
        # Lab: Course(bold) / Lab / G1|G2 / Room display name / Teacher(assistant)
        lines = [course, "Lab"]
        if session.scope == "group" and session.group:
            lines.append(session.group)
        lines.append(_room_display(data, room_code))
        lines.append(teacher)
        return lines
    # Lecture/tutorial/lec_tut: Course / Lec|Tut|Lec & Tut / Teacher / Room code
    type_line = _short_type(session)
    others = [
        _section_display_name(data, code)
        for code in session.section_codes
        if normalize_key(code) != normalize_key(section.code)
    ]
    lines = [course, type_line, teacher, room_code]
    if others:
        lines.append("(with " + ", ".join(others) + ")")
    return lines


def teacher_cell_lines(
    data: ImportData, session: Session, placement: Placement
) -> list[str]:
    sections = ", ".join(
        _section_display_name(data, code) for code in session.section_codes
    )
    if session.scope == "group" and session.group:
        sections += f" {session.group}"
    return [
        _course_name(data, session),
        sections,
        _short_type(session),
        _room_display(data, placement.room_code),
    ]


def room_cell_lines(
    data: ImportData, session: Session, placement: Placement
) -> list[str]:
    sections = ", ".join(
        _section_display_name(data, code) for code in session.section_codes
    )
    if session.scope == "group" and session.group:
        sections += f" {session.group}"
    return [
        _course_name(data, session),
        sections,
        _short_type(session),
        ", ".join(session.teachers),
    ]


def _wrap_text(text: str, font_name: str, size: float, width: float) -> list[str]:
    text = " ".join(text.split())
    if not text:
        return [""]
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = f"{current} {word}".strip()
        if stringWidth(candidate, font_name, size) <= width:
            current = candidate
            continue
        if current:
            lines.append(current)
        while stringWidth(word, font_name, size) > width:
            cut = len(word)
            while cut > 1 and stringWidth(word[:cut], font_name, size) > width:
                cut -= 1
            lines.append(word[:cut])
            word = word[cut:]
        current = word
    if current:
        lines.append(current)
    return lines or [""]


def _ellipsize(text: str, font_name: str, size: float, width: float) -> str:
    """REMOVED: Stage 7 never truncates cell text with '...'. Kept for compat; no-op."""
    return text


def _fit_paragraph(
    components: list[str],
    width: float,
    height: float,
    *,
    max_font: float = 10.0,
    min_font: float = 6.0,
    color: colors.Color = colors.black,
    bold: bool = False,
    align: int = TA_LEFT,
) -> Paragraph:
    """Wrap + shrink until fit; NEVER truncate with '...'. Returns Paragraph."""
    return _fit_paragraph_report(
        components, width, height, max_font=max_font, min_font=min_font,
        color=color, bold=bold, align=align,
    )[0]


def _fit_paragraph_report(
    components: list[str],
    width: float,
    height: float,
    *,
    max_font: float = 10.0,
    min_font: float = 6.0,
    color: colors.Color = colors.black,
    bold: bool = False,
    align: int = TA_LEFT,
) -> tuple[Paragraph, bool]:
    """Choose LARGEST font 10..6 that fits width+height; wrap; no ellipsis.

    Returns (paragraph, fits).  If nothing fits at min_font, render at min_font
    anyway and return fits=False (caller records a 'Cell crowded' warning).
    """
    width = max(8.0, width)
    height = max(6.0, height)
    font_name = PDF_FONT_BOLD if bold else PDF_FONT
    sizes = [max_font - 0.5 * step for step in range(int((max_font - min_font) / 0.5) + 1)]
    last_paragraph: Paragraph | None = None
    for size in sizes:
        leading = size * 1.15
        lines: list[str] = []
        for component in components:
            lines.extend(_wrap_text(component, font_name, size, width))
        style = ParagraphStyle(
            "cell", fontName=font_name, fontSize=size, leading=leading,
            textColor=color, alignment=align, spaceBefore=0, spaceAfter=0,
        )
        paragraph = Paragraph("<br/>".join(escape(line) for line in lines), style)
        paragraph.wrap(width, height)
        last_paragraph = paragraph
        if paragraph.height <= height + 0.1:
            return paragraph, True
    # print anyway at min_font; nothing truncated
    return last_paragraph, False  # type: ignore[return-value]


def _time_lines(
    start: int, end: int, *, ethiopian: bool
) -> list[str]:
    lines = [f"{format_minutes(start)}-{format_minutes(end)}"]
    if ethiopian:
        lines.append(ethiopian_range(start, end))
    return lines


def _lunch_label(start: int, end: int, *, ethiopian: bool) -> str:
    label = f"LUNCH  {format_minutes(start)}-{format_minutes(end)}"
    if ethiopian:
        label += f"  Â·  {ethiopian_range(start, end)}"
    return label


# ---------------------------------------------------------------------------- pdf


def _row_heights(
    data: ImportData, header_heights: list[float]
) -> tuple[list[float], float]:
    teaching = len(data.teaching_blocks)
    lunch = len(data.time_blocks) - teaching
    lunch_height = 22.0 if lunch else 0.0
    available = (
        CONTENT_HEIGHT - sum(header_heights) - lunch * lunch_height - 8.0
    )
    teaching_height = min(
        42.0, max(12.0, available / max(1, teaching))
    )
    block_heights = [
        teaching_height if block.kind == "teaching" else lunch_height
        for block in data.time_blocks
    ]
    if sum(header_heights) + sum(block_heights) > CONTENT_HEIGHT + 0.1:
        raise ValueError(
            "This workbook has too many time blocks to fit one section on "
            "one page. Shorten the day or split the timetable."
        )
    return [*header_heights, *block_heights], teaching_height


def _base_table_style() -> list[tuple[object, ...]]:
    return [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.35, GRID_COLOR),
        ("BOX", (0, 0), (-1, -1), 0.8, HEADER_BG),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]




from .layout import build_day_grid, grid_to_matrix, section_display  # noqa: E402

PDF_FONT = "Times-Roman"
PDF_FONT_BOLD = "Times-Bold"


# ---------------------------------------------------------------------------
# Stage 8 cleaner cells: ONE font size per page, bold course name in every
# entry, ~4 pt gap between stacked entries.
# ---------------------------------------------------------------------------

ENTRY_GAP_LINES = 1  # one blank line between stacked entries (~4 pt at 6 pt+)
PAGE_FONT_MAX = 11.0  # Stage 9: largest font tried is 11 pt (down to 6 pt)
PAGE_FONT_MIN = 6.0
CELL_PADDING = 4.0
ENTRY_GAP_PT = 4.0  # ~4 pt between stacked entries
# Stage 9 fixed header sizes (do NOT shrink with table text)
TITLE_FONT = 14.0
SECTION_FONT = 11.0
DAY_FONT = 10.0
TIME_FONT = 9.0
PAGE_FONT_STEP = 0.5


def _split_entries(lines: list[str]) -> list[list[str]]:
    """Split a cell's line list on blank separator lines into entries."""
    entries: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line.strip() == "":
            if current:
                entries.append(current)
                current = []
        else:
            current.append(line)
    if current:
        entries.append(current)
    return entries


def _wrap_font(text: str, font_name: str, size: float, width: float) -> list[str]:
    """Word-wrap one component at ``size`` for ``font_name``; no truncation."""
    return _wrap_text(text, font_name, size, width)


def _wrapped_lines(
    lines: list[str], size: float, width: float, *, session_cell: bool
) -> list[tuple[str, bool]]:
    """Wrap all lines; return (text, bold) pairs with blank-line separators.

    Stage 8: the first line of EVERY entry (the course name) is bold in session
    cells; entries are separated by one blank line (~4 pt at 6 pt).
    """
    width = max(8.0, width)
    out: list[tuple[str, bool]] = []
    entries = _split_entries(lines) if session_cell else [[x for x in lines if x.strip() != ""]]
    for entry_index, entry in enumerate(entries):
        if entry_index:
            out.append(("", False))  # visual separation between stacked entries
        for line_index, line in enumerate(entry):
            bold = session_cell and line_index == 0  # course name bold
            font = PDF_FONT_BOLD if bold else PDF_FONT
            for wrapped in _wrap_font(line, font, size, width):
                out.append((wrapped, bold))
    return out or [("", False)]


def _measure_height(wrapped: list[tuple[str, bool]], size: float) -> float:
    leading = size * 1.15
    return len(wrapped) * leading


def _cell_need(lines: list[str], size: float, width: float, *, session_cell: bool) -> float:
    """Height a cell needs at ``size``: all lines, wrapping, bold course, ~4 pt gaps."""
    wrapped = _wrapped_lines(lines, size, width, session_cell=session_cell)
    return _measure_height(wrapped, size) + CELL_PADDING


def _cell_fits(
    lines: list[str], size: float, width: float, height: float, *, session_cell: bool, bold: bool = False
) -> bool:
    font_name = PDF_FONT_BOLD if bold else PDF_FONT
    width = max(8.0, width)
    if bold:  # headers: whole cell bold
        wrapped: list[tuple[str, bool]] = []
        for line in [x for x in lines if x.strip() != ""]:
            wrapped.extend((w, True) for w in _wrap_font(line, font_name, size, width))
        text = wrapped
    else:
        text = _wrapped_lines(lines, size, width, session_cell=session_cell)
    return _measure_height(text, size) <= max(6.0, height - CELL_PADDING) + 0.1


def _markup(wrapped: list[tuple[str, bool]]) -> str:
    parts = [f"<b>{escape(text)}</b>" if bold and text else escape(text) for text, bold in wrapped]
    return "<br/>".join(parts)


@dataclass(frozen=True)
class _Cell:
    r: int
    c: int
    lines: list[str]
    width: float
    height: float
    is_header: bool
    session_cell: bool
    center: bool
    rowspan: int = 1
    colspan: int = 1
    start_block: int = 0
    end_block: int = 0


def _cell_width(c: int, colspan: int, day_width: float) -> float:
    base = TIME_COLUMN_WIDTH if c == 0 else day_width
    return base * colspan - 6


def _collect_session_cells(full, grid, day_width: float, header_rows: int) -> list[_Cell]:
    """Session cells (not headers) used to size the page."""
    cells: list[_Cell] = []
    for cell in grid.cells:
        r = header_rows + cell.start_block
        c = 1 + cell.col
        lines = [str(x) for x in (full[r][c] if isinstance(full[r][c], list) else [])]
        if not any(str(x).strip() != "" for x in lines):
            continue
        width = (day_width - 6) * max(1, cell.colspan)
        cells.append(
            _Cell(
                r=r, c=c, lines=lines, width=max(8.0, width), height=0.0,
                is_header=False, session_cell=True, center=False,
                rowspan=max(1, cell.rowspan), colspan=max(1, cell.colspan),
                start_block=cell.start_block, end_block=cell.end_block,
            )
        )
    return cells


def _row_groups(data: ImportData) -> list[tuple[str, list[int]]]:
    from .layout import row_groups

    return row_groups(data)


def _page_layout(
    data: ImportData,
    grid,
    session_cells: list[_Cell],
    available_teaching: float,
    header_height: float,
    lunch_height: float,
    header_rows: int,
    n_rows: int,
):
    """Stage 9/9.1: choose ONE page font size + VARIABLE per-band heights.

    At a trial font size, compute the height every band needs (all lines of all
    stacked entries, wrapping, bold course, ~4 pt gap; cells spanning bands
    split their need across spanned bands).  Every period row also has a hard
    floor (``ROW_FLOOR_PT``) so the fixed 9 pt time label always fits.  The
    largest size 11..6 pt whose sum of band heights (floors included) fits the
    page is chosen.  Leftover height is then shared by ALL teaching bands in
    proportion to their period count, with the row/empty-band caps from
    ``distribute_band_heights``; rows of one band share the band height
    equally.
    """
    groups = _row_groups(data)
    n_groups = len(groups)
    block_to_group: dict[int, int] = {}
    for gi, (_kind, members) in enumerate(groups):
        for member in members:
            block_to_group[member] = gi
    lunch_groups = {gi for gi, (kind, _g) in enumerate(groups) if kind == "lunch"}
    row_counts = [
        0 if gi in lunch_groups else len(members) for gi, (_kind, members) in enumerate(groups)
    ]

    def cell_groups(cell: _Cell) -> list[int]:
        ids = []
        for block in range(cell.start_block, max(cell.start_block + 1, cell.end_block)):
            gi = block_to_group.get(block)
            if gi is not None and gi not in lunch_groups:
                ids.append(gi)
        return sorted(set(ids))

    def content_needs(size: float) -> tuple[list[float], list[bool]]:
        need = [0.0] * n_groups
        content_flag = [False] * n_groups
        for cell in session_cells:
            req = _cell_need(cell.lines, size, cell.width, session_cell=True)
            spanned = cell_groups(cell)
            if not spanned:
                continue
            share = req / len(spanned)
            for gi in spanned:
                content_flag[gi] = True
                need[gi] = max(need[gi], share)
        return need, content_flag

    page_size = PAGE_FONT_MIN
    chosen_row_heights: list[float] | None = None
    size = PAGE_FONT_MAX
    while size >= PAGE_FONT_MIN - 1e-9:
        need, content_flag = content_needs(size)
        minimum = band_minimum_heights(need, row_counts, lunch_groups, ROW_FLOOR_PT)
        teaching_total = sum(minimum[gi] for gi in range(n_groups) if gi not in lunch_groups)
        if teaching_total <= available_teaching + 0.1 or size <= PAGE_FONT_MIN + 1e-9:
            page_size = size
            chosen_row_heights = distribute_band_heights(
                need,
                content_flag,
                row_counts,
                lunch_groups,
                available_teaching,
                ROW_FLOOR_PT,
            )
            break
        size -= PAGE_FONT_STEP

    if chosen_row_heights is None:  # defensive fallback at the minimum size
        need, content_flag = content_needs(PAGE_FONT_MIN)
        chosen_row_heights = distribute_band_heights(
            need,
            content_flag,
            row_counts,
            lunch_groups,
            available_teaching,
            ROW_FLOOR_PT,
        )

    # per-band group -> row_heights per body row; lunch fixed
    body_heights = [0.0] * (n_rows - header_rows)
    for gi, (kind, members) in enumerate(groups):
        h = lunch_height if kind == "lunch" else chosen_row_heights[gi]
        share = h / len(members)
        for member in members:
            if 0 <= member < len(body_heights):
                body_heights[member] = share
    row_heights = [header_height, header_height, *body_heights][:n_rows]
    return page_size, row_heights


def _collect_render_cells(
    full, merges, day_width, session_positions, header_rows, n_cols, row_heights, body_min
) -> list[_Cell]:
    cells: list[_Cell] = []
    n_rows = len(full)
    for r in range(n_rows):
        is_header = r < header_rows
        for c in range(n_cols):
            content = full[r][c]
            if not isinstance(content, list):
                continue
            lines = [str(x) for x in content]
            if not any(str(x).strip() != "" for x in lines):
                full[r][c] = ""
                continue
            rowspan = 1
            colspan = 1
            for (mc0, mr0, mc1, mr1) in merges:
                if mr0 == r and mc0 == c:
                    rowspan = mr1 - mr0 + 1
                    colspan = mc1 - mc0 + 1
            width = _cell_width(c, colspan, day_width)
            if rowspan > 1:
                cell_height = sum(row_heights[r: r + rowspan]) - 4
            else:
                cell_height = row_heights[r] - 4 if r < len(row_heights) else body_min - 4
            cells.append(
                _Cell(
                    r=r, c=c, lines=lines, width=max(8.0, width), height=max(6.0, cell_height),
                    is_header=is_header, session_cell=(r, c) in session_positions,
                    center=is_header or c == 0, rowspan=rowspan, colspan=colspan,
                )
            )
    return cells


def _grid_table(
    data: ImportData,
    grid,
    *,
    header_heights: list[float] | None = None,
    body_min: float = 30.0,
    header_height: float = 22.0,
    lunch_height: float = 22.0,
    crowded: list[str] | None = None,
) -> Table:
    """Stage 7/8 table. Title is NOT inside; caller renders it above.

    Row 1: 'Time' merged vertically across first two rows | section display
    merged across days. Row 2: day names. Every period its own Time row.
    'Lunch break' full-width merged ~22 pt. Table stretches to fill page
    height. Stage 8: ONE font size for the whole page, the largest (10..6 pt)
    at which every cell fits; nothing truncated; un-fittable cells printed at
    6 pt + 'Cell crowded'; course name BOLD in every entry; ~4 pt between
    stacked entries.
    """
    matrix, merges = grid_to_matrix(grid, header_rows=2)
    n_rows = len(matrix)
    n_cols = 1 + len(grid.columns)
    day_width = (CONTENT_WIDTH - TIME_COLUMN_WIDTH) / max(1, len(grid.columns))
    col_widths = [TIME_COLUMN_WIDTH] + [day_width] * len(grid.columns)

    full: list[list[object]] = [list(row) for row in matrix]
    style: list[tuple[object, ...]] = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.black),
        ("BOX", (0, 0), (-1, -1), 0.8, colors.black),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]
    # no colours; serif black handled by no BACKGROUND

    # 'Time' merged vertically across first two rows
    style.append(("SPAN", (0, 0), (0, 1)))
    full[1][0] = ""

    # shift grid merges (section row0 + lunch + session) from grid_to_matrix
    for (c0, r0, c1, r1) in merges:
        style.append(("SPAN", (c0, r0), (c1, r1)))

    # ---- Stage 9 VARIABLE band heights + fixed headers + one page font size ----
    header_rows = 2
    n_lunch = sum(1 for t in grid.rows if t.kind == "lunch")
    title_reserve = 46.0  # title above table + spacing
    # fixed header + lunch rows; rest is available for teaching bands
    available = (
        CONTENT_HEIGHT - title_reserve
        - header_rows * header_height - n_lunch * lunch_height
    )
    session_positions = {
        (header_rows + cell.start_block, 1 + cell.col) for cell in grid.cells
    }
    # session cells (not headers) drive sizing
    raw_session_cells = _collect_session_cells(full, grid, day_width, header_rows)
    # blank out empty list cells
    for r in range(n_rows):
        for c in range(n_cols):
            v = full[r][c]
            if isinstance(v, list) and not any(str(x).strip() != "" for x in v):
                full[r][c] = ""

    # header rows are FIXED size and don't shrink; re-collect non-header cells only
    page_size, row_heights = _page_layout(
        data, grid, raw_session_cells, available, header_height, lunch_height,
        header_rows, n_rows,
    )

    # ---- render ----
    for cell in _collect_render_cells(
        full, merges, day_width, session_positions, header_rows, n_cols,
        row_heights, body_min,
    ):
        r, c = cell.r, cell.c
        align = TA_CENTER if cell.center else TA_LEFT
        if cell.is_header:
            # Stage 9 FIXED header sizes (not shrinking):
            # section-name row 11 bold / day names 10 bold /
            # Time column 9 not bold (incl. 'Time' header). Title 14 handled above table.
            if r == 0 and c == 0:  # 'Time' merged header
                size, font_name, bold = TIME_FONT, PDF_FONT, False
            elif r == 0:  # section name row
                size, font_name, bold = SECTION_FONT, PDF_FONT_BOLD, True
            elif r == header_rows - 1 and c == 0:
                size, font_name, bold = TIME_FONT, PDF_FONT, False
            elif r == header_rows - 1:  # day names bold
                size, font_name, bold = DAY_FONT, PDF_FONT_BOLD, True
            elif c == 0:  # time labels 9pt not bold
                size, font_name, bold = TIME_FONT, PDF_FONT, False
            else:
                size, font_name, bold = page_size, PDF_FONT_BOLD, True
            style_name = ParagraphStyle(
                "cell", fontName=font_name, fontSize=size, leading=size * 1.15,
                textColor=colors.black, alignment=align, spaceBefore=0, spaceAfter=0,
            )
            wrapped = [
                (w, True)
                for line in [x for x in cell.lines if str(x).strip() != ""]
                for w in _wrap_font(str(line), font_name, size, max(8.0, cell.width))
            ]
            markup = "<br/>".join(escape(text) for text, _ in wrapped)
            full[r][c] = Paragraph(markup, style_name)
            continue
        # session / time cells at the page-wide size
        if c == 0 and not cell.is_header:
            size = TIME_FONT
            font_name = PDF_FONT
        else:
            size = page_size
            font_name = PDF_FONT
        style_name = ParagraphStyle(
            "cell", fontName=font_name, fontSize=size, leading=size * 1.15,
            textColor=colors.black, alignment=align, spaceBefore=0, spaceAfter=0,
        )
        wrapped = _wrapped_lines(
            [str(x) for x in cell.lines], size, max(8.0, cell.width),
            session_cell=cell.session_cell,
        )
        full[r][c] = Paragraph(_markup(wrapped), style_name)
        if c > 0 and cell.session_cell and size <= PAGE_FONT_MIN and not _cell_fits(
            cell.lines, PAGE_FONT_MIN, cell.width, cell.height,
            session_cell=cell.session_cell, bold=False,
        ):
            if crowded is not None:
                crowded.append(_crowded_label(grid, r, c))

    return Table(
        full,
        colWidths=col_widths,
        rowHeights=row_heights,
        style=TableStyle(style),
        repeatRows=header_rows,
    )


def _crowded_label(grid, row: int, col: int) -> str:
    day = grid.columns[col - 1] if 1 <= col <= len(grid.columns) else ""
    band = ""
    for t in grid.rows:
        if t.block_index == row - 2:
            band = t.label
            break
    section = grid.header_section
    return f"Cell crowded: {section}, {day}, {band}".rstrip(", ")


def collect_crowded(data: ImportData, placements: tuple[Placement, ...]) -> list[str]:
    """Stage 7: 'Cell crowded: <section>, <day>, <band>' warnings for un-fittable cells."""
    crowded: list[str] = []
    for section in sorted(data.sections.values(), key=lambda item: item.code):
        grid = build_day_grid(
            data, section.code, tuple(placements), kind="section",
            header_section=section_display(section),
            lines_fn=lambda d, s, p: section_cell_lines(d, s, p, section),
        )
        _grid_table(data, grid, crowded=crowded)
    return crowded


def _page_blocks(data: ImportData, table: Table) -> list[object]:
    """Title plain bold centred ABOVE the table; then the table."""
    title_style = ParagraphStyle(
        "stagetitle", fontName=PDF_FONT_BOLD, fontSize=TITLE_FONT, leading=TITLE_FONT + 2,
        textColor=colors.black, alignment=TA_CENTER, spaceAfter=4,
    )
    return [Paragraph(escape(data.settings.title), title_style), table]


def _grid_table_section(data: ImportData, section: Section, placements: tuple[Placement, ...]):
    grid = build_day_grid(
        data, section.code, placements, kind="section",
        header_section=section_display(section),
        lines_fn=lambda d, s, p: section_cell_lines(d, s, p, section),
    )
    return _page_blocks(data, _grid_table(data, grid))


def _grid_table_resource(
    data: ImportData, *, kind: str, code: str, header: str, placements: tuple[Placement, ...]
):
    lines_fn = teacher_cell_lines if kind == "teacher" else room_cell_lines
    grid = build_day_grid(
        data, code, placements, kind=kind, header_section=header, lines_fn=lines_fn,
    )
    return _page_blocks(data, _grid_table(data, grid))


def _draw_footer(
    canvas, doc, *, total_pages: int, generated_at: str
) -> None:
    canvas.saveState()
    canvas.setFont(PDF_FONT, 7)
    canvas.setFillColor(colors.black)
    canvas.drawString(MARGIN_LEFT, 10, f"Generated {generated_at}")
    canvas.drawRightString(
        PAGE_WIDTH - MARGIN_RIGHT,
        10,
        f"Page {doc.page} of {total_pages}",
    )
    canvas.restoreState()


def export_pdf(
    data: ImportData,
    placements: tuple[Placement, ...],
    options: ExportOptions | None = None,
) -> bytes:
    """Build the A4-landscape PDF, refusing any timetable with violations."""
    options = options or ExportOptions()
    if not options.any_selected:
        raise ValueError("Select at least one of sections, teachers or rooms.")
    report = validate(data, tuple(placements))
    if not report.ok:
        raise ExportRefused(report)

    generated_at = datetime.now().strftime("%d %b %Y %H:%M")
    tables: list[Table] = []

    if options.sections:
        for section in sorted(data.sections.values(), key=lambda item: item.code):
            tables.append(_grid_table_section(data, section, tuple(placements)))
    if options.teachers:
        sessions_by_code = _sessions(data)
        for teacher in sorted(data.teachers.values(), key=lambda item: item.name):
            teacher_key = normalize_key(teacher.name)
            teacher_placements = tuple(
                placement
                for placement in placements
                if teacher_key
                in {
                    normalize_key(name)
                    for name in sessions_by_code[
                        normalize_key(placement.session_code)
                    ].teachers
                }
            )
            count = sum(
                sessions_by_code[normalize_key(placement.session_code)].consecutive_periods
                for placement in teacher_placements
            )
            title = f"Teacher: {teacher.name}"
            if teacher.title:
                title += f" | {teacher.title}"
            title += f" | {count} scheduled period(s)"
            if not teacher_placements:
                title += " | no scheduled sessions"
            tables.append(
                _grid_table_resource(
                    data, kind="teacher", code=teacher.name, header=title,
                    placements=teacher_placements,
                )
            )
    if options.rooms:
        used = sorted(
            {
                normalize_key(placement.room_code)
                for placement in placements
                if normalize_key(placement.room_code) in data.rooms
            }
        )
        for room_key in used:
            room = data.rooms[room_key]
            room_placements = tuple(
                placement
                for placement in placements
                if normalize_key(placement.room_code) == room_key
            )
            title = (
                f"Room: {room.code} | {room.building} | {room.room_type} | "
                f"capacity {room.capacity}"
            )
            tables.append(
                _grid_table_resource(
                    data, kind="room", code=room.code, header=title,
                    placements=room_placements,
                )
            )

    if not tables:
        raise ValueError("No pages were selected for export.")

    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=PAGE,
        leftMargin=MARGIN_LEFT,
        rightMargin=MARGIN_RIGHT,
        topMargin=MARGIN_TOP,
        bottomMargin=MARGIN_BOTTOM,
        title=data.settings.title,
        author="Timetable App",
        subject="Weekly timetable",
    )
    story: list[object] = []
    for index, block in enumerate(tables):
        if isinstance(block, list):
            story.extend(block)
        else:
            story.append(block)
        if index != len(tables) - 1:
            story.append(PageBreak())
    footer = lambda canvas, doc: _draw_footer(  # noqa: E731
        canvas,
        doc,
        total_pages=len(tables),
        generated_at=generated_at,
    )
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()


# -------------------------------------------------------------------------- excel


def _sheet_title(text: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]", " ", text).strip() or "Sheet"
    base = base[:31]
    candidate = base
    number = 2
    while candidate in used:
        suffix = f" ({number})"
        candidate = base[: 31 - len(suffix)] + suffix
        number += 1
    used.add(candidate)
    return candidate


def _xlsx_fill(hex_color: str) -> PatternFill:
    return PatternFill("solid", fgColor=hex_color)


def _xlsx_rich(lines: list[str]):
    """Stage 8: rich cell text; course name BOLD; blank line between entries."""
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont

    rich = CellRichText()
    entries = _split_entries(lines)
    for entry_index, entry in enumerate(entries):
        if entry_index:
            rich.append("\n")  # visual separation between stacked entries
        for line_index, line in enumerate(entry):
            if line_index:
                rich.append("\n")
            if line_index == 0:  # course name bold
                rich.append(TextBlock(InlineFont(b=True), str(line)))
            else:
                rich.append(str(line))
    return rich


def _xlsx_border_range(
    ws, min_row: int, max_row: int, min_col: int, max_col: int
) -> None:
    for row in range(min_row, max_row + 1):
        for col in range(min_col, max_col + 1):
            ws.cell(row=row, column=col).border = XLSX_BORDER


def _xlsx_header(
    ws, row: int, col: int, value: str, *, fill: PatternFill = XLSX_HEADER_FILL
) -> None:
    cell = ws.cell(row=row, column=col, value=value)
    cell.fill = fill
    cell.font = Font(bold=True, color="FFFFFF" if fill is XLSX_HEADER_FILL else "000000")
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    cell.border = XLSX_BORDER



def _section_sheet(
    ws, data: ImportData, section: Section, placements: tuple[Placement, ...]
) -> None:
    """Stage 7: ONE column per day, bands, no colours, no G1/G2 columns."""
    from .layout import section_display

    grid = build_day_grid(
        data, section.code, placements, kind="section",
        header_section=section_display(section),
        lines_fn=lambda d, s, p: section_cell_lines(d, s, p, section),
    )
    matrix, merges = grid_to_matrix(grid, header_rows=2)
    n_cols = 1 + len(grid.columns)
    last_col = n_cols
    last_letter = get_column_letter(last_col)
    title_rows = 1
    data_start = title_rows + 2 + 1  # title + Time/section + day + 1-based

    # merged title row
    ws.merge_cells(f"A1:{last_letter}1")
    cell = ws.cell(row=1, column=1, value=data.settings.title)
    cell.font = Font(bold=True, size=13)
    cell.alignment = Alignment(horizontal="center", vertical="center")

    # Stage 8: session cells in the same matrix coordinates as PDF
    session_positions = {
        (2 + cell.start_block, 1 + cell.col) for cell in grid.cells
    }
    for r in range(len(matrix)):
        for c in range(n_cols):
            value = matrix[r][c]
            cell = ws.cell(row=r + title_rows + 1, column=c + 1)
            if isinstance(value, list):
                kept = [str(x) for x in value]
                if (r, c) in session_positions:
                    cell.value = _xlsx_rich(kept)
                else:
                    cell.value = "\n".join(
                        str(x) for x in kept if str(x).strip() != ""
                    )
            else:
                cell.value = value
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            cell.border = XLSX_BORDER
            cell.font = Font(size=8, bold=(r < 2))
    for (c0, r0, c1, r1) in merges:
        try:
            ws.merge_cells(
                start_row=r0 + title_rows + 1, start_column=c0 + 1,
                end_row=r1 + title_rows + 1, end_column=c1 + 1,
            )
        except ValueError:
            pass

    # Stage 9 VARIABLE band heights (shared layout): content bands taller; empty min.
    _apply_excel_band_heights(ws, data, grid, title_rows, len(matrix))
    # Stage 9 fixed header sizes: title 14 / section 11 / day 10 / time 9
    ws.row_dimensions[1].height = 18
    if len(matrix) > 1:
        ws.row_dimensions[title_rows + 1].height = 14  # section name row
        ws.row_dimensions[title_rows + 2].height = 13  # day names
    ws[f"A{title_rows + 1}"].font = Font(size=9, bold=False)
    ws[f"A{title_rows + 2}"].font = Font(size=9, bold=False)
    ws.column_dimensions["A"].width = 14
    for index in range(len(grid.columns)):
        ws.column_dimensions[get_column_letter(2 + index)].width = 22
    ws.freeze_panes = f"B{title_rows + 3}"
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_area = f"A1:{last_letter}{title_rows + len(matrix)}"



def _apply_excel_band_heights(ws, data: ImportData, grid, title_rows: int, n_matrix: int) -> None:
    """Stage 9.1 shared variable band heights for the Excel timetable.

    Uses the same ``ROW_FLOOR_PT`` and ``distribute_band_heights`` as the PDF.
    Excel has no fixed page height, so the available height is exactly the sum
    of the content/floor minimums: rows are never padded into giant rows and
    every row keeps the time-label floor.
    """
    from .layout import (
        ROW_FLOOR_PT,
        band_minimum_heights,
        distribute_band_heights,
        row_groups,
    )

    groups = row_groups(data)
    lunch_groups = {gi for gi, (kind, _g) in enumerate(groups) if kind == "lunch"}
    n = len(groups)
    row_counts = [
        0 if gi in lunch_groups else len(members) for gi, (_kind, members) in enumerate(groups)
    ]
    block_to_group = {}
    for gi, (_kind, members) in enumerate(groups):
        for member in members:
            block_to_group[member] = gi
    header_rows = 2
    need = [0.0] * n
    content_flag = [False] * n
    # count lines per band from session cells
    for cell in grid.cells:
        r = header_rows + cell.start_block
        c = 1 + cell.col
        value = ws.cell(row=r + title_rows + 1, column=c + 1).value
        text = value if isinstance(value, str) else ""
        lines = len([ln for ln in text.split("\n")]) + sum(
            len(ln) // 40 for ln in text.split("\n")
        )
        spanned = []
        for block in range(cell.start_block, max(cell.start_block + 1, cell.end_block)):
            gi = block_to_group.get(block)
            if gi is not None and gi not in lunch_groups:
                spanned.append(gi)
        spanned = sorted(set(spanned))
        if not spanned:
            continue
        req = max(12.0, lines * 12.0)
        share = req / len(spanned)
        for gi in spanned:
            content_flag[gi] = True
            need[gi] = max(need[gi], share)
    minimum = band_minimum_heights(need, row_counts, lunch_groups, ROW_FLOOR_PT)
    available_teaching = sum(
        minimum[gi] for gi in range(n) if gi not in lunch_groups
    )
    heights = distribute_band_heights(
        need,
        content_flag,
        row_counts,
        lunch_groups,
        available_teaching,
        ROW_FLOOR_PT,
    )
    body_start = title_rows + header_rows + 1  # 1-based excel row of first body row
    for gi, (kind, members) in enumerate(groups):
        h = 22.0 if kind == "lunch" else max(ROW_FLOOR_PT * len(members), heights[gi])
        share = h / len(members)
        for member in members:
            ws.row_dimensions[body_start + member].height = share


def _summary_sheets(
    wb: Workbook, data: ImportData, placements: tuple[Placement, ...], used: set[str]
) -> None:
    sessions = _sessions(data)
    ws = wb.create_sheet(_sheet_title("Teachers", used))
    headers = [
        "Teacher",
        "Day",
        "Start",
        "End",
        "Course",
        "Section(s)/Group",
        "Type",
        "Room",
    ]
    for col, header in enumerate(headers, start=1):
        _xlsx_header(ws, 1, col, header)
    rows = []
    for placement in placements:
        session = sessions[normalize_key(placement.session_code)]
        section_label = ", ".join(session.section_codes)
        if session.scope == "group" and session.group:
            section_label += f" {session.group}"
        for teacher in session.teachers:
            rows.append(
                (
                    teacher,
                    day_name(placement.day),
                    format_minutes(placement.start),
                    format_minutes(placement.end),
                    _course_name(data, session),
                    section_label,
                    _short_type(session),
                    placement.room_code,
                )
            )
    for row in sorted(rows):
        ws.append(row)
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(headers)):
        for cell in row:
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = XLSX_BORDER
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{ws.max_row}"
    ws.sheet_view.showGridLines = False
    for col, width in enumerate([22, 11, 9, 9, 40, 20, 8, 12], start=1):
        ws.column_dimensions[get_column_letter(col)].width = width

    ws = wb.create_sheet(_sheet_title("Rooms", used))
    headers = [
        "Room",
        "Day",
        "Start",
        "End",
        "Course",
        "Section(s)/Group",
        "Type",
        "Teacher(s)",
    ]
    for col, header in enumerate(headers, start=1):
        _xlsx_header(ws, 1, col, header)
    rows = []
    for placement in placements:
        session = sessions[normalize_key(placement.session_code)]
        section_label = ", ".join(session.section_codes)
        if session.scope == "group" and session.group:
            section_label += f" {session.group}"
        rows.append(
            (
                placement.room_code,
                day_name(placement.day),
                format_minutes(placement.start),
                format_minutes(placement.end),
                _course_name(data, session),
                section_label,
                _short_type(session),
                ", ".join(session.teachers),
            )
        )
    for row in sorted(rows):
        ws.append(row)
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(headers)):
        for cell in row:
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = XLSX_BORDER
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{ws.max_row}"
    ws.sheet_view.showGridLines = False
    for col, width in enumerate([12, 11, 9, 9, 40, 20, 8, 30], start=1):
        ws.column_dimensions[get_column_letter(col)].width = width


def export_excel(
    data: ImportData, placements: tuple[Placement, ...]
) -> bytes:
    """Build the workbook with one section sheet per section plus summaries."""
    report = validate(data, tuple(placements))
    if not report.ok:
        raise ExportRefused(report)

    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    for section in sorted(data.sections.values(), key=lambda item: item.code):
        ws = wb.create_sheet(_sheet_title(section.code, used))
        _section_sheet(ws, data, section, tuple(placements))
    _summary_sheets(wb, data, tuple(placements), used)

    output = BytesIO()
    wb.save(output)
    return output.getvalue()




