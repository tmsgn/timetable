# Reused from the old app

Old app (read-only): `C:\Users\hp\Documents\Codex\2026-11-26\files-pasted-by-the-user-project`
New app: `C:\Users\hp\Desktop\TimetableApp`

The old backend is treated as a reference only. Nothing in it is modified. The table
below records every file/function whose logic is copied or adapted, and every deliberate
behaviour change.

## Kept (logic copied, database code removed)

| Old file + function | New file | What is kept | What is removed / changed |
| --- | --- | --- | --- |
| `backend/app/services/generation/input.py`: `TeacherData`, `RoomData`, `Requirement`, `Task`, `Placement`, `TimeWindow`, dataclass style | `app/models.py` | Frozen dataclasses, string codes instead of UUIDs, one `Placement` per occurrence | No `date`, `week_key`, `LabGroupData`, `fixed`, `locked`, `occupancy_keys`, `preferred` tuples, lab-room/transition fields. A student group is `"<section>:G1"` instead of a DB cohort row. |
| `input.py`: `_windows_from(blocks, start_index, count, duration)` | `app/importer.py` and `app/solver.py` (`window_block_indices`) | A window is valid only when consecutive teaching blocks touch end-to-start, the request fits inside them and does not cross a non-teaching block | Operates on index lists and integer minutes; no `TimeBlock` ORM objects. Checks lunch crossing directly. |
| `input.py`: `_resource_allows(rules, session_date, start, end)` and `_effective_rules` | `app/importer.py` (`teacher_allows`) | "Available only inside a rule; unavailable wins on overlap" | Rules are built from `available_days` / `available_from` / `available_to` columns instead of `TeacherTimeRule` rows. Rooms have no availability rules in the new format. |
| `input.py`: capacity/type/feature filtering of eligible rooms | `app/importer.py` (`room_fits`) and `app/solver.py` | `capacity >= min_capacity`, case-insensitive room type, every required feature present | Applied per session scope (whole section vs. one group). |
| `generation/solver.py`: choice model (`choices_by_task`, one BoolVar per allowed placement, `AddExactlyOne`) | `app/solver.py`: `solve()` | One Boolean variable per (occurrence, day, start block, room); exactly one chosen per occurrence | One week only; choices are generated inline from the problem, not by `input.py`. |
| `solver.py`: block-indexed conflict constraints (`slot_choices`, `AddAtMostOne` per resource/day/block) | `app/solver.py`: `_add_conflicts()` | Teacher, room and student-group occupancy keys; one resource cannot appear twice in the same block | `consecutive periods` are handled by marking every block the occurrence spans, so merged-cell overlaps are impossible. |
| `solver.py`: weekly/daily teacher workload constraints | `app/solver.py` | `max_minutes_per_day` and `max_minutes_per_week` counted for every teacher on the session | No week key; a single template week. |
| `solver.py`: two-phase solve (find a hard-feasible incumbent with a compact model, then optimise) | `app/solver.py` | `hard_model_proto` snapshot, `stop_after_first_solution`, hint the incumbent into the optimisation model | Kept because it makes the tight 38/50-period case much more reliable. |
| `solver.py`: soft objective ideas (`cohort_gaps`, `spread_across_days`, `room_changes`, `long_teaching_days`, isolated periods) | `app/solver.py`: `_add_objective()` | Group gaps, spread across days, avoid first/last slot, teacher > 6 periods/day, room changes | Rewritten for a single week with small fixed weights; no `ObjectiveWeights` schema and no teacher preference rules. |
| `solver.py`: `_new_solver`, time limit, status names, cancellation callback | `app/solver.py` | Status names (`OPTIMAL`, `FEASIBLE`, `INFEASIBLE`, `UNKNOWN`, `CANCELLED`), runtime, diagnostics | Uses all CPU workers (`num_search_workers = min(8, cpu_count)`) instead of 1, because there is no DB and the new case is single-week. Time limit still comes from the workbook. |
| `generation/validator.py`: independent re-check of resource intervals and workload | `app/validator.py`: `validate()` | Rebuilds intervals from the result, not from solver variables; teacher/room/group overlap, capacity/type/feature, workload, lunch, duration, occurrence count | No DB, dates, calendar exceptions, lab-room or lock checks. Returns a structured `ValidationReport` with clash lists instead of raising on the first error, so the web page can show every clash. |
| `timetable_validation.py`: grouping by resource/day and pairwise overlap detection | `app/validator.py` | Pairwise interval overlap reporting with human-readable messages | Same simplification as above. |
| `timetable_pdf.py`: `_grid_table`, `_safe_span`, `_time_cell`, A4 landscape page setup, merged-cell rules | `app/pdf_export.py` | Column widths, `TableStyle` grid, `SPAN` only into empty non-break rows, lunch band, repeated header row, auto-shrink via `Paragraph` + font size | Header is the `Settings.title`; one page per section/teacher/room chosen by checkboxes. No cancelled/changed status styling. |
| `timetable_presentation.py`: `session_type_label`, `course_text`, `entry_lines` | `app/views.py` | `Lec` / `Tut` / `Lab` labels, short course text, compact cell lines | Lines are course/type, teacher, room, group label. `G1`/`G2` entries are merged into one cell with labels. |
| `timetable_views.py`: `_slot_index_for`, `_span_for` | `app/views.py`: `build_grid()` | Map a placement start to a grid row and compute the merged span | Pure in-memory; no saved versions, weeks or date changes. Includes the lunch row as a shaded band. |
| `timetable_excel.py`: `_write_grid`, `_merge`, `_safe_title`, column widths | `app/excel_export.py` | One sheet per section, merged multi-period cells, lunch row, borders | No status colours, teacher/room sheets only if requested. |
| `backend/app/services/ethiopian_time.py`: `ethiopian_clock` | `app/views.py`: `ethiopian_clock()` | Subtract 6 hours, 12-hour label, keep minutes | None. |

## Dropped completely (per the brief)

- `app/api/auth.py`, `core/security.py`, users/roles: no login.
- `app/db/*`, SQLAlchemy models, Alembic migrations, PostgreSQL: no database or ORM.
- `generation/jobs.py`, version states, publishing, locks, `selected_session_ids`, base versions, `scheduled_session_changes`: one in-memory run.
- `AcademicCalendarException`, holidays, per-week dates, `date` arithmetic, `recurrence_mode="per_week"`: one template week without real dates.
- `SessionLabGroup`/`SessionLabGroupMember` tables: the Excel file already defines exactly two groups per section (`G1`, `G2`).
- Teacher qualifications, offerings, eligibility: the Excel session lists its own teachers.
- Next.js/Node frontend, Docker, compose files.
- `timetable_views.py` catalogue/version/week payload code and `timetable_pdf.py` change/status rendering.

## Deliberate behaviour changes (so they are not silent)

1. **One week, no dates.** Tasks are `(session, group-or-None, occurrence_index)`. "Different
   days" for `weekly_frequency > 1` is enforced with `AddAtMostOne` over all start blocks per
   day for that task, not by date choice.
2. **Merged cells are enforced in the model.** A 3-period lab marks all 3 block indices as
   occupied for its group/room/teacher, so two lessons can never occupy the same block.
3. **All CPU workers.** The old `_new_solver` pinned one worker; the new solver uses up to 8
   for faster search (CP-SAT multi-worker results can differ between runs). This only affects
   search speed, not the model.
4. **Validator reports, export refuses.** The old validator raised on the first error. The new
   one collects every clash and the export endpoint returns HTTP 409 unless the report is clean.
5. **No lab-room coupling.** The old model required all lab groups of a session to use one
   chosen laboratory with transition padding. The new format only gives `required_room_type`
   and `required_features`, so each group occurrence gets its own compatible room.
6. **Whole-section vs. group occupancy.** A `whole_section` session occupies
   `section:G1` and `section:G2` for every listed section; a `group` session occupies only
   `section:Gx`. This is the new app's replacement for the old cohort/lab-group tables.

7. **Stage 8 lab pairs.** Sessions sharing a non-empty `Sessions.pair_key` form a pair; scheduling becomes HARD same-day/same-half-day/back-to-back/same-room (not the old lab-room transition padding). The old app had no pair concept.
8. **Stage 8 home room.** Optional `Sections.home_room` becomes a SOFT `uses[S,R]` objective term (W_HOME=40, 3x-5x gap weight); it never blocks feasibility. The old model had no home-room preference.
9. **Stage 8 cleaner objective/cells.** The old 'avoid first/last slot' penalty is removed in band mode and replaced by a small day-length (ends-late) term + existing gap; cells use one page-wide font size, bold course names, and ~4 pt entry separation. Metrics (rooms-per-section, group-day, objective bound + gap) are added.
