"""Build output/sample_timetable.pdf and PNG previews for visual inspection."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pymupdf  # noqa: E402

from app.export import ExportOptions, export_pdf  # noqa: E402
from app.importer import read_workbook  # noqa: E402
from app.models import Placement  # noqa: E402
from app.validator import validate  # noqa: E402

SAMPLE = ROOT / "tests" / "data" / "sample_input.xlsx"
RESULT = ROOT / "output" / "sample_result.json"
PDF_OUT = ROOT / "output" / "sample_timetable.pdf"
PREVIEW = ROOT / "output" / "preview"


def load_placements() -> tuple[Placement, ...]:
    payload = json.loads(RESULT.read_text(encoding="utf-8"))
    return tuple(Placement(**item) for item in payload["placements"])


def render(page: pymupdf.Page, name: str) -> Path:
    path = PREVIEW / f"{name}.png"
    pixmap = page.get_pixmap(dpi=150, alpha=False)
    pixmap.save(path)
    return path


def find_page(document: pymupdf.Document, needle: str) -> pymupdf.Page:
    for page in document:
        if needle in page.get_text():
            return page
    raise SystemExit(f"Could not find a PDF page containing {needle!r}")


def main() -> None:
    imported = read_workbook(SAMPLE)
    if not imported.ok:
        raise SystemExit("Sample import failed")
    data = imported.data
    placements = load_placements()
    report = validate(data, placements)
    if not report.ok:
        raise SystemExit(f"Sample result is not valid: {report.as_dict()}")

    pdf = export_pdf(
        data, placements, ExportOptions(sections=True, teachers=False, rooms=False)
    )
    PDF_OUT.write_bytes(pdf)
    document = pymupdf.open(stream=pdf, filetype="pdf")
    print(f"PDF: {PDF_OUT}")
    print(f"PDF size: {len(pdf):,} bytes")
    print(f"PDF pages: {len(document)}")

    PREVIEW.mkdir(parents=True, exist_ok=True)
    for section_code in ("CS-3A", "SE-5A"):
        page = find_page(document, f"{section_code}")
        path = render(page, section_code)
        print(f"preview: {path} (PDF page {page.number + 1})")

    people_pdf = export_pdf(
        data, placements, ExportOptions(sections=False, teachers=True, rooms=True)
    )
    people = pymupdf.open(stream=people_pdf, filetype="pdf")
    print(f"selected-page PDF pages (in memory): {len(people)}")
    for label, needle, name in (
        ("teacher", "Teacher: Dr. Elias Dessie", "teacher_Dr_Elias_Dessie"),
        ("room", "Room: Hall-1A |", "room_Hall-1A"),
    ):
        page = find_page(people, needle)
        path = render(page, name)
        print(f"{label} preview: {path} (PDF page {page.number + 1})")


if __name__ == "__main__":
    main()
