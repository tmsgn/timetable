"""Pure grid calculations shared by the PDF, Excel export and their tests.

Nothing here writes a document. It turns validated placements into cell spans
so the two exporters cannot disagree about G1/G2 columns or merged periods.
"""

from __future__ import annotations

from dataclasses import dataclass

from .importer import normalize_key
from .models import ImportData, Placement, Room, Section, Session, TimeBlock


class LayoutError(ValueError):
    """A placement cannot be represented as a grid cell."""


class GridCollision(LayoutError):
    """Two placements would occupy the same grid cell."""


@dataclass(frozen=True)
class ResourceSpan:
    session_code: str
    occurrence: int
    day: int
    start_block: int
    periods: int
    placement: Placement

    @property
    def cells(self) -> frozenset[tuple[int, int]]:
        """(day, block index) cells covered by this span."""
        return frozenset(
            (self.day, block)
            for block in range(self.start_block, self.start_block + self.periods)
        )


def _sessions(data: ImportData) -> dict[str, Session]:
    return {normalize_key(session.code): session for session in data.sessions}


def _start_index(data: ImportData, placement: Placement) -> int:
    index = next(
        (
            index
            for index, block in enumerate(data.time_blocks)
            if block.kind == "teaching" and block.start == placement.start
        ),
        None,
    )
    if index is None:
        raise LayoutError(
            f"Placement for '{placement.session_code}' starts at "
            f"{placement.start}, which is not a teaching block start."
        )
    return index


def _check_chunk(data: ImportData, placement: Placement, index: int, periods: int) -> None:
    chunk = data.time_blocks[index : index + periods]
    if len(chunk) != periods or any(block.kind != "teaching" for block in chunk):
        raise LayoutError(
            f"Placement for '{placement.session_code}' does not cover "
            f"{periods} teaching blocks."
        )
    if not all(left.end == right.start for left, right in zip(chunk, chunk[1:])):
        raise LayoutError(
            f"Placement for '{placement.session_code}' covers non-contiguous blocks."
        )
    expected_end = placement.start + periods * 60
    if placement.end != expected_end:
        raise LayoutError(
            f"Placement for '{placement.session_code}' ends at {placement.end}; "
            f"expected {expected_end}."
        )



def build_resource_spans(
    data: ImportData,
    placements: tuple[Placement, ...],
    *,
    teacher: str | None = None,
    room: str | None = None,
) -> tuple[ResourceSpan, ...]:
    """Build day columns for one teacher or room, rejecting double occupancy."""
    if (teacher is None) == (room is None):
        raise LayoutError("Pass exactly one of teacher= or room=.")
    sessions = _sessions(data)
    teacher_key = normalize_key(teacher) if teacher is not None else None
    room_key = normalize_key(room) if room is not None else None
    occupied: set[tuple[int, int]] = set()
    spans: list[ResourceSpan] = []

    for placement in placements:
        session = sessions.get(normalize_key(placement.session_code))
        if session is None:
            raise LayoutError(f"Unknown session '{placement.session_code}'.")
        if teacher_key is not None:
            if teacher_key not in {normalize_key(name) for name in session.teachers}:
                continue
        elif normalize_key(placement.room_code) != room_key:
            continue
        if placement.day not in data.settings.working_days:
            raise LayoutError(
                f"Placement for '{session.code}' is on non-working day {placement.day}."
            )
        index = _start_index(data, placement)
        periods = session.consecutive_periods
        _check_chunk(data, placement, index, periods)

        for offset in range(periods):
            key = (placement.day, index + offset)
            if key in occupied:
                kind = f"teacher '{teacher}'" if teacher is not None else f"room '{room}'"
                raise GridCollision(
                    f"Cell collision for {kind} on day {placement.day}, "
                    f"block {index + offset}."
                )
            occupied.add(key)
        spans.append(
            ResourceSpan(
                session_code=session.code,
                occurrence=placement.occurrence,
                day=placement.day,
                start_block=index,
                periods=periods,
                placement=placement,
            )
        )

    spans.sort(key=lambda span: (span.day, span.start_block, span.session_code))
    return tuple(spans)


def ethiopian_clock(minutes: int) -> str:
    """Ethiopian clock label: subtract 6 hours, wrapping into 1..12."""
    hour = ((minutes // 60) - 6) % 12
    if hour == 0:
        hour = 12
    return f"{hour}:{minutes % 60:02d}"


def ethiopian_range(start: int, end: int) -> str:
    return f"{ethiopian_clock(start)}-{ethiopian_clock(end)}"


# ---------------------------------------------------------------------------
# Stage 7: ONE column per day, bands, connected-component cell merging.
# This single function feeds the PDF, the Excel export and the web preview.
# ---------------------------------------------------------------------------

SCOPE_RANK = {"whole_section": 0, "G1": 1, "G2": 2}


@dataclass(frozen=True)
class DayEntry:
    """One stacked lesson inside a cell."""

    session_code: str
    occurrence: int
    start_minutes: int
    end_minutes: int
    scope: str  # "whole_section" / "G1" / "G2"
    group: str | None
    order: tuple  # (start, scope_rank, end, session_code, occurrence)
    lines: tuple[str, ...]
    placement: Placement


@dataclass(frozen=True)
class DayCell:
    """A merged cell region on one day column."""

    day: int  # 1 = Monday
    col: int  # index within working days
    start_block: int  # index in data.time_blocks
    end_block: int  # exclusive
    rowspan: int
    colspan: int
    entries: tuple[DayEntry, ...]  # sorted; empty = empty cell
    kind: str  # "session" / "empty"


@dataclass(frozen=True)
class TimeRow:
    block_index: int
    label: str
    kind: str  # "teaching" / "lunch"
    start: int
    end: int
    band: int | None
    rowspan: int = 1  # lunch spans all day columns


@dataclass(frozen=True)
class DayGrid:
    title: str
    columns: tuple[str, ...]  # one per working day
    header_section: str  # e.g. section display name, or "Teacher: X" / "Room: X"
    rows: tuple[TimeRow, ...]
    cells: tuple[DayCell, ...]
    lunch_rows: tuple[int, ...]


def block_label(data: ImportData, block: TimeBlock) -> str:  # type: ignore[name-defined]
    """Printed time label: explicit label, else start-end (Ethiopian if enabled)."""
    if block.label:
        return block.label
    if data.settings.ethiopian_time_labels:
        return ethiopian_range(block.start, block.end)
    return f"{_hhmm(block.start)}-{_hhmm(block.end)}"


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def section_display(section: Section) -> str:  # type: ignore[name-defined]
    return section.display_name or section.code


def room_display(room: Room, code: str) -> str:  # type: ignore[name-defined]
    return room.display_name or code


def _scope(session: Session) -> str:
    if session.scope == "whole_section":
        return "whole_section"
    return session.group or "whole_section"


def _teaching_indices(data: ImportData) -> list[int]:
    return [i for i, b in enumerate(data.time_blocks) if b.kind == "teaching"]


def build_day_grid(
    data: ImportData,
    code: str,
    placements: tuple[Placement, ...],
    *,
    kind: str,
    header_section: str,
    lines_fn,  # (data, session, placement) -> list[str]
) -> DayGrid:
    """Build one-column-per-day grid with band merging + overlap regions."""
    from .rules import day_name, half_days  # local to avoid cycle

    sessions = _sessions(data)
    days = data.settings.working_days
    day_index = {day: i for i, day in enumerate(days)}
    blocks = data.time_blocks
    teaching = _teaching_indices(data)
    pos_in_teaching = {block_index: pos for pos, block_index in enumerate(teaching)}

    # row index in `blocks` for each teaching position; lunch keeps its own row
    # blocks list is ordered; teaching indices map directly.
    total_rows = len(blocks)
    # rows list = every block as a TimeRow
    rows: list[TimeRow] = []
    lunch_rows: list[int] = []
    for index, block in enumerate(blocks):
        if block.kind == "lunch":
            lunch_rows.append(index)
            rows.append(
                TimeRow(index, block_label(data, block), "lunch", block.start, block.end, None)
            )
        else:
            rows.append(
                TimeRow(
                    index,
                    block_label(data, block),
                    "teaching",
                    block.start,
                    block.end,
                    block.band,
                )
            )

    # collect entries per (day, col)
    per_day: dict[int, list[DayEntry]] = {day: [] for day in days}
    for placement in placements:
        session = sessions.get(normalize_key(placement.session_code))
        if session is None:
            raise LayoutError(f"Unknown session '{placement.session_code}'.")
        if placement.day not in day_index:
            raise LayoutError(
                f"Placement for '{session.code}' is on non-working day {placement.day}."
            )
        if not _applies(kind, session, placement, code, data):
            continue
        index = _start_index(data, placement)
        periods = session.consecutive_periods
        _check_chunk(data, placement, index, periods)
        scope = _scope(session)
        order = (
            placement.start,
            SCOPE_RANK.get(scope, 0),
            placement.end,
            session.code,
            placement.occurrence,
        )
        entry = DayEntry(
            session_code=session.code,
            occurrence=placement.occurrence,
            start_minutes=placement.start,
            end_minutes=placement.end,
            scope=scope,
            group=session.group if session.scope == "group" else None,
            order=order,
            lines=tuple(lines_fn(data, session, placement)),
            placement=placement,
        )
        per_day[placement.day].append((index, index + periods, entry))  # type: ignore[arg-type]

    cells: list[DayCell] = []
    for day in days:
        col = day_index[day]
        items = sorted(per_day[day], key=lambda t: t[2].order)  # type: ignore[index]
        # connected components of overlapping block ranges on this day column
        regions = _merge_regions(items, total_rows)
        for rs, re_, entries in regions:
            cells.append(
                DayCell(
                    day=day,
                    col=col,
                    start_block=rs,
                    end_block=re_,
                    rowspan=max(1, re_ - rs),
                    colspan=1,
                    entries=tuple(sorted(entries, key=lambda e: e.order)),
                    kind="session",
                )
            )

    return DayGrid(
        title=data.settings.title,
        columns=tuple(day_name(day) for day in days),
        header_section=header_section,
        rows=tuple(rows),
        cells=tuple(cells),
        lunch_rows=tuple(lunch_rows),
    )


def _applies(kind, session, placement, code, data) -> bool:
    key = normalize_key(code)
    if kind == "section":
        return key in {normalize_key(c) for c in session.section_codes}
    if kind == "teacher":
        return key in {normalize_key(name) for name in session.teachers}
    if kind == "room":
        return key == normalize_key(placement.room_code)
    return True


def _merge_regions(items, total_rows):
    """Union-find over block rows; returns (start, end_exclusive, entries)."""
    # items: list[(rs, re_, entry)]
    parent: dict[int, int] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for rs, re_, _entry in items:
        for r in range(rs, re_):
            find(r)
        for r in range(rs + 1, re_):
            union(rs, r)
    # merge regions that touch across entries: union any rows shared
    for i, (rs1, re1, _) in enumerate(items):
        for rs2, re2, _ in items[i + 1 :]:
            if rs1 < re2 and rs2 < re1:  # overlap
                union(rs1, rs2)
    # group
    groups: dict[int, list] = {}
    for rs, re_, entry in items:
        root = find(rs)
        groups.setdefault(root, []).append((rs, re_, entry))
    regions = []
    for members in groups.values():
        start = min(m[0] for m in members)
        end = max(m[1] for m in members)
        entries = [m[2] for m in members]
        # expand connected rows: any member touching expands; union already merges
        regions.append((start, end, entries))
    regions.sort(key=lambda r: (r[0], r[1]))
    return regions


def row_groups(data: ImportData) -> list[tuple[str, list[int]]]:
    """Stage 9 shared: (kind, block-index groups) for every band + lunch, in order.

    kind is 'teach' or 'lunch'. Teaching blocks sharing a band (or contiguous
    per-period in non-band mode) form one band; lunch rows are separate.
    """
    from .rules import bands as _bands

    blocks = data.time_blocks
    groups = [("teach", list(g)) for g in _bands(blocks, data.settings.band_mode)]
    groups += [("lunch", [i]) for i, block in enumerate(blocks) if block.kind == "lunch"]
    groups.sort(key=lambda item: item[1][0])
    return groups


# Stage 9.1: hard floor for EVERY period row so the fixed 9 pt time label can
# never overlap the next row or hang below the table.  9 pt x 1.2 line height +
# 2 x cell padding is about 16 pt.
TIME_LABEL_FONT_PT = 9.0
TIME_LABEL_LINE_HEIGHT = 1.2
ROW_CELL_PADDING_PT = 2.5
ROW_FLOOR_PT = TIME_LABEL_FONT_PT * TIME_LABEL_LINE_HEIGHT + 2 * ROW_CELL_PADDING_PT
MAX_ROW_FACTOR = 3.0  # a row may grow to ~3x its content-based height, no more


def band_minimum_heights(
    need: list[float],
    row_counts: list[int],
    lunch_groups: set[int],
    row_floor: float = ROW_FLOOR_PT,
) -> list[float]:
    """Stage 9.1: minimum height of every band: content need or rows x floor."""
    out: list[float] = []
    for gi, count in enumerate(row_counts):
        if gi in lunch_groups:
            out.append(0.0)
        else:
            out.append(max(float(need[gi]), max(0, count) * row_floor))
    return out


def distribute_band_heights(
    need: list[float],
    content_flag: list[bool],
    row_counts: list[int],
    lunch_groups: set[int],
    available_teaching: float,
    row_floor: float = ROW_FLOOR_PT,
) -> list[float]:
    """Stage 9.1 shared: hard row floor + proportional leftover, with caps.

    Every teaching band starts at ``max(content need, n rows x row_floor)``.
    The leftover page height is then distributed among ALL teaching bands in
    proportion to their number of period rows (so a 3-period band is taller
    than a 2-period band).  Each row is capped at ~3x its content-based height,
    and an empty band never becomes taller than the tallest content band (the
    row floor always wins).  Any height left over after the caps stays as white
    space below the table: this function never returns more than is needed to
    fill ``available_teaching`` beyond the floors/content.
    """
    n = len(need)
    minimum = band_minimum_heights(need, row_counts, lunch_groups, row_floor)
    heights = list(minimum)
    teaching = [gi for gi in range(n) if gi not in lunch_groups]
    base = sum(minimum[gi] for gi in teaching)
    leftover = available_teaching - base
    if leftover > 0 and teaching:
        total_rows = sum(row_counts[gi] for gi in teaching)
        if total_rows > 0:
            for gi in teaching:
                heights[gi] += leftover * row_counts[gi] / total_rows
        # cap one row at ~3x the content-based row height
        for gi in teaching:
            count = row_counts[gi]
            if count <= 0:
                continue
            content_row = max(row_floor, float(need[gi]) / count)
            cap = count * MAX_ROW_FACTOR * content_row
            if heights[gi] > cap:
                heights[gi] = cap
        # empty bands are never taller than the tallest content band
        content_bands = [gi for gi in teaching if content_flag[gi]]
        if content_bands:
            tallest = max(heights[gi] for gi in content_bands)
            for gi in teaching:
                if content_flag[gi]:
                    continue
                floor_height = max(0, row_counts[gi]) * row_floor
                heights[gi] = max(floor_height, min(heights[gi], tallest))
    return heights


def grid_to_matrix(grid: DayGrid, *, header_rows: int = 2) -> tuple[list, list]:
    """Render a DayGrid into a rectangular matrix + merge list (no overlaps).

    Returns (matrix, merges).  matrix cells hold lists-of-lines; merges are
    (col, row, col_end, row_end) inclusive in final matrix coordinates.
    """
    n_cols = 1 + len(grid.columns)
    n_time = len(grid.rows)
    total_rows = header_rows + n_time
    matrix: list[list] = [[[] for _ in range(n_cols)] for _ in range(total_rows)]
    merges: list[tuple[int, int, int, int]] = []

    # header: 'Time' merged vertically across first two rows; section across days
    matrix[0][0] = ["Time"]
    merges.append((0, 0, 0, 1))  # 'Time' vertical merge
    if len(grid.columns):
        matrix[0][1] = [grid.header_section]
        if len(grid.columns) > 1:
            merges.append((1, 0, n_cols - 1, 0))
    for i, name in enumerate(grid.columns):
        matrix[header_rows - 1][1 + i] = [name]

    # time rows + lunch
    for r_index, trow in enumerate(grid.rows):
        row = header_rows + r_index
        matrix[row][0] = [trow.label]
        if trow.kind == "lunch":
            matrix[row][1] = ["Lunch break"]
            merges.append((1, row, n_cols - 1, row))

    # session cells
    covered: set[tuple[int, int]] = set()
    for cell in sorted(grid.cells, key=lambda c: (c.start_block, c.col)):
        row = header_rows + cell.start_block
        col = 1 + cell.col
        for r in range(row, row + cell.rowspan):
            for c in range(col, col + cell.colspan):
                if (r, c) in covered:
                    raise LayoutError("Overlapping cells in day grid.")
                covered.add((r, c))
        lines: list[str] = []
        for entry_index, entry in enumerate(cell.entries):
            if entry_index:
                lines.append("")  # small gap between stacked entries
            lines.extend(entry.lines)
        matrix[row][col] = lines
        if cell.rowspan > 1 or cell.colspan > 1:
            merges.append((col, row, col + cell.colspan - 1, row + cell.rowspan - 1))

    return matrix, merges


