"""Blank, valid Excel template with example rows and a column reference sheet."""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from .importer import SHEET_COLUMNS

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")
TITLE_FONT = Font(bold=True, size=14, color="1F3864")
NOTE_FONT = Font(size=10, color="404040")
THIN = Side(style="thin", color="B0B0B0")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

SETTINGS_ROWS = [
    ("title", "BDU Faculty of Computing - Semester 1"),
    ("working_days", "1,2,3,4,5"),
    ("solver_time_limit_seconds", 120),
    ("ethiopian_time_labels", "no"),
    ("band_mode", "no"),
    ("w_gap", 10),
    ("w_day_length", 1),
    ("w_home_room", 40),
    ("w_afternoon", 20),
    ("w_start", 8),
    ("one_lab_per_half_day", "yes"),
]

TIME_BLOCK_ROWS = [
    ("P1", "08:00", "09:00", "teaching", 1, "2:00-2:50"),
    ("P2", "09:00", "10:00", "teaching", 1, "2:55-3:45"),
    ("P3", "10:00", "11:00", "teaching", 2, "3:50-4:30"),
    ("P4", "11:00", "12:00", "teaching", 2, "4:35-5:25"),
    ("P5", "12:00", "13:00", "teaching", 2, "5:30-6:20"),
    ("LUNCH", "13:00", "14:00", "lunch", None, "6:30-7:30"),
    ("P6", "14:00", "15:00", "teaching", 3, "7:35-8:25"),
    ("P7", "15:00", "16:00", "teaching", 3, "8:30-9:20"),
    ("P8", "16:00", "17:00", "teaching", 4, "9:25-10:15"),
    ("P9", "17:00", "18:00", "teaching", 4, "10:20-11:10"),
    ("P10", "18:00", "19:00", "teaching", 4, "11:15-12:05"),
]

TEACHER_ROWS = [
    ("Dr. Abebe Kebede", "Dr.", "1,2,3,4,5", None, None, 360, 1200),
    ("Sara Tesfaye", "Mrs.", None, None, None, 300, 900),
    ("Yonas Girma", "Mr.", "1,2,3", "08:00", "16:00", 300, 900),
]

ROOM_ROWS = [
    ("LH-1", "Main Building", 120, "lecture_hall", "PROJECTOR", "Hall 1"),
    ("LAB-1", "Computing Building", 40, "project_lab", "PROJECTOR,GPU", "Software testing Lab"),
    ("LAB-2", "Computing Building", 40, "project_lab", "GPU", "Project Lab"),
]

SECTION_ROWS = [
    ("SE-3A", "Software Engineering", "Computing", 3, 80, 40, 40, "SE 3rd A"),
    ("CS-3A", "Computer Science", "Computing", 3, 60, 30, 30, "CS 3rd A"),
]

COURSE_ROWS = [
    ("SE301", "Database Systems", 3),
    ("SE302", "Operating Systems", 3),
]

SESSION_ROWS = [
    (
        "SE301-LEC",
        "SE301",
        "Database Systems",
        "lecture",
        1,
        2,
        "whole_section",
        "SE-3A",
        None,
        "Dr. Abebe Kebede",
        80,
        "lecture_hall",
        "PROJECTOR",
    ),
    (
        "SE301-LAB-G1",
        "SE301",
        "Database Systems Lab",
        "lab",
        1,
        2,
        "group",
        "SE-3A",
        "G1",
        "Sara Tesfaye",
        40,
        "project_lab",
        "GPU",
    ),
    (
        "SE301-LAB-G2",
        "SE301",
        "Database Systems Lab",
        "lab",
        1,
        2,
        "group",
        "SE-3A",
        "G2",
        "Sara Tesfaye",
        40,
        "project_lab",
        "GPU",
    ),
]

EXAMPLES = {
    "Settings": SETTINGS_ROWS,
    "TimeBlocks": TIME_BLOCK_ROWS,
    "Teachers": TEACHER_ROWS,
    "Rooms": ROOM_ROWS,
    "Sections": SECTION_ROWS,
    "Courses": COURSE_ROWS,
    "Sessions": SESSION_ROWS,
}

WIDTHS = {
    "Settings": {"A": 28, "B": 46},
    "TimeBlocks": {"A": 12, "B": 10, "C": 10, "D": 12},
    "Teachers": {"A": 24, "B": 10, "C": 22, "D": 16, "E": 16, "F": 22, "G": 22},
    "Rooms": {"A": 12, "B": 22, "C": 10, "D": 18, "E": 28},
    "Sections": {"A": 12, "B": 24, "C": 18, "D": 8, "E": 12, "F": 20, "G": 20},
    "Courses": {"A": 12, "B": 30, "C": 10},
    "Sessions": {
        "A": 18,
        "B": 13,
        "C": 26,
        "D": 14,
        "E": 16,
        "F": 20,
        "G": 16,
        "H": 18,
        "I": 8,
        "J": 26,
        "K": 14,
        "L": 22,
        "M": 24,
    },
}

COLUMN_NOTES = {
    "Settings": {
        "key": "One of: title, working_days, solver_time_limit_seconds, ethiopian_time_labels, band_mode, w_gap, w_day_length, w_home_room, w_afternoon, one_lab_per_half_day, w_start.",
        "value": "The setting value. Working days use 1=Monday ... 7=Sunday.",
    },
    "TimeBlocks": {
        "code": "Short label shown in the timetable, e.g. P1 or LUNCH.",
        "start": "Start time. Accepts 08:00, 8:00, an Excel time cell or a datetime cell.",
        "end": "End time, must be after start.",
        "kind": "teaching or lunch. Lunch blocks are shaded and never contain lessons.",
    "band": "Optional integer (Stage 7). Consecutive teaching blocks sharing a band number form one band; lunch has no band; bands contiguous, not split by lunch.",
    "label": "Optional text printed exactly in the Time column (e.g. 2:00-2:50); falls back to start-end (Ethiopian when ethiopian_time_labels=yes).",
    },
    "Teachers": {
        "name": "Full teacher name. Must match the Sessions.teachers cell (case-insensitive).",
        "title": "Optional title such as Dr. or Mrs.",
        "available_days": "Comma list 1-7. Blank means every working day.",
        "available_from": "Earliest available time. Blank means the whole day. Set both from and to.",
        "available_to": "Latest available time. Blank means the whole day.",
        "max_minutes_per_day": "Optional daily teaching limit in minutes.",
        "max_minutes_per_week": "Optional weekly teaching limit in minutes.",
    },
    "Rooms": {
        "code": "Unique room code shown in the timetable.",
        "building": "Optional building name.",
        "capacity": "Number of students the room holds.",
        "room_type": "Room type, e.g. lecture_hall or project_lab. Matched case-insensitively.",
        "features": "Optional comma list, e.g. PROJECTOR,GPU.",
        "display_name": "Optional display name shown on the timetable; falls back to code.",
    },
    "Sections": {
        "code": "Unique section code, e.g. SE-3A.",
        "program": "Program name.",
        "department": "Department name.",
        "year": "Year of study.",
        "enrollment": "Whole-section enrollment.",
        "group1_enrollment": "Students in group G1.",
        "group2_enrollment": "Students in group G2. Every section automatically has G1 and G2.",
        "display_name": "Optional display name shown on the timetable; falls back to code.",
        "home_room": "Stage 8 optional. Room code; SOFT home-room preference for all non-lab sessions (never makes a timetable infeasible). Error if unknown; warning if smaller than enrollment or a lab room.",
    },
    "Courses": {
        "code": "Unique course code.",
        "name": "Course name.",
        "credits": "Optional credit value.",
    },
    "Sessions": {
        "code": "Unique code, at most 32 characters.",
        "course_code": "Must exist in the Courses sheet.",
        "name": "Session name shown in the timetable.",
        "session_type": "lecture, tutorial, lab or lec_tut (lecture+tutorial block).",
        "weekly_frequency": "How many times per week. More than 1 must use different days.",
        "consecutive_periods": "How many back-to-back teaching blocks. Duration is this x 60 minutes.",
        "scope": "whole_section or group.",
        "section_codes": "Comma list of section codes. More than one means a combined session.",
        "group": "G1 or G2 when scope=group. Must be blank when scope=whole_section.",
        "teachers": "Comma list of teacher names. All listed teachers are busy at the same time.",
        "min_capacity": "Minimum room capacity required.",
        "required_room_type": "Must match a room_type in the Rooms sheet.",
        "required_features": "Optional comma list of features the room must have.",
        "pair_key": "Stage 8 optional. Non-empty key; exactly 2 sessions share it = a PAIR. Both scope=group, same section(s), DIFFERENT groups (G1/G2), same teachers (set), same required_room_type, weekly_frequency 1 each; consecutive_periods sum must fit the longest half-day. HARD: same day, same half-day, back-to-back, same room.",
    },
}

OPTIONAL_COLUMNS = {
    ("Teachers", "title"),
    ("Teachers", "available_days"),
    ("Teachers", "available_from"),
    ("Teachers", "available_to"),
    ("Teachers", "max_minutes_per_day"),
    ("Teachers", "max_minutes_per_week"),
    ("Rooms", "features"),
    ("Rooms", "display_name"),
    ("Courses", "credits"),
    ("Sessions", "required_features"),
    ("Sessions", "pair_key"),
    ("Sections", "display_name"),
    ("Sections", "home_room"),
    ("TimeBlocks", "band"),
    ("TimeBlocks", "label"),
    ("Settings", "band_mode"),
}
CONDITIONAL_COLUMNS = {("Sessions", "group")}

# Stage 7 optional columns appended to each sheet header in the blank template.
TEMPLATE_EXTRA: dict[str, list[str]] = {
    "Settings": ["band_mode"],
    "TimeBlocks": ["band", "label"],
    "Sections": ["display_name", "home_room"],
    "Rooms": ["display_name"],
    "Sessions": ["pair_key"],
}

# session_type now also allows lec_tut; backward compatible.

NOTES = [
    "One workbook describes ONE template week. No dates or semesters are required.",
    "Comma-separated lists: trim spaces, empty parts are ignored, names are matched case-insensitively.",
    "Times may be Excel time cells, datetime cells, 8:00 or 08:00:00; they are normalised to 24-hour time.",
    "Every section automatically has two groups, G1 and G2. Create a separate group session row for each lab group.",
    "A lesson may not cross a lunch block, and a session's periods must be back-to-back teaching blocks.",
    "The Sessions sheet is the heart of the file: one row per scheduled session code.",
    "Stage 7 (optional, backward compatible): TimeBlocks.band (integer; consecutive teaching blocks sharing it form one band; lunch has none), TimeBlocks.label (printed time label), Sections.display_name (e.g. 'SE 3rd A'), Rooms.display_name (e.g. 'Project Lab'; falls back to code), Settings.band_mode (yes/no, default no).",
    "session_type may also be lec_tut (lecture+tutorial in one block; behaves like a lecture for scheduling).",
    "Band mode (band_mode=yes): a session starts at a band start and covers a whole number of consecutive bands inside one half-day (never across lunch); allowed lengths are computed from the data, e.g. 2,3,5 for 2+3 before/after lunch; not required to equal exactly one band.",
    "In band mode consecutive_periods must have an allowed placement; the importer error lists the allowed lengths.",
    "Stage 9 (optional objective weights; non-negative integers): Settings.w_gap (default 10), Settings.w_day_length (1), Settings.w_home_room (40), Settings.w_afternoon (20). w_afternoon = weight on W_AFTERNOON*max(0,A-1) per group-day for non-lab afternoon sessions after lunch; labs excluded; no day-balancing term.",
    "Stage 12 (optional hard constraint; yes/no, default yes): Settings.one_lab_per_half_day. For every section, day and half-day (morning before lunch, afternoon after lunch) at most one lab block may start there; a lab pair is one block, a combined lab counts once per section. Lectures/tutorials/lec_tut unaffected. When no, behaviour is as before.",
    "Stage 8 (optional, backward compatible): Sessions.pair_key (non-empty; exactly 2 sessions share it = a lab PAIR; same day, same half-day, back-to-back, same room; both scope=group, same section(s), different groups G1/G2, same teachers, same required_room_type, weekly_frequency 1; consecutive_periods sum must fit the longest half-day) and Sections.home_room (room code; SOFT home-room preference; unknown room = error; smaller-than-enrollment or lab room = warning).",
]


def _style_table(sheet, header_row: int = 1) -> None:
    for cell in sheet[header_row]:
        if cell.value is None:
            continue
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER
    for row in sheet.iter_rows(min_row=header_row + 1):
        for cell in row:
            cell.border = BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)


def _write_data_sheet(workbook: Workbook, name: str) -> None:
    sheet = workbook.create_sheet(name)
    sheet.append(list(SHEET_COLUMNS[name]) + TEMPLATE_EXTRA.get(name, []))
    for row in EXAMPLES[name]:
        sheet.append(list(row))
    for letter, width in WIDTHS[name].items():
        sheet.column_dimensions[letter].width = width
    _style_table(sheet)


def _write_readme(workbook: Workbook) -> None:
    sheet = workbook.create_sheet("README")
    sheet["A1"] = "Timetable input workbook - column reference"
    sheet["A1"].font = TITLE_FONT
    row = 3
    for note in NOTES:
        sheet.cell(row=row, column=1, value=f"- {note}").font = NOTE_FONT
        row += 1
    header_row = row + 1
    headers = ("Sheet", "Column", "Required", "Description")
    sheet.append([])
    for index, value in enumerate(headers, start=1):
        sheet.cell(row=header_row, column=index, value=value)
    for sheet_name, columns in SHEET_COLUMNS.items():
        for column in columns:
            if (sheet_name, column) in CONDITIONAL_COLUMNS:
                required = "Conditional"
            elif (sheet_name, column) in OPTIONAL_COLUMNS:
                required = "Optional"
            else:
                required = "Yes"
            sheet.append(
                [
                    sheet_name,
                    column,
                    required,
                    COLUMN_NOTES[sheet_name][column],
                ]
            )
    for letter, width in {"A": 16, "B": 24, "C": 10, "D": 96}.items():
        sheet.column_dimensions[letter].width = width
    _style_table(sheet, header_row=header_row)
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)


def build_template_workbook() -> Workbook:
    workbook = Workbook()
    workbook.remove(workbook.active)
    _write_readme(workbook)
    for name in SHEET_COLUMNS:
        _write_data_sheet(workbook, name)
    workbook.active = 0
    return workbook


def template_bytes() -> bytes:
    buffer = BytesIO()
    build_template_workbook().save(buffer)
    return buffer.getvalue()
