import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { setLocale } from "./i18n/index.js";
import {
  KIND_LABEL, PYTHON_TEMPLATE, PYTHON_TYPES, countsText, newStep, pythonAvailability, pythonLimitLines, pythonRunText, stepIssues, stepSummary, stepTitle,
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
