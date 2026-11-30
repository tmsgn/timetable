"""FastAPI entry point: import, generate, preview, and export one timetable."""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .export import (
    ExportOptions,
    ExportRefused,
    collect_crowded,
    export_excel,
    export_pdf,
)
from .importer import normalize_key, read_workbook, summary
from .models import ImportData, Placement
from .preview import room_view, section_view, teacher_view
from .rules import group_day_metrics, rooms_per_section
from .solver import SolveOptions, solve
from .template import template_bytes
from .validator import ValidationReport, validate

STATIC = Path(__file__).parent / "static"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF = "application/pdf"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

app = FastAPI(title="Timetable App")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# One run lives in memory. Restarting the server clears everything.
IMPORTED: ImportData | None = None


class GenerateRequest(BaseModel):
    time_limit_seconds: int | None = None


@dataclass
class GenerationState:
    state: str = "idle"  # idle / running / ready / invalid / failed / cancelled
    data: ImportData | None = None
    placements: tuple[Placement, ...] = ()
    report: ValidationReport | None = None
    solver_status: str | None = None
    runtime_ms: int | None = None
    objective: float | None = None
    first_solution_ms: int | None = None
    diagnostics: tuple[str, ...] = ()
    error: str | None = None
    time_limit_seconds: int | None = None
    cancel_requested: bool = False
    objective_bound: float | None = None
    objective_gap_percent: float | None = None


GENERATED = GenerationState()
_GENERATION_LOCK = threading.Lock()
_GENERATION_TOKEN = 0
_CURRENT_CANCEL: threading.Event | None = None


def _reset_generation() -> None:
    global GENERATED, _GENERATION_TOKEN, _CURRENT_CANCEL
    with _GENERATION_LOCK:
        if _CURRENT_CANCEL is not None:
            _CURRENT_CANCEL.set()
        _CURRENT_CANCEL = None
        _GENERATION_TOKEN += 1
        GENERATED = GenerationState()


def _run_generation(
    token: int, data: ImportData, seconds: int, cancel_event: threading.Event
) -> None:
    global GENERATED
    try:
        result = solve(
            data,
            SolveOptions(time_limit_seconds=seconds, cancel_event=cancel_event),
        )
    except Exception as exc:  # noqa: BLE001 - report a readable failure, not a traceback
        with _GENERATION_LOCK:
            if token == _GENERATION_TOKEN and GENERATED.data is data:
                GENERATED.state = "cancelled" if cancel_event.is_set() else "failed"
                GENERATED.error = f"The solver failed: {exc}."
        return

    with _GENERATION_LOCK:
        if token != _GENERATION_TOKEN or GENERATED.data is not data:
            return
        GENERATED.solver_status = result.status
        GENERATED.runtime_ms = result.runtime_ms
        GENERATED.objective = result.objective_value
        GENERATED.first_solution_ms = result.first_solution_ms
        GENERATED.diagnostics = result.diagnostics
        GENERATED.objective_bound = result.objective_bound
        GENERATED.objective_gap_percent = result.objective_gap_percent

        if cancel_event.is_set() or result.cancelled or result.status == "CANCELLED":
            GENERATED.state = "cancelled"
            GENERATED.placements = ()
            GENERATED.report = None
            GENERATED.error = None
            if not GENERATED.diagnostics:
                GENERATED.diagnostics = ("Generation was cancelled.",)
            return

        if result.status not in {"OPTIMAL", "FEASIBLE"}:
            GENERATED.state = "failed"
            GENERATED.placements = ()
            GENERATED.report = None
            GENERATED.error = "No timetable was produced. See the diagnostics below."
            return

        report = validate(data, result.placements)
        GENERATED.placements = result.placements
        GENERATED.report = report
        if report.ok:
            GENERATED.state = "ready"
            GENERATED.error = None
        else:
            GENERATED.state = "invalid"
            GENERATED.error = (
                "The solver result failed the independent validator; export is blocked."
            )


def _generated_for_export() -> tuple[ImportData, tuple[Placement, ...]]:
    with _GENERATION_LOCK:
        snapshot = GENERATED
        if snapshot.state == "running":
            raise HTTPException(status_code=409, detail="Generation is still running.")
        if snapshot.state == "idle":
            raise HTTPException(
                status_code=409, detail="Generate a timetable before exporting."
            )
        if snapshot.state == "cancelled":
            raise HTTPException(
                status_code=409, detail="The generation was cancelled; generate again."
            )
        if snapshot.state == "failed":
            raise HTTPException(
                status_code=409, detail=snapshot.error or "No timetable is available."
            )
        if snapshot.data is None or snapshot.report is None:
            raise HTTPException(status_code=409, detail="No timetable is available.")
        if not snapshot.report.ok:
            raise HTTPException(
                status_code=409,
                detail="The timetable has validator violations; export is blocked.",
            )
        return snapshot.data, snapshot.placements


def _ready_snapshot() -> GenerationState:
    with _GENERATION_LOCK:
        snapshot = GENERATED
        if snapshot.state == "running":
            raise HTTPException(status_code=409, detail="Generation is still running.")
        if snapshot.state != "ready" or snapshot.data is None:
            raise HTTPException(
                status_code=409,
                detail="Generate a valid timetable before viewing the result.",
            )
        if snapshot.report is None or not snapshot.report.ok:
            raise HTTPException(
                status_code=409,
                detail="The result has validator violations and cannot be viewed.",
            )
        return snapshot


def _with_ethiopian(data: ImportData, ethiopian: int | None) -> ImportData:
    if ethiopian is None:
        return data
    return replace(
        data,
        settings=replace(
            data.settings, ethiopian_time_labels=bool(ethiopian)
        ),
    )


def _upload_error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={
            "ok": False,
            "summary": None,
            "errors": [
                {
                    "sheet": "",
                    "row": 0,
                    "column": "",
                    "message": message,
                }
            ],
            "warnings": [],
        },
    )


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/template")
def download_template() -> Response:
    return Response(
        content=template_bytes(),
        media_type=XLSX,
        headers={"Content-Disposition": 'attachment; filename="timetable_template.xlsx"'},
    )


@app.post("/api/import")
async def import_workbook(file: UploadFile = File(...)) -> JSONResponse:
    global IMPORTED
    name = (file.filename or "").strip()
    if not name.lower().endswith(".xlsx"):
        return _upload_error("Please upload an .xlsx workbook.")

    try:
        content = await file.read()
    except Exception as exc:  # noqa: BLE001
        return _upload_error(f"Could not read the uploaded file: {exc}.")

    if not content:
        return _upload_error("The uploaded file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        return _upload_error("The workbook is larger than the 10 MB limit.")

    # A new upload invalidates the old generated result.
    IMPORTED = None
    _reset_generation()

    try:
        result = read_workbook(BytesIO(content))
    except Exception as exc:  # noqa: BLE001 - never show a stack trace to the user
        return _upload_error(f"Could not read the uploaded workbook: {exc}.", 422)

    payload = {
        "ok": result.ok,
        "summary": summary(result.data) if result.ok and result.data else None,
        "errors": [issue.as_dict() for issue in result.errors],
        "warnings": [issue.as_dict() for issue in result.warnings],
    }
    if not result.ok:
        return JSONResponse(status_code=422, content=payload)
    IMPORTED = result.data
    return JSONResponse(content=payload)


@app.post("/api/generate")
def generate(request: GenerateRequest | None = None) -> JSONResponse:
    global GENERATED, _GENERATION_TOKEN, _CURRENT_CANCEL
    data = IMPORTED
    if data is None:
        return JSONResponse(
            status_code=409,
            content={"error": "Import a workbook before generating a timetable."},
        )

    limit = (
        data.settings.solver_time_limit_seconds
        if request is None or request.time_limit_seconds is None
        else request.time_limit_seconds
    )
    if limit < 1 or limit > 86_400:
        return JSONResponse(
            status_code=422,
            content={"error": "Time limit must be between 1 and 86400 seconds."},
        )

    with _GENERATION_LOCK:
        if GENERATED.state == "running":
            return JSONResponse(
                status_code=409,
                content={"error": "A generation run is already in progress."},
            )
        _GENERATION_TOKEN += 1
        token = _GENERATION_TOKEN
        cancel_event = threading.Event()
        _CURRENT_CANCEL = cancel_event
        GENERATED = GenerationState(
            state="running", data=data, time_limit_seconds=limit
        )
    thread = threading.Thread(
        target=_run_generation,
        args=(token, data, limit, cancel_event),
        name="timetable-solver",
        daemon=True,
    )
    thread.start()
    return JSONResponse(content={"state": "running", "time_limit_seconds": limit})


@app.post("/api/generate/cancel")
def cancel_generation() -> JSONResponse:
    global _CURRENT_CANCEL
    with _GENERATION_LOCK:
        if GENERATED.state != "running" or _CURRENT_CANCEL is None:
            return JSONResponse(
                status_code=409,
                content={"error": "No generation run is currently active."},
            )
        _CURRENT_CANCEL.set()
        GENERATED.cancel_requested = True
        return JSONResponse(content={"state": "cancelling"})


@app.get("/api/generate/status")
def generation_status() -> dict[str, object]:
    with _GENERATION_LOCK:
        snapshot = GENERATED
        cancel_requested = snapshot.cancel_requested or (
            snapshot.state == "running"
            and _CURRENT_CANCEL is not None
            and _CURRENT_CANCEL.is_set()
        )
        return {
            "state": snapshot.state,
            "solver_status": snapshot.solver_status,
            "runtime_ms": snapshot.runtime_ms,
            "objective": snapshot.objective,
            "objective_bound": snapshot.objective_bound,
            "objective_gap_percent": snapshot.objective_gap_percent,
            "first_solution_ms": snapshot.first_solution_ms,
            "placements": len(snapshot.placements),
            "validator": (
                snapshot.report.as_dict() if snapshot.report is not None else None
            ),
            "diagnostics": list(snapshot.diagnostics),
            "error": snapshot.error,
            "time_limit_seconds": snapshot.time_limit_seconds,
            "cancel_requested": cancel_requested,
        }


@app.get("/api/result/summary")
def result_summary() -> dict[str, object]:
    snapshot = _ready_snapshot()
    data = snapshot.data
    assert data is not None
    used_rooms = sorted(
        {
            normalize_key(placement.room_code)
            for placement in snapshot.placements
            if normalize_key(placement.room_code) in data.rooms
        }
    )
    return {
        "state": snapshot.state,
        "solver_status": snapshot.solver_status,
        "runtime_ms": snapshot.runtime_ms,
        "objective": snapshot.objective,
        # Stage 8: CP-SAT best objective bound + gap percent (esp. when FEASIBLE)
        "objective_bound": snapshot.objective_bound,
        "objective_gap_percent": snapshot.objective_gap_percent,
        "first_solution_ms": snapshot.first_solution_ms,
        "placements": len(snapshot.placements),
        "validator": snapshot.report.as_dict() if snapshot.report else None,
        # Stage 8 metrics (not violations)
        "group_day_metrics": group_day_metrics(data, snapshot.placements),
        "rooms_per_section": rooms_per_section(data, snapshot.placements),
        "rooms_per_section_summary": {
            "sections": len(data.sections),
            "sections_using_more_than_one_room": sum(
                1
                for row in rooms_per_section(data, snapshot.placements)
                if row["distinct_rooms"] > 1
            ),
        },
        "title": data.settings.title,
        "ethiopian_time_labels": data.settings.ethiopian_time_labels,
        # Stage 7: cells that could not fit even at 6 pt (still printed)
        "crowded_cells": collect_crowded(data, snapshot.placements),
        "sections": [
            {
                "code": section.code,
                "label": f"{section.code} | {section.program} | Year {section.year}",
            }
            for section in sorted(data.sections.values(), key=lambda item: item.code)
        ],
        "teachers": [
            {"code": teacher.name, "label": teacher.name}
            for teacher in sorted(data.teachers.values(), key=lambda item: item.name)
        ],
        "rooms": [
            {
                "code": data.rooms[key].code,
                "label": f"{data.rooms[key].code} | {data.rooms[key].building}",
            }
            for key in used_rooms
        ],
    }


@app.get("/api/result/view")
def result_view(
    kind: str, code: str, ethiopian: int | None = None
) -> dict[str, object]:
    snapshot = _ready_snapshot()
    data = snapshot.data
    assert data is not None
    effective = _with_ethiopian(data, ethiopian)
    try:
        if kind == "section":
            return section_view(effective, code, snapshot.placements)
        if kind == "teacher":
            return teacher_view(effective, code, snapshot.placements)
        if kind == "room":
            return room_view(effective, code, snapshot.placements)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    raise HTTPException(
        status_code=422,
        detail="View kind must be section, teacher or room.",
    )


@app.post("/api/export/pdf")
def export_pdf_endpoint(
    sections: int = 1,
    teachers: int = 0,
    rooms: int = 0,
    ethiopian: int | None = None,
) -> Response:
    data, placements = _generated_for_export()
    options = ExportOptions(
        sections=bool(sections), teachers=bool(teachers), rooms=bool(rooms)
    )
    try:
        content = export_pdf(
            _with_ethiopian(data, ethiopian), placements, options
        )
    except ExportRefused as exc:
        return JSONResponse(
            status_code=409,
            content={
                "error": str(exc),
                "validator": exc.report.as_dict(),
            },
        )
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"error": str(exc)})
    return Response(
        content=content,
        media_type=PDF,
        headers={"Content-Disposition": 'attachment; filename="timetable.pdf"'},
    )


@app.post("/api/export/excel")
def export_excel_endpoint(ethiopian: int | None = None) -> Response:
    data, placements = _generated_for_export()
    try:
        content = export_excel(_with_ethiopian(data, ethiopian), placements)
    except ExportRefused as exc:
        return JSONResponse(
            status_code=409,
            content={
                "error": str(exc),
                "validator": exc.report.as_dict(),
            },
        )
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"error": str(exc)})
    return Response(
        content=content,
        media_type=XLSX,
        headers={"Content-Disposition": 'attachment; filename="timetable.xlsx"'},
    )


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")
