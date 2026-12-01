"""Stage 4: solve the big sample, validate it, and save placements as JSON.

Usage:  .venv/Scripts/python.exe scripts/run_sample.py
"""

from __future__ import annotations

import json
import sys
import threading
import time
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.export import collect_crowded  # noqa: E402
from app.importer import normalize_key, read_workbook  # noqa: E402
from app.rules import day_name, group_day_metrics, rooms_per_section  # noqa: E402
from app.solver import SolveOptions, solve  # noqa: E402
from app.validator import validate  # noqa: E402

SAMPLE = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "tests/data/sample_input.xlsx")
OUTPUT = ROOT / "output" / "sample_result.json"


def quality_metrics(data, placements) -> dict[str, object]:
    sessions = {normalize_key(session.code): session for session in data.sessions}
    teaching_indices = [
        index
        for index, block in enumerate(data.time_blocks)
        if block.kind == "teaching"
    ]
    position = {index: pos for pos, index in enumerate(teaching_indices)}
    start_to_index = {
        block.start: index
        for index, block in enumerate(data.time_blocks)
        if block.kind == "teaching"
    }

    group_positions: dict[tuple[str, int], set[int]] = defaultdict(set)
    group_periods: dict[tuple[str, int], int] = defaultdict(int)
    teacher_periods: dict[tuple[str, int], int] = defaultdict(int)
    first_or_last = 0

    for placement in placements:
        session = sessions[normalize_key(placement.session_code)]
        start_index = start_to_index[placement.start]
        start_pos = position[start_index]
        end_pos = position[start_index + session.consecutive_periods - 1]
        for group in session.occupied_groups():
            group_positions[(group, placement.day)].update(
                range(start_pos, end_pos + 1)
            )
            group_periods[(group, placement.day)] += session.consecutive_periods
        for teacher in session.teachers:
            teacher_periods[(teacher, placement.day)] += session.consecutive_periods
        if start_pos in {0, len(teaching_indices) - 1}:
            first_or_last += 1

    total_gaps = sum(
        (max(positions) - min(positions) + 1) - len(positions)
        for positions in group_positions.values()
        if positions
    )
    teacher_over = sorted(
        (
            (teacher, day, periods)
            for (teacher, day), periods in teacher_periods.items()
            if periods > 6
        ),
        key=lambda item: item[2],
        reverse=True,
    )
    weekly_group = defaultdict(int)
    for (group, _day), periods in group_periods.items():
        weekly_group[group] += periods
    busiest_group = (
        max(weekly_group.items(), key=lambda item: item[1])[0]
        if weekly_group
        else None
    )
    busiest_group_day = (
        max(group_periods.items(), key=lambda item: item[1])
        if group_periods
        else None
    )
    per_day = {}
    if busiest_group is not None:
        per_day = {
            day_name(day): group_periods.get((busiest_group, day), 0)
            for day in data.settings.working_days
        }

    return {
        "total_group_gaps": total_gaps,
        "teacher_days_over_6": len(teacher_over),
        "teacher_days_over_6_detail": [
            {"teacher": teacher, "day": day_name(day), "periods": periods}
            for teacher, day, periods in teacher_over
        ],
        "placements_first_or_last_block": first_or_last,
        "busiest_group": busiest_group,
        "busiest_group_day": (
            {
                "group": busiest_group_day[0][0],
                "day": day_name(busiest_group_day[0][1]),
                "periods": busiest_group_day[1],
            }
            if busiest_group_day
            else None
        ),
        "busiest_group_periods_per_day": per_day,
    }


def _time_limit(argv: list[str], default: int | None) -> int | None:
    if "--time-limit" in argv:
        index = argv.index("--time-limit")
        return int(argv[index + 1])
    return default


def _override_weight(data, argv: list[str], flag: str, field: str):
    if flag in argv:
        from dataclasses import replace
        value = int(argv[argv.index(flag) + 1])
        return replace(data, settings=replace(getattr(data, "settings"), **{field: value}))
    return data


def main() -> None:
    imported = read_workbook(SAMPLE)
    if not imported.ok:
        print("IMPORT FAILED")
        for issue in imported.errors:
            print(f"  {issue.sheet}!{issue.column} row {issue.row}: {issue.message}")
        raise SystemExit(1)

    data = imported.data
    expected = sum(session.weekly_frequency for session in data.sessions)
    print(f"Imported: {data.settings.title}")
    print(
        f"Data: {len(data.sections)} sections, {len(data.sessions)} sessions, "
        f"{expected} expected placements"
    )
    started = time.monotonic()
    stop_heartbeat = threading.Event()

    def heartbeat() -> None:
        while not stop_heartbeat.wait(15):
            print(f"  ... {time.monotonic() - started:.0f}s elapsed", flush=True)

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    # Stage 9: optional objective-weight overrides (e.g. --w-afternoon 0)
    data = _override_weight(data, sys.argv, "--w-afternoon", "w_afternoon")
    data = _override_weight(data, sys.argv, "--w-start", "w_start")
    data = _override_weight(data, sys.argv, "--w-gap", "w_gap")
    data = _override_weight(data, sys.argv, "--w-day-length", "w_day_length")
    data = _override_weight(data, sys.argv, "--w-home-room", "w_home_room")
    limit = _time_limit(sys.argv, data.settings.solver_time_limit_seconds)
    print(f"Solving with time limit {limit}s and all available workers...")
    print(f"weights: w_gap={data.settings.w_gap} w_day_length={data.settings.w_day_length} w_home_room={data.settings.w_home_room} w_afternoon={data.settings.w_afternoon} w_start={data.settings.w_start}")
    result = solve(data, SolveOptions(time_limit_seconds=limit or data.settings.solver_time_limit_seconds))
    stop_heartbeat.set()

    print(f"status: {result.status}")
    print(f"runtime: {result.runtime_ms / 1000:.2f}s")
    print(
        "first feasible: "
        + (
            f"{result.first_solution_ms / 1000:.2f}s"
            if result.first_solution_ms is not None
            else "none"
        )
    )
    print(f"objective: {result.objective_value}")
    # Stage 8: CP-SAT best objective bound + gap % (status passthrough; never claim OPTIMAL unless OPTIMAL)
    print(f"best objective bound: {result.objective_bound}")
    print(
        "objective gap percent: "
        + (
            f"{result.objective_gap_percent:.3f}"
            if result.objective_gap_percent is not None
            else "n/a"
        )
    )
    print(f"placements: {len(result.placements)} / {expected}")
    stats = result.model_stats
    print(
        "model: "
        f"hard variables={stats.get('hard_variables')}, "
        f"hard constraints={stats.get('hard_constraints')}, "
        f"final variables={stats.get('variables')}, "
        f"final constraints={stats.get('constraints')}, "
        f"choices={stats.get('choices')}, workers={stats.get('workers')}"
    )

    report = None
    quality = None
    rooms_rows: list = []
    group_days: dict = {}
    crowded_cells: list[str] = []
    if result.status in {"OPTIMAL", "FEASIBLE"}:
        report = validate(data, result.placements)
        print(
            f"validator: {'OK' if report.ok else 'FAILED'} | "
            f"{len(report.violations)} violation(s)"
        )
        print("violations by kind:")
        for kind, count in report.as_dict()["counts"].items():
            print(f"  {kind}: {count}")
        if not report.ok:
            print("validator messages:")
            for violation in report.violations:
                print(f"  [{violation.kind}] {violation.message}")
        quality = quality_metrics(data, result.placements)
        print("quality:")
        print(f"  total group gaps: {quality['total_group_gaps']}")
        print(f"  teacher-days above 6 periods: {quality['teacher_days_over_6']}")
        for item in quality["teacher_days_over_6_detail"]:
            print(
                f"    {item['teacher']} on {item['day']}: {item['periods']} periods"
            )
        print(
            "  placements starting at the first or last block: "
            f"{quality['placements_first_or_last_block']}"
        )
        print(f"  busiest group-day: {quality['busiest_group_day']}")
        print(
            f"  busiest group ({quality['busiest_group']}) periods per day: "
            f"{quality['busiest_group_periods_per_day']}"
        )
        # Stage 8 metrics
        rooms_rows = rooms_per_section(data, result.placements)
        group_days = group_day_metrics(data, result.placements)
        crowded_cells = collect_crowded(data, result.placements)
        multi_room = [row for row in rooms_rows if row["distinct_rooms"] > 1]
        print("rooms per section (non-lab, non-combined):")
        for row in rooms_rows:
            print(
                f"  {row['section']}: {row['distinct_rooms']} room(s) "
                f"{row['rooms']}"
                + (f" home={row['home_room']}" if row["home_room"] else "")
            )
        print(f"  sections using more than one room: {len(multi_room)}")
        print("group-day metrics:")
        print(f"  average periods per group-day: {group_days['average_periods_per_group_day']:.3f}")
        print(f"  group-days with more than 8 periods: {group_days['group_days_over_8_periods']}")
        print(f"  days where a group starts after the first band: {group_days['days_starting_after_first_band']}")
        print(f"  total leading empty periods (sum L): {group_days['total_leading_empty_periods']}")
        print(f"  group-days with L = 5: {group_days['group_days_with_L_5']}")
        print(f"  average last-period index per group-day: {group_days['average_last_period_index']:.3f}")
        # Stage 9 morning-preference metrics
        print(f"  group-days with 2+ non-lab afternoon sessions: {group_days.get('group_days_with_2plus_afternoon_nonlab', 0)}")
        print(f"  group-days with exactly 1 non-lab afternoon session: {group_days.get('group_days_with_exactly_1_afternoon_nonlab', 0)}")
        print(f"  average afternoon periods per group-day: {group_days.get('average_afternoon_periods_per_group_day', 0.0):.3f}")
        # Stage 12 lab-block metrics
        print(f"  section half-days with more than one lab block: {group_days.get('section_half_days_with_multiple_lab_blocks', 0)}")
        print(f"  section half-days that contain a lab block: {group_days.get('section_half_days_with_lab_block', 0)}")
        unavoidable = group_days.get('groups_with_2plus_afternoon') or []
        print(f"  groups still with 2+ afternoon non-lab (weekly periods listed): {len(unavoidable)}")
        for item in unavoidable:
            print(f"    {item['group']}: weekly_periods={item['weekly_periods']}")
        print(f"crowded cells: {len(crowded_cells)}")
        for message in crowded_cells:
            print(f"  {message}")
    else:
        print("diagnostics:")
        for message in result.diagnostics:
            print(f"  - {message}")

    payload = {
        "title": data.settings.title,
        "status": result.status,
        "runtime_ms": result.runtime_ms,
        "first_solution_ms": result.first_solution_ms,
        "objective": result.objective_value,
        "objective_bound": result.objective_bound,
        "objective_gap_percent": result.objective_gap_percent,
        "model_stats": result.model_stats,
        "placements": [asdict(placement) for placement in result.placements],
        "validator": report.as_dict() if report is not None else None,
        "quality": quality,
        # Stage 8 metrics
        "rooms_per_section": rooms_rows,
        "rooms_per_section_summary": {
            "sections": len(data.sections),
            "sections_using_more_than_one_room": sum(
                1 for row in rooms_rows if row["distinct_rooms"] > 1
            ),
        },
        "group_day_metrics": group_days,
        "crowded_cells": crowded_cells,
        "diagnostics": list(result.diagnostics),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"saved: {OUTPUT}")


if __name__ == "__main__":
    main()
