"""CP-SAT solver for one template week, built from the Stage 2 dataclasses.

The model is a port of the old app's choice model: one Boolean variable per
(occurrence, day, start block, room), one choice per occurrence, and
at-most-one occupancy per resource/day/block. There is no database.
"""

from __future__ import annotations

import os
import threading
from collections import defaultdict
from dataclasses import dataclass
from time import monotonic

from ortools.sat.python import cp_model

from .importer import normalize_key
from .models import ImportData, Placement, Session
from .rules import (
    band_aligned,
    band_starts,
    day_name,
    group_capacity,
    half_of_block,
    lab_block_key,
    occupied_group_keys,
    paired_lab_keys,
    pair_key,
    room_fits,
    teacher_allows,
    window_starts,
)

TWO_PHASE_FEASIBILITY_SHARE = 0.6
MAX_PHASE_ONE_SECONDS = 60.0
MAX_WORKERS = 8

# Stage 8 soft weights. Gap penalty is 10; W_HOME must be 3x-5x the gap weight;
# day-length penalty stays small relative to W_HOME.
# Stage 9: optional Settings keys override (w_gap, w_day_length, w_home_room, w_afternoon).
GAP_WEIGHT = 10
W_HOME = 40
W_DAY_LENGTH = 1
W_AFTERNOON = 20
W_START = 8


@dataclass(frozen=True)
class SolveOptions:
    time_limit_seconds: int
    random_seed: int = 1
    cancel_event: threading.Event | None = None


@dataclass(frozen=True)
class SolveResult:
    status: str  # OPTIMAL / FEASIBLE / INFEASIBLE / UNKNOWN / MODEL_INVALID
    placements: tuple[Placement, ...]
    runtime_ms: int
    objective_value: float | None
    diagnostics: tuple[str, ...]
    model_stats: dict[str, int]
    first_solution_ms: int | None = None
    cancelled: bool = False
    # Stage 8: CP-SAT best objective bound + gap percent (reported esp. when FEASIBLE)
    objective_bound: float | None = None
    objective_gap_percent: float | None = None


@dataclass(frozen=True)
class _Choice:
    day: int
    start_index: int
    end_index: int
    start: int
    end: int
    room_code: str


@dataclass(frozen=True)
class _Task:
    session: Session
    occurrence: int
    choices: tuple[_Choice, ...]


def _worker_count() -> int:
    return max(1, min(MAX_WORKERS, os.cpu_count() or 1))


def _solve_with_cancel(
    solver: cp_model.CpSolver,
    model: cp_model.CpModel,
    cancel_event: threading.Event | None,
) -> int:
    """Run CP-SAT while a watchdog calls StopSearch() on cancellation."""
    if cancel_event is None:
        return solver.Solve(model)
    if cancel_event.is_set():
        return cp_model.UNKNOWN

    done = threading.Event()

    def watch() -> None:
        while not done.wait(0.1):
            if cancel_event.is_set():
                solver.StopSearch()
                return

    watcher = threading.Thread(target=watch, name="cp-sat-cancel", daemon=True)
    watcher.start()
    try:
        return solver.Solve(model)
    finally:
        done.set()
        watcher.join(timeout=1.0)


def _cancelled_result(
    started: float,
    model_stats: dict[str, int],
    first_solution_ms: int | None = None,
) -> SolveResult:
    return SolveResult(
        "CANCELLED",
        (),
        int((monotonic() - started) * 1000),
        None,
        ("Generation was cancelled.",),
        model_stats,
        first_solution_ms=first_solution_ms,
        cancelled=True,
    )


def _new_solver(seconds: float, *, stop_after_first_solution: bool = False):
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(0.1, seconds)
    solver.parameters.num_search_workers = _worker_count()
    solver.parameters.random_seed = 1
    solver.parameters.stop_after_first_solution = stop_after_first_solution
    return solver


def _status_name(solver: cp_model.CpSolver, status: int) -> str:
    name = solver.StatusName(status)
    return "MODEL_INVALID" if name == "MODEL_INVALID" else name


def _required_teacher_minutes(data: ImportData) -> dict[str, int]:
    required: dict[str, int] = defaultdict(int)
    for session in data.sessions:
        for teacher in session.teachers:
            required[teacher] += session.duration_minutes * session.weekly_frequency
    return required


def _required_group_periods(data: ImportData) -> dict[str, int]:
    required: dict[str, int] = defaultdict(int)
    for session in data.sessions:
        for group in occupied_group_keys(session):
            required[group] += session.weekly_periods
    return required


def _starts_for(data: ImportData, session) -> list[int]:
    starts = window_starts(data.time_blocks, session.consecutive_periods)
    if data.settings.band_mode:
        band_start_set = band_starts(data.time_blocks, True)
        starts = [
            index
            for index in starts
            if index in band_start_set
            and band_aligned(data.time_blocks, index, session.consecutive_periods, True)
        ]
    return starts


def _preflight(data: ImportData) -> list[str]:
    """Necessary conditions that make a schedule impossible, with plain reasons."""
    diagnostics: list[str] = []
    for session in data.sessions:
        if not _starts_for(data, session):
            diagnostics.append(
                f"Session '{session.code}' needs {session.consecutive_periods} "
                "back-to-back teaching periods, but no such window exists without "
                "crossing lunch."
            )
        if not any(room_fits(room, session) for room in data.rooms.values()):
            diagnostics.append(
                f"No room fits session '{session.code}' "
                f"(capacity {session.min_capacity}, type "
                f"'{session.required_room_type}', features "
                f"{', '.join(session.required_features) or 'none'})."
            )

    required_teacher = _required_teacher_minutes(data)
    for name, minutes in required_teacher.items():
        teacher = data.teachers.get(normalize_key(name))
        if teacher is None:
            continue
        if (
            teacher.max_minutes_per_week is not None
            and minutes > teacher.max_minutes_per_week
        ):
            diagnostics.append(
                f"Teacher '{teacher.name}' is assigned {minutes} minutes per week "
                f"but max_minutes_per_week is {teacher.max_minutes_per_week}."
            )
    for session in data.sessions:
        for name in session.teachers:
            teacher = data.teachers.get(normalize_key(name))
            if (
                teacher is not None
                and teacher.max_minutes_per_day is not None
                and session.duration_minutes > teacher.max_minutes_per_day
            ):
                diagnostics.append(
                    f"Session '{session.code}' lasts {session.duration_minutes} "
                    f"minutes but teacher '{teacher.name}' has "
                    f"max_minutes_per_day {teacher.max_minutes_per_day}."
                )

    capacity = group_capacity(data.time_blocks, len(data.settings.working_days))
    for group, periods in _required_group_periods(data).items():
        if periods > capacity:
            diagnostics.append(
                f"Group '{group}' needs {periods} periods this week but only "
                f"{capacity} teaching periods exist."
            )
    diagnostics.extend(_lab_capacity_diagnostics(data))
    return diagnostics


def _lab_capacity_diagnostics(data: ImportData) -> list[str]:
    """Stage 12 preflight for one_lab_per_half_day."""
    if not getattr(data.settings, "one_lab_per_half_day", True):
        return []
    from .rules import section_lab_block_counts, total_half_days

    notes: list[str] = []
    total = total_half_days(data)
    for section_key, count in sorted(section_lab_block_counts(data).items()):
        section = data.sections.get(section_key)
        if section is None or count <= total:
            continue
        notes.append(
            f"Section '{section.code}' has {count} lab blocks but only "
            f"{total} half-days are available ({len(data.settings.working_days)} "
            "working day(s) x 2); one_lab_per_half_day cannot be satisfied."
        )
    return notes


def _teacher_allows(
    data: ImportData, name: str, day: int, start: int, end: int
) -> bool:
    teacher = data.teachers.get(_teacher_key(data, name))
    return teacher is not None and teacher_allows(teacher, day, start, end)


def _build_tasks(data: ImportData) -> tuple[list[_Task], list[str]]:
    tasks: list[_Task] = []
    diagnostics: list[str] = []
    blocks = data.time_blocks
    for session in data.sessions:
        starts = window_starts(blocks, session.consecutive_periods)
        if data.settings.band_mode:
            band_start_set = band_starts(blocks, True)
            starts = [
                index
                for index in starts
                if index in band_start_set
                and band_aligned(blocks, index, session.consecutive_periods, True)
            ]
        for occurrence in range(session.weekly_frequency):
            choices: list[_Choice] = []
            for day in data.settings.working_days:
                for start_index in starts:
                    start = blocks[start_index].start
                    end = start + session.duration_minutes
                    last_block = blocks[start_index + session.consecutive_periods - 1]
                    if end > last_block.end:
                        continue
                    if not all(
                        _teacher_allows(
                            data, name, day, start, end
                        )
                        for name in session.teachers
                    ):
                        continue
                    for room in data.rooms.values():
                        if room_fits(room, session):
                            choices.append(
                                _Choice(
                                    day=day,
                                    start_index=start_index,
                                    end_index=start_index
                                    + session.consecutive_periods
                                    - 1,
                                    start=start,
                                    end=end,
                                    room_code=room.code,
                                )
                            )
            if not choices:
                diagnostics.append(
                    f"Session '{session.code}' occurrence {occurrence + 1} has no "
                    "possible day/time/room. Check the teachers' available_days and "
                    "available_from/available_to, the room type/features, and the "
                    "working-day hours."
                )
            tasks.append(_Task(session, occurrence, tuple(choices)))
    return tasks, diagnostics


def _teacher_key(data: ImportData, name: str) -> str:
    for key, teacher in data.teachers.items():
        if teacher.name == name:
            return key
    return name.casefold()


def _build_hard_model(
    data: ImportData, tasks: list[_Task]
) -> tuple[
    cp_model.CpModel,
    list[list[tuple[_Choice, cp_model.IntVar]]],
]:
    model = cp_model.CpModel()
    variables: list[list[tuple[_Choice, cp_model.IntVar]]] = []
    index = 0
    for task in tasks:
        entries = []
        for choice in task.choices:
            variable = model.NewBoolVar(f"place_{index}")
            index += 1
            entries.append((choice, variable))
        model.AddExactlyOne([variable for _choice, variable in entries])
        variables.append(entries)

    # Occurrences of one session must use different days.
    per_session_day: dict[tuple[str, int], list[cp_model.IntVar]] = defaultdict(list)
    for task, entries in zip(tasks, variables, strict=True):
        for choice, variable in entries:
            per_session_day[(task.session.code, choice.day)].append(variable)
    for bucket in per_session_day.values():
        if len(bucket) > 1:
            model.AddAtMostOne(bucket)

    # Teacher, room and student-group occupancy.
    slots: dict[tuple[str, int, int], list[cp_model.IntVar]] = defaultdict(list)
    for task, entries in zip(tasks, variables, strict=True):
        session = task.session
        for choice, variable in entries:
            keys = [
                *(f"teacher:{_teacher_key(data, name)}" for name in session.teachers),
                f"room:{choice.room_code.casefold()}",
                *(f"group:{group.casefold()}" for group in occupied_group_keys(session)),
            ]
            for block_index in range(choice.start_index, choice.end_index + 1):
                for key in keys:
                    slots[(key, choice.day, block_index)].append(variable)
    for bucket in slots.values():
        if len(bucket) > 1:
            model.AddAtMostOne(bucket)

    # Teacher workload: every listed teacher counts, every occurrence counts once.
    teacher_day: dict[tuple[str, int], list[object]] = defaultdict(list)
    teacher_week: dict[str, list[object]] = defaultdict(list)
    for task, entries in zip(tasks, variables, strict=True):
        duration = task.session.duration_minutes
        for choice, variable in entries:
            for name in task.session.teachers:
                key = _teacher_key(data, name)
                teacher_day[(key, choice.day)].append(duration * variable)
                teacher_week[key].append(duration * variable)
    for (key, _day), terms in teacher_day.items():
        teacher = data.teachers.get(key)
        if teacher is not None and teacher.max_minutes_per_day is not None:
            model.Add(sum(terms) <= teacher.max_minutes_per_day)
    for key, terms in teacher_week.items():
        teacher = data.teachers.get(key)
        if teacher is not None and teacher.max_minutes_per_week is not None:
            model.Add(sum(terms) <= teacher.max_minutes_per_week)

    _add_pair_constraints(model, data, tasks, variables)
    _add_lab_mix_constraints(model, data, tasks, variables)
    return model, variables


def _add_pair_constraints(
    model: cp_model.CpModel,
    data: ImportData,
    tasks: list[_Task],
    variables: list[list[tuple[_Choice, cp_model.IntVar]]],
) -> None:
    """Stage 8 HARD constraints for sessions sharing a non-empty pair_key.

    For each pair: same day; same half-day; back-to-back with no gap (one ends
    exactly where the other starts, either order); never across lunch; SAME
    physical room. Band mode keeps each member band-aligned, which with
    back-to-back gives a 2-period band then a 3-period band, or the reverse.
    """
    blocks = data.time_blocks
    by_key: dict[str, list[int]] = defaultdict(list)
    for index, task in enumerate(tasks):
        key = pair_key(task.session)
        if key:
            by_key[key.casefold()].append(index)

    def compatible(left: _Choice, right: _Choice) -> bool:
        if left.day != right.day:
            return False
        if left.room_code.casefold() != right.room_code.casefold():
            return False
        if not (left.end == right.start or right.end == left.start):
            return False
        # same half-day (each member individually never crosses lunch)
        if half_of_block(blocks, left.start_index) != half_of_block(
            blocks, right.start_index
        ):
            return False
        return True

    for members in by_key.values():
        if len(members) != 2:
            continue  # importer rejects; stay safe
        a_index, b_index = members
        a_vars = [(choice, var) for choice, var in variables[a_index]]
        b_vars = [(choice, var) for choice, var in variables[b_index]]
        for choice_a, var_a in a_vars:
            for choice_b, var_b in b_vars:
                if not compatible(choice_a, choice_b):
                    model.Add(var_a + var_b <= 1)


def _add_lab_mix_constraints(
    model: cp_model.CpModel,
    data: ImportData,
    tasks: list[_Task],
    variables: list[list[tuple[_Choice, cp_model.IntVar]]],
) -> None:
    """Stage 12 HARD: at most one lab BLOCK per section per day per half-day.

    A lab pair (both G1/G2 sessions) is ONE block. A combined lab counts once
    for each section it covers. Lectures, tutorials and lec_tut are ignored.
    Added to the hard model before BOTH feasibility and optimization phases.
    """
    if not getattr(data.settings, "one_lab_per_half_day", True):
        return
    blocks = data.time_blocks
    paired = paired_lab_keys(data)
    section_keys = {normalize_key(code) for code in data.sections}
    # (section, day, half, block_key) -> choice variables contributing to block
    block_vars: dict[tuple[str, int, int, str], list[cp_model.IntVar]] = defaultdict(list)
    for task, entries in zip(tasks, variables, strict=True):
        session = task.session
        if session.session_type.casefold() != "lab":
            continue
        block_key = lab_block_key(session, paired)
        section_codes = [normalize_key(code) for code in session.section_codes]
        for choice, variable in entries:
            half = half_of_block(blocks, choice.start_index)
            for section_key in section_codes:
                if section_key not in section_keys:
                    continue
                block_vars[(section_key, choice.day, half, block_key)].append(variable)
    # section/day/half -> list of block-active flags
    by_slot: dict[tuple[str, int, int], list[cp_model.IntVar]] = defaultdict(list)
    for slot, flags in block_vars.items():
        section_key, day, half, _block_key = slot
        block_flag = model.NewBoolVar(
            f"labblock_{section_key}_{day}_{half}_{len(by_slot)}"
        )
        model.AddMaxEquality(block_flag, flags)
        by_slot[(section_key, day, half)].append(block_flag)
    for slot_flags in by_slot.values():
        if len(slot_flags) > 1:
            model.AddAtMostOne(slot_flags)


def _add_objective(
    model: cp_model.CpModel,
    data: ImportData,
    tasks: list[_Task],
    variables: list[list[tuple[_Choice, cp_model.IntVar]]],
) -> list[object]:
    """Soft goals, added only after a hard-feasible incumbent exists."""
    terms: list[object] = []
    # Stage 9: weights from Settings with Stage-8 defaults
    w_gap = getattr(data.settings, "w_gap", GAP_WEIGHT)
    w_day_length = getattr(data.settings, "w_day_length", W_DAY_LENGTH)
    w_afternoon = getattr(data.settings, "w_afternoon", W_AFTERNOON)
    w_start = getattr(data.settings, "w_start", W_START)
    teaching = [block for block in data.time_blocks if block.kind == "teaching"]
    position_by_block = {
        index: position
        for position, index in enumerate(
            block_index
            for block_index, block in enumerate(data.time_blocks)
            if block.kind == "teaching"
        )
    }
    if not teaching:
        return terms
    last_position = len(teaching) - 1

    # Group gaps and spread across days.
    group_slot: dict[tuple[str, int, int], list[cp_model.IntVar]] = defaultdict(list)
    group_day: dict[tuple[str, int], list[cp_model.IntVar]] = defaultdict(list)
    for task, entries in zip(tasks, variables, strict=True):
        for choice, variable in entries:
            for group in occupied_group_keys(task.session):
                group_day[(group, choice.day)].append(variable)
                for block_index in range(choice.start_index, choice.end_index + 1):
                    group_slot[(group, choice.day, block_index)].append(variable)

    by_group_day: dict[tuple[str, int], dict[int, list[cp_model.IntVar]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for (group, day, block_index), bucket in group_slot.items():
        position = position_by_block.get(block_index)
        if position is not None:
            by_group_day[(group, day)][position].extend(bucket)

    for (group, day), per_position in by_group_day.items():
        occupied = []
        effective_first = []
        effective_last = []
        for position in sorted(per_position):
            bucket = per_position[position]
            flag = model.NewBoolVar(f"g_{group}_{day}_{position}")
            model.AddMaxEquality(flag, bucket)
            occupied.append(flag)
            first_value = model.NewIntVar(0, len(teaching), f"gf_{group}_{day}_{position}")
            last_value = model.NewIntVar(0, len(teaching), f"gl_{group}_{day}_{position}")
            model.Add(first_value == position).OnlyEnforceIf(flag)
            model.Add(first_value == len(teaching)).OnlyEnforceIf(flag.Not())
            model.Add(last_value == position).OnlyEnforceIf(flag)
            model.Add(last_value == 0).OnlyEnforceIf(flag.Not())
            effective_first.append(first_value)
            effective_last.append(last_value)
        if not occupied:
            continue
        present = model.NewBoolVar(f"gp_{group}_{day}")
        model.AddMaxEquality(present, occupied)
        first = model.NewIntVar(0, len(teaching), f"gfirst_{group}_{day}")
        last = model.NewIntVar(0, len(teaching), f"glast_{group}_{day}")
        model.AddMinEquality(first, effective_first)
        model.AddMaxEquality(last, effective_last)
        gap = model.NewIntVar(0, len(teaching), f"ggap_{group}_{day}")
        model.Add(gap == 0).OnlyEnforceIf(present.Not())
        model.Add(gap == last - first + 1 - sum(occupied)).OnlyEnforceIf(present)
        terms.append(w_gap * gap)
        # Stage 11 SOFT start-early: penalty w_start * L, where L = number of
        # teaching periods in this day before the group's first occupied period
        # (lunch not counted; afternoon-only days have L=5; empty days no cost).
        if w_start > 0:
            leading = model.NewIntVar(0, len(teaching), f"gleading_{group}_{day}")
            model.Add(leading == 0).OnlyEnforceIf(present.Not())
            model.Add(leading == first).OnlyEnforceIf(present)
            terms.append(w_start * leading)
        # Stage 8: small penalty for every period a group's day ends late
        # (day length); a day present ends at `last`, 0-based teaching index.
        late = model.NewIntVar(0, len(teaching), f"glate_{group}_{day}")
        model.Add(late == 0).OnlyEnforceIf(present.Not())
        model.Add(late == last).OnlyEnforceIf(present)
        terms.append(w_day_length * late)

    for group in sorted({group for group, _day in group_day}):
        used_days = []
        for day in data.settings.working_days:
            bucket = group_day.get((group, day))
            if not bucket:
                continue
            used = model.NewBoolVar(f"gd_{group}_{day}")
            model.AddMaxEquality(used, bucket)
            used_days.append(used)
        if used_days:
            terms.append(50 * (len(data.settings.working_days) - sum(used_days)))

    # Avoid very early and very late slots when an alternative exists.
    # Stage 8: REMOVED in band mode -- the real day starts in the first band;
    # replaced by the day-length (ends-late) penalty above + gap penalty.
    if not data.settings.band_mode:
        for task, entries in zip(tasks, variables, strict=True):
            for choice, variable in entries:
                start_position = position_by_block.get(choice.start_index)
                end_position = position_by_block.get(choice.end_index)
                if start_position == 0:
                    terms.append(3 * variable)
                if end_position == last_position:
                    terms.append(3 * variable)

    # Avoid more than six periods for one teacher in one day.
    teacher_day_periods: dict[tuple[str, int], list[object]] = defaultdict(list)
    teacher_day_possible: dict[tuple[str, int], int] = defaultdict(int)
    for task, entries in zip(tasks, variables, strict=True):
        periods = task.session.consecutive_periods
        days_for_task = {choice.day for choice, _variable in entries}
        for name in task.session.teachers:
            key = _teacher_key(data, name)
            for day in days_for_task:
                teacher_day_possible[(key, day)] += periods
            for choice, variable in entries:
                teacher_day_periods[(key, choice.day)].append(periods * variable)
    for (key, day), period_terms in teacher_day_periods.items():
        possible = teacher_day_possible[(key, day)]
        if possible <= 6:
            continue
        over = model.NewIntVar(0, possible, f"tover_{key}_{day}")
        model.Add(over >= sum(period_terms) - 6)
        terms.append(20 * over)

    _add_afternoon_terms(model, data, tasks, variables, terms, w_afternoon)
    _add_home_room_terms(model, data, tasks, variables, terms)
    return terms


def _add_afternoon_terms(
    model: cp_model.CpModel,
    data: ImportData,
    tasks: list[_Task],
    variables: list[list[tuple[_Choice, cp_model.IntVar]]],
    terms: list[object],
    w_afternoon: int,
) -> None:
    """Stage 9 SOFT morning preference (optimisation phase only).

    Real BDU practice: students prefer mornings; after lunch a group normally
    has at most ONE lecture-type class per day. For every (group, day), let A =
    number of NON-LAB sessions of that group in the afternoon half-day (lecture,
    tutorial, lec_tut; a whole-section session counts for both groups; a
    combined session counts once per group). Penalty = W_AFTERNOON * max(0, A-1).
    Lab sessions and lab pairs are NOT counted. No day-balancing/afternoon-use
    term is added. Never makes a timetable infeasible.
    """
    if w_afternoon <= 0:
        return
    blocks = data.time_blocks
    afternoon: dict[tuple[str, int], list[cp_model.IntVar]] = defaultdict(list)
    for task, entries in zip(tasks, variables, strict=True):
        session = task.session
        if session.session_type.casefold() == "lab":
            continue
        groups = occupied_group_keys(session)
        for choice, variable in entries:
            # afternoon half-day = after-lunch half(s); half 0 = morning
            if half_of_block(blocks, choice.start_index) < 1:
                continue
            for group in groups:
                afternoon[(group, choice.day)].append(variable)
    for (group, day), flags in afternoon.items():
        if not flags:
            continue
        over = model.NewIntVar(0, len(flags), f"aft_{group}_{day}")
        model.Add(over >= sum(flags) - 1)
        model.Add(over >= 0)
        terms.append(w_afternoon * over)


def _add_home_room_terms(
    model: cp_model.CpModel,
    data: ImportData,
    tasks: list[_Task],
    variables: list[list[tuple[_Choice, cp_model.IntVar]]],
    terms: list[object],
) -> None:
    """Stage 8 SOFT home-room terms (optimisation phase only; never infeasible).

    For every section S and room R that can host one of S's non-lab sessions
    (lecture, tutorial, lec_tut), a Boolean uses[S,R] is true when any such
    session of S is placed in R. Lab sessions and combined sessions (more than
    one section) are excluded.
      home_room H set:   penalty W_HOME * (rooms other than H that S uses)
      no home_room:      penalty W_HOME * (distinct rooms used by S minus 1)
    """
    from .importer import normalize_key

    w_home = getattr(data.settings, "w_home_room", W_HOME)
    rooms = list(data.rooms.values())
    # relevant sessions per section key
    relevant: dict[str, list[tuple[Session, list[tuple[_Choice, cp_model.IntVar]]]]] = (
        defaultdict(list)
    )
    for task, entries in zip(tasks, variables, strict=True):
        session = task.session
        if session.session_type.casefold() == "lab":
            continue
        if len(session.section_codes) != 1:
            continue  # exclude combined sessions
        key = normalize_key(session.section_codes[0])
        relevant[key].append((session, entries))

    sections = {normalize_key(code): section for code, section in data.sections.items()}
    for section_key in sorted(sections):
        section = sections[section_key]
        members = relevant.get(section_key, [])
        if not members:
            continue
        # rooms that can host at least one relevant session
        hosting: list[str] = []
        for room in rooms:
            if any(room_fits(room, session) for session, _entries in members):
                hosting.append(room.code)
        if not hosting:
            continue
        room_keys = {room.code.casefold(): room.code for room in rooms}
        uses: dict[str, cp_model.IntVar] = {}
        for room_code in hosting:
            room_key = room_code.casefold()
            feeders = [
                variable
                for session, entries in members
                for choice, variable in entries
                if choice.room_code.casefold() == room_key
            ]
            flag = model.NewBoolVar(
                f"uses_{section_key}_{room_keys.get(room_key, room_code)}"
            )
            if feeders:
                model.AddMaxEquality(flag, feeders)
            else:
                model.Add(flag == 0)
            uses[room_key] = flag
        home = section.home_room.strip().casefold() if section.home_room else ""
        if home:
            other = [
                flag for room_key, flag in uses.items() if room_key != home
            ]
            if other:
                terms.append(w_home * sum(other))
        else:
            total = sum(uses.values())
            # penalty = W_HOME * (k - 1); every section with a relevant session
            # uses >= 1 room, so total - 1 >= 0.
            terms.append(w_home * (total - 1))


def _extract(
    tasks: list[_Task],
    variables: list[list[tuple[_Choice, cp_model.IntVar]]],
    solver: cp_model.CpSolver,
) -> tuple[Placement, ...] | None:
    placements: list[Placement] = []
    for task, entries in zip(tasks, variables, strict=True):
        chosen = [
            choice for choice, variable in entries if solver.Value(variable) == 1
        ]
        if len(chosen) != 1:
            return None
        choice = chosen[0]
        placements.append(
            Placement(
                session_code=task.session.code,
                occurrence=task.occurrence,
                day=choice.day,
                start=choice.start,
                end=choice.end,
                room_code=choice.room_code,
            )
        )
    placements.sort(
        key=lambda item: (item.day, item.start, item.session_code, item.occurrence)
    )
    return tuple(placements)


def _gap_percent(objective: float | None, bound: float | None) -> float | None:
    if objective is None or bound is None:
        return None
    return abs(objective - bound) / max(abs(objective), 1e-9) * 100.0


def _tight_resources(data: ImportData) -> list[str]:
    notes: list[str] = []
    capacity = group_capacity(data.time_blocks, len(data.settings.working_days))
    group_loads = sorted(
        _required_group_periods(data).items(), key=lambda item: item[1], reverse=True
    )
    for group, periods in group_loads[:5]:
        notes.append(
            f"Group '{group}' is scheduled for {periods} of {capacity} weekly periods."
        )
    teacher_loads = sorted(
        _required_teacher_minutes(data).items(), key=lambda item: item[1], reverse=True
    )
    for name, minutes in teacher_loads[:5]:
        notes.append(f"Teacher '{name}' is scheduled for {minutes} minutes per week.")
    return notes


def solve(data: ImportData, options: SolveOptions | None = None) -> SolveResult:
    started = monotonic()
    options = options or SolveOptions(data.settings.solver_time_limit_seconds)
    limit = max(1, int(options.time_limit_seconds))
    if options.cancel_event is not None and options.cancel_event.is_set():
        return _cancelled_result(started, {})

    preflight = _preflight(data)
    if preflight:
        return SolveResult(
            "INFEASIBLE",
            (),
            int((monotonic() - started) * 1000),
            None,
            tuple(preflight),
            {},
        )

    tasks, task_diagnostics = _build_tasks(data)
    if task_diagnostics:
        return SolveResult(
            "INFEASIBLE",
            (),
            int((monotonic() - started) * 1000),
            None,
            tuple(task_diagnostics),
            {},
        )

    model, variables = _build_hard_model(data, tasks)
    hard_variables = len(model.Proto().variables)
    hard_constraints = len(model.Proto().constraints)
    model_stats = {
        "hard_variables": hard_variables,
        "hard_constraints": hard_constraints,
        "variables": hard_variables,
        "constraints": hard_constraints,
        "occurrences": len(tasks),
        "choices": sum(len(entries) for entries in variables),
        "workers": _worker_count(),
    }

    phase_one_seconds = min(MAX_PHASE_ONE_SECONDS, max(1.0, limit * TWO_PHASE_FEASIBILITY_SHARE))
    feasibility = _new_solver(phase_one_seconds, stop_after_first_solution=True)
    feasibility_status = _status_name(
        feasibility, _solve_with_cancel(feasibility, model, options.cancel_event)
    )
    if options.cancel_event is not None and options.cancel_event.is_set():
        return _cancelled_result(started, model_stats)
    if feasibility_status == "MODEL_INVALID":
        return SolveResult(
            "MODEL_INVALID",
            (),
            int((monotonic() - started) * 1000),
            None,
            ("The solver rejected the model as invalid; this is a bug, not bad input.",),
            model_stats,
        )

    incumbent: tuple[Placement, ...] | None = None
    first_solution_ms: int | None = None
    if feasibility_status in {"OPTIMAL", "FEASIBLE"}:
        incumbent = _extract(tasks, variables, feasibility)
        if incumbent is not None:
            first_solution_ms = int((monotonic() - started) * 1000)
    elif feasibility_status == "INFEASIBLE":
        return SolveResult(
            "INFEASIBLE",
            (),
            int((monotonic() - started) * 1000),
            None,
            (
                "No timetable can satisfy all hard constraints (for example a "
                "teacher or group is double-booked no matter what, a room is too "
                "small, or a teacher has too little availability).",
                *_tight_resources(data),
            ),
            model_stats,
        )

    objective_terms = _add_objective(model, data, tasks, variables)
    if objective_terms:
        model.Minimize(sum(objective_terms))
    if incumbent is not None:
        for entries in variables:
            for _choice, variable in entries:
                model.AddHint(variable, feasibility.Value(variable))
    model_stats["variables"] = len(model.Proto().variables)
    model_stats["constraints"] = len(model.Proto().constraints)

    if not objective_terms and incumbent is not None:
        return SolveResult(
            feasibility_status,
            incumbent,
            int((monotonic() - started) * 1000),
            None,
            (),
            model_stats,
            first_solution_ms=first_solution_ms,
        )

    if options.cancel_event is not None and options.cancel_event.is_set():
        return _cancelled_result(started, model_stats, first_solution_ms)
    remaining = max(0.1, limit - feasibility.WallTime())
    optimizer = _new_solver(remaining)
    optimized_status = _status_name(
        optimizer, _solve_with_cancel(optimizer, model, options.cancel_event)
    )
    if options.cancel_event is not None and options.cancel_event.is_set():
        return _cancelled_result(started, model_stats, first_solution_ms)
    if optimized_status in {"OPTIMAL", "FEASIBLE"}:
        optimized = _extract(tasks, variables, optimizer)
        if optimized is not None:
            objective = float(optimizer.ObjectiveValue())
            bound = float(optimizer.BestObjectiveBound())
            return SolveResult(
                optimized_status,
                optimized,
                int((monotonic() - started) * 1000),
                objective,
                (),
                model_stats,
                first_solution_ms=first_solution_ms,
                objective_bound=bound,
                objective_gap_percent=_gap_percent(objective, bound),
            )
    if incumbent is not None:
        return SolveResult(
            "FEASIBLE",
            incumbent,
            int((monotonic() - started) * 1000),
            None,
            (),
            model_stats,
            first_solution_ms=first_solution_ms,
        )
    if optimized_status == "INFEASIBLE":
        return SolveResult(
            "INFEASIBLE",
            (),
            int((monotonic() - started) * 1000),
            None,
            (
                "No timetable can satisfy all hard constraints.",
                *_tight_resources(data),
            ),
            model_stats,
        )
    return SolveResult(
        "UNKNOWN",
        (),
        int((monotonic() - started) * 1000),
        None,
        (
            f"No complete timetable was found within the {limit}-second limit. "
            "The solver did not prove the data infeasible.",
            "Increase solver_time_limit_seconds in the Settings sheet and try again.",
            *_tight_resources(data),
        ),
        model_stats,
    )
