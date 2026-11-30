"""Browser end-to-end test driven by Playwright (Chromium).

Starts the real server, opens the page, uploads tests/data/sample_input.xlsx,
generates a timetable, checks the summary/badge/preview, downloads PDF+Excel,
tests a broken workbook, double-generate refusal and cancellation.

Saves screenshots to output/screens/ and a JSON report to
output/screens/e2e_results.json.  Run with the project venv python.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCREENS = ROOT / "output" / "screens"
DOWNLOADS = ROOT / "output" / "e2e_downloads"
SAMPLE = ROOT / "tests" / "data" / "sample_input_bdu.xlsx"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"

results: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_health(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"server did not become healthy at {url}")


def make_broken_workbook(tmp: Path) -> Path:
    """Copy the sample and delete the Rooms sheet."""
    from openpyxl import load_workbook

    wb = load_workbook(SAMPLE)
    if "Rooms" in wb.sheetnames:
        del wb["Rooms"]
    broken = tmp / "broken_no_rooms.xlsx"
    wb.save(broken)
    return broken


def main() -> int:
    SCREENS.mkdir(parents=True, exist_ok=True)
    DOWNLOADS.mkdir(parents=True, exist_ok=True)

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ, NO_BROWSER="1", PORT=str(port))
    server = subprocess.Popen(
        [str(PYTHON), "run.py"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    from playwright.sync_api import sync_playwright

    try:
        wait_health(f"{base}/api/health")
        print(f"server healthy at {base}", flush=True)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            page.set_viewport_size({"width": 1400, "height": 1000})

            # ---- step 0: page loads -------------------------------------
            page.goto(base + "/", wait_until="networkidle")
            page.screenshot(path=str(SCREENS / "01-page-loaded.png"), full_page=False)
            check("page loads", page.title() == "Timetable App", page.title())
            check("four steps present", page.locator("section.step").count() == 4)
            check("steps 2-4 locked initially",
                  page.locator("#step-2.locked").count() == 1
                  and page.locator("#step-3.locked").count() == 1
                  and page.locator("#step-4.locked").count() == 1)

            # ---- step 1: upload sample ----------------------------------
            page.set_input_files("#file-input", str(SAMPLE))
            page.wait_for_selector("#import-success:not([hidden])", timeout=30_000)
            keys = page.locator("#import-summary dt").all_text_contents()
            vals = page.locator("#import-summary dd").all_text_contents()
            summary = dict(zip(keys, vals))
            page.screenshot(path=str(SCREENS / "02-import-summary.png"), full_page=False)
            check("18 sections", summary.get("Sections") == "18", str(summary))
            check("102 teachers", summary.get("Teachers") == "102", str(summary))
            check("30 rooms", summary.get("Rooms") == "30", str(summary))
            check("254 sessions", summary.get("Sessions") == "254", str(summary))
            check("generate unlocked", not page.locator("#generate-btn").is_disabled())

            # ---- step 2: generate with 60 s limit -----------------------
            page.fill("#time-limit", "60")
            page.click("#generate-btn")
            # running state visible
            page.wait_for_function(
                "() => document.getElementById('generation-status').classList.contains('running')",
                timeout=10_000,
            )
            page.wait_for_function(
                "() => document.getElementById('generation-status').innerText.includes('elapsed')",
                timeout=15_000,
            )
            page.screenshot(path=str(SCREENS / "03-generating.png"), full_page=False)
            check("status line shows running",
                  "elapsed" in page.locator("#generation-status").inner_text(),
                  page.locator("#generation-status").inner_text())
            check("cancel enabled while running",
                  not page.locator("#cancel-btn").is_disabled())
            time_limit_seen = page.evaluate(
                "async () => (await (await fetch('/api/generate/status')).json()).time_limit_seconds")
            check("time limit 60 sent", time_limit_seen == 60, str(time_limit_seen))

            page.wait_for_selector("#step-4:not(.locked)", timeout=120_000)
            page.wait_for_function(
                "() => document.getElementById('generation-status').classList.contains('ok')",
                timeout=30_000,
            )
            badge_text = page.locator("#result-badge").inner_text()
            badge_class = page.locator("#result-badge").get_attribute("class") or ""
            page.screenshot(path=str(SCREENS / "04-result-no-clashes.png"), full_page=False)
            check("green No clashes badge",
                  badge_text == "No clashes (0 violations)" and "success" in badge_class,
                  f"{badge_text} / {badge_class}")
            status_text = page.locator("#generation-status").inner_text()
            check("finished status line", status_text.startswith("Finished:"), status_text)

            # backend confirms ready + validator ok
            st = page.evaluate(
                "async () => await (await fetch('/api/generate/status')).json()")
            check("backend state ready", st.get("state") == "ready", st.get("state"))
            check("256 placements", st.get("placements") == 256, str(st.get("placements")))
            check("0 validator violations",
                  (st.get("validator") or {}).get("total") == 0,
                  json.dumps(st.get("validator"))[:200])
            check("solver status FEASIBLE/OPTIMAL",
                  st.get("solver_status") in ("FEASIBLE", "OPTIMAL"), st.get("solver_status"))

            # ---- step 3: preview CS-3A ----------------------------------
            page.select_option("#view-kind", "section")
            page.wait_for_function(
                """() => [...document.querySelectorAll('#view-item option')]
                       .some(o => o.value === 'CS-3A')""", timeout=10_000)
            page.select_option("#view-item", "CS-3A")
            page.wait_for_selector("#preview-container table.timetable-grid", timeout=10_000)
            page.wait_for_function(
                """() => document.querySelector('#preview-subtitle').innerText.includes('CS-3A')""",
                timeout=10_000)
            headers = page.locator("#preview-container thead").inner_text()
            preview_title = page.locator("#preview-title").inner_text()
            page.screenshot(path=str(SCREENS / "05-preview-cs-3a.png"), full_page=False)
            check("preview title section", preview_title == "Section preview", preview_title)
            check("NO G1/G2 sub-columns in preview (one column per day)",
                  not any(line.strip() in ("G1", "G2") for line in headers.split("\n")),
                  headers.replace("\n", " ")[:160])
            check("Lunch break band in preview",
                  page.locator("#preview-container td.lunch").count() >= 1)
            check("preview has sessions",
                  page.locator("#preview-container td.session").count() >= 1)

            # ---- step 4: downloads --------------------------------------
            # sections only (default), PDF
            pdf_path = DOWNLOADS / "timetable.pdf"
            with page.expect_download(timeout=60_000) as dl:
                page.click("#download-pdf")
            download = dl.value
            shutil.copy(download.path(), pdf_path)
            pdf_size = pdf_path.stat().st_size
            import pymupdf
            doc = pymupdf.open(pdf_path)
            pdf_pages = doc.page_count
            doc.close()
            page.screenshot(path=str(SCREENS / "06-after-download-pdf.png"), full_page=False)
            check("PDF download non-empty", pdf_size > 1000, f"{pdf_size} bytes")
            check("PDF has 18 pages (sections only)", pdf_pages == 18, f"{pdf_pages} pages")
            check("PDF is landscape", _landscape_ok(pdf_path))

            xlsx_path = DOWNLOADS / "timetable.xlsx"
            with page.expect_download(timeout=60_000) as dl:
                page.click("#download-excel")
            download = dl.value
            shutil.copy(download.path(), xlsx_path)
            xlsx_size = xlsx_path.stat().st_size
            from openpyxl import load_workbook
            wb = load_workbook(xlsx_path, read_only=True)
            sheets = wb.sheetnames
            wb.close()
            check("Excel download non-empty", xlsx_size > 1000, f"{xlsx_size} bytes")
            check("Excel 18 section sheets + Teachers + Rooms",
                  len(sheets) == 20 and "Teachers" in sheets and "Rooms" in sheets,
                  f"{len(sheets)} sheets")
            check("Excel has CS-3A sheet", "CS-3A" in sheets)
            check("export status line",
                  "Downloaded" in page.locator("#export-status").inner_text(),
                  page.locator("#export-status").inner_text())

            # ---- step 4: Rooms per section table -----------------------
            page.wait_for_selector("#rooms-per-section-table", timeout=10_000)
            rooms_rows = page.locator("#rooms-per-section-body tr").count()
            check("Rooms per section table populated", rooms_rows >= 1, f"{rooms_rows} rows")
            check("Rooms per section summary", "section(s)" in page.locator("#rooms-per-section-summary").inner_text(),
                  page.locator("#rooms-per-section-summary").inner_text())
            check("Rooms per section header",
                  "Distinct non-lab rooms" in page.locator("#rooms-per-section-table thead").inner_text(),
                  page.locator("#rooms-per-section-table thead").inner_text())
            # backend exposes the same metric
            st = page.evaluate(
                "async () => await (await fetch('/api/result/summary')).json()")
            check("summary has rooms_per_section",
                  isinstance(st.get("rooms_per_section"), list) and len(st["rooms_per_section"]) == rooms_rows,
                  str(len(st.get("rooms_per_section") or [])))
            check("summary has rooms_per_section_summary",
                  isinstance(st.get("rooms_per_section_summary"), dict)
                  and "sections_using_more_than_one_room" in st["rooms_per_section_summary"],
                  json.dumps(st.get("rooms_per_section_summary")))
            check("summary has group_day_metrics",
                  isinstance(st.get("group_day_metrics"), dict)
                  and "average_periods_per_group_day" in st["group_day_metrics"],
                  json.dumps(st.get("group_day_metrics")))

            # ---- step 5: broken workbook (Rooms sheet deleted) ----------
            tmp = Path(tempfile.mkdtemp(prefix="e2e_broken_"))
            broken = make_broken_workbook(tmp)
            page.set_input_files("#file-input", str(broken))
            page.wait_for_selector("#import-failure:not([hidden])", timeout=30_000)
            error_rows = page.locator("#error-table-body tr").count()
            first_error = (page.locator("#error-table-body tr").first.inner_text()
                           if error_rows else "")
            page.screenshot(path=str(SCREENS / "07-broken-file-error.png"), full_page=False)
            check("red error table shown", page.locator("#import-failure").is_visible())
            check("error table has rows", error_rows >= 1, f"{error_rows} rows")
            check("error mentions Rooms", "Rooms" in first_error, first_error[:200])
            check("generate locked after broken upload",
                  page.locator("#step-3.locked").count() == 1)

            # ---- step 6: pressing Generate twice is refused -------------
            page.set_input_files("#file-input", str(SAMPLE))
            page.wait_for_selector("#import-success:not([hidden])", timeout=30_000)
            page.fill("#time-limit", "600")  # long job so it is still running
            page.click("#generate-btn")
            print("step6: generate clicked", flush=True)
            page.wait_for_function(
                "() => document.getElementById('generation-status').classList.contains('running')",
                timeout=10_000,
            )
            print("step6: running", flush=True)
            second_click_disabled = page.locator("#generate-btn").is_disabled()
            print("step6: disabled=", second_click_disabled, flush=True)
            # a disabled button cannot be pressed; also check the raw API refusal
            print("step6: posting second generate...", flush=True)
            resp = _post_json(f"{base}/api/generate", {"time_limit_seconds": 600})
            body = resp["body"]
            page.screenshot(path=str(SCREENS / "08-generate-twice-refused.png"), full_page=False)
            check("Generate button disabled while running", second_click_disabled)
            check("second POST /api/generate -> 409",
                  resp["status"] == 409, f"{resp['status']} {body}")
            check("refusal message",
                  "already in progress" in json.dumps(body), json.dumps(body)[:200])

            # ---- step 7: Cancel really stops the job --------------------
            print("step7: cancel disabled=", page.locator("#cancel-btn").is_disabled(), flush=True)
            page.click("#cancel-btn")
            print("step7: cancel clicked", flush=True)
            page.wait_for_timeout(2500)  # allow app.js to poll once and update
            page.screenshot(path=str(SCREENS / "09-cancel-stopped.png"), full_page=False)
            check("status line 'Generation cancelled.'",
                  "cancelled" in page.locator("#generation-status").inner_text().lower(),
                  page.locator("#generation-status").inner_text())
            # app.js only reaches "Generation cancelled." from backend state "cancelled";
            # exact backend fields are asserted separately in the standalone check.
            st = _wait_cancelled(base)
            check("backend state cancelled", st.get("state") == "cancelled", st.get("state"))
            check("no placements after cancel", st.get("placements") in (0, None), str(st.get("placements")))
            check("step 4 stays locked after cancel",
                  page.locator("#step-4.locked").count() == 1)
            check("downloads disabled after cancel",
                  page.locator("#download-pdf").is_disabled()
                  and page.locator("#download-excel").is_disabled())
            # no partial export
            resp = _post_json(f"{base}/api/export/pdf", None)
            check("export refused after cancel", resp["status"] == 409, str(resp["status"]))

            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except Exception:
            server.kill()
        out = server.stdout.read() if server.stdout else ""
        (ROOT / "output" / "screens" / "server.log").write_text(out, encoding="utf-8")

    report = {
        "ok": all(r["ok"] for r in results),
        "passed": sum(1 for r in results if r["ok"]),
        "failed": sum(1 for r in results if not r["ok"]),
        "results": results,
    }
    (SCREENS / "e2e_results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, indent=2))
    return 0 if report["ok"] else 1


def _get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read() or b"{}")


def _wait_cancelled(base: str, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        try:
            last = _get_json(base + "/api/generate/status")
            if last.get("state") == "cancelled":
                return last
        except Exception:
            pass  # transient read timeout; retry until deadline
        time.sleep(0.5)
    return last


def _post_json(url: str, payload: dict | None) -> dict:
    """POST JSON with urllib (no page context needed); returns status + body."""
    data = json.dumps(payload).encode() if payload is not None else b""
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    last_exc: Exception | None = None
    for _ in range(3):  # retry transient slow reads in a busy sandbox
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return {"status": response.status, "body": json.loads(response.read() or b"{}")}
        except urllib.error.HTTPError as exc:
            raw = exc.read() or b"{}"
            try:
                body = json.loads(raw)
            except Exception:
                body = {"raw": raw.decode("utf-8", "replace")}
            return {"status": exc.code, "body": body}
        except Exception as exc:  # transient slow read; retry
            last_exc = exc
            time.sleep(0.5)
    return {"status": 0, "body": {"error": str(last_exc)}}


def _landscape_ok(pdf_path: Path) -> bool:
    import pymupdf
    doc = pymupdf.open(pdf_path)
    rect = doc[0].rect
    doc.close()
    return rect.width > rect.height


if __name__ == "__main__":
    sys.exit(main())
