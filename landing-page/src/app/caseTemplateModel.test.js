import assert from "node:assert/strict";
import test from "node:test";

import { draftPayload } from "./caseCheckModel.js";
import { casesSheet, clauseOptions, exportHref, fieldOptions, historyLine, mappingPayload, picked, stateKey, templateLines, uploadPayload } from "./caseTemplateModel.js";
import { setLocale } from "./i18n/index.js";

const CHOICES = {
  clauses: [{ id: "R1.1", text: "R1.1 When start_cmd changes from 0 to 1 while the pump is in Standby, the controller shall enter Priming." }, { id: "R1.2", text: "R1.2 When the flow rate has stayed above 5 L/h" }],
  default_clauses: ["R1.1"],
  vocabularies: [{ id: "term", name: "Term" }],
  states: [{ type: "pump_state_map", column: "pump_state", name: "Pump state · pump_state" }],
  defaults: { vocabulary: "term", states: { type: "pump_state_map", column: "pump_state" } },
};

const TEMPLATE = {
  id: "clearwater", name: "Clearwater cases", version: 2, state: "checked", may_confirm: true, may_export: false, proposed_by: "Ann",
  problems: ["Test cases: Priority (G) has no mapping"],
  formulas: [{ sheet: "Test cases", cell: "A4", formula: "=ROW()-3" }],
  external_links: ["http://example.invalid/prices.xlsx"],
  left_out: [{ kind: "charts", label: "charts", count: 1 }, { kind: "tables", label: "tables", count: 2 }],
  sheets: [
    { name: "Cover", use: "keep", header_row: 3, examples: 1, columns: [] },
    { name: "Test cases", use: "cases", header_row: 3, examples: 2, columns: [
      { letter: "A", header: "Case ID", field: "id", how: "header" },
      { letter: "G", header: "Priority", field: null, how: null },
      { letter: "H", header: "Actual result", field: "", how: "execution" },
    ] },
  ],
};

test("the draft sends the clauses, the vocabulary and the state map a person picked, and leaves out what they did not", () => {
  assert.deepEqual(draftPayload({ document: "document:x", records: "runs", clauses: [], vocabulary: "", states: "" }), { document: "document:x", records: "runs" });
  assert.deepEqual(draftPayload({ document: "document:x", records: "runs", clauses: ["R1.2", "R1.1"], vocabulary: "term", states: "pump_state_map:pump_state" }),
    { document: "document:x", records: "runs", clauses: ["R1.2", "R1.1"], vocabulary: "term", states: { type: "pump_state_map", column: "pump_state" } });
  assert.deepEqual(draftPayload({ document: "document:x", records: "", clauses: ["R1.1"] }), { document: "document:x", clauses: ["R1.1"] });   // records are optional (#195)
  assert.equal(draftPayload({ document: "", records: "runs", clauses: ["R1.1"] }), null);
});

test("the choices start from what the service says the document's rule items use", () => {
  assert.deepEqual(picked(CHOICES), { clauses: ["R1.1"], vocabulary: "term", states: "pump_state_map:pump_state" });
  assert.deepEqual(picked({ ...CHOICES, defaults: { vocabulary: null, states: null } }), { clauses: ["R1.1"], vocabulary: "", states: "" });
  assert.equal(stateKey({ type: "a", column: "b" }), "a:b");
  const options = clauseOptions(CHOICES);
  assert.deepEqual(options.map((o) => o.value), ["R1.1", "R1.2"]);
  assert.ok(options[0].label.startsWith("R1.1 When start_cmd"));
  assert.ok(options[0].label.length <= 90);
});

test("a past set is one line: its number, document, cases, defaults, who and when", () => {
  setLocale("en");
  const line = historyLine({ id: 7, document_name: "DP-20 spec", cases: 5, defaults: { count: 2, of: 9 }, by: "Ann", at: "2026-12-08T10:00:00+00:00", current: false });
  assert.ok(line.startsWith("#7 · DP-20 spec · 5 cases · defaults 2 of 9 · Ann"), line);
  assert.ok(line.endsWith("· older version"), line);
  setLocale("zh");
  assert.ok(historyLine({ id: 7, document_name: "DP-20", cases: 5, defaults: { count: 2, of: 9 }, by: "Ann", at: "x", current: true }).includes("5 个用例"));
  setLocale("en");
});

test("the mapping: the sheet that takes the cases, every column with its field, a column without one named as a problem", () => {
  setLocale("en");
  assert.equal(casesSheet(TEMPLATE).name, "Test cases");
  const values = fieldOptions().map((o) => o.value);
  assert.deepEqual(values.slice(0, 2), ["?", ""]);   // not mapped, leave empty
  assert.ok(values.includes("id") && values.includes("expected") && values.includes("defaults"));
  assert.deepEqual(mappingPayload(TEMPLATE, { Priority: "" }), { id: "clearwater", version: 2, sheets: { "Test cases": { columns: { Priority: "" } } } });
  assert.deepEqual(mappingPayload(TEMPLATE, { Priority: "?" }), { id: "clearwater", version: 2, sheets: { "Test cases": { columns: { Priority: null } } } });
  assert.deepEqual(mappingPayload(TEMPLATE, {}, "Cover"), { id: "clearwater", version: 2, sheets: { Cover: { use: "cases" } } });
  const lines = templateLines(TEMPLATE);
  assert.deepEqual(lines.map((l) => l.key), ["state", "problems", "formulas", "links", "leftOut"]);
  assert.ok(lines[4].text.includes("charts: 1; tables: 2"), lines[4].text);   // what the export will not carry, known before mapping
  assert.equal(lines[1].warn, true);
  assert.ok(lines[1].text.includes("Priority"));
  assert.ok(lines[2].text.includes("Test cases!A4 =ROW()-3"), lines[2].text);   // each formula cell with its text: the export writes none
  assert.ok(lines[3].text.includes("http://example.invalid/prices.xlsx"), lines[3].text);
});

test("upload and export say exactly what the service takes", () => {
  assert.deepEqual(uploadPayload("clearwater", "Clearwater cases", "t.xlsx", "QUJD"), { english_name: "clearwater", name: "Clearwater cases", filename: "t.xlsx", content_base64: "QUJD" });
  assert.equal(exportHref(7, "clear water"), "/api/workspace/case-sets/export?set=7&template=clear%20water");
});

// Review of W3 (D-1): #191 put a line beside a drafted set's download links saying the file is the model's draft; the export into a lab's template had none.
test("the export link of a drafted set carries the drafted download's own note, from the same helper; a set the drafter did not write carries none", async () => {
  const { readFileSync } = await import("node:fs");
  const { downloadNote } = await import("./datasetModel.js");
  const { exportNote } = await import("./caseTemplateModel.js");
  const before = "en";
  for (const language of ["zh", "en"]) {
    setLocale(language);
    assert.equal(exportNote({ id: 7, origin: "case_drafter:case_drafter.v2:fake" }), downloadNote({ drafted_by_model: true }));
    assert.notEqual(exportNote({ id: 7, origin: "case_drafter:case_drafter.v2:fake" }), null);
    assert.equal(exportNote({ id: 7, origin: "upload" }), null);
    assert.equal(exportNote(null), null);
  }
  setLocale(before);
  const page = readFileSync(new URL("./CaseCheckPage.jsx", import.meta.url), "utf8");
  const at = page.indexOf("exportHref(set.id, template.id)");
  assert.ok(at > 0);
  assert.match(page.slice(at, at + 400), /exportNote\(set\)/);
});
