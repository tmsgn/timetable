"use strict";

const DAY_NAMES = {
  1: "Monday",
  2: "Tuesday",
  3: "Wednesday",
  4: "Thursday",
  5: "Friday",
  6: "Saturday",
  7: "Sunday",
};

const state = {
  importData: null,
  resultSummary: null,
  running: false,
  generated: false,
  pollTimer: null,
  elapsedTimer: null,
  startedAt: 0,
  cancelRequested: false,
};

const $ = (id) => document.getElementById(id);

const step1 = $("step-1");
const step2 = $("step-2");
const step3 = $("step-3");
const step4 = $("step-4");
const fileInput = $("file-input");
const dropZone = $("drop-zone");
const selectedFile = $("selected-file");
const uploadStatus = $("upload-status");
const importSuccess = $("import-success");
const importFailure = $("import-failure");
const importTitle = $("import-title");
const importSummary = $("import-summary");
const importWarnings = $("import-warnings");
const warningList = $("warning-list");
const errorTableBody = $("error-table-body");
const timeLimit = $("time-limit");
const generateBtn = $("generate-btn");
const cancelBtn = $("cancel-btn");
const generationStatus = $("generation-status");
const generationDiagnostics = $("generation-diagnostics");
const generationDiagnosticsTitle = $("generation-diagnostics-title");
const generationDiagnosticList = $("generation-diagnostic-list");
const resultBadge = $("result-badge");
const resultStatus = $("result-status");
const resultRuntime = $("result-runtime");
const resultObjective = $("result-objective");
const resultFirst = $("result-first");
const viewKind = $("view-kind");
const viewItem = $("view-item");
const ethiopianToggle = $("ethiopian-toggle");
const previewTitle = $("preview-title");
const previewSubtitle = $("preview-subtitle");
const previewContainer = $("preview-container");
const exportSections = $("export-sections");
const exportTeachers = $("export-teachers");
const exportRooms = $("export-rooms");
const downloadPdf = $("download-pdf");
const downloadExcel = $("download-excel");
const exportStatus = $("export-status");

function setStatus(element, text, kind = "") {
  element.textContent = text;
  element.classList.remove("ok", "error", "running");
  if (kind) element.classList.add(kind);
}

function unlock(step, open) {
  step.classList.toggle("locked", !open);
}

function markComplete(step, complete) {
  step.classList.toggle("complete", complete);
}

function dayName(day) {
  return DAY_NAMES[day] || `Day ${day}`;
}

function formatSeconds(ms) {
  return `${(Number(ms) / 1000).toFixed(1)} s`;
}

function formatRuntime(ms) {
  if (ms === null || ms === undefined) return "Runtime —";
  return `Runtime ${formatSeconds(ms)}`;
}

function diagnosticList(messages, title = "Solver diagnostics") {
  generationDiagnosticList.replaceChildren();
  const list = Array.isArray(messages) ? messages : [];
  if (!list.length) {
    generationDiagnostics.hidden = true;
    return;
  }
  generationDiagnosticsTitle.textContent = title;
  for (const message of list) {
    const item = document.createElement("li");
    item.textContent = String(message);
    generationDiagnosticList.appendChild(item);
  }
  generationDiagnostics.hidden = false;
}

function showImportErrors(errors) {
  errorTableBody.replaceChildren();
  const list = Array.isArray(errors) && errors.length
    ? errors
    : [{ sheet: "", row: "", column: "", message: "The workbook could not be read." }];
  for (const error of list) {
    const row = document.createElement("tr");
    for (const value of [
      error.sheet || "—",
      error.row || "—",
      error.column || "—",
      error.message || "Unknown import error.",
    ]) {
      const cell = document.createElement("td");
      cell.textContent = String(value);
      row.appendChild(cell);
    }
    errorTableBody.appendChild(row);
  }
  importSuccess.hidden = true;
  importFailure.hidden = false;
  unlock(step2, true);
  markComplete(step2, false);
  unlock(step3, false);
  unlock(step4, false);
  markComplete(step3, false);
  state.importData = null;
  state.generated = false;
  state.resultSummary = null;
  downloadPdf.disabled = true;
  downloadExcel.disabled = true;
  diagnosticList([], "");
}

function resetResultView() {
  state.generated = false;
  state.resultSummary = null;
  unlock(step4, false);
  markComplete(step4, false);
  resultBadge.textContent = "No clashes (0 violations)";
  resultBadge.className = "badge";
  resultStatus.textContent = "Status —";
  resultRuntime.textContent = "Runtime —";
  resultObjective.textContent = "Objective —";
  resultFirst.textContent = "First solution —";
  previewTitle.textContent = "Preview";
  previewSubtitle.textContent = "";
  previewContainer.replaceChildren();
  const placeholder = document.createElement("p");
  placeholder.className = "muted";
  placeholder.textContent = "Choose a section, teacher or room to preview.";
  previewContainer.appendChild(placeholder);
  viewItem.replaceChildren();
  state.resultSummary = null;
  downloadPdf.disabled = true;
  downloadExcel.disabled = true;
  exportStatus.textContent = "";
  exportStatus.classList.remove("ok", "error", "running");
}

function resetForUpload() {
  stopPolling();
  state.running = false;
  state.generated = false;
  state.resultSummary = null;
  state.cancelRequested = false;
  cancelBtn.disabled = true;
  cancelBtn.textContent = "Cancel";
  generateBtn.disabled = false;
  fileInput.disabled = false;
  unlock(step3, false);
  markComplete(step3, false);
  unlock(step2, false);
  generateBtn.disabled = true;
  delete ethiopianToggle.dataset.touched;
  resetResultView();
  diagnosticList([], "");
  generationStatus.textContent = "Ready to generate.";
  generationStatus.classList.remove("ok", "error", "running");
  importSuccess.hidden = true;
  importFailure.hidden = true;
  importWarnings.hidden = true;
  importSummary.replaceChildren();
  errorTableBody.replaceChildren();
  uploadStatus.textContent = "";
  uploadStatus.classList.remove("ok", "error", "running");
  selectedFile.textContent = "No file selected";
  exportSections.checked = true;
  exportTeachers.checked = false;
  exportRooms.checked = false;
}

function renderImportSummary(payload) {
  const summary = payload.summary || {};
  state.importData = payload;
  importTitle.textContent = summary.title || "Imported workbook";

  const fields = [
    ["Sections", summary.sections],
    ["Teachers", summary.teachers],
    ["Rooms", summary.rooms],
    ["Sessions", summary.sessions],
    [
      "Working days",
      (summary.working_days || []).map(dayName).join(", ") || "—",
    ],
  ];
  importSummary.replaceChildren();
  for (const [label, value] of fields) {
    const wrapper = document.createElement("div");
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = String(value ?? "—");
    wrapper.append(term, detail);
    importSummary.appendChild(wrapper);
  }

  warningList.replaceChildren();
  const warnings = Array.isArray(payload.warnings) ? payload.warnings : [];
  if (warnings.length) {
    for (const warning of warnings) {
      const item = document.createElement("li");
      const where = warning.sheet
        ? `${warning.sheet}${warning.row ? ` row ${warning.row}` : ""}${warning.column ? ` (${warning.column})` : ""}: `
        : "";
      item.textContent = `${where}${warning.message || ""}`;
      warningList.appendChild(item);
    }
    importWarnings.hidden = false;
  } else {
    importWarnings.hidden = true;
  }

  importSuccess.hidden = false;
  importFailure.hidden = true;
  unlock(step2, true);
  markComplete(step2, true);
  unlock(step3, true);
  markComplete(step3, false);
  unlock(step4, false);
  timeLimit.value = String(summary.solver_time_limit_seconds || 120);
  ethiopianToggle.checked = Boolean(summary.ethiopian_time_labels);
  generateBtn.disabled = false;
  cancelBtn.disabled = true;
  setStatus(uploadStatus, "Workbook imported successfully.", "ok");
  generationStatus.textContent = "Ready to generate.";
  generationStatus.classList.remove("ok", "error", "running");
}

async function uploadFile(file) {
  if (!file) return;
  if (state.running) {
    setStatus(uploadStatus, "Cancel the running generation before uploading a new file.", "error");
    return;
  }

  resetForUpload();
  selectedFile.textContent = file.name;
  const extension = file.name.toLowerCase().endsWith(".xlsx");
  const empty = file.size === 0;
  const tooLarge = file.size > 10 * 1024 * 1024;
  if (!extension || empty || tooLarge) {
    const message = !extension
      ? "Please upload an .xlsx workbook."
      : empty
        ? "The uploaded file is empty."
        : "The workbook is larger than the 10 MB limit.";
    showImportErrors([{ sheet: "", row: "", column: "", message }]);
    setStatus(uploadStatus, message, "error");
    return;
  }

  unlock(step2, true);
  markComplete(step2, false);
  importSuccess.hidden = true;
  importFailure.hidden = true;
  setStatus(uploadStatus, "Importing workbook…", "running");
  fileInput.disabled = true;

  const form = new FormData();
  form.append("file", file);
  try {
    const response = await fetch("/api/import", { method: "POST", body: form });
    let payload = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (!response.ok || !payload || !payload.ok) {
      const errors = payload && Array.isArray(payload.errors) ? payload.errors : [];
      showImportErrors(errors);
      const message = errors.length
        ? errors[0].message
        : `The workbook could not be imported (HTTP ${response.status}).`;
      setStatus(uploadStatus, message, "error");
      return;
    }
    renderImportSummary(payload);
    resetResultView();
  } catch (error) {
    showImportErrors([{ sheet: "", row: "", column: "", message: "The server could not be reached." }]);
    setStatus(uploadStatus, "The server could not be reached.", "error");
  } finally {
    fileInput.disabled = false;
    fileInput.value = "";
  }
}

function startElapsed() {
  stopElapsed();
  state.elapsedTimer = window.setInterval(() => {
    if (!state.running) return;
    const elapsed = Math.max(0, Math.round((Date.now() - state.startedAt) / 1000));
    const prefix = state.cancelRequested ? "Cancelling" : "Running";
    setStatus(generationStatus, `${prefix}… ${elapsed} s elapsed`, "running");
  }, 1000);
}

function stopElapsed() {
  if (state.elapsedTimer !== null) {
    window.clearInterval(state.elapsedTimer);
    state.elapsedTimer = null;
  }
}

function stopPolling() {
  if (state.pollTimer !== null) {
    window.clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
  stopElapsed();
}

function stopRunningUi() {
  state.running = false;
  stopPolling();
  generateBtn.disabled = false;
  cancelBtn.disabled = true;
  cancelBtn.textContent = "Cancel";
  fileInput.disabled = false;
}

function showResultMetadata(data) {
  const validator = data.validator || {};
  const violations = Number(validator.total || 0);
  resultBadge.textContent = violations === 0
    ? "No clashes (0 violations)"
    : `${violations} validator violation${violations === 1 ? "" : "s"}`;
  resultBadge.className = `badge ${violations === 0 ? "success" : "danger"}`;
  resultStatus.textContent = `Status ${data.solver_status || "—"}`;
  resultRuntime.textContent = formatRuntime(data.runtime_ms);
  resultObjective.textContent = data.objective === null || data.objective === undefined
    ? "Objective not reported"
    : `Objective ${Number(data.objective).toFixed(1)}`;
  resultFirst.textContent = data.first_solution_ms === null || data.first_solution_ms === undefined
    ? "First solution —"
    : `First solution ${formatSeconds(data.first_solution_ms)}`;
}

async function pollStatus() {
  if (!state.running) return;
  try {
    const response = await fetch("/api/generate/status", { cache: "no-store" });
    const data = await response.json();
    if (data.cancel_requested) {
      state.cancelRequested = true;
      cancelBtn.disabled = true;
      cancelBtn.textContent = "Cancelling…";
    }
    if (data.state === "running") {
      const elapsed = Math.max(0, Math.round((Date.now() - state.startedAt) / 1000));
      const prefix = state.cancelRequested ? "Cancelling" : "Running";
      let line = `${prefix}… ${elapsed} s elapsed`;
      if (data.first_solution_ms !== null && data.first_solution_ms !== undefined) {
        line += ` · first solution found at ${formatSeconds(data.first_solution_ms)}`;
      }
      setStatus(generationStatus, line, "running");
      state.pollTimer = window.setTimeout(pollStatus, 2000);
      return;
    }

    if (data.state === "ready") {
      stopRunningUi();
      state.generated = true;
      state.resultSummary = null;
      markComplete(step3, true);
      unlock(step4, true);
      downloadPdf.disabled = false;
      downloadExcel.disabled = false;
      showResultMetadata(data);
      const first = data.first_solution_ms === null || data.first_solution_ms === undefined
        ? ""
        : ` First solution at ${formatSeconds(data.first_solution_ms)}.`;
      setStatus(
        generationStatus,
        `Finished: ${data.solver_status}. ${data.validator && data.validator.total === 0
          ? "No clashes (0 violations)."
          : "The validator reported problems."}${first}`,
        data.validator && data.validator.total === 0 ? "ok" : "error",
      );
      diagnosticList([], "");
      await loadResultSummary();
      return;
    }

    stopRunningUi();
    markComplete(step3, false);
    unlock(step4, false);
    state.generated = false;
    if (data.state === "cancelled") {
      setStatus(generationStatus, "Generation cancelled.", "error");
      diagnosticList([], "");
    } else {
      const message = data.error || "No timetable was produced.";
      setStatus(generationStatus, message, "error");
      const validatorMessages = data.validator && Array.isArray(data.validator.violations)
        ? data.validator.violations.map((violation) => `[${violation.kind}] ${violation.message}`)
        : [];
      diagnosticList(
        data.state === "invalid" ? validatorMessages : data.diagnostics || [],
        data.state === "invalid" ? "Validator problems" : "Solver diagnostics",
      );
      showResultMetadata(data);
    }
  } catch (error) {
    stopRunningUi();
    markComplete(step3, false);
    unlock(step4, false);
    setStatus(generationStatus, "The server stopped responding while generating.", "error");
  }
}

async function startGeneration() {
  if (state.running) {
    setStatus(generationStatus, "A generation is already running; wait for it to finish.", "error");
    return;
  }
  if (!state.importData) {
    setStatus(generationStatus, "Import a valid workbook before generating.", "error");
    return;
  }
  const limit = Number(timeLimit.value);
  if (!Number.isInteger(limit) || limit < 1 || limit > 86400) {
    setStatus(generationStatus, "Enter a whole-number time limit between 1 and 86400 seconds.", "error");
    return;
  }

  resetResultView();
  diagnosticList([], "");
  state.running = true;
  state.cancelRequested = false;
  state.startedAt = Date.now();
  generateBtn.disabled = true;
  cancelBtn.disabled = false;
  cancelBtn.textContent = "Cancel";
  fileInput.disabled = true;
  setStatus(generationStatus, "Starting the solver…", "running");
  startElapsed();

  try {
    const response = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ time_limit_seconds: limit }),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      stopRunningUi();
      setStatus(
        generationStatus,
        (data && (data.detail || data.error)) || `Could not start generation (HTTP ${response.status}).`,
        "error",
      );
      return;
    }
    state.pollTimer = window.setTimeout(pollStatus, 2000);
  } catch (error) {
    stopRunningUi();
    setStatus(generationStatus, "The server could not be reached.", "error");
  }
}

async function cancelGeneration() {
  if (!state.running) return;
  state.cancelRequested = true;
  cancelBtn.disabled = true;
  cancelBtn.textContent = "Cancelling…";
  setStatus(generationStatus, "Cancelling…", "running");
  try {
    const response = await fetch("/api/generate/cancel", { method: "POST" });
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      setStatus(
        generationStatus,
        (data && (data.detail || data.error)) || "The cancellation request was rejected.",
        "error",
      );
    }
  } catch {
    setStatus(generationStatus, "The cancellation request could not reach the server.", "error");
  }
}

function populateItems() {
  const kind = viewKind.value;
  const key = kind === "section" ? "sections" : kind === "teacher" ? "teachers" : "rooms";
  const items = (state.resultSummary && state.resultSummary[key]) || [];
  const previous = viewItem.value;
  viewItem.replaceChildren();
  if (!items.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No items available";
    viewItem.appendChild(option);
    viewItem.disabled = true;
    return;
  }
  viewItem.disabled = false;
  for (const item of items) {
    const option = document.createElement("option");
    option.value = item.code;
    option.textContent = item.label || item.code;
    viewItem.appendChild(option);
  }
  const keep = items.some((item) => item.code === previous);
  viewItem.value = keep ? previous : items[0].code;
}

async function loadView() {
  const kind = viewKind.value;
  const code = viewItem.value;
  if (!state.generated || !code) return;
  const params = new URLSearchParams({ kind, code });
  params.set("ethiopian", ethiopianToggle.checked ? "1" : "0");
  try {
    const response = await fetch(`/api/result/view?${params.toString()}`, { cache: "no-store" });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error((data && (data.detail || data.error)) || `Preview failed (HTTP ${response.status}).`);
    }
    renderPreview(data);
  } catch (error) {
    previewTitle.textContent = "Preview";
    previewSubtitle.textContent = "";
    previewContainer.replaceChildren();
    const message = document.createElement("p");
    message.className = "inline-status error";
    message.textContent = error.message || "The preview could not be loaded.";
    previewContainer.appendChild(message);
  }
}

function appendLines(element, lines, boldCourse) {
  const values = Array.isArray(lines) ? lines : [];
  // Stage 8: course name (first line of every entry) bold; blank line between entries
  let atEntryStart = true;
  let rendered = 0;
  for (const line of values) {
    const text = String(line);
    if (text.trim() === "") {
      if (rendered) { element.appendChild(document.createElement("br")); rendered++; }
      atEntryStart = true;
      continue;
    }
    if (rendered) element.appendChild(document.createElement("br"));
    if (boldCourse && atEntryStart) {
      const strong = document.createElement("strong");
      strong.textContent = text;
      element.appendChild(strong);
    } else {
      element.appendChild(document.createTextNode(text));
    }
    atEntryStart = false;
    rendered++;
  }
}

function renderPreview(payload) {
  previewTitle.textContent = `${payload.kind === "section" ? "Section" : payload.kind === "teacher" ? "Teacher" : "Room"} preview`;
  previewSubtitle.textContent = payload.subtitle || "";
  previewContainer.replaceChildren();

  const table = document.createElement("table");
  table.className = "timetable-grid";
  const thead = document.createElement("thead");
  const columns = Array.isArray(payload.columns) ? payload.columns : [];
  const hasGroups = columns.some((column) => Array.isArray(column.groups) && column.groups.length > 0);

  if (hasGroups) {
    const dayRow = document.createElement("tr");
    const timeHead = document.createElement("th");
    timeHead.className = "time-head";
    timeHead.rowSpan = 2;
    timeHead.textContent = "Time";
    dayRow.appendChild(timeHead);
    for (const column of columns) {
      const cell = document.createElement("th");
      cell.className = "day-head";
      cell.colSpan = 2;
      cell.textContent = column.label;
      dayRow.appendChild(cell);
    }
    thead.appendChild(dayRow);

    const groupRow = document.createElement("tr");
    for (const column of columns) {
      for (const group of column.groups) {
        const cell = document.createElement("th");
        cell.className = "group-head";
        cell.textContent = group;
        groupRow.appendChild(cell);
      }
    }
    thead.appendChild(groupRow);
  } else {
    const row = document.createElement("tr");
    const timeHead = document.createElement("th");
    timeHead.className = "time-head";
    timeHead.textContent = "Time";
    row.appendChild(timeHead);
    for (const column of columns) {
      const cell = document.createElement("th");
      cell.className = "day-head";
      cell.textContent = column.label;
      row.appendChild(cell);
    }
    thead.appendChild(row);
  }
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  const rowHeights = Array.isArray(payload.row_heights) ? payload.row_heights : [];
  if (payload.page_font_size) table.style.fontSize = `${Number(payload.page_font_size)}pt`;
  const bodyRows = payload.body || [];
  for (let rowIndex = 0; rowIndex < bodyRows.length; rowIndex++) {
    const row = bodyRows[rowIndex];
    const tr = document.createElement("tr");
    if (rowHeights[rowIndex]) tr.style.height = `${Number(rowHeights[rowIndex])}pt`;
    for (const cell of row) {
      if (cell.type === "time") {
        const time = document.createElement("th");
        time.className = "time-cell";
        appendLines(time, cell.text);
        tr.appendChild(time);
      } else if (cell.type === "lunch") {
        const lunch = document.createElement("td");
        lunch.className = "lunch";
        lunch.colSpan = Number(cell.colspan || 1);
        appendLines(lunch, cell.text);
        tr.appendChild(lunch);
      } else if (cell.type === "session") {
        const session = document.createElement("td");
        session.className = "session";
        session.rowSpan = Number(cell.rowspan || 1);
        session.colSpan = Number(cell.colspan || 1);
        appendLines(session, cell.text, true);
        tr.appendChild(session);
      } else {
        const empty = document.createElement("td");
        empty.className = "empty";
        tr.appendChild(empty);
      }
    }
    tbody.appendChild(tr);
  }
  // rowHeights indexed over body rows; re-apply heights on trs
  const trs = tbody.querySelectorAll("tr");
  for (let i = 0; i < trs.length; i++) {
    if (rowHeights[i]) trs[i].style.height = `${Number(rowHeights[i])}pt`;
  }
  table.appendChild(tbody);
  previewContainer.appendChild(table);
}

async function loadResultSummary() {
  if (!state.generated) return;
  try {
    const response = await fetch("/api/result/summary", { cache: "no-store" });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error((data && (data.detail || data.error)) || "The result summary could not be loaded.");
    }
    state.resultSummary = data;
    showCrowded(data.crowded_cells || []);
    showRoomsPerSection(data.rooms_per_section || [], data.rooms_per_section_summary || null);
    showGroupDayMetrics(data.group_day_metrics || null);
    if (data.ethiopian_time_labels !== undefined && !ethiopianToggle.dataset.touched) {
      ethiopianToggle.checked = Boolean(data.ethiopian_time_labels);
    }
    populateItems();
    await loadView();
  } catch (error) {
    setStatus(exportStatus, error.message || "The result summary could not be loaded.", "error");
  }
}

function showGroupDayMetrics(m) {
  let box = document.getElementById("group-day-metrics");
  if (!box) {
    box = document.createElement("div");
    box.id = "group-day-metrics";
    box.className = "notice";
    const anchor = document.getElementById("rooms-per-section");
    if (anchor) anchor.after(box); else {
      const step4 = document.querySelector("#step-4 .step-body");
      if (step4) step4.appendChild(box);
    }
  }
  if (!m) { box.hidden = true; return; }
  box.hidden = false;
  box.replaceChildren();
  const title = document.createElement("p");
  title.className = "notice-title";
  title.textContent = "Group-day metrics";
  box.appendChild(title);
  const list = document.createElement("ul");
  const items = [
    `group-days with 2+ non-lab afternoon sessions: ${m.group_days_with_2plus_afternoon_nonlab ?? 0}`,
    `group-days with exactly 1 non-lab afternoon session: ${m.group_days_with_exactly_1_afternoon_nonlab ?? 0}`,
    `average afternoon periods per group-day: ${Number(m.average_afternoon_periods_per_group_day ?? 0).toFixed(3)}`,
    `group-days over 8 periods: ${m.group_days_over_8_periods ?? 0}`,
    `days starting after the first band: ${m.days_starting_after_first_band ?? 0}`,
    `total leading empty periods (sum L): ${m.total_leading_empty_periods ?? 0}`,
    `group-days with L = 5: ${m.group_days_with_L_5 ?? 0}`,
    `section half-days with more than one lab block: ${m.section_half_days_with_multiple_lab_blocks ?? 0}`,
    `section half-days that contain a lab block: ${m.section_half_days_with_lab_block ?? 0}`,
    `average periods per group-day: ${Number(m.average_periods_per_group_day ?? 0).toFixed(3)}`,
    `average last-period index per group-day: ${Number(m.average_last_period_index ?? 0).toFixed(3)}`,
  ];
  for (const text of items) {
    const li = document.createElement("li");
    li.textContent = text;
    list.appendChild(li);
  }
  box.appendChild(list);
}

function showRoomsPerSection(rows, summary) {
  const body = document.getElementById("rooms-per-section-body");
  const summaryEl = document.getElementById("rooms-per-section-summary");
  if (!body) return;
  body.replaceChildren();
  for (const row of rows) {
    const tr = document.createElement("tr");
    const cells = [
      row.display_name || row.section || "",
      String(row.distinct_rooms ?? 0),
      (Array.isArray(row.rooms) ? row.rooms : []).join(", ") || "—",
      row.home_room || "—",
    ];
    for (const value of cells) {
      const td = document.createElement("td");
      td.textContent = String(value);
      tr.appendChild(td);
    }
    body.appendChild(tr);
  }
  if (summaryEl) {
    const total = summary && typeof summary.sections === "number" ? summary.sections : rows.length;
    const multi = summary && typeof summary.sections_using_more_than_one_room === "number"
      ? summary.sections_using_more_than_one_room
      : rows.filter((row) => (row.distinct_rooms || 0) > 1).length;
    summaryEl.textContent =
      `${total} section(s); ${multi} use more than one non-lab room. Labs and combined sessions are not counted.`;
  }
}

function showCrowded(messages) {
  let box = document.getElementById("crowded-warnings");
  if (!box) {
    box = document.createElement("div");
    box.id = "crowded-warnings";
    box.className = "notice";
    box.setAttribute("role", "status");
    const anchor = document.querySelector("#step-4 .result-badges");
    if (anchor) anchor.after(box);
  }
  if (!messages.length) { box.hidden = true; box.replaceChildren(); return; }
  box.hidden = false;
  box.textContent = "";
  const title = document.createElement("p");
  title.className = "notice-title";
  title.textContent = "Crowded cells (still printed at 6 pt)";
  box.appendChild(title);
  const list = document.createElement("ul");
  for (const message of messages) {
    const item = document.createElement("li");
    item.textContent = String(message);
    list.appendChild(item);
  }
  box.appendChild(list);
}

function selectedExportOptions() {
  return {
    sections: exportSections.checked ? 1 : 0,
    teachers: exportTeachers.checked ? 1 : 0,
    rooms: exportRooms.checked ? 1 : 0,
  };
}

async function downloadFile(url, filename) {
  setStatus(exportStatus, "Preparing the file…", "running");
  downloadPdf.disabled = true;
  downloadExcel.disabled = true;
  try {
    const response = await fetch(url, { method: "POST" });
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      const message = data && (data.detail || data.error)
        ? data.detail || data.error
        : `Export failed (HTTP ${response.status}).`;
      throw new Error(message);
    }
    const blob = await response.blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    setStatus(exportStatus, `Downloaded ${filename}.`, "ok");
  } catch (error) {
    setStatus(exportStatus, error.message || "The export could not be created.", "error");
  } finally {
    downloadPdf.disabled = !state.generated;
    downloadExcel.disabled = !state.generated;
  }
}

function downloadPdfFile() {
  if (!state.generated) return;
  const options = selectedExportOptions();
  if (!options.sections && !options.teachers && !options.rooms) {
    setStatus(exportStatus, "Choose at least one of section, teacher or room pages.", "error");
    return;
  }
  const params = new URLSearchParams(options);
  params.set("ethiopian", ethiopianToggle.checked ? "1" : "0");
  downloadFile(`/api/export/pdf?${params.toString()}`, "timetable.pdf");
}

function downloadExcelFile() {
  if (!state.generated) return;
  const params = new URLSearchParams({
    ethiopian: ethiopianToggle.checked ? "1" : "0",
  });
  downloadFile(`/api/export/excel?${params.toString()}`, "timetable.xlsx");
}

dropZone.addEventListener("click", () => fileInput.click());
dropZone.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    fileInput.click();
  }
});
for (const eventName of ["dragenter", "dragover"]) {
  dropZone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropZone.classList.add("dragover");
  });
}
for (const eventName of ["dragleave", "drop"]) {
  dropZone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropZone.classList.remove("dragover");
  });
}
dropZone.addEventListener("drop", (event) => {
  const file = event.dataTransfer && event.dataTransfer.files
    ? event.dataTransfer.files[0]
    : null;
  if (file) uploadFile(file);
});
fileInput.addEventListener("change", () => {
  const file = fileInput.files && fileInput.files[0];
  if (file) uploadFile(file);
});

generateBtn.addEventListener("click", startGeneration);
cancelBtn.addEventListener("click", cancelGeneration);
viewKind.addEventListener("change", () => {
  populateItems();
  loadView();
});
viewItem.addEventListener("change", loadView);
ethiopianToggle.addEventListener("change", () => {
  ethiopianToggle.dataset.touched = "1";
  loadView();
});
downloadPdf.addEventListener("click", downloadPdfFile);
downloadExcel.addEventListener("click", downloadExcelFile);

// Start with steps 2-4 locked; step 1 is always available.
unlock(step2, false);
unlock(step3, false);
unlock(step4, false);
generateBtn.disabled = true;
cancelBtn.disabled = true;
downloadPdf.disabled = true;
downloadExcel.disabled = true;
