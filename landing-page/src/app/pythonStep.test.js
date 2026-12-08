import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { setLocale } from "./i18n/index.js";
import {
  KIND_LABEL, PYTHON_MAX_INPUTS, PYTHON_TABLE_TEMPLATE, PYTHON_TEMPLATE, PYTHON_TYPES, addTableInput, countsText, inputsOf, layout, newStep, pythonAvailability, pythonCountsText,
  pythonLimitLines, pythonModePatch, pythonRunText, readPatch, stepIssues, stepSummary, stepTitle, unlinkSteps,
} from "./pipelineModel.js";

const LIMITS = { wall_seconds: 10, cpu_seconds: 5, guest_memory_mib: 256, output_mib: 64 };
const STEPS = [{ id: "in1", type: "input", dataset: "orders" }];

test("a new Python step reads the selected step, runs per row (map), and starts with the shape of process(rows), nothing filled in", () => {
  setLocale("en");
  const step = newStep(STEPS, "python", "in1");
  assert.equal(step.type, "python");
  assert.equal(step.id, "py1");
  assert.equal(step.from, "in1");
  assert.equal(step.mode, "map");
  assert.deepEqual(step.reads, []);
  assert.equal(step.code, PYTHON_TEMPLATE);
  assert.match(step.code, /def process\(rows\)/);
  assert.deepEqual(step.columns, [{ name: "", type: "text" }]);
  assert.deepEqual(PYTHON_TYPES, ["text", "integer", "decimal", "boolean", "date", "datetime"]);
  assert.equal(KIND_LABEL.python, "Python step");
});

test("what a Python step still needs: a column for the code, a name for every new column, a process function", () => {
  setLocale("en");
  const fresh = newStep(STEPS, "python", "in1");
  assert.deepEqual(stepIssues(fresh), ["Python step: tick at least one column the code gets", "Python step: name every new column"]);
  assert.deepEqual(stepIssues({ ...fresh, reads: ["amount"], columns: [{ name: "band", type: "text" }] }), []);
  assert.deepEqual(stepIssues({ ...fresh, reads: ["amount"], columns: [{ name: "band", type: "text" }], code: "print(1)" }), ["Python step: the code needs a def process(rows) function"]);
});

test("its title is the columns it writes, and its summary for the confirm screen names what it reads and writes and shows the code line by line", () => {
  setLocale("en");
  const step = { id: "py1", type: "python", from: "in1", mode: "map", reads: ["amount"], columns: [{ name: "band", type: "text" }, { name: "n", type: "integer" }], code: "def process(rows):\n\n    return rows\n" };
  assert.equal(stepTitle(step), "band, n");
  const lines = stepSummary(step, STEPS);
  assert.equal(lines[0], "Reads orders; Python gets amount and writes band (text), n (whole number)");
  assert.deepEqual(lines.slice(1), ["  def process(rows):", "      return rows"]);
  setLocale("zh");
  assert.equal(stepSummary(step, STEPS)[0], "读 orders，Python 拿到 amount，写出 band (文本)、n (整数)");
});

test("the limits shown are the service's, and whether it can run here comes with the service's reason", () => {
  setLocale("en");
  assert.deepEqual(pythonLimitLines(LIMITS), ["Runs in a sandbox: at most 10 s, 5 s of CPU, 256 MB of memory, 64 MB of output, 200,000 rows; no network, no files, no other processes"]);
  assert.deepEqual(pythonLimitLines(undefined), []);
  assert.deepEqual(pythonAvailability({ enabled: true }), { ok: true, text: "Python steps can run here" });
  const off = pythonAvailability({ enabled: false, reason: "the runtime is not installed" });
  assert.equal(off.ok, false);
  assert.match(off.text, /the runtime is not installed/);
  assert.equal(pythonAvailability(null).ok, false);
  setLocale("zh");
  assert.match(pythonAvailability({ enabled: false, reason: "公开演示站不运行" }).text, /^这里不能运行 Python 步骤：公开演示站不运行/);
});

test("a run record reads as outcome, rows, time and the start of the step hash; an unknown outcome is shown as it came; the guest's error output is not in the line", () => {
  setLocale("en");
  const record = { outcome: "cpu", rows_in: 1200, rows_out: 0, wall_ms: 5300, step_sha256: "abcdef0123456789ffff", stderr_tail: "<b>boom</b>" };
  assert.equal(pythonRunText(record), "Stopped: CPU limit: 1,200 rows in, 0 out, 5.3 s; step abcdef012345");
  assert.doesNotMatch(pythonRunText(record), /boom/);
  assert.match(pythonRunText({ ...record, outcome: "weird" }), /^weird:/);
  assert.equal(pythonRunText(null), "");
});

test("a failed run's Python node has no row counts: the counts column stays empty instead of failing", () => {
  assert.equal(countsText({ id: "py1", type: "python", python: { outcome: "error" } }), "");
});

test("the guest's error output is drawn as text: the Python editor and its tail never use raw HTML", () => {
  const source = readFileSync(new URL("./PythonEditor.jsx", import.meta.url), "utf8");
  assert.doesNotMatch(source, /dangerouslySetInnerHTML|innerHTML/);
  assert.match(source, /<pre className="py-stderr">\{record\.stderr_tail\}<\/pre>/);
});

// --- table mode ---

test("switching a Python step to table mode reads whole tables by step and starts from process(tables); switching back restores map", () => {
  setLocale("en");
  const step = newStep(STEPS, "python", "in1");
  const table = { ...step, ...pythonModePatch(step, "table") };
  assert.equal(table.mode, "table");
  assert.deepEqual(table.inputs, ["in1"]);
  assert.equal(table.from, undefined);
  assert.equal(table.reads, undefined);
  assert.equal(table.code, PYTHON_TABLE_TEMPLATE);
  assert.match(table.code, /def process\(tables\)/);
  assert.equal(PYTHON_MAX_INPUTS, 3);
  const back = { ...table, ...pythonModePatch(table, "map") };
  assert.equal(back.mode, "map");
  assert.equal(back.from, "in1");
  assert.deepEqual(back.reads, []);
  assert.equal(back.inputs, undefined);
  assert.equal(back.code, PYTHON_TEMPLATE);
  const written = { ...table, code: "def process(tables):\n    return []\n" };
  assert.equal("code" in pythonModePatch(written, "map"), false);   // code the person wrote is kept: only an untouched template is swapped
});

test("a table step's inputs are its edges: picked, linked and unlinked like a union's, never more than three", () => {
  const table = { id: "py1", type: "python", mode: "table", inputs: ["in1"], code: PYTHON_TABLE_TEMPLATE, columns: [{ name: "n", type: "integer" }] };
  const steps = [...STEPS, { id: "in2", type: "input", dataset: "rates" }, { ...table, inputs: ["in1", "in2"] }];
  assert.deepEqual(inputsOf(table), ["in1"]);
  assert.deepEqual(readPatch(table, "inputs", "in2"), { inputs: ["in1", "in2"] });
  assert.deepEqual(readPatch({ ...table, inputs: ["a", "b", "c"] }, "inputs", "d"), {});
  assert.deepEqual(readPatch(table, "inputs", "in1"), {});   // already read
  assert.deepEqual(unlinkSteps(steps, "in2", "py1"), { id: "py1", patch: { inputs: ["in1"] } });
  const edges = layout(steps).edges.filter((e) => e.to === "py1").map((e) => e.from);
  assert.deepEqual(edges, ["in1", "in2"]);
});

test("picking a dataset as a table input adds an input step for it before the Python step (read under the run's access like any input)", () => {
  const spec = { steps: [...STEPS, { id: "py1", type: "python", mode: "table", inputs: ["in1"], code: PYTHON_TABLE_TEMPLATE, columns: [] }, { id: "out1", type: "output", from: "py1", name: "x" }] };
  const added = addTableInput(spec, "py1", { dataset: "rates" });
  assert.deepEqual(added.steps.map((s) => s.id), ["in1", "in2", "py1", "out1"]);
  assert.deepEqual(added.steps[1], { id: "in2", type: "input", dataset: "rates" });
  assert.deepEqual(added.steps[2].inputs, ["in1", "in2"]);
  assert.deepEqual(addTableInput(spec, "py1", { dataset: "orders" }).steps[1].inputs, ["in1"]);   // a dataset already read through an input step is that step
  assert.deepEqual(addTableInput(added, "py1", { step: "in1" }), added);
  const full = { steps: spec.steps.map((s) => (s.id === "py1" ? { ...s, inputs: ["a", "b", "c"] } : s)) };
  assert.equal(addTableInput(full, "py1", { dataset: "rates" }), full);   // a fourth is not added
});

test("what a table step still needs, and how it reads on the confirm screen", () => {
  setLocale("en");
  const table = { id: "py1", type: "python", mode: "table", inputs: [], code: PYTHON_TABLE_TEMPLATE, columns: [{ name: "", type: "text" }] };
  assert.deepEqual(stepIssues(table), ["Python step: pick at least one input table", "Python step: name every new column"]);
  assert.deepEqual(stepIssues({ ...table, inputs: ["a", "b", "c", "d"], columns: [{ name: "n", type: "integer" }] }), ["Python step: at most 3 input tables"]);
  assert.deepEqual(stepIssues({ ...table, inputs: ["in1"], columns: [{ name: "n", type: "integer" }] }), []);
  const steps = [...STEPS, { id: "in2", type: "input", dataset: "rates" }];
  const lines = stepSummary({ ...table, inputs: ["in1", "in2"], columns: [{ name: "n", type: "integer" }], code: "def process(tables):\n    return []\n" }, steps);
  assert.equal(lines[0], "Reads the tables orders, rates; Python writes the table n (whole number), any number of rows");
  assert.deepEqual(lines.slice(1), ["  def process(tables):", "      return []"]);
  setLocale("zh");
  assert.equal(stepSummary({ ...table, inputs: ["in1", "in2"], columns: [{ name: "n", type: "integer" }] }, steps)[0], "读整张表 orders、rates，Python 写出一张表 n (整数)，行数不限");
});

test("a table run shows rows in against rows out with the change, and the rows of each input", () => {
  setLocale("en");
  assert.equal(pythonCountsText({ rows_in: 3, rows_out: 5 }), "3 in → 5 out (+2)");
  assert.equal(pythonCountsText({ rows_in: 5, rows_out: 4 }), "5 in → 4 out (−1)");
  assert.equal(pythonCountsText({ rows_in: 3, rows_out: 3 }), "3 in → 3 out (no change)");
  assert.equal(pythonCountsText({ rows_in: 1200, rows_out: 0 }), "1,200 in → 0 out (−1,200)");
  assert.equal(pythonCountsText({ outcome: "error" }), "");
  const record = { mode: "table", outcome: "ok", rows_in: 3, rows_in_by_input: { orders: 2, rates: 1 }, rows_out: 5, wall_ms: 1200, step_sha256: "abcdef0123456789ffff", stderr_tail: "<i>x</i>" };
  assert.equal(pythonRunText(record), "Finished: 3 in → 5 out (+2) (orders 2, rates 1), 1.2 s; step abcdef012345");
  assert.doesNotMatch(pythonRunText(record), /<i>/);
  setLocale("zh");
  assert.equal(pythonCountsText({ rows_in: 3, rows_out: 5 }), "进 3 行 → 出 5 行（+2）");
  assert.equal(pythonCountsText({ rows_in: 3, rows_out: 3 }), "进 3 行 → 出 3 行（不变）");
});

test("the Python editor offers the mode switch, the input picker and the output columns, and still draws guest text as text", () => {
  const source = readFileSync(new URL("./PythonEditor.jsx", import.meta.url), "utf8");
  assert.match(source, /pythonModePatch/);
  assert.match(source, /addTableInput/);
  assert.match(source, /PYTHON_MAX_INPUTS/);
  assert.doesNotMatch(source, /dangerouslySetInnerHTML|innerHTML/);
});
