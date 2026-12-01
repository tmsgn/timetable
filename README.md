# Timetable App

A small, single-user timetable builder for one teaching week. Upload one Excel workbook, solve it with Google OR-Tools CP-SAT, review the week in the browser, and download an A4-landscape PDF or an Excel workbook.

There is no login, database, Docker, Node build, or cloud service. Everything runs locally on `127.0.0.1`; restarting the server clears the imported workbook and generated result.

## Requirements

- Windows 10/11, macOS or Linux
- Python 3.11 or newer (the current virtual environment uses Python 3.13)
- A modern browser
- No internet connection is needed to use the page after installation

The Python dependencies are in `requirements.txt`: FastAPI, Uvicorn, OR-Tools, openpyxl, ReportLab, pytest, HTTPX and PyMuPDF. The installed PyMuPDF version is **2.2**; `pip show pymupdf` reports the same version.

## Install

From this folder in PowerShell or Command Prompt:

```bat
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

On macOS/Linux the activation command is:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### If PyPI times out

The packages were installed successfully from the Aliyun mirror in this environment. If direct PyPI downloads time out:

```bat
python -m pip install ^
  -i https://mirrors.aliyun.com/pypi/simple/ ^
  -r requirements.txt
```

On macOS/Linux, use `\` instead of `^` for line continuation.

## Run

Double-click **`start.bat`** on Windows (it activates `.venv` and runs `run.py`), or run the app directly with the virtual environment's Python:

```bat
.venv\Scripts\python.exe run.py
```

(If you activate the virtual environment first, `python run.py` works too. On macOS/Linux: `.venv/bin/python run.py`.)

`run.py` starts the server on `127.0.0.1:8000` and opens the browser. If port 8000 is busy it tries 8001, 8002, and so on, and prints the chosen URL:

```text
Timetable app: http://127.0.0.1:8001/
Port 8000 was busy, so the app is using 8001.
```

Set `NO_BROWSER=1` if you want to start the server without opening a browser. Set `PORT=9000` to start the search at a different port.

## The four steps

1. **Upload** — choose or drag one `.xlsx` workbook. The blank template link downloads `timetable_template.xlsx`.
2. **Import result** — green summary and warnings, or a red table with sheet, row, column and message. A new upload resets steps 3 and 4.
3. **Generate** — the time limit is prefilled from the workbook's `Settings` sheet. The status line shows elapsed time and the first-solution time when available. Cancel stops the CP-SAT search.
4. **Result** — validator badge, solver status, runtime and objective. Choose Section, Teacher or Room and an item to see the same grid structure as the PDF. Choose which pages to include and download PDF or Excel.

Only one generation job can run at a time. A second request is refused with a readable message. Cancelling a job leaves no downloadable partial result.

## Excel workbook format

The workbook must contain these seven sheets. Column names are case-insensitive, but the template uses the exact names below. The template also includes a `README` sheet describing the columns; that sheet is ignored by the importer.

General rules:

- Every section automatically has two student groups, **G1** and **G2**.
- Comma-separated lists are trimmed and matched case-insensitively.
- Times can be Excel time cells, datetime cells, `08:00`, `8:00` or `08:00:00`; they are normalized to 24-hour minutes.
- A session may not cross a `lunch` block. Its periods must be back-to-back teaching blocks.
- `weekly_frequency > 1` must use different days for each occurrence.
- A `whole_section` session occupies both G1 and G2. A `group` session occupies only its named group.
- A session with more than one `section_codes` value is combined and appears on each section's page.

### `Settings`

Two columns: `key`, `value`. These four keys are supported.

| key | Example | Meaning |
|---|---|---|
| `title` | `BDU Faculty of Computing - Semester 1` | Printed at the top of every PDF page |
| `working_days` | `1,2,3,4,5` | 1=Monday … 7=Sunday |
| `solver_time_limit_seconds` | `120` | Default time limit shown on the Generate step |
| `ethiopian_time_labels` | `no` | `yes` adds Ethiopian clock labels under the normal times |
| `band_mode` | `no` | Stage 7; `yes` restricts session starts to whole consecutive bands in one half-day (never across lunch); allowed lengths are computed from the data, not hard-coded |

### `TimeBlocks`

| Column | Required | Example | Meaning |
|---|---|---|---|
| `code` | yes | `P1` | Short block label |
| `start` | yes | `08:00` | Start time |
| `end` | yes | `09:00` | End time, after start |
| `kind` | yes | `teaching` | `teaching` or `lunch` |
| `band` | no (Stage 7) | `1` | Integer; consecutive teaching blocks sharing a number form one band; lunch has no band; bands contiguous, never split by lunch |
| `label` | no (Stage 7) | `2:00-2:50` | Printed EXACTLY in the Time column; falls back to start-end (Ethiopian when `ethiopian_time_labels=yes`) |

Example teaching day: `P1 08:00–09:00`, `P2 09:00–10:00`, `P3 10:00–11:00`, `P4 11:00–12:00`, `P5 12:00–13:00`, `LUNCH 13:00–14:00`, `P6 14:00–15:00`, `P7 15:00–16:00`, `P8 16:00–17:00`, `P9 17:00–18:00`, `P10 18:00–19:00`.

### `Teachers`

| Column | Required | Example | Meaning |
|---|---|---|---|
| `name` | yes | `Dr. Abebe Kebede` | Must match the names in `Sessions.teachers` |
| `title` | optional | `Dr.` | Shown on teacher pages |
| `available_days` | optional | `1,2,3,4,5` | Blank means every working day |
| `available_from` | optional | `08:00` | Blank means the whole day; set both from and to |
| `available_to` | optional | `16:00` | Latest available end time |
| `max_minutes_per_day` | optional | `360` | Daily teaching limit |
| `max_minutes_per_week` | optional | `1200` | Weekly teaching limit |

### `Rooms`

| Column | Required | Example | Meaning |
|---|---|---|---|
| `code` | yes | `LH-1` | Unique room code shown on the timetable |
| `building` | optional | `Main Building` | Shown on room pages |
| `capacity` | yes | `120` | Must be at least `Sessions.min_capacity` |
| `room_type` | yes | `lecture_hall` | Matched case-insensitively |
| `features` | optional | `PROJECTOR,GPU` | Comma list of required features |

### `Sections`

| Column | Required | Example | Meaning |
|---|---|---|---|
| `code` | yes | `SE-3A` | Unique section code |
| `program` | yes | `Software Engineering` | Program name |
| `department` | yes | `Computing` | Department name |
| `year` | yes | `3` | Year of study |
| `enrollment` | yes | `80` | Whole-section enrollment |
| `group1_enrollment` | yes | `40` | G1 students |
| `group2_enrollment` | yes | `40` | G2 students |
| `home_room` | optional (Stage 8) | `Hall-1A` | Room code; **SOFT** home-room preference for all non-lab sessions (never makes a timetable infeasible). Error if the room doesn't exist; warning if smaller than `enrollment` or a lab room. Falls back to any allowed room when `home_room` is busy |

### `Courses`

| Column | Required | Example | Meaning |
|---|---|---|---|
| `code` | yes | `SE301` | Unique course code |
| `name` | yes | `Database Systems` | Course name shown in cells |
| `credits` | optional | `3` | Credit value |

### `Sessions`

One row per scheduled session code. This is the heart of the workbook.

| Column | Required | Example | Meaning |
|---|---|---|---|
| `code` | yes | `SE301-LEC` | Unique code, at most 32 characters |
| `course_code` | yes | `SE301` | Must exist in `Courses` |
| `name` | yes | `Database Systems` | Fallback name if the course is not found |
| `session_type` | yes | `lecture` | `lecture`, `tutorial` or `lab` |
| `weekly_frequency` | yes | `1` | Occurrences per week; >1 needs different days |
| `consecutive_periods` | yes | `2` | Back-to-back teaching blocks; duration = this × 60 minutes |
| `scope` | yes | `whole_section` | `whole_section` or `group` |
| `section_codes` | yes | `SE-3A` | Comma list; more than one means combined |
| `group` | conditional | `G1` | Required for `scope=group`; blank for whole section |
| `teachers` | yes | `Dr. Abebe Kebede` | Comma list; all listed teachers are busy together |
| `min_capacity` | yes | `80` | Minimum room capacity |
| `required_room_type` | yes | `lecture_hall` | Must match a room type |
| `required_features` | optional | `PROJECTOR` | Comma list of features the room must have |
| `pair_key` | optional (Stage 8) | `LAB-PAIR-1` | Non-empty key; exactly 2 sessions share it = a **lab pair**. Both `scope=group`, same section(s), **different** groups (G1/G2), same teachers (as a set), same `required_room_type`, `weekly_frequency 1` each; `consecutive_periods` sum must fit the longest half-day (e.g. 2+3=5). **HARD**: same day, same half-day, back-to-back no gap (either order), never across lunch, **same physical room**; in band mode both stay band-aligned (2+3 or 3+2). Violations reported as `pair`. Optional column; blank = no pair |

Examples:

```text
SE301-LEC      SE301  Database Systems          lecture   1  2  whole_section  SE-3A             (blank)  Dr. Abebe Kebede  80  lecture_hall  PROJECTOR
SE301-LAB-G1   SE301  Database Systems Lab      lab       1  2  group          SE-3A             G1       Sara Tesfaye      40  project_lab   GPU
SE301-LAB-G2   SE301  Database Systems Lab      lab       1  2  group          SE-3A             G2       Sara Tesfaye      40  project_lab   GPU
SE302-LEC-CMB  SE302  Operating Systems          lecture   1  2  whole_section  SE-3A,SE-3B       (blank)  Dr. Abebe Kebede  80  lecture_hall  PROJECTOR
```

The blank template already contains these example rows and a `README` sheet explaining each column.

## How to read the PDF

- The PDF is A4 landscape, one page per selected section, then one page per selected teacher, then one page per used room. Serif, black, thin borders, no colours; title plain bold centred above the table; table stretched to fill page height; largest font 10→6 pt per cell, nothing truncated with `...`.
- **ONE column per day; no G1/G2 sub-columns anywhere** (PDF, Excel, web preview).
- Settings title above the table; row 1 `Time` (merged vertically) | section display name merged across days; row 2 day names; every period its own Time row; `label` printed exactly if set; Ethiopian-clock labels optional (`ethiopian_time_labels`); lunch row `Lunch break` full-width ~22 pt with its time label.
- Cells merged per **band**; overlapping bands merged into one connected region; **G1 + G2 in the same band share ONE cell with stacked entries** (G1 first); whole-section = one entry; empty band = empty cell; never overlapping cells. Lab `G1`/`G2` shown inside the cell.
- Entry text: Lecture `Course / Lec / Teacher / Room`; Tutorial `Course / Tut / Teacher / Room`; **`lec_tut` `Course / Lec & Tut / Teacher / Room`**; **Lab `Course (bold) / Lab / G1|G2 / Room display name / Teacher (lab assistant)`**; whole-section lab `Course / Lab / Room display name / Teacher`; combined `(with …)` optional last line.
- Cells that still don't fit at 6 pt are printed anyway and produce **`Cell crowded: <section>, <day>, <band>`** (`crowded_cells` in `/api/result/summary`, shown in Step 4).
- **Course name is BOLD in every entry** (lecture, tutorial, lec_tut, lab; PDF + Excel + preview).
- **When several entries are stacked in one cell, about 4 pt separates entries** (blank line / thin separator); G1 first.
- **ONE font size per page**: the largest (**11 down to 6 pt**) at which **every cell on that page fits**; only a cell that still doesn't fit at 6 pt is printed at 6 pt and reported `Cell crowded`; nothing truncated with `...`. Same rule on section, teacher and room pages.
- **Stage 9 VARIABLE band heights** (PDF, Excel, web preview, shared `app.layout` `row_groups`/`distribute_band_heights`): no equal period rows; per page at trial size compute each **band's** needed height (all lines, wrapping, bold course, ~4 pt gap; spanning cells split across bands); **every period row has a hard floor** = fixed 9 pt Time label x 1.2 line height + 2 x cell padding (~16 pt); largest 11→6 pt whose total (floors included) fits; **leftover shared by ALL teaching bands proportionally to period count**, each row capped at ~3x its content-based height and empty bands never taller than the tallest content band; any remainder is white space below the table; **rows in one band share height equally**; lunch fixed; one font size per page. Excel and the web preview use the same function and floor.
- **Stage 9 FIXED header sizes** (not shrinking): **title 14 bold**, **section-name row 11 bold**, **day names 10 bold**, **Time column 9 not bold**.
- **Stage 11 start-early** (optional `Settings.w_start`, **non-negative integer, default 8** (Stage 11 winner `w_start=8`, `w_day_length=1`, `w_afternoon=20`); `scripts/run_sample.py --w-start N`): SOFT **optimisation-phase-only** term, never phase 1. For each `(group, day)` with at least one session, `L` = number of teaching periods **before** the group's first occupied period in that day (lunch not counted; `L=0` when day starts in band 1; afternoon-only day `L=5`). Penalty `w_start × L`. Whole-section and combined sessions count for every group; lab pairs count normally; `w_start=0` reproduces old objective exactly. No day-balancing / use-afternoon term. Keeps `w_afternoon`, `w_gap`, `w_day_length`, `w_home_room`. Metrics: `total_leading_empty_periods`, `group_days_with_L_gt_0` (= `days_starting_after_first_band`), `group_days_with_L_5`. One-line weights: `w_gap`=gap between sessions; `w_day_length`=late end; `w_home_room`=room other than home; `w_afternoon`=extra non-lab afternoon sessions; `w_start`=empty leading periods.
- **Stage 9 metrics**: `group_days_with_2plus_afternoon_nonlab`, `group_days_with_exactly_1_afternoon_nonlab`, `average_afternoon_periods_per_group_day`, `groups_with_2plus_afternoon`, `group_days_over_8_periods`, `days_starting_after_first_band`, `rooms_per_section` in `/api/result/summary`, `scripts/run_sample.py`, Step 4.
- **Stage 12 one lab course per half-day**: optional `Settings.one_lab_per_half_day` (**yes/no, default yes; clear error otherwise**; **no = previous behaviour**). HARD in **both** solver phases: for every section, working day and half-day (morning before lunch / afternoon after lunch) at most one **lab block** starts there. Lab block = a lab pair (both groups, one block), a whole-section lab, or a single-group lab not in a pair; a combined lab counts once per section it covers; lectures/tutorials/lec_tut unaffected. Importer before solving: **ERROR** if a section has more lab blocks than half-days (`working days x 2`, exact numbers); **WARNING** if a section has >70% of half-days as lab blocks. Validator kind **`lab_mix`** (0 when flag yes). Metrics in summary/run_sample/Step 4: **`section_half_days_with_multiple_lab_blocks`** (must be 0 when flag yes) and **`section_half_days_with_lab_block`**. Blank template has `one_lab_per_half_day=yes`.
- **Band mode** (`band_mode=yes`): `TimeBlocks.band`, `label`; `Sections.display_name`, `Rooms.display_name`; session `lec_tut`; allowed lengths computed from data (e.g. 2/3/5 for 2+3+2+3); nothing across lunch; optional + backward compatible.
- **Stage 9 objective weights** (optional `Settings` keys; non-negative integers; defaults): **`w_gap` (10)**, **`w_day_length` (1)**, **`w_home_room` (40)**, **`w_afternoon` (20)**. `w_afternoon` = `W_AFTERNOON` on `max(0, A−1)` per (group, day) where `A` = number of **non-lab** sessions (lecture, tutorial, lec_tut) in the **afternoon half-day**; whole-section counts for both groups; combined once per group; **labs + lab pairs excluded**; **no day-balancing / use-the-afternoon term**; **optimisation phase only; hard rules + first-feasible unaffected**; `w_afternoon=0` restores old behaviour. `scripts/run_sample.py --w-afternoon N` (also `--w-gap`, `--w-day-length`, `--w-home-room`, `--time-limit`).
- **Stage 8 objective** (`app.solver._add_objective`, optimisation phase only; first feasible phase unchanged): the old "avoid very early/late slots" penalty is **removed in band mode**; replaced with a small penalty for every period a group's day **ends late (day length)**; existing **gap** penalty kept; **home-room** soft terms added (weight `W_HOME=40`, 3x-5x the gap weight `10`). **Lab pairs are HARD** (not soft).
- **Home room** (`Sections.home_room`): for every section S and room R that can host one of S's non-lab sessions (lecture, tutorial, lec_tut), a `uses[S,R]` Boolean; excludes lab and combined (>1 section) sessions. Home room H set → penalty `W_HOME × (rooms other than H used)`; no home room → `W_HOME × (distinct rooms used − 1)`. Never makes a timetable infeasible.
- **`/api/result/summary` metrics** (not violations): `objective_bound` + `objective_gap_percent` (CP-SAT best objective bound + gap % when `FEASIBLE`, not just `OPTIMAL`; status is reported as CP-SAT says, never claimed `OPTIMAL` otherwise); **`rooms_per_section`** table (distinct non-lab rooms per section; labs + combined excluded) + `rooms_per_section_summary` (`sections`, `sections_using_more_than_one_room`); **`group_day_metrics`** (`average_periods_per_group_day`, `group_days_over_8_periods`, `days_starting_after_first_band`, `average_last_period_index`); `crowded_cells`.
- **Step 4 UI**: small **"Rooms per section"** table (section, distinct non-lab rooms, rooms, home room) + summary line.
- **`scripts/run_sample.py`**: `--time-limit N`; prints status, first-feasible time, objective, **best objective bound**, **gap %**, validator violations by kind, **rooms per section**, **group-day metrics**, **crowded cell count**; saves `output/sample_result.json`.
- **`scripts/render_sample.py`**: BDU PDF + PNGs. Pairs output `output/sample_timetable_pairs.pdf`.
- **Blank template**: optional `Sessions.pair_key`, `Sections.home_room` columns + notes.
- **Completeness safety net** (`tests/test_stage8_completeness.py`): every placement on every section/teacher/room page appears in the layout grid AND its course name + group appears in extracted PDF text; counts match; no `...`; runs on BDU + pairs samples; `Compiler Design Lab G2` regression.
- Teacher pages: `Course / section display + group / Lec|Tut|Lab|Lec & Tut / Room`. Room pages: `Course / section display + group / type / Teacher`. Same band layout, one column per day, no G1/G2 columns.
- `LUNCH`→**`Lunch break`**. Footer `Generated …` + `Page X of Y`.

## Testing

Normal suite (excludes the slow sample solve by design):

```bat
python -m pytest -q
```

Slow sample solve and validation:

```bat
python -m pytest -m slow tests/test_sample_solve.py -q
```

Backend API end-to-end tests (upload, generate, poll, view, PDF/Excel, bad uploads, cancel and busy-job refusal):

```bat
python -m pytest tests/test_api_e2e.py -q
```

## Troubleshooting

### “No timetable can satisfy all hard constraints”

The data is infeasible. The red diagnostics list the most likely cause, such as a teacher's weekly limit being lower than the minutes already required, a room that is too small, or a session that cannot fit without crossing lunch. Fix the workbook; the app never exports a partial or invalid timetable.

### Generation is slow

The first feasible solution is usually much faster than the final optimization. The status line shows elapsed seconds, and the result shows the first-solution time. Increase the time limit if the solver reaches `UNKNOWN`; a `FEASIBLE` result is still a valid timetable. Cancelling stops the CP-SAT search and produces no partial file.

### Port 8000 is busy

`run.py` automatically tries the next free port and prints the chosen URL. Look at the terminal output for the actual address. You can also set `PORT=9000`.

### Upload errors

The red table shows the sheet, row, column and a plain message for every import problem. Fix the workbook and upload it again. Wrong file type, empty files and files over 10 MB are rejected before parsing.

### “The server could not be reached”

The local server stopped. Run `python run.py` or `start.bat` again. A restart clears the in-memory workbook and result.

## Project layout

```text
app/
  main.py        FastAPI routes, in-memory state, background generation/cancel
  importer.py    Workbook parsing and validation
  models.py      Plain dataclasses
  rules.py       Shared hard-rule helpers
  solver.py      CP-SAT solver with StopSearch cancellation
  validator.py   Independent final-placement validator
  layout.py      Shared G1/G2 span builder for PDF, Excel and preview
  export.py      PDF and Excel writers
  preview.py     JSON grid payloads for the browser
  template.py    Blank workbook generator
  static/        Offline HTML, CSS and JavaScript
tests/
  data/sample_input.xlsx
  test_importer.py
  test_sample_import.py
  test_solver_validator.py
  test_sample_solve.py       (slow)
  test_export.py
  test_api_e2e.py
scripts/
  run_sample.py
  render_sample.py
run.py
start.bat
requirements.txt
pytest.ini
```
