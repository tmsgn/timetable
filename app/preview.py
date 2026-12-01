"""JSON grid payloads for the browser preview.

The spans come from the same ``app.layout`` functions as the PDF, so the
preview and the printed pages cannot disagree about G1/G2 cells.
"""

from __future__ import annotations

from .export import (
    room_cell_lines,
    section_cell_lines,
    section_info,
    teacher_cell_lines,
)
from .importer import format_minutes, normalize_key
from .layout import (
    ResourceSpan,
    build_resource_spans,
    ethiopian_range,
)
from .models import ImportData, Placement, Section, Session
from .rules import day_name


def _sessions(data: ImportData) -> dict[str, Session]:
    return {normalize_key(session.code): session for session in data.sessions}


def _rows(data: ImportData) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for block in data.time_blocks:
        row: dict[str, object] = {
            "kind": block.kind,
            "time": f"{format_minutes(block.start)}-{format_minutes(block.end)}",
            "ethiopian": (
                ethiopian_range(block.start, block.end)
                if data.settings.ethiopian_time_labels
                else None
            ),
        }
        if block.kind == "lunch":
            label = f"LUNCH  {format_minutes(block.start)}-{format_minutes(block.end)}"
            if data.settings.ethiopian_time_labels:
                label += f"  ·  {ethiopian_range(block.start, block.end)}"
            row["lunch"] = label
        rows.append(row)
    return rows


def _columns(data: ImportData, *, sub_groups: bool) -> list[dict[str, object]]:
    # Stage 7: ONE column per day; no G1/G2 sub-columns anywhere.
    return [{"label": day_name(day), "groups": []} for day in data.settings.working_days]


def _section_payload(
    data: ImportData,
    section: Section,
    placements: tuple[Placement, ...],
) -> dict[str, object]:
    # Stage 7 shared layout: ONE column per day, bands, no G1/G2 sub-columns.
    from .layout import block_label, build_day_grid, section_display
    from .export import section_cell_lines

    grid = build_day_grid(
        data, section.code, placements, kind="section",
        header_section=section_display(section),
        lines_fn=lambda d, s, p: section_cell_lines(d, s, p, section),
    )
    days = data.settings.working_days
    n_cols = 1 + len(days)
    cells_by_pos: dict[tuple[int, int], dict[str, object]] = {}
    covered: set[tuple[int, int]] = set()
    for cell in grid.cells:
        row = cell.start_block
        col = 1 + cell.col
        for r in range(row, row + cell.rowspan):
            for c in range(col, col + cell.colspan):
                covered.add((r, c))
        lines: list[str] = []
        for i, entry in enumerate(cell.entries):
            if i:
                lines.append("")
            lines.extend(entry.lines)
        cells_by_pos[(row, col)] = {
            "type": "session",
            "rowspan": cell.rowspan,
            "colspan": cell.colspan,
            "text": lines,
        }

    body: list[list[dict[str, object]]] = []
    for row_index, block in enumerate(data.time_blocks):
        label = block_label(data, block)
        if block.kind == "lunch":
            body.append([{"type": "lunch", "colspan": n_cols, "text": ["Lunch break", label]}])
            continue
        row_cells: list[dict[str, object]] = [{"type": "time", "text": [label]}]
        for col in range(1, n_cols):
            if (row_index, col) in cells_by_pos:
                row_cells.append(cells_by_pos[(row_index, col)])
            elif (row_index, col) not in covered:
                row_cells.append({"type": "empty"})
        body.append(row_cells)

    return {
        "kind": "section",
        "code": section.code,
        "title": data.settings.title,
        "subtitle": section_info(section),
        "columns": _columns(data, sub_groups=False),
        "rows": _rows(data),
        "body": body,
        # Stage 9: per-band variable heights (shared layout) + one page font size
        "row_heights": _preview_band_heights(data, grid, len(body)),
        "page_font_size": _preview_page_font(data, grid),
        "ethiopian_time_labels": data.settings.ethiopian_time_labels,
    }


def _resource_payload(
    data: ImportData,
    *,
    kind: str,
    code: str,
    subtitle: str,
    spans: tuple[ResourceSpan, ...],
    lines,
) -> dict[str, object]:
    sessions = _sessions(data)
    days = data.settings.working_days
    column_count = 1 + len(days)
    covered = [[False] * column_count for _ in data.time_blocks]
    starts: dict[tuple[int, int], dict[str, object]] = {}

    for span in spans:
        session = sessions.get(normalize_key(span.session_code))
        if session is None:
            continue
        col = 1 + days.index(span.day)
        row = span.start_block
        for offset in range(span.periods):
            covered[row + offset][col] = True
        starts[(row, col)] = {
            "type": "session",
            "rowspan": span.periods,
            "colspan": 1,
            "tint": session.session_type.casefold(),
            "text": lines(data, session, span.placement),
        }

    body: list[list[dict[str, object]]] = []
    for row_index, block in enumerate(data.time_blocks):
        if block.kind == "lunch":
            body.append(
                [
                    {
                        "type": "lunch",
                        "colspan": column_count,
                        "text": [
                            f"LUNCH  {format_minutes(block.start)}-{format_minutes(block.end)}"
                        ],
                    }
                ]
            )
            continue
        row_cells: list[dict[str, object]] = [
            {
                "type": "time",
                "text": [
                    f"{format_minutes(block.start)}-{format_minutes(block.end)}",
                    *(
                        [ethiopian_range(block.start, block.end)]
                        if data.settings.ethiopian_time_labels
                        else []
                    ),
                ],
            }
        ]
        for col in range(1, column_count):
            if (row_index, col) in starts:
                row_cells.append(starts[(row_index, col)])
            elif not covered[row_index][col]:
                row_cells.append({"type": "empty"})
        body.append(row_cells)

    return {
        "kind": kind,
        "code": code,
        "title": data.settings.title,
        "subtitle": subtitle,
        "columns": _columns(data, sub_groups=False),
        "rows": _rows(data),
        "body": body,
        "ethiopian_time_labels": data.settings.ethiopian_time_labels,
    }


def _preview_band_heights(data, grid, n_body_rows: int) -> list[float]:
    """Stage 9.1 shared variable band heights for web preview (points).

    Same ``ROW_FLOOR_PT`` and ``distribute_band_heights`` as PDF/Excel.  The
    preview has no fixed page height, so the available height is the sum of the
    content/floor minimums; every period row keeps the time-label floor.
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
    need = [0.0] * n
    content_flag = [False] * n
    line_height = _preview_page_font(data, grid) * 1.2
    for cell in grid.cells:
        spanned = []
        for block in range(cell.start_block, max(cell.start_block + 1, cell.end_block)):
            gi = block_to_group.get(block)
            if gi is not None and gi not in lunch_groups:
                spanned.append(gi)
        spanned = sorted(set(spanned))
        if not spanned:
            continue
        lines = sum(len(entry.lines) for entry in cell.entries)
        lines += max(0, len(cell.entries) - 1)  # stacked-entry separator
        req = max(ROW_FLOOR_PT, lines * line_height + 4.0)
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
    out = [ROW_FLOOR_PT] * n_body_rows
    for gi, (kind, members) in enumerate(groups):
        h = 22.0 if kind == "lunch" else max(ROW_FLOOR_PT * len(members), heights[gi])
        for member in members:
            if member < len(out):
                out[member] = round(h / len(members), 2)
    return out


def _preview_page_font(data, grid) -> float:
    """One page font size; web shares PDF rule (clamped 6..11)."""
    return 11.0


def _resource_from_grid(grid, data, *, kind, code, subtitle) -> dict[str, object]:
    """Teacher/room payload from build_day_grid (same structure as PDF)."""
    n_cols = 1 + len(grid.columns)
    cells_by_pos: dict[tuple[int, int], dict[str, object]] = {}
    covered: set[tuple[int, int]] = set()
    for cell in grid.cells:
        row = cell.start_block
        col = 1 + cell.col
        for r in range(row, row + cell.rowspan):
            for c in range(col, col + cell.colspan):
                covered.add((r, c))
        lines: list[str] = []
        for i, entry in enumerate(cell.entries):
            if i:
                lines.append("")
            lines.extend(entry.lines)
        cells_by_pos[(row, col)] = {
            "type": "session", "rowspan": cell.rowspan, "colspan": cell.colspan, "text": lines,
        }
    body: list[list[dict[str, object]]] = []
    for row_index, block in enumerate(data.time_blocks):
        label = block.label or f"{format_minutes(block.start)}-{format_minutes(block.end)}"
        if block.kind == "lunch":
            body.append([{"type": "lunch", "colspan": n_cols, "text": ["Lunch break", label]}])
            continue
        row_cells: list[dict[str, object]] = [{"type": "time", "text": [label]}]
        for col in range(1, n_cols):
            if (row_index, col) in cells_by_pos:
                row_cells.append(cells_by_pos[(row_index, col)])
            elif (row_index, col) not in covered:
                row_cells.append({"type": "empty"})
        body.append(row_cells)
    return {
        "kind": kind, "code": code, "title": data.settings.title, "subtitle": subtitle,
        "columns": _columns(data, sub_groups=False), "rows": _rows(data), "body": body,
        "row_heights": _preview_band_heights(data, grid, len(body)),
        "page_font_size": _preview_page_font(data, grid),
        "ethiopian_time_labels": data.settings.ethiopian_time_labels,
    }


def section_view(
    data: ImportData, section_code: str, placements: tuple[Placement, ...]
) -> dict[str, object]:
    section = data.sections.get(normalize_key(section_code))
    if section is None:
        raise KeyError(f"Unknown section '{section_code}'.")
    return _section_payload(data, section, placements)


def teacher_view(
    data: ImportData, teacher_name: str, placements: tuple[Placement, ...]
) -> dict[str, object]:
    teacher = data.teachers.get(normalize_key(teacher_name))
    if teacher is None:
        raise KeyError(f"Unknown teacher '{teacher_name}'.")
    subtitle = f"Teacher: {teacher.name}"
    if teacher.title:
        subtitle += f" | {teacher.title}"
    # Stage 7: route teacher preview through the SAME build_day_grid
    from .layout import build_day_grid
    grid = build_day_grid(
        data, teacher.name, placements, kind="teacher",
        header_section=subtitle, lines_fn=teacher_cell_lines,
    )
    return _resource_from_grid(grid, data, kind="teacher", code=teacher.name, subtitle=subtitle)


def room_view(
    data: ImportData, room_code: str, placements: tuple[Placement, ...]
) -> dict[str, object]:
    room = data.rooms.get(normalize_key(room_code))
    if room is None:
        raise KeyError(f"Unknown room '{room_code}'.")
    subtitle = (
        f"Room: {room.code} | {room.building} | {room.room_type} | "
        f"capacity {room.capacity}"
    )
    # Stage 7: route room preview through the SAME build_day_grid
    from .layout import build_day_grid
    grid = build_day_grid(
        data, room.code, placements, kind="room",
        header_section=subtitle, lines_fn=room_cell_lines,
    )
    return _resource_from_grid(grid, data, kind="room", code=room.code, subtitle=subtitle)
