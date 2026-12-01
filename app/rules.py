"""Shared hard-rule helpers used by both the solver and the validator."""

from __future__ import annotations

from collections import defaultdict

from .importer import normalize_key
from .models import Room, Session, Teacher, TimeBlock

DAY_NAMES = {
    1: "Monday",
    2: "Tuesday",
    3: "Wednesday",
    4: "Thursday",
    5: "Friday",
    6: "Saturday",
    7: "Sunday",
}


def day_name(day: int) -> str:
    return DAY_NAMES.get(day, f"Day {day}")


def room_fits(room: Room, session: Session) -> bool:
    """Capacity, type and every required feature must match."""
    if room.capacity < session.min_capacity:
        return False
    if normalize_key(room.room_type) != normalize_key(session.required_room_type):
        return False
    available = {normalize_key(feature) for feature in room.features}
    return all(normalize_key(feature) in available for feature in session.required_features)


def teacher_allows(teacher: Teacher, day: int, start: int, end: int) -> bool:
    if day not in teacher.available_days:
        return False
    if teacher.available_from is not None and start < teacher.available_from:
        return False
    if teacher.available_to is not None and end > teacher.available_to:
        return False
    return True


def window_starts(blocks: tuple[TimeBlock, ...], count: int) -> list[int]:
    """Indices of full block lists where ``count`` teaching blocks touch.

    A lunch block can never be inside the window, because the block must be a
    teaching block and each next block must start exactly when the previous ends.
    """
    starts: list[int] = []
    for index, block in enumerate(blocks):
        if block.kind != "teaching":
            continue
        chunk = blocks[index : index + count]
        if len(chunk) != count:
            continue
        if any(item.kind != "teaching" for item in chunk):
            continue
        if all(
            left.end == right.start for left, right in zip(chunk, chunk[1:])
        ):
            starts.append(index)
    return starts


def half_days(blocks: tuple[TimeBlock, ...]) -> list[list[int]]:
    """Split teaching-block indices into half-days separated by lunch."""
    halves: list[list[int]] = [[]]
    for index, block in enumerate(blocks):
        if block.kind == "lunch":
            halves.append([])
        else:
            halves[-1].append(index)
    return [half for half in halves if half]


def bands(blocks: tuple[TimeBlock, ...], band_mode: bool) -> list[tuple[int, ...]]:
    """Teaching-block index groups forming one band; never spans lunch.

    Without band_mode every period is its own band.  With band_mode, consecutive
    teaching blocks sharing a ``band`` number in one half-day form one band.
    """
    result: list[tuple[int, ...]] = []
    for half in half_days(blocks):
        if not band_mode:
            result.extend((index,) for index in half)
            continue
        current: list[int] = []
        current_band: int | None = None
        for index in half:
            band = blocks[index].band
            if band != current_band and current:
                result.append(tuple(current))
                current = []
            current.append(index)
            current_band = band
        if current:
            result.append(tuple(current))
    return result


def band_starts(blocks: tuple[TimeBlock, ...], band_mode: bool) -> set[int]:
    """First block index of every band (the only legal session starts in band_mode)."""
    return {group[0] for group in bands(blocks, band_mode)}


def allowed_lengths(blocks: tuple[TimeBlock, ...], band_mode: bool) -> list[int]:
    """Session lengths (in periods) that fit a whole run of consecutive bands in one half-day."""
    lengths: set[int] = set()
    for half in half_days(blocks):
        band_list = _bands_in_half(blocks, half, band_mode)
        sizes = [len(group) for group in band_list]
        for start in range(len(sizes)):
            total = 0
            for end in range(start, len(sizes)):
                total += sizes[end]
                lengths.add(total)
    return sorted(lengths)


def _bands_in_half(
    blocks: tuple[TimeBlock, ...], half: list[int], band_mode: bool
) -> list[tuple[int, ...]]:
    if not band_mode:
        return [(index,) for index in half]
    groups: list[tuple[int, ...]] = []
    current: list[int] = []
    current_band: int | None = None
    for index in half:
        band = blocks[index].band
        if band != current_band and current:
            groups.append(tuple(current))
            current = []
        current.append(index)
        current_band = band
    if current:
        groups.append(tuple(current))
    return groups


def band_aligned(
    blocks: tuple[TimeBlock, ...], start_index: int, count: int, band_mode: bool
) -> bool:
    """True if [start_index, start_index+count) covers whole consecutive bands in one half-day."""
    if not band_mode:
        return True
    span = list(range(start_index, start_index + count))
    if not span:
        return False
    # never across lunch
    if any(blocks[i].kind != "teaching" for i in span):
        return False
    for group in bands(blocks, band_mode):
        g = set(group)
        if g & set(span) and not g.issubset(set(span)):
            return False
    # find half-day containing span start; span must not leave it
    for half in half_days(blocks):
        if start_index in half:
            return set(span).issubset(set(half))
    return False


def occupied_group_keys(session: Session) -> tuple[str, ...]:
    """``SE-3A G1`` style keys; a whole-section session occupies both groups."""
    return session.occupied_groups()


def group_capacity(data_blocks: tuple[TimeBlock, ...], working_days: int) -> int:
    teaching = sum(1 for block in data_blocks if block.kind == "teaching")
    return teaching * working_days


def half_of_block(blocks: tuple[TimeBlock, ...], index: int) -> int:
    """Which half-day a block index sits in (split by lunch)."""
    half = 0
    for i, block in enumerate(blocks):
        if i == index:
            return half
        if block.kind == "lunch":
            half += 1
    return half


def pair_key(session: Session) -> str:
    return session.pair_key.strip()


def group_day_metrics(data, placements) -> dict:
    """Stage 8 group-day metrics (not violations).

    Group-days = (student group, working day) pairs with at least one period.
    Returns average periods per group-day, number of group-days with more than
    8 periods, number of days where a group starts after the first band, and
    average last-period index per group-day.
    """
    sessions = {normalize_key(session.code): session for session in data.sessions}
    blocks = data.time_blocks
    teaching = [i for i, block in enumerate(blocks) if block.kind == "teaching"]
    position = {index: pos for pos, index in enumerate(teaching)}
    start_to_index = {
        blocks[index].start: index for index in teaching
    }
    first_band_index = min(position.values(), default=0)
    per_group_day: dict[tuple[str, int], set[int]] = {}
    for placement in placements:
        session = sessions.get(normalize_key(placement.session_code))
        if session is None:
            continue
        start_index = start_to_index.get(placement.start)
        if start_index is None or start_index not in position:
            continue
        for group in session.occupied_groups():
            key = (group, placement.day)
            slots = per_group_day.setdefault(key, set())
            slots.update(
                position[i]
                for i in range(start_index, start_index + session.consecutive_periods)
                if i in position
            )
    group_days = [slots for slots in per_group_day.values() if slots]
    count = len(group_days)
    total_periods = sum(len(slots) for slots in group_days)
    over_8 = sum(1 for slots in group_days if len(slots) > 8)
    starts_after_first = sum(1 for slots in group_days if min(slots) > first_band_index)
    avg_last = sum(max(slots) for slots in group_days) / count if count else 0.0
    return {
        "group_days": count,
        "average_periods_per_group_day": (total_periods / count) if count else 0.0,
        "group_days_over_8_periods": over_8,
        "days_starting_after_first_band": starts_after_first,
        # Stage 11 start-early metrics: L = teaching periods before first occupied.
        "total_leading_empty_periods": sum(min(slots) for slots in group_days),
        "group_days_with_L_gt_0": sum(1 for slots in group_days if min(slots) > 0),
        "group_days_with_L_5": sum(1 for slots in group_days if min(slots) == 5),
        "average_last_period_index": avg_last,
        **afternoon_metrics(data, placements),
        **lab_half_day_metrics(data, placements),
    }


def afternoon_metrics(data, placements) -> dict:
    """Stage 9: afternoon (after-lunch) NON-LAB metrics (not violations).

    A = number of non-lab sessions in the afternoon half-day. Counts lecture,
    tutorial, lec_tut; whole-section for both groups; combined once per group;
    labs + lab pairs excluded. Average afternoon periods per group-day counts
    non-lab afternoon periods. `groups_with_2plus_afternoon` lists groups that
    still have a group-day with A>=2, with their total weekly periods.
    """
    sessions = {normalize_key(session.code): session for session in data.sessions}
    blocks = data.time_blocks
    teaching = [i for i, block in enumerate(blocks) if block.kind == "teaching"]
    position = {index: pos for pos, index in enumerate(teaching)}
    start_to_index = {blocks[index].start: index for index in teaching}

    def half_of(block_index: int) -> int:
        return half_of_block(blocks, block_index)

    group_days: set[tuple[str, int]] = set()  # any period
    aft_sessions: dict[tuple[str, int], int] = defaultdict(int)
    aft_periods: dict[tuple[str, int], int] = defaultdict(int)
    weekly_periods: dict[str, int] = defaultdict(int)
    for placement in placements:
        session = sessions.get(normalize_key(placement.session_code))
        if session is None:
            continue
        start_index = start_to_index.get(placement.start)
        if start_index is None:
            continue
        groups = session.occupied_groups()
        for group in groups:
            group_days.add((group, placement.day))
            weekly_periods[group] += session.consecutive_periods
        if session.session_type.casefold() == "lab":
            continue  # labs + lab pairs not counted
        is_afternoon = half_of(start_index) >= 1
        for group in groups:
            if is_afternoon:
                aft_sessions[(group, placement.day)] += 1
                aft_periods[(group, placement.day)] += session.consecutive_periods
    total_group_days = len(group_days)
    aft_session_values = [aft_sessions.get(key, 0) for key in group_days]
    aft_period_values = [aft_periods.get(key, 0) for key in group_days]
    groups_2plus = sorted(
        {group for (group, _day), count in aft_sessions.items() if count >= 2}
    )
    total_aft_periods = sum(aft_periods.values())
    return {
        "group_days_with_2plus_afternoon_nonlab": sum(1 for v in aft_session_values if v >= 2),
        "group_days_with_exactly_1_afternoon_nonlab": sum(1 for v in aft_session_values if v == 1),
        "average_afternoon_periods_per_group_day": (
            total_aft_periods / total_group_days if total_group_days else 0.0
        ),
        "groups_with_2plus_afternoon": [
            {"group": group, "weekly_periods": weekly_periods.get(group, 0)}
            for group in groups_2plus
        ],
    }


def rooms_per_section(data, placements) -> list[dict]:
    """Stage 8 metric: distinct NON-LAB rooms used per section.

    Lab sessions and combined sessions (more than one section) are NOT counted,
    matching the home-room objective. Returns one row per section.
    """
    sessions = {normalize_key(session.code): session for session in data.sessions}
    per_section: dict[str, set[str]] = {
        normalize_key(code): set() for code in data.sections
    }
    for placement in placements:
        session = sessions.get(normalize_key(placement.session_code))
        if session is None:
            continue
        if session.session_type.casefold() == "lab":
            continue
        if len(session.section_codes) != 1:
            continue
        key = normalize_key(session.section_codes[0])
        if key in per_section:
            per_section[key].add(normalize_key(placement.room_code))
    rows: list[dict] = []
    for section in sorted(data.sections.values(), key=lambda item: item.code):
        rooms = sorted(per_section.get(normalize_key(section.code), set()))
        home = section.home_room
        rows.append(
            {
                "section": section.code,
                "display_name": section.display_name or section.code,
                "rooms": rooms,
                "distinct_rooms": len(rooms),
                "home_room": home or None,
                "uses_home_room": (
                    bool(home) and normalize_key(home) in rooms
                ),
            }
        )
    return rows



def is_lab_session(session: Session) -> bool:
    """Stage 12: scheduled lab sessions (not lectures/tutorials/lec_tut)."""
    return session.session_type.casefold() == "lab"


def paired_lab_keys(data) -> set[str]:
    """Normalized pair_key values that form a valid two-session lab pair."""
    counts: dict[str, int] = defaultdict(int)
    for session in data.sessions:
        key = (getattr(session, "pair_key", "") or "").strip()
        if key and is_lab_session(session):
            counts[normalize_key(key)] += 1
    return {key for key, count in counts.items() if count == 2}


def lab_block_key(session: Session, paired_keys: set[str]) -> str:
    """One lab BLOCK identity: pair_key for a pair, else unique session."""
    key = (getattr(session, "pair_key", "") or "").strip()
    if key and normalize_key(key) in paired_keys:
        return f"pair:{normalize_key(key)}"
    return f"session:{normalize_key(session.code)}"


def section_lab_block_counts(data) -> dict[str, int]:
    """Total lab blocks per section (pair=1; combined lab counts for each section)."""
    paired = paired_lab_keys(data)
    section_keys = {normalize_key(code) for code in data.sections}
    counts: dict[str, int] = defaultdict(int)
    seen_pairs: set[str] = set()
    for session in data.sessions:
        if not is_lab_session(session):
            continue
        key = (getattr(session, "pair_key", "") or "").strip()
        if key and normalize_key(key) in paired:
            pair_id = normalize_key(key)
            if pair_id in seen_pairs:
                continue
            seen_pairs.add(pair_id)
            factor = 1
        else:
            factor = max(1, int(session.weekly_frequency))
        for section_code in session.section_codes:
            section_key = normalize_key(section_code)
            if section_key in section_keys:
                counts[section_key] += factor
    return dict(counts)


def total_half_days(data) -> int:
    """Stage 12: working days x 2 (morning before lunch, afternoon after lunch)."""
    return max(1, len(data.settings.working_days)) * 2


def _start_index_map(data) -> dict[int, int]:
    return {
        block.start: index
        for index, block in enumerate(data.time_blocks)
        if block.kind == "teaching"
    }


def lab_half_day_blocks(data, placements) -> set[tuple[str, int, int, str]]:
    """(section_key, day, half, block_key) for every scheduled lab block."""
    sessions = {normalize_key(session.code): session for session in data.sessions}
    start_to_index = _start_index_map(data)
    paired = paired_lab_keys(data)
    section_keys = {normalize_key(code) for code in data.sections}
    result: set[tuple[str, int, int, str]] = set()
    for placement in placements:
        session = sessions.get(normalize_key(placement.session_code))
        if session is None or not is_lab_session(session):
            continue
        start_index = start_to_index.get(placement.start)
        if start_index is None:
            continue
        half = half_of_block(data.time_blocks, start_index)
        block_key = lab_block_key(session, paired)
        for section_code in session.section_codes:
            section_key = normalize_key(section_code)
            if section_key in section_keys:
                result.add((section_key, placement.day, half, block_key))
    return result


def lab_half_day_metrics(data, placements) -> dict[str, int]:
    """Stage 12 metrics for section half-days containing lab blocks."""
    grouped: dict[tuple[str, int, int], set[str]] = defaultdict(set)
    for section_key, day, half, block_key in lab_half_day_blocks(data, placements):
        grouped[(section_key, day, half)].add(block_key)
    return {
        "section_half_days_with_multiple_lab_blocks": sum(
            1 for keys in grouped.values() if len(keys) > 1
        ),
        "section_half_days_with_lab_block": len(grouped),
    }


def lab_mix_details(data, placements) -> list[dict[str, object]]:
    """Section half-days with more than one lab block."""
    grouped: dict[tuple[str, int, int], set[str]] = defaultdict(set)
    for section_key, day, half, block_key in lab_half_day_blocks(data, placements):
        grouped[(section_key, day, half)].add(block_key)
    details: list[dict[str, object]] = []
    for (section_key, day, half), keys in sorted(grouped.items()):
        if len(keys) <= 1:
            continue
        section = data.sections.get(section_key)
        details.append({
            "section": section.code if section else section_key,
            "day": day,
            "day_name": day_name(day),
            "half_day": "afternoon" if half >= 1 else "morning",
            "lab_blocks": len(keys),
            "block_keys": sorted(keys),
        })
    return details

