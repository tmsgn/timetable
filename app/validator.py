"""Independent timetable validator.

It reads only the final placements and the original import data. It never
looks at solver variables, so a bug in the solver cannot hide a clash here.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from .importer import normalize_key
from .models import ImportData, Placement
from .rules import band_aligned, day_name, half_of_block, occupied_group_keys

KINDS = (
    "teacher_clash",
    "room_clash",
    "group_clash",
    "lunch",
    "day",
    "block",
    "room",
    "room_capacity",
    "room_type",
    "room_feature",
    "availability",
    "workload",
    "occurrence",
    "repeated_day",
    "unknown_session",
    "band",
    "pair",
    "lab_mix",
)


@dataclass(frozen=True)
class Violation:
    kind: str
    message: str


@dataclass(frozen=True)
class ValidationReport:
    violations: tuple[Violation, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.violations

    def count(self, kind: str) -> int:
        return sum(1 for violation in self.violations if violation.kind == kind)

    def messages(self, kind: str) -> tuple[str, ...]:
        return tuple(
            violation.message
            for violation in self.violations
            if violation.kind == kind
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "total": len(self.violations),
            "counts": {kind: self.count(kind) for kind in KINDS},
            "violations": [
                {"kind": violation.kind, "message": violation.message}
                for violation in self.violations
            ],
        }


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _overlap(left_start: int, left_end: int, right_start: int, right_end: int) -> bool:
    return left_start < right_end and right_start < left_end


def validate(data: ImportData, placements: tuple[Placement, ...]) -> ValidationReport:
    violations: list[Violation] = []

    def add(kind: str, message: str) -> None:
        violations.append(Violation(kind, message))

    sessions = {normalize_key(session.code): session for session in data.sessions}
    by_session: dict[str, list[Placement]] = defaultdict(list)
    valid: list[tuple[Placement, object]] = []
    for placement in placements:
        session = sessions.get(normalize_key(placement.session_code))
        if session is None:
            add(
                "unknown_session",
                f"Placement refers to unknown session '{placement.session_code}'.",
            )
            continue
        by_session[session.code].append(placement)
        valid.append((placement, session))

    # Exactly weekly_frequency placements, one per occurrence index.
    for session in data.sessions:
        rows = by_session.get(session.code, [])
        if len(rows) != session.weekly_frequency:
            add(
                "occurrence",
                f"Session '{session.code}' has {len(rows)} placement(s); "
                f"weekly_frequency requires exactly {session.weekly_frequency}.",
            )
        seen = Counter(placement.occurrence for placement in rows)
        for occurrence in range(session.weekly_frequency):
            if seen.get(occurrence, 0) != 1:
                add(
                    "occurrence",
                    f"Session '{session.code}' occurrence {occurrence + 1} appears "
                    f"{seen.get(occurrence, 0)} time(s); expected exactly 1.",
                )
        for occurrence in seen:
            if occurrence < 0 or occurrence >= session.weekly_frequency:
                add(
                    "occurrence",
                    f"Session '{session.code}' has out-of-range occurrence index "
                    f"{occurrence}.",
                )
        days = Counter(placement.day for placement in rows)
        for day, count in days.items():
            if count > 1:
                add(
                    "repeated_day",
                    f"Session '{session.code}' appears {count} times on "
                    f"{day_name(day)}; occurrences must use different days.",
                )

    teacher_names = {
        normalize_key(teacher.name): teacher.name for teacher in data.teachers.values()
    }
    room_names = {normalize_key(room.code): room.code for room in data.rooms.values()}
    lunch_blocks = [block for block in data.time_blocks if block.kind == "lunch"]

    teacher_day_minutes: dict[tuple[str, int], int] = defaultdict(int)
    teacher_week_minutes: dict[str, int] = defaultdict(int)
    teacher_slots: dict[tuple[str, int], list[tuple[int, int, str]]] = defaultdict(list)
    room_slots: dict[tuple[str, int], list[tuple[int, int, str]]] = defaultdict(list)
    group_slots: dict[tuple[str, int], list[tuple[int, int, str]]] = defaultdict(list)

    for placement, session in valid:
        code = session.code
        label = (
            f"{code} occurrence {placement.occurrence + 1} "
            f"({day_name(placement.day)} {_hhmm(placement.start)}-"
            f"{_hhmm(placement.end)})"
        )
        if placement.day not in data.settings.working_days:
            add(
                "day",
                f"{label} is on a non-working day.",
            )

        if placement.end <= placement.start:
            add("block", f"{label} has an end time that is not after its start.")
        for block in lunch_blocks:
            if _overlap(placement.start, placement.end, block.start, block.end):
                add(
                    "lunch",
                    f"{label} crosses the '{block.code}' lunch block "
                    f"({_hhmm(block.start)}-{_hhmm(block.end)}).",
                )

        start_index = next(
            (
                index
                for index, block in enumerate(data.time_blocks)
                if block.kind == "teaching" and block.start == placement.start
            ),
            None,
        )
        if start_index is None:
            add(
                "block",
                f"{label} starts at {_hhmm(placement.start)}, which is not the "
                "start of a teaching block.",
            )
        else:
            count = session.consecutive_periods
            chunk = data.time_blocks[start_index : start_index + count]
            if len(chunk) != count or any(
                block.kind != "teaching" for block in chunk
            ):
                add(
                    "block",
                    f"{label} does not cover {count} back-to-back teaching block(s).",
                )
            elif not all(
                left.end == right.start for left, right in zip(chunk, chunk[1:])
            ):
                add(
                    "block",
                    f"{label} spans teaching blocks that are not contiguous.",
                )
            else:
                expected_end = placement.start + session.duration_minutes
                if placement.end != expected_end:
                    add(
                        "block",
                        f"{label} ends at {_hhmm(placement.end)}; a "
                        f"{count}-period session must end at {_hhmm(expected_end)}.",
                    )
                elif expected_end > chunk[-1].end:
                    add(
                        "block",
                        f"{label} does not fit inside its teaching blocks.",
                    )

        if data.settings.band_mode and placement.end > placement.start:
            # band kind: placement must start at a band start and end at a band
            # end, covering whole consecutive bands inside one half-day.
            start_index_b = next(
                (
                    i
                    for i, block in enumerate(data.time_blocks)
                    if block.kind == "teaching" and block.start == placement.start
                ),
                None,
            )
            if start_index_b is not None and not band_aligned(
                data.time_blocks,
                start_index_b,
                session.consecutive_periods,
                True,
            ):
                add(
                    "band",
                    f"{label} is not band-aligned: it must start at a band start "
                    "and end at a band end within one half-day.",
                )

        room = data.rooms.get(normalize_key(placement.room_code))
        if room is None:
            add("room", f"{label} uses unknown room '{placement.room_code}'.")
        else:
            if room.capacity < session.min_capacity:
                add(
                    "room_capacity",
                    f"{label} uses room '{room.code}' with capacity {room.capacity}, "
                    f"below the required {session.min_capacity}.",
                )
            if normalize_key(room.room_type) != normalize_key(
                session.required_room_type
            ):
                add(
                    "room_type",
                    f"{label} uses room '{room.code}' of type '{room.room_type}', "
                    f"but '{session.required_room_type}' is required.",
                )
            available_features = {
                normalize_key(feature) for feature in room.features
            }
            missing = [
                feature
                for feature in session.required_features
                if normalize_key(feature) not in available_features
            ]
            if missing:
                add(
                    "room_feature",
                    f"{label} uses room '{room.code}' without required feature(s): "
                    f"{', '.join(missing)}.",
                )

        for name in session.teachers:
            teacher = data.teachers.get(normalize_key(name))
            if teacher is None:
                add(
                    "availability",
                    f"{label} lists unknown teacher '{name}'.",
                )
                continue
            if placement.day not in teacher.available_days:
                add(
                    "availability",
                    f"{label} uses teacher '{teacher.name}' on "
                    f"{day_name(placement.day)}, which is not an available day.",
                )
            if (
                teacher.available_from is not None
                and placement.start < teacher.available_from
            ):
                add(
                    "availability",
                    f"{label} starts before teacher '{teacher.name}' is available "
                    f"({_hhmm(teacher.available_from)}).",
                )
            if (
                teacher.available_to is not None
                and placement.end > teacher.available_to
            ):
                add(
                    "availability",
                    f"{label} ends after teacher '{teacher.name}' is available "
                    f"({_hhmm(teacher.available_to)}).",
                )
            duration = max(0, placement.end - placement.start)
            teacher_day_minutes[(normalize_key(name), placement.day)] += duration
            teacher_week_minutes[normalize_key(name)] += duration

        interval = (placement.start, placement.end, label)
        for name in session.teachers:
            teacher_slots[(normalize_key(name), placement.day)].append(interval)
        room_slots[(normalize_key(placement.room_code), placement.day)].append(interval)
        for group in occupied_group_keys(session):
            group_slots[(normalize_key(group), placement.day)].append(interval)

    group_names = {
        normalize_key(group): group
        for session in data.sessions
        for group in occupied_group_keys(session)
    }

    for (key, day), minutes in teacher_day_minutes.items():
        teacher = data.teachers.get(key)
        if (
            teacher is not None
            and teacher.max_minutes_per_day is not None
            and minutes > teacher.max_minutes_per_day
        ):
            add(
                "workload",
                f"Teacher '{teacher.name}' has {minutes} minutes on {day_name(day)}, "
                f"above max_minutes_per_day {teacher.max_minutes_per_day}.",
            )
    for key, minutes in teacher_week_minutes.items():
        teacher = data.teachers.get(key)
        if (
            teacher is not None
            and teacher.max_minutes_per_week is not None
            and minutes > teacher.max_minutes_per_week
        ):
            add(
                "workload",
                f"Teacher '{teacher.name}' has {minutes} minutes this week, above "
                f"max_minutes_per_week {teacher.max_minutes_per_week}.",
            )

    def report_overlaps(
        kind: str,
        buckets: dict[tuple[str, int], list[tuple[int, int, str]]],
        names: dict[str, str] | None = None,
    ) -> None:
        for (key, day), items in buckets.items():
            for index, left in enumerate(items):
                for right in items[index + 1 :]:
                    if left[0] < right[1] and right[0] < left[1]:
                        display = names.get(key, key) if names else key
                        add(
                            kind,
                            f"{kind.replace('_', ' ').title()} '{display}' on "
                            f"{day_name(day)}: {left[2]} overlaps {right[2]}.",
                        )

    report_overlaps("teacher_clash", teacher_slots, teacher_names)
    report_overlaps("room_clash", room_slots, room_names)
    report_overlaps("group_clash", group_slots, group_names)

    _check_pairs(data, valid, add)
    _check_lab_mix(data, valid, add)
    return ValidationReport(tuple(violations))


def _check_pairs(data: ImportData, valid: list[tuple[Placement, object]], add) -> None:
    """Stage 8 `pair` violations: same day, same half-day, back-to-back, same room."""
    sessions = {normalize_key(session.code): session for session in data.sessions}
    blocks = data.time_blocks

    def block_index(start: int) -> int | None:
        return next(
            (
                index
                for index, block in enumerate(blocks)
                if block.kind == "teaching" and block.start == start
            ),
            None,
        )

    groups: dict[str, list[tuple[Placement, object]]] = defaultdict(list)
    for placement, session in valid:
        key = (getattr(session, "pair_key", "") or "").strip()
        if key:
            groups[key.casefold()].append((placement, session))
    for key, members in groups.items():
        if len(members) != 2:
            continue  # structural problems are import errors; not a `pair` violation
        (place_a, sess_a), (place_b, sess_b) = members
        label = f"pair '{key}' ({sess_a.code}, {sess_b.code})"  # type: ignore[attr-defined]
        if place_a.day != place_b.day:
            add("pair", f"Pair {label}: not same day ({day_name(place_a.day)} vs {day_name(place_b.day)}).")
        half_a = half_of_block(blocks, block_index(place_a.start) or 0)
        half_b = half_of_block(blocks, block_index(place_b.start) or 0)
        if place_a.day == place_b.day and half_a != half_b:
            add("pair", f"Pair {label}: not same half-day.")
        back_to_back = place_a.end == place_b.start or place_b.end == place_a.start
        if not back_to_back:
            add("pair", f"Pair {label}: not back-to-back with no gap.")
        if place_a.room_code.casefold() != place_b.room_code.casefold():
            add(
                "pair",
                f"Pair {label}: different rooms ({place_a.room_code} vs {place_b.room_code}).",
            )


def _check_lab_mix(data: ImportData, valid: list[tuple[Placement, object]], add) -> None:
    """Stage 12 `lab_mix`: >1 lab block in a section/day/half-day."""
    if not getattr(data.settings, "one_lab_per_half_day", True):
        return
    from .rules import lab_mix_details

    placements = [placement for placement, _session in valid]
    for detail in lab_mix_details(data, placements):
        add(
            "lab_mix",
            "Section %r on %s %s has %d lab blocks in one half-day; "
            "at most one lab block per section half-day is allowed."
            % (
                detail["section"],
                detail["day_name"],
                detail["half_day"],
                detail["lab_blocks"],
            ),
        )
