"""Read and validate one timetable workbook.

Every problem is collected into ``ImportResult.errors`` as
(sheet, row, column, message) rows. Nothing raises for bad user data.
"""

from __future__ import annotations

import re
from datetime import datetime, time
from pathlib import Path

from openpyxl import load_workbook

from .models import (
    Course,
    ImportData,
    ImportResult,
    Issue,
    Room,
    Section,
    Session,
    Settings,
    Teacher,
    TimeBlock,
)

SHEET_COLUMNS: dict[str, tuple[str, ...]] = {
    "Settings": ("key", "value"),
    "TimeBlocks": ("code", "start", "end", "kind"),
    "Teachers": (
        "name",
        "title",
        "available_days",
        "available_from",
        "available_to",
        "max_minutes_per_day",
        "max_minutes_per_week",
    ),
    "Rooms": ("code", "building", "capacity", "room_type", "features"),
    "Sections": (
        "code",
        "program",
        "department",
        "year",
        "enrollment",
        "group1_enrollment",
        "group2_enrollment",
    ),
    "Courses": ("code", "name", "credits"),
    "Sessions": (
        "code",
        "course_code",
        "name",
        "session_type",
        "weekly_frequency",
        "consecutive_periods",
        "scope",
        "section_codes",
        "group",
        "teachers",
        "min_capacity",
        "required_room_type",
        "required_features",
    ),
}
SESSION_TYPES = {"lecture", "tutorial", "lab", "lec_tut"}
SCOPES = {"whole_section", "group"}
BLOCK_KINDS = {"teaching", "lunch"}
TIME_PATTERN = re.compile(r"^(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?$")


def normalize_key(value: str) -> str:
    """Case- and space-insensitive lookup key, preserving nothing for display."""
    return " ".join(value.casefold().split())


SHEET_LOOKUP = {normalize_key(name): name for name in SHEET_COLUMNS}


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value).strip()


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _as_integer(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[+-]?\d+", text):
            return int(text)
        try:
            number = float(text)
        except ValueError:
            return None
        return int(number) if number.is_integer() else None
    return None


def _as_minutes(value: object) -> int:
    """Normalise Excel time, datetime, fraction-of-day or text to minutes."""
    if isinstance(value, datetime):
        value = value.time()
    if isinstance(value, time):
        if value.second or value.microsecond:
            raise ValueError("seconds are not supported")
        return value.hour * 60 + value.minute
    if isinstance(value, float) and 0 <= value < 1:
        return int(round(value * 24 * 60)) % (24 * 60)
    if isinstance(value, str):
        match = TIME_PATTERN.fullmatch(value.strip())
        if not match:
            raise ValueError("expected a time like 08:00")
        hour, minute = int(match.group(1)), int(match.group(2))
        second = int(match.group(3) or 0)
        if hour > 23 or minute > 59 or second > 59:
            raise ValueError("time is out of range")
        if second:
            raise ValueError("seconds are not supported")
        return hour * 60 + minute
    raise ValueError("expected a time like 08:00")


def format_minutes(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def split_list(value: object) -> list[str]:
    """Comma-separated cell -> trimmed non-empty parts (original spelling)."""
    if value is None:
        return []
    parts = str(value).split(",") if not isinstance(value, (list, tuple)) else value
    return [str(part).strip() for part in parts if str(part).strip()]


class RowReader:
    """Reads one spreadsheet row and records located errors instead of raising."""

    def __init__(
        self,
        sheet: str,
        row: int,
        values: tuple[object, ...],
        headers: dict[str, int],
        errors: list[Issue],
    ) -> None:
        self.sheet = sheet
        self.row = row
        self.values = values
        self.headers = headers
        self.errors = errors

    def raw(self, column: str) -> object:
        index = self.headers.get(column)
        if index is None:
            return None
        return self.values[index] if index < len(self.values) else None

    def error(self, column: str, message: str) -> None:
        self.errors.append(Issue(self.sheet, self.row, column, message))

    def text(self, column: str, *, required: bool = True) -> str:
        value = _text(self.raw(column))
        if not value and required:
            self.error(column, f"'{column}' is required.")
        return value

    def integer(self, column: str, *, required: bool = True) -> int | None:
        raw = self.raw(column)
        if _is_blank(raw):
            if required:
                self.error(column, f"'{column}' is required.")
            return None
        value = _as_integer(raw)
        if value is None:
            self.error(column, f"'{column}' must be a whole number (got {raw!r}).")
            return None
        if value <= 0:
            self.error(column, f"'{column}' must be greater than 0 (got {value}).")
            return None
        return value

    def time(self, column: str, *, required: bool = True) -> int | None:
        raw = self.raw(column)
        if _is_blank(raw):
            if required:
                self.error(column, f"'{column}' is required.")
            return None
        try:
            return _as_minutes(raw)
        except ValueError as exc:
            self.error(column, f"Invalid time {raw!r} in '{column}': {exc}.")
            return None

    def list(self, column: str) -> list[str]:
        return split_list(self.raw(column))


def _iter_rows(
    sheet: str,
    rows: list[tuple[object, ...]],
    headers: dict[str, int],
    errors: list[Issue],
):
    for offset, values in enumerate(rows[1:], start=2):
        if any(not _is_blank(value) for value in values):
            yield RowReader(sheet, offset, values, headers, errors)


def _read_headers(
    sheets: dict[str, list[tuple[object, ...]]], errors: list[Issue]
) -> dict[str, dict[str, int]]:
    headers: dict[str, dict[str, int]] = {}
    for sheet, columns in SHEET_COLUMNS.items():
        rows = sheets[sheet]
        header_row = rows[0] if rows else ()
        positions: dict[str, int] = {}
        for index, value in enumerate(header_row):
            label = _text(value)
            if not label:
                continue
            key = normalize_key(label)
            if key in positions:
                errors.append(
                    Issue(sheet, 1, label, f"Duplicate column '{label}'.")
                )
                continue
            positions[key] = index
        resolved: dict[str, int] = {}
        for column in columns:
            key = normalize_key(column)
            if key not in positions:
                errors.append(
                    Issue(
                        sheet,
                        1,
                        column,
                        f"Required column '{column}' is missing from sheet '{sheet}'.",
                    )
                )
            else:
                resolved[column] = positions[key]
        # keep optional extra columns (e.g. band, label, display_name) available
        for key, index in positions.items():
            resolved.setdefault(key, index)
        headers[sheet] = resolved
    return headers


def _parse_settings(
    rows: list[tuple[object, ...]], headers: dict[str, int], errors: list[Issue]
) -> Settings:
    values: dict[str, tuple[int, object]] = {}
    for reader in _iter_rows("Settings", rows, headers, errors):
        key = reader.text("key")
        if not key:
            continue
        normalized = normalize_key(key)
        if normalized in values:
            reader.error("key", f"Duplicate setting '{key}'.")
            continue
        values[normalized] = (reader.row, reader.raw("value"))

    title = ""
    if "title" not in values:
        errors.append(
            Issue("Settings", 0, "title", "Settings must contain a 'title' row.")
        )
    else:
        row, raw = values["title"]
        title = _text(raw)
        if not title:
            errors.append(Issue("Settings", row, "value", "'title' must not be empty."))

    working_days: tuple[int, ...] = ()
    if "working_days" not in values:
        errors.append(
            Issue(
                "Settings",
                0,
                "working_days",
                "Settings must contain a 'working_days' row (1=Monday).",
            )
        )
    else:
        row, raw = values["working_days"]
        parsed: list[int] = []
        for part in split_list(raw):
            day = _as_integer(part)
            if day is None or not 1 <= day <= 7:
                errors.append(
                    Issue(
                        "Settings",
                        row,
                        "value",
                        f"Invalid working day {part!r}; use numbers 1-7 separated by commas.",
                    )
                )
            elif day in parsed:
                errors.append(
                    Issue("Settings", row, "value", f"Working day {day} is listed twice.")
                )
            else:
                parsed.append(day)
        if not parsed:
            errors.append(
                Issue("Settings", row, "value", "At least one working day is required.")
            )
        working_days = tuple(sorted(parsed))

    time_limit = 120
    if "solver_time_limit_seconds" in values:
        row, raw = values["solver_time_limit_seconds"]
        parsed = _as_integer(raw)
        if parsed is None or parsed <= 0:
            errors.append(
                Issue(
                    "Settings",
                    row,
                    "value",
                    "'solver_time_limit_seconds' must be a whole number greater than 0.",
                )
            )
        else:
            time_limit = parsed

    ethiopian = False
    if "ethiopian_time_labels" in values:
        row, raw = values["ethiopian_time_labels"]
        text = _text(raw).casefold()
        if text in {"yes", "true", "1"}:
            ethiopian = True
        elif text in {"no", "false", "0"}:
            ethiopian = False
        else:
            errors.append(
                Issue(
                    "Settings",
                    row,
                    "value",
                    "'ethiopian_time_labels' must be yes or no.",
                )
            )

    band_mode = False
    if "band_mode" in values:
        row, raw = values["band_mode"]
        text = _text(raw).casefold()
        if text in {"yes", "true", "1"}:
            band_mode = True
        elif text in {"no", "false", "0", ""}:
            band_mode = False
        else:
            errors.append(
                Issue("Settings", row, "value", "'band_mode' must be yes or no.")
            )

    # Stage 9 optional objective-weight keys (non-negative integers; defaults)
    def _weight(name: str, default: int) -> int:
        if name not in values:
            return default
        row, raw = values[name]
        parsed = _as_integer(raw)
        if parsed is None or parsed < 0:
            errors.append(
                Issue(
                    "Settings", row, "value",
                    f"'{name}' must be a whole number >= 0.",
                )
            )
            return default
        return parsed

    w_gap = _weight("w_gap", 10)
    w_day_length = _weight("w_day_length", 1)
    w_home_room = _weight("w_home_room", 40)
    w_afternoon = _weight("w_afternoon", 20)
    w_start = _weight("w_start", 8)

    # Stage 12: optional hard constraint; default yes. Only yes/no are valid.
    one_lab_per_half_day = True
    if "one_lab_per_half_day" in values:
        row, raw = values["one_lab_per_half_day"]
        text = _text(raw).casefold()
        if text == "yes":
            one_lab_per_half_day = True
        elif text == "no":
            one_lab_per_half_day = False
        else:
            errors.append(
                Issue(
                    "Settings",
                    row,
                    "value",
                    "'one_lab_per_half_day' must be yes or no.",
                )
            )

    return Settings(
        title, working_days, time_limit, ethiopian, band_mode,
        w_gap, w_day_length, w_home_room, w_afternoon, w_start,
        one_lab_per_half_day,
    )


def _parse_time_blocks(
    rows: list[tuple[object, ...]], headers: dict[str, int], errors: list[Issue]
) -> tuple[TimeBlock, ...]:
    blocks: list[TimeBlock] = []
    seen: dict[str, TimeBlock] = {}
    for reader in _iter_rows("TimeBlocks", rows, headers, errors):
        code = reader.text("code")
        start = reader.time("start")
        end = reader.time("end")
        kind = reader.text("kind").casefold()
        if kind and kind not in BLOCK_KINDS:
            reader.error("kind", f"Kind must be 'teaching' or 'lunch' (got '{kind}').")
        if not code:
            continue
        key = normalize_key(code)
        if key in seen:
            reader.error(
                "code",
                f"Duplicate time block code '{code}' (first used in row {seen[key].row}).",
            )
            continue
        if start is None or end is None or kind not in BLOCK_KINDS:
            continue
        if end <= start:
            reader.error(
                "end",
                f"End time {format_minutes(end)} must be after start {format_minutes(start)}.",
            )
            continue
        band: int | None = None
        if kind == "teaching":
            band = reader.integer("band", required=False)
        label = _text(reader.raw("label"))
        block = TimeBlock(code, start, end, kind, reader.row, band, label)
        seen[key] = block
        blocks.append(block)

    ordered = sorted(blocks, key=lambda block: (block.start, block.row))
    for index, block in enumerate(ordered):
        for previous in ordered[:index]:
            if previous.start < block.end and block.start < previous.end:
                errors.append(
                    Issue(
                        "TimeBlocks",
                        block.row,
                        "start",
                        f"Time block '{block.code}' "
                        f"({format_minutes(block.start)}-{format_minutes(block.end)}) "
                        f"overlaps '{previous.code}' "
                        f"({format_minutes(previous.start)}-"
                        f"{format_minutes(previous.end)}).",
                    )
                )
                break
    _validate_bands(ordered, errors)
    return tuple(ordered)


def _band_end_ok(blocks: tuple[TimeBlock, ...], start_index: int, count: int) -> bool:
    """In band mode the window must end at a band end inside one half-day."""
    from .rules import band_aligned

    return band_aligned(blocks, start_index, count, True)


def _validate_bands(ordered: list[TimeBlock], errors: list[Issue]) -> None:
    """Bands: contiguous teaching blocks, same number, never split by lunch."""
    by_band: dict[int, list[TimeBlock]] = {}
    for block in ordered:
        if block.kind == "teaching" and block.band is not None:
            by_band.setdefault(block.band, []).append(block)
    for band_number, members in sorted(by_band.items()):
        members.sort(key=lambda block: block.start)
        for prev, cur in zip(members, members[1:]):
            if prev.end != cur.start:
                errors.append(
                    Issue(
                        "TimeBlocks",
                        cur.row,
                        "band",
                        f"Band {band_number} is not contiguous: '{prev.code}' ends "
                        f"{format_minutes(prev.end)} but '{cur.code}' starts "
                        f"{format_minutes(cur.start)}.",
                    )
                )
        # no lunch block inside a band's span
        span_start = members[0].start
        span_end = members[-1].end
        for block in ordered:
            if block.kind != "lunch":
                continue
            if span_start < block.end and block.start < span_end:
                errors.append(
                    Issue(
                        "TimeBlocks",
                        block.row,
                        "band",
                        f"Lunch block '{block.code}' is inside band {band_number}.",
                    )
                )
        # a band number must not reappear in both halves around lunch
        halves: list[int] = []  # 0 before lunch, 1 after
        lunch = [b for b in ordered if b.kind == "lunch"]
        for block in members:
            half = sum(1 for l in lunch if l.start < block.start)
            halves.append(half)
        if len(set(halves)) > 1:
            errors.append(
                Issue(
                    "TimeBlocks",
                    members[0].row,
                    "band",
                    f"Band number {band_number} is split by lunch; renumber bands.",
                )
            )


def _parse_days(reader: RowReader, working_days: tuple[int, ...]) -> tuple[int, ...]:
    parts = reader.list("available_days")
    if not parts:
        return working_days
    days: list[int] = []
    for part in parts:
        day = _as_integer(part)
        if day is None or not 1 <= day <= 7:
            reader.error(
                "available_days",
                f"Invalid available day {part!r}; use numbers 1-7 separated by commas.",
            )
        elif day in days:
            reader.error("available_days", f"Available day {day} is listed twice.")
        else:
            days.append(day)
    if days and working_days and not set(days) & set(working_days):
        reader.error(
            "available_days",
            "None of the available days is a working day "
            f"({', '.join(str(day) for day in working_days)}).",
        )
    return tuple(sorted(days))


def _parse_teachers(
    rows: list[tuple[object, ...]],
    headers: dict[str, int],
    settings: Settings,
    errors: list[Issue],
    warnings: list[Issue],
) -> dict[str, Teacher]:
    teachers: dict[str, Teacher] = {}
    for reader in _iter_rows("Teachers", rows, headers, errors):
        name = reader.text("name")
        if not name:
            continue
        key = normalize_key(name)
        if key in teachers:
            first = teachers[key]
            if name == first.name:
                warnings.append(
                    Issue(
                        "Teachers",
                        reader.row,
                        "name",
                        f"Duplicate teacher '{name}' ignored (first used in row {first.row}).",
                    )
                )
            else:
                warnings.append(
                    Issue(
                        "Teachers",
                        reader.row,
                        "name",
                        f"Teacher '{name}' differs only by case/spacing from "
                        f"'{first.name}' (row {first.row}); '{first.name}' is used.",
                    )
                )
            continue

        available_days = _parse_days(reader, settings.working_days)
        raw_from = reader.raw("available_from")
        raw_to = reader.raw("available_to")
        available_from: int | None = None
        available_to: int | None = None
        if _is_blank(raw_from) and _is_blank(raw_to):
            pass
        elif _is_blank(raw_from):
            reader.error(
                "available_from",
                "Set both available_from and available_to, or leave both blank.",
            )
        elif _is_blank(raw_to):
            reader.error(
                "available_to",
                "Set both available_from and available_to, or leave both blank.",
            )
        else:
            available_from = reader.time("available_from")
            available_to = reader.time("available_to")
            if (
                available_from is not None
                and available_to is not None
                and available_to <= available_from
            ):
                reader.error(
                    "available_to", "available_to must be after available_from."
                )

        teacher = Teacher(
            name=name,
            title=reader.text("title", required=False),
            available_days=available_days,
            available_from=available_from,
            available_to=available_to,
            max_minutes_per_day=reader.integer(
                "max_minutes_per_day", required=False
            ),
            max_minutes_per_week=reader.integer(
                "max_minutes_per_week", required=False
            ),
            row=reader.row,
        )
        teachers[key] = teacher
    return teachers


def _parse_rooms(
    rows: list[tuple[object, ...]],
    headers: dict[str, int],
    errors: list[Issue],
) -> tuple[dict[str, Room], dict[str, str]]:
    rooms: dict[str, Room] = {}
    feature_names: dict[str, str] = {}
    for reader in _iter_rows("Rooms", rows, headers, errors):
        code = reader.text("code")
        capacity = reader.integer("capacity")
        room_type = reader.text("room_type")
        features: list[str] = []
        seen_features: set[str] = set()
        for feature in reader.list("features"):
            key = normalize_key(feature)
            if key in seen_features:
                continue
            seen_features.add(key)
            feature_names.setdefault(key, feature)
            features.append(feature_names[key])
        if not code:
            continue
        key = normalize_key(code)
        if key in rooms:
            reader.error(
                "code",
                f"Duplicate room code '{code}' (first used in row {rooms[key].row}).",
            )
            continue
        if capacity is None or not room_type:
            continue
        rooms[key] = Room(
            code=code,
            building=reader.text("building", required=False),
            capacity=capacity,
            room_type=room_type,
            features=tuple(features),
            row=reader.row,
            display_name=reader.text("display_name", required=False),
        )
    return rooms, feature_names


def _parse_sections(
    rows: list[tuple[object, ...]],
    headers: dict[str, int],
    errors: list[Issue],
    rooms: dict[str, Room],
    warnings: list[Issue],
) -> dict[str, Section]:
    sections: dict[str, Section] = {}
    for reader in _iter_rows("Sections", rows, headers, errors):
        code = reader.text("code")
        program = reader.text("program")
        department = reader.text("department")
        year = reader.integer("year")
        enrollment = reader.integer("enrollment")
        group1 = reader.integer("group1_enrollment")
        group2 = reader.integer("group2_enrollment")
        if not code:
            continue
        key = normalize_key(code)
        if key in sections:
            reader.error(
                "code",
                f"Duplicate section code '{code}' (first used in row {sections[key].row}).",
            )
            continue
        if None in (year, enrollment, group1, group2) or not program or not department:
            continue
        # Stage 8: optional home_room. Unknown room = error; small/lab room = warning.
        home_room = reader.text("home_room", required=False)
        home_key = normalize_key(home_room)
        if home_room:
            room = rooms.get(home_key)
            if room is None:
                reader.error(
                    "home_room",
                    f"Unknown home_room '{home_room}'; it must match a room code.",
                )
                home_room = ""
            else:
                home_room = room.code
                if room.capacity < enrollment:
                    warnings.append(
                        Issue(
                            "Sections",
                            reader.row,
                            "home_room",
                            f"Home room '{room.code}' has capacity {room.capacity}, "
                            f"smaller than section enrollment {enrollment}.",
                        )
                    )
                if "lab" in normalize_key(room.room_type):
                    warnings.append(
                        Issue(
                            "Sections",
                            reader.row,
                            "home_room",
                            f"Home room '{room.code}' is a lab room "
                            f"(room_type '{room.room_type}').",
                        )
                    )
        sections[key] = Section(
            code,
            program,
            department,
            year,
            enrollment,
            group1,
            group2,
            reader.row,
            reader.text("display_name", required=False),
            home_room,
        )
    return sections


def _parse_courses(
    rows: list[tuple[object, ...]], headers: dict[str, int], errors: list[Issue]
) -> dict[str, Course]:
    courses: dict[str, Course] = {}
    for reader in _iter_rows("Courses", rows, headers, errors):
        code = reader.text("code")
        name = reader.text("name")
        credits = reader.integer("credits", required=False)
        if not code:
            continue
        key = normalize_key(code)
        if key in courses:
            reader.error(
                "code",
                f"Duplicate course code '{code}' (first used in row {courses[key].row}).",
            )
            continue
        if not name:
            continue
        courses[key] = Course(code, name, credits, reader.row)
    return courses


def possible_start_blocks(
    blocks: tuple[TimeBlock, ...], count: int, band_mode: bool = False
) -> list[TimeBlock]:
    """Teaching blocks that start ``count`` touching blocks with no break between.

    NOTE: this works on the *teaching-only* list for backwards compatibility.
    Band-aware callers should use :func:`app.rules.window_starts` with the full
    block list.  When ``band_mode`` is set, starts are restricted to band starts
    and the window must end at a band end inside one half-day.
    """
    teaching = [block for block in blocks if block.kind == "teaching"]
    starts: list[TimeBlock] = []
    for index in range(len(teaching) - count + 1):
        chunk = teaching[index : index + count]
        if all(
            left.end == right.start for left, right in zip(chunk, chunk[1:])
        ):
            starts.append(chunk[0])
    return starts


def _parse_sessions(
    rows: list[tuple[object, ...]],
    headers: dict[str, int],
    settings: Settings,
    teachers: dict[str, Teacher],
    rooms: dict[str, Room],
    sections: dict[str, Section],
    courses: dict[str, Course],
    feature_names: dict[str, str],
    blocks: tuple[TimeBlock, ...],
    errors: list[Issue],
) -> tuple[Session, ...]:
    sessions: list[Session] = []
    seen_codes: dict[str, int] = {}
    room_types = {normalize_key(room.room_type) for room in rooms.values()}

    for reader in _iter_rows("Sessions", rows, headers, errors):
        before = len(errors)
        code = reader.text("code")
        if not code:
            continue
        if len(code) > 32:
            reader.error("code", f"Session code '{code}' is longer than 32 characters.")
        key = normalize_key(code)
        if key in seen_codes:
            reader.error(
                "code",
                f"Duplicate session code '{code}' (first used in row {seen_codes[key]}).",
            )
            continue
        seen_codes[key] = reader.row

        course_code = reader.text("course_code")
        course = courses.get(normalize_key(course_code)) if course_code else None
        if course_code and course is None:
            reader.error("course_code", f"Unknown course code '{course_code}'.")
        name = reader.text("name")
        session_type = reader.text("session_type").casefold()
        if session_type and session_type not in SESSION_TYPES:
            reader.error(
                "session_type",
                f"Session type must be lecture, tutorial, lab or lec_tut (got '{session_type}').",
            )
        weekly_frequency = reader.integer("weekly_frequency")
        consecutive = reader.integer("consecutive_periods")
        if (
            weekly_frequency is not None
            and settings.working_days
            and weekly_frequency > len(settings.working_days)
        ):
            reader.error(
                "weekly_frequency",
                f"Weekly frequency {weekly_frequency} needs "
                f"{weekly_frequency} different days but only "
                f"{len(settings.working_days)} working days are configured.",
            )

        scope = reader.text("scope").casefold()
        if scope and scope not in SCOPES:
            reader.error(
                "scope", f"Scope must be whole_section or group (got '{scope}')."
            )
        group_raw = reader.text("group", required=False)
        group: str | None = None
        if scope == "group":
            if not group_raw:
                reader.error(
                    "group", "Group is required when scope=group (G1 or G2)."
                )
            elif group_raw.upper() not in {"G1", "G2"}:
                reader.error("group", f"Group must be G1 or G2 (got '{group_raw}').")
            else:
                group = group_raw.upper()
        elif scope == "whole_section" and group_raw:
            reader.error(
                "group", "Leave 'group' empty when scope=whole_section."
            )

        section_codes: list[str] = []
        seen_sections: set[str] = set()
        for raw in reader.list("section_codes"):
            section_key = normalize_key(raw)
            section = sections.get(section_key)
            if section is None:
                reader.error("section_codes", f"Unknown section '{raw}'.")
            elif section_key in seen_sections:
                reader.error(
                    "section_codes", f"Section '{section.code}' is listed more than once."
                )
            else:
                seen_sections.add(section_key)
                section_codes.append(section.code)
        if not section_codes and not reader.list("section_codes"):
            reader.error("section_codes", "At least one section is required.")

        teacher_names: list[str] = []
        seen_teachers: set[str] = set()
        listed_teachers = reader.list("teachers")
        for raw in listed_teachers:
            teacher_key = normalize_key(raw)
            teacher = teachers.get(teacher_key)
            if teacher is None:
                reader.error("teachers", f"Unknown teacher '{raw}'.")
            elif teacher_key not in seen_teachers:
                seen_teachers.add(teacher_key)
                teacher_names.append(teacher.name)
        if not listed_teachers:
            reader.error("teachers", "At least one teacher is required.")

        min_capacity = reader.integer("min_capacity")
        required_type = reader.text("required_room_type")
        type_known = bool(required_type) and normalize_key(required_type) in room_types
        if required_type and not type_known:
            reader.error(
                "required_room_type", f"Unknown room type '{required_type}'."
            )

        required_features: list[str] = []
        unknown_features: list[str] = []
        for feature in reader.list("required_features"):
            feature_key = normalize_key(feature)
            if feature_key not in feature_names:
                unknown_features.append(feature)
            elif feature_names[feature_key] not in required_features:
                required_features.append(feature_names[feature_key])
        if unknown_features:
            reader.error(
                "required_features",
                "Unknown room feature(s): "
                + ", ".join(unknown_features)
                + ".",
            )

        if (
            min_capacity is not None
            and type_known
            and not unknown_features
            and rooms
        ):
            matching = [
                room
                for room in rooms.values()
                if normalize_key(room.room_type) == normalize_key(required_type)
            ]
            capacity_ok = [
                room for room in matching if room.capacity >= min_capacity
            ]
            if not capacity_ok:
                largest = max((room.capacity for room in matching), default=0)
                reader.error(
                    "min_capacity",
                    f"No room of type '{required_type}' has capacity >= "
                    f"{min_capacity} (largest is {largest}).",
                )
            else:
                feature_ok = [
                    room
                    for room in capacity_ok
                    if all(
                        feature in room.features for feature in required_features
                    )
                ]
                if not feature_ok:
                    reader.error(
                        "required_features",
                        f"No '{required_type}' room with capacity >= {min_capacity} "
                        "has all required features ("
                        + ", ".join(required_features)
                        + ").",
                    )

        starts: list[TimeBlock] = []
        if consecutive is not None:
            starts = possible_start_blocks(blocks, consecutive)
            if settings.band_mode:
                # band mode: starts restricted to band starts; whole consecutive
                # bands inside one half-day; length need not equal exactly one band
                from .rules import allowed_lengths, band_starts, window_starts

                band_start_set = band_starts(blocks, True)
                allowed = allowed_lengths(blocks, True)
                lengths_ok = consecutive in allowed
                window_starts_full = window_starts(blocks, consecutive)
                starts = [
                    blocks[index]
                    for index in window_starts_full
                    if index in band_start_set
                    and _band_end_ok(blocks, index, consecutive)
                ]
                if not lengths_ok or not starts:
                    reader.error(
                        "consecutive_periods",
                        f"No {consecutive}-period window fits this session in band "
                        f"mode. Allowed lengths: "
                        + (", ".join(str(length) for length in allowed) or "none")
                        + ". A session must start at a band start, cover whole "
                        "consecutive bands in one half-day, and not cross lunch.",
                    )
            elif not starts:
                reader.error(
                    "consecutive_periods",
                    f"No {consecutive}-period window fits this session: "
                    "possible starts: none. A session must use back-to-back "
                    "teaching blocks and may not cross a lunch block.",
                )

        if len(errors) != before:
            continue
        sessions.append(
            Session(
                code=code,
                course_code=course.code if course else course_code,
                name=name,
                session_type=session_type,
                weekly_frequency=weekly_frequency or 0,
                consecutive_periods=consecutive or 0,
                scope=scope,
                section_codes=tuple(section_codes),
                group=group,
                teachers=tuple(teacher_names),
                min_capacity=min_capacity or 0,
                required_room_type=required_type,
                required_features=tuple(required_features),
                row=reader.row,
                possible_starts=tuple(block.code for block in starts),
                pair_key=_text(reader.raw("pair_key")),
            )
        )
    sessions_tuple = tuple(sessions)
    _validate_pairs(sessions_tuple, blocks, errors)
    return sessions_tuple


def _check_lab_half_day_capacity(
    data: ImportData,
    errors: list[Issue],
    warnings: list[Issue],
) -> None:
    """Stage 12 importer checks for one lab block per section half-day."""
    if not getattr(data.settings, "one_lab_per_half_day", True):
        return
    from .rules import section_lab_block_counts, total_half_days

    total = total_half_days(data)
    working_days = len(data.settings.working_days)
    lab_counts = section_lab_block_counts(data)
    for section_key, count in sorted(lab_counts.items()):
        section = data.sections.get(section_key)
        if section is None:
            continue
        if count > total:
            errors.append(
                Issue(
                    "Sessions",
                    section.row,
                    "session_type",
                    f"Section '{section.code}' has {count} lab block(s) but only "
                    f"{total} half-days are available ({working_days} working day(s) x 2).",
                )
            )
        elif count * 100 > total * 70:
            warnings.append(
                Issue(
                    "Sessions",
                    section.row,
                    "session_type",
                    f"Section '{section.code}' has {count} lab block(s) of "
                    f"{total} half-days ({count}/{total} = "
                    f"{round(count / total * 100)}% > 70%); probably too tight.",
                )
            )


def _validate_pairs(
    sessions: tuple[Session, ...],
    blocks: tuple[TimeBlock, ...],
    errors: list[Issue],
) -> None:
    """Stage 8: sessions sharing a non-empty pair_key must form valid PAIRS."""
    from .rules import half_days

    groups: dict[str, list[Session]] = {}
    for session in sessions:
        key = session.pair_key.strip()
        if key:
            groups.setdefault(normalize_key(key), []).append(session)
    if not groups:
        return
    longest_half = max((len(half) for half in half_days(blocks)), default=0)
    for key, members in sorted(groups.items()):
        original_key = members[0].pair_key.strip()
        if len(members) != 2:
            for member in members:
                errors.append(
                    Issue(
                        "Sessions",
                        member.row,
                        "pair_key",
                        f"Pair '{original_key}' has {len(members)} session(s); "
                        "a pair must have exactly 2 sessions.",
                    )
                )
            continue
        first, second = members

        def pair_error(row: int, message: str) -> None:
            errors.append(Issue("Sessions", row, "pair_key", message))

        if first.scope != "group" or second.scope != "group":
            for member in members:
                if member.scope != "group":
                    pair_error(
                        member.row,
                        f"Pair '{original_key}': session '{member.code}' has "
                        f"scope '{member.scope}'; both sessions must have scope=group.",
                    )
            continue
        first_sections = {normalize_key(code) for code in first.section_codes}
        second_sections = {normalize_key(code) for code in second.section_codes}
        if first_sections != second_sections:
            pair_error(
                second.row,
                f"Pair '{original_key}': sessions must cover the same section(s); "
                f"'{first.code}' has {sorted(first_sections)}, "
                f"'{second.code}' has {sorted(second_sections)}.",
            )
            continue
        if first.group == second.group:
            pair_error(
                second.row,
                f"Pair '{original_key}': sessions must have DIFFERENT groups; "
                f"both are '{first.group}'.",
            )
            continue
        first_teachers = {normalize_key(name) for name in first.teachers}
        second_teachers = {normalize_key(name) for name in second.teachers}
        if first_teachers != second_teachers:
            pair_error(
                second.row,
                f"Pair '{original_key}': sessions must have the same teachers "
                f"(as a set); '{first.code}' has {sorted(first_teachers)}, "
                f"'{second.code}' has {sorted(second_teachers)}.",
            )
            continue
        if normalize_key(first.required_room_type) != normalize_key(
            second.required_room_type
        ):
            pair_error(
                second.row,
                f"Pair '{original_key}': sessions must have the same "
                f"required_room_type; '{first.code}' wants "
                f"'{first.required_room_type}', '{second.code}' wants "
                f"'{second.required_room_type}'.",
            )
            continue
        if first.weekly_frequency != 1 or second.weekly_frequency != 1:
            for member in members:
                if member.weekly_frequency != 1:
                    pair_error(
                        member.row,
                        f"Pair '{original_key}': session '{member.code}' has "
                        f"weekly_frequency {member.weekly_frequency}; "
                        "paired sessions must have weekly_frequency 1.",
                    )
            continue
        total = first.consecutive_periods + second.consecutive_periods
        if total > longest_half:
            for member in members:
                pair_error(
                    member.row,
                    f"Pair '{original_key}': pair needs {total} periods, "
                    f"longest half-day has {longest_half}.",
                )


def _load_warnings(data: ImportData) -> list[Issue]:
    warnings: list[Issue] = []
    teacher_minutes: dict[str, int] = {}
    group_periods: dict[str, int] = {}

    for session in data.sessions:
        for teacher_name in session.teachers:
            key = normalize_key(teacher_name)
            teacher_minutes[key] = (
                teacher_minutes.get(key, 0)
                + session.duration_minutes * session.weekly_frequency
            )
        for group_key in session.occupied_groups():
            group_periods[group_key] = group_periods.get(group_key, 0) + session.weekly_periods

    for key, minutes in teacher_minutes.items():
        teacher = data.teachers.get(key)
        if teacher is None or teacher.max_minutes_per_week is None:
            continue
        if minutes > teacher.max_minutes_per_week:
            warnings.append(
                Issue(
                    "Teachers",
                    teacher.row,
                    "max_minutes_per_week",
                    f"Teacher '{teacher.name}' is assigned {minutes} minutes per week "
                    f"({minutes // 60} periods) but max_minutes_per_week is "
                    f"{teacher.max_minutes_per_week}.",
                )
            )

    capacity = len(data.teaching_blocks) * len(data.settings.working_days)
    if capacity:
        for group_key, periods in sorted(group_periods.items()):
            if periods <= capacity:
                continue
            section_code = group_key.rsplit(" ", 1)[0]
            section = next(
                (
                    item
                    for item in data.sections.values()
                    if item.code == section_code
                ),
                None,
            )
            if section is None:
                continue
            warnings.append(
                Issue(
                    "Sections",
                    section.row,
                    "code",
                    f"Group '{group_key}' needs {periods} periods this week but only "
                    f"{capacity} teaching periods exist "
                    f"({len(data.teaching_blocks)} blocks x "
                    f"{len(data.settings.working_days)} days).",
                )
            )
    return warnings


def read_workbook(source: str | Path | object) -> ImportResult:
    """Read an .xlsx file (path or binary stream) and validate it fully."""
    try:
        workbook = load_workbook(source, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - any read failure is user-facing data
        return ImportResult(
            None,
            (
                Issue(
                    "",
                    0,
                    "",
                    f"Could not read the Excel file: {exc}. Upload a valid .xlsx workbook.",
                ),
            ),
        )

    errors: list[Issue] = []
    warnings: list[Issue] = []
    try:
        sheets_found: dict[str, list[tuple[object, ...]]] = {}
        for worksheet in workbook.worksheets:
            name = SHEET_LOOKUP.get(normalize_key(worksheet.title))
            if name and name not in sheets_found:
                sheets_found[name] = list(worksheet.iter_rows(values_only=True))
        for name in SHEET_COLUMNS:
            if name not in sheets_found:
                errors.append(Issue(name, 0, "", f"Sheet '{name}' is missing."))
        if errors:
            return ImportResult(None, tuple(errors))

        headers = _read_headers(sheets_found, errors)
        if errors:
            return ImportResult(None, tuple(errors))

        settings = _parse_settings(sheets_found["Settings"], headers["Settings"], errors)
        blocks = _parse_time_blocks(
            sheets_found["TimeBlocks"], headers["TimeBlocks"], errors
        )
        if not any(block.kind == "teaching" for block in blocks):
            errors.append(
                Issue(
                    "TimeBlocks",
                    0,
                    "kind",
                    "At least one teaching time block is required.",
                )
            )
            return ImportResult(None, tuple(errors))

        teachers = _parse_teachers(
            sheets_found["Teachers"],
            headers["Teachers"],
            settings,
            errors,
            warnings,
        )
        rooms, feature_names = _parse_rooms(
            sheets_found["Rooms"], headers["Rooms"], errors
        )
        sections = _parse_sections(
            sheets_found["Sections"], headers["Sections"], errors, rooms, warnings
        )
        courses = _parse_courses(
            sheets_found["Courses"], headers["Courses"], errors
        )
        sessions = _parse_sessions(
            sheets_found["Sessions"],
            headers["Sessions"],
            settings,
            teachers,
            rooms,
            sections,
            courses,
            feature_names,
            blocks,
            errors,
        )

        # Stage 12: lab-block capacity checks after sessions + pairs are known.
        if not errors:
            probe = ImportData(
                settings=settings,
                time_blocks=blocks,
                teachers=teachers,
                rooms=rooms,
                sections=sections,
                courses=courses,
                sessions=sessions,
            )
            _check_lab_half_day_capacity(probe, errors, warnings)

        if errors:
            return ImportResult(None, tuple(errors), tuple(warnings))

        data = ImportData(
            settings=settings,
            time_blocks=blocks,
            teachers=teachers,
            rooms=rooms,
            sections=sections,
            courses=courses,
            sessions=sessions,
        )
        warnings.extend(_load_warnings(data))
        return ImportResult(data, (), tuple(warnings))
    finally:
        workbook.close()


def summary(data: ImportData) -> dict[str, object]:
    """Small JSON-safe import summary for the web page."""
    return {
        "title": data.settings.title,
        "working_days": list(data.settings.working_days),
        "solver_time_limit_seconds": data.settings.solver_time_limit_seconds,
        "ethiopian_time_labels": data.settings.ethiopian_time_labels,
        "time_blocks": len(data.time_blocks),
        "teaching_blocks_per_day": len(data.teaching_blocks),
        "teachers": len(data.teachers),
        "rooms": len(data.rooms),
        "sections": len(data.sections),
        "student_groups": len(data.sections) * 2,
        "courses": len(data.courses),
        "sessions": len(data.sessions),
        "session_windows": [
            {
                "code": session.code,
                "name": session.name,
                "possible_starts": list(session.possible_starts),
            }
            for session in data.sessions
        ],
    }
