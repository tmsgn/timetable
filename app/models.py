"""Plain in-memory dataclasses for one workbook. No database, no ORM."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Issue:
    """One import error or warning, located exactly where the user can fix it."""

    sheet: str
    row: int
    column: str
    message: str

    def as_dict(self) -> dict[str, object]:
        return {
            "sheet": self.sheet,
            "row": self.row,
            "column": self.column,
            "message": self.message,
        }


@dataclass(frozen=True)
class Settings:
    title: str
    working_days: tuple[int, ...]
    solver_time_limit_seconds: int = 120
    ethiopian_time_labels: bool = False
    band_mode: bool = False
    # Stage 9 objective weights (optional Settings keys; defaults keep Stage 8 values)
    w_gap: int = 10
    w_day_length: int = 1
    w_home_room: int = 40
    w_afternoon: int = 20
    # Stage 11 soft morning/start-early weight (optimisation phase only)
    w_start: int = 8
    # Stage 12: at most one lab block per section per half-day (hard, both phases)
    one_lab_per_half_day: bool = True


@dataclass(frozen=True)
class TimeBlock:
    code: str
    start: int  # minutes since midnight
    end: int
    kind: str  # "teaching" or "lunch"
    row: int
    band: int | None = None  # band-mode group number; lunch has none
    label: str = ""  # printed time label; falls back to start-end


@dataclass(frozen=True)
class Teacher:
    name: str
    title: str
    available_days: tuple[int, ...]
    available_from: int | None
    available_to: int | None
    max_minutes_per_day: int | None
    max_minutes_per_week: int | None
    row: int


@dataclass(frozen=True)
class Room:
    code: str
    building: str
    capacity: int
    room_type: str
    features: tuple[str, ...]
    row: int
    display_name: str = ""


@dataclass(frozen=True)
class Section:
    code: str
    program: str
    department: str
    year: int
    enrollment: int
    group1_enrollment: int
    group2_enrollment: int
    row: int
    display_name: str = ""
    home_room: str = ""  # Stage 8: optional room code; SOFT preference only


@dataclass(frozen=True)
class Course:
    code: str
    name: str
    credits: int | None
    row: int


@dataclass(frozen=True)
class Session:
    code: str
    course_code: str
    name: str
    session_type: str
    weekly_frequency: int
    consecutive_periods: int
    scope: str  # "whole_section" or "group"
    section_codes: tuple[str, ...]
    group: str | None  # "G1" or "G2" when scope == "group"
    teachers: tuple[str, ...]
    min_capacity: int
    required_room_type: str
    required_features: tuple[str, ...]
    row: int
    possible_starts: tuple[str, ...] = ()
    pair_key: str = ""  # Stage 8: non-empty key; exactly 2 sessions share it = a PAIR

    @property
    def duration_minutes(self) -> int:
        return self.consecutive_periods * 60

    @property
    def weekly_periods(self) -> int:
        return self.consecutive_periods * self.weekly_frequency

    def occupied_groups(self) -> tuple[str, ...]:
        """Student-group keys this session occupies, e.g. ``('SE-3A G1',)``."""
        if self.scope == "whole_section":
            return tuple(
                f"{section} {group}"
                for section in self.section_codes
                for group in ("G1", "G2")
            )
        return tuple(f"{section} {self.group}" for section in self.section_codes)


@dataclass(frozen=True)
class Placement:
    """One scheduled occurrence. This is the only thing the validator trusts."""

    session_code: str
    occurrence: int  # 0-based
    day: int  # 1 = Monday
    start: int  # minutes since midnight
    end: int
    room_code: str


@dataclass(frozen=True)
class ImportData:
    settings: Settings
    time_blocks: tuple[TimeBlock, ...]
    teachers: dict[str, Teacher]
    rooms: dict[str, Room]
    sections: dict[str, Section]
    courses: dict[str, Course]
    sessions: tuple[Session, ...]

    @property
    def teaching_blocks(self) -> tuple[TimeBlock, ...]:
        return tuple(block for block in self.time_blocks if block.kind == "teaching")

    @property
    def group_keys(self) -> tuple[str, ...]:
        return tuple(
            f"{section.code} {group}"
            for section in self.sections.values()
            for group in ("G1", "G2")
        )


@dataclass(frozen=True)
class ImportResult:
    data: ImportData | None
    errors: tuple[Issue, ...]
    warnings: tuple[Issue, ...] = ()

    @property
    def ok(self) -> bool:
        return self.data is not None and not self.errors
