"""FastAPI end-to-end tests: upload, generate, preview, export, cancel."""

from __future__ import annotations

import time
from io import BytesIO
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

import app.main as main
from app.importer import SHEET_COLUMNS

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SAMPLE = Path(__file__).parent / "data" / "sample_input.xlsx"


def tiny_workbook() -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)

    def sheet(name: str):
        worksheet = workbook.create_sheet(name)
        worksheet.append(list(SHEET_COLUMNS[name]))
        return worksheet

    settings = sheet("Settings")
    for row in (
        ("title", "Tiny Faculty"),
        ("working_days", "1,2,3"),
        ("solver_time_limit_seconds", 3),
        ("ethiopian_time_labels", "no"),
    ):
        settings.append(row)

    blocks = sheet("TimeBlocks")
    for row in (
        ("P1", "08:00", "09:00", "teaching"),
        ("P2", "09:00", "10:00", "teaching"),
        ("P3", "10:00", "11:00", "teaching"),
        ("LUNCH", "11:00", "12:00", "lunch"),
        ("P4", "12:00", "13:00", "teaching"),
        ("P5", "13:00", "14:00", "teaching"),
    ):
        blocks.append(row)

    teachers = sheet("Teachers")
    for row in (
        ("Alice", "Dr.", "1,2,3", None, None, 120, 600),
        ("Bob", "Mr.", "1,2,3", None, None, 120, 600),
        ("Carol", "Ms.", "1,2,3", None, None, 120, 600),
        ("Dave", "Mr.", "1,2", None, None, 240, 400),
    ):
        teachers.append(row)

    rooms = sheet("Rooms")
    for row in (
        ("R1", "Main", 60, "lecture_hall", "PROJECTOR"),
        ("R2", "Lab", 40, "project_lab", "GPU,PROJECTOR"),
        ("R3", "Lab", 20, "project_lab", "GPU"),
    ):
        rooms.append(row)

    sections = sheet("Sections")
    for row in (
        ("SE-3A", "Software Engineering", "Computing", 3, 60, 30, 30),
        ("SE-3B", "Software Engineering", "Computing", 3, 60, 30, 30),
        ("CS-3A", "Computer Science", "Computing", 3, 40, 20, 20),
    ):
        sections.append(row)

    courses = sheet("Courses")
    courses.append(("C1", "Data Structures", 3))
    courses.append(("C2", "Networks", 3))

    sessions = sheet("Sessions")
    for row in (
        (
            "A-LEC", "C1", "Data Structures", "lecture", 1, 2,
            "whole_section", "SE-3A", None, "Alice", 50,
            "lecture_hall", "PROJECTOR",
        ),
        (
            "A-LAB-G1", "C1", "Data Structures Lab", "lab", 1, 2,
            "group", "SE-3A", "G1", "Bob", 25, "project_lab", "GPU",
        ),
        (
            "A-LAB-G2", "C1", "Data Structures Lab", "lab", 1, 2,
            "group", "SE-3A", "G2", "Carol", 20, "project_lab", "GPU",
        ),
        (
            "B-LEC", "C2", "Networks", "lecture", 1, 2,
            "whole_section", "SE-3B", None, "Alice", 50,
            "lecture_hall", "PROJECTOR",
        ),
        (
            "C-TUT", "C2", "Networks Tutorial", "tutorial", 1, 1,
            "whole_section", "CS-3A", None, "Dave", 20,
            "project_lab", "GPU,PROJECTOR",
        ),
        (
            "B-TUT", "C2", "Networks Tutorial", "tutorial", 2, 1,
            "whole_section", "SE-3B", None, "Dave", 20,
            "lecture_hall", "PROJECTOR",
        ),
    ):
        sessions.append(row)

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


@pytest.fixture(autouse=True)
def clean_main_state():
    main.IMPORTED = None
    main._reset_generation()
    yield
    main._reset_generation()
    main.IMPORTED = None


@pytest.fixture
def client():
    with TestClient(main.app) as test_client:
        yield test_client


def wait_for_generation(client: TestClient, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        last = client.get("/api/generate/status").json()
        if last.get("state") != "running":
            return last
        time.sleep(0.1)
    raise AssertionError(f"Generation did not finish in {timeout}s: {last}")


def test_upload_generate_view_and_both_downloads(client: TestClient) -> None:
    imported = client.post(
        "/api/import",
        files={"file": ("tiny.xlsx", tiny_workbook(), XLSX)},
    )
    assert imported.status_code == 200, imported.text
    payload = imported.json()
    assert payload["ok"] is True
    assert payload["summary"]["sections"] == 3
    assert payload["summary"]["working_days"] == [1, 2, 3]

    started = client.post("/api/generate", json={"time_limit_seconds": 3})
    assert started.status_code == 200, started.text
    status = wait_for_generation(client)
    assert status["state"] == "ready", status
    assert status["solver_status"] in {"OPTIMAL", "FEASIBLE"}
    assert status["placements"] == 7
    assert status["validator"]["ok"] is True
    assert status["validator"]["total"] == 0

    summary = client.get("/api/result/summary")
    assert summary.status_code == 200, summary.text
    summary_payload = summary.json()
    assert [item["code"] for item in summary_payload["sections"]] == [
        "CS-3A",
        "SE-3A",
        "SE-3B",
    ]
    assert any(item["code"] == "Alice" for item in summary_payload["teachers"])
    assert any(item["code"] == "R1" for item in summary_payload["rooms"])

    section = client.get(
        "/api/result/view",
        params={"kind": "section", "code": "SE-3A"},
    )
    assert section.status_code == 200, section.text
    section_payload = section.json()
    assert section_payload["columns"][0]["groups"] == []  # Stage 7: no G1/G2 sub-columns
    assert any(
        cell.get("type") == "session"
        for row in section_payload["body"]
        for cell in row
        if isinstance(cell, dict)
    )

    teacher = client.get(
        "/api/result/view",
        params={"kind": "teacher", "code": "Alice"},
    )
    assert teacher.status_code == 200, teacher.text
    assert teacher.json()["columns"][0]["groups"] == []

    room = client.get(
        "/api/result/view",
        params={"kind": "room", "code": "R1"},
    )
    assert room.status_code == 200, room.text
    assert room.json()["kind"] == "room"

    pdf = client.post(
        "/api/export/pdf",
        params={"sections": 1, "teachers": 0, "rooms": 0},
    )
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF")
    document = pymupdf.open(stream=pdf.content, filetype="pdf")
    assert len(document) == 3

    excel = client.post("/api/export/excel")
    assert excel.status_code == 200, excel.text
    workbook = load_workbook(BytesIO(excel.content))
    assert {"SE-3A", "SE-3B", "CS-3A", "Teachers", "Rooms"} <= set(
        workbook.sheetnames
    )


def test_bad_uploads_return_readable_error_tables(client: TestClient) -> None:
    wrong_type = client.post(
        "/api/import",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert wrong_type.status_code == 400
    assert wrong_type.json()["errors"][0]["message"]

    empty = client.post(
        "/api/import",
        files={"file": ("empty.xlsx", b"", XLSX)},
    )
    assert empty.status_code == 400
    assert "empty" in empty.json()["errors"][0]["message"].lower()

    too_large = client.post(
        "/api/import",
        files={"file": ("huge.xlsx", b"x" * (10 * 1024 * 1024 + 1), XLSX)},
    )
    assert too_large.status_code == 400
    assert "10 MB" in too_large.json()["errors"][0]["message"]

    not_an_xlsx = client.post(
        "/api/import",
        files={"file": ("broken.xlsx", b"not a zip", XLSX)},
    )
    assert not_an_xlsx.status_code == 422
    assert not_an_xlsx.json()["errors"][0]["message"]


def test_generate_before_import_and_export_before_result_are_4xx(
    client: TestClient,
) -> None:
    generate = client.post("/api/generate")
    assert generate.status_code == 409

    export = client.post("/api/export/pdf")
    assert export.status_code == 409

    summary = client.get("/api/result/summary")
    assert summary.status_code == 409


def test_cancel_and_second_generate_while_running(client: TestClient) -> None:
    imported = client.post(
        "/api/import",
        files={
            "file": (
                "sample_input.xlsx",
                SAMPLE.read_bytes(),
                XLSX,
            )
        },
    )
    assert imported.status_code == 200, imported.text

    started = client.post("/api/generate", json={"time_limit_seconds": 60})
    assert started.status_code == 200, started.text

    # Let the model build and CP-SAT get into the search before cancelling.
    time.sleep(2.0)
    running = client.get("/api/generate/status").json()
    assert running["state"] == "running", running

    second = client.post("/api/generate", json={"time_limit_seconds": 60})
    assert second.status_code == 409

    cancel = client.post("/api/generate/cancel")
    assert cancel.status_code == 200, cancel.text
    status = wait_for_generation(client, timeout=20.0)
    assert status["state"] == "cancelled", status
    assert status["placements"] == 0

    export = client.post("/api/export/pdf")
    assert export.status_code == 409
