# sample_input_real.xlsx  (30 sections, 386 sessions)

Built from the university's own files: the two docx timetables (3rd+ year and 2nd year), the FC 2019 Semester I course list (credits, hours, instructors) and Classrooms_Inventory_Data.xlsx (room capacities, enrolments).

What is REAL: section list (18 + 12), course names, lecturers, lecture/tutorial/lab structure, Lec & Tut blocks, lab G1/G2 pairs, credits, FC lecture rooms with their real capacities (16 rooms: 6 x 70, 8 x 45, 2 x 35), real enrolments per department/year.

What I had to decide (assumptions):
1. Seven combined lectures (SE 3rd A+B 125, SE 4th A+B 124, SE 5th A+B+C 116 x2, CS 3rd A+B 83 x3) do not fit any real FC room (max 70). In the real timetable they share one room, so the real room list is incomplete (Hall-3A and NDB-7 are used there but are not FC rooms in the inventory). In this file each section gets its own lecture, same lecturer.
2. IT 2nd year (100 students, "proposed") is split into IT 2nd A and IT 2nd B (50 each); no FC room holds 100.
3. No laboratory inventory was given: lab rooms are my assumption (60 seats, counts sized to demand, one Electronics Lab).
4. All lecture rooms are assumed to have a projector.
5. The 2nd-year docx has no room names: lectures use any fitting room, home_room filled by balance.
6. Teacher weekly limit = max(22 periods, real load + 1). Amelework B really has 25 periods.
7. Names of 2nd-year lecturers were normalised (e.g. "Abebe", "Abebe K." -> "Abebe K").

Finding: sessions that need a room with more than 45 seats take 259 periods per week; the six 70-seat rooms offer 300. That is 86% usage, so some sections WILL use a second room and the solver will have to work. This is a real capacity problem of the faculty's data, not a bug.

Checks done here (independent of the app): all references resolve, 88 lab pairs have two groups, same teacher, 2+3 periods; no session lacks a fitting room; a clash-free week (rooms, teachers, groups, bands, pairs, part-time days) was found by my own search, so the file is solvable.
