import assert from "node:assert/strict";
import test from "node:test";

import {
  durationText, editPayload, emptyForm, formOf, formProblem, functionPayload, historyLines, inputLine, modelCallRows, publishAdvice, stateOf, stateText, stepRows, summaryRows,
  tableView, toolRows,
} from "./functionModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("en");

const INPUTS = [{ name: "orders", type: "order" }, { name: "codes", meanings: { type: "order", column: "status" } }];
const COLUMNS = [{ name: "order_no", type: "text" }, { name: "amount", type: "decimal" }];
const FN = {
  id: "order_totals", state: "checked", version: 4, may_publish: true, who_can_publish: ["Bob"], problems: [], unpublished_change: true,
  published: { version: 2, confirmed_by: "Bob", confirmed_at: "2026-12-01T10:00:00+00:00", name: "Order totals", description: "x", inputs: INPUTS, columns: COLUMNS },
  draft: { proposed_by: "Ann", name: "Order totals", description: "Each order's total", code: "def process(tables):\n    return []\n", inputs: INPUTS, columns: COLUMNS,
           model: { prompt: "Say $order_no in a line", column: "note" } },
};

test("a new function starts with one input, one column and no model block, and what is written is sent as the service takes it", () => {
  const form = emptyForm();
  assert.equal(form.inputs.length, 1);
  assert.equal(form.columns.length, 1);
  assert.equal(form.model, null);
  const written = {
    ...form, english_name: " order_totals ", name: " Order totals ", description: "", code: "def process(tables):\n    return []\n",
    inputs: [{ name: "orders", kind: "type", value: "order", column: "" }, { name: "codes", kind: "meanings", value: "order", column: "status" }],
    columns: [{ name: "order_no", type: "text" }],
  };
  assert.deepEqual(functionPayload(written), {
    english_name: "order_totals", name: "Order totals", description: "", code: "def process(tables):\n    return []\n",
    inputs: [{ name: "orders", type: "order" }, { name: "codes", meanings: { type: "order", column: "status" } }], columns: [{ name: "order_no", type: "text" }],
  });
  assert.deepEqual(functionPayload({ ...written, model: { prompt: " Say $order_no ", column: " note " } }).model, { prompt: "Say $order_no", column: "note" });
});

test("an edit goes against the version that was read, never changes the English name, and takes the model block off by saying null", () => {
  const form = formOf(FN);
  assert.equal(form.english_name, "order_totals");
  assert.deepEqual(form.inputs, [{ name: "orders", kind: "type", value: "order", column: "" }, { name: "codes", kind: "meanings", value: "order", column: "status" }]);
  assert.deepEqual(form.model, { prompt: "Say $order_no in a line", column: "note" });
  const body = editPayload(FN, form);
  assert.equal(body.id, "order_totals");
  assert.equal(body.version, 4);
  assert.ok(!("english_name" in body));
  assert.deepEqual(body.inputs, INPUTS);
  assert.deepEqual(editPayload(FN, { ...form, model: null }).model, null);
});

test("a form says what is missing before the service has to", () => {
  const ok = { ...emptyForm(), english_name: "f", name: "F", inputs: [{ name: "a", kind: "type", value: "order", column: "" }], columns: [{ name: "c", type: "text" }] };
  assert.equal(formProblem(ok, { inputs: 3 }), "");
  assert.match(formProblem({ ...ok, english_name: "1x" }, { inputs: 3 }), /English name/);
  assert.match(formProblem({ ...ok, inputs: [{ name: "a", kind: "type", value: "", column: "" }] }, { inputs: 3 }), /input/i);
  assert.match(formProblem({ ...ok, inputs: [{ name: "a", kind: "meanings", value: "order", column: "" }] }, { inputs: 3 }), /input/i);
  assert.match(formProblem({ ...ok, columns: [{ name: "", type: "text" }] }, { inputs: 3 }), /column/i);
  assert.match(formProblem({ ...ok, model: { prompt: "", column: "note" } }, { inputs: 3 }), /model/i);
  assert.match(formProblem({ ...ok, model: { prompt: "Say $c", column: "c" } }, { inputs: 3 }), /model/i);   // the model's column is a new one
  assert.equal(formProblem({ ...ok, model: { prompt: "Say $c", column: "note" } }, { inputs: 3 }), "");
});

test("a function is waiting, published or edited since, and the publish button says why it cannot be pressed", () => {
  assert.equal(stateOf({ published: null }), "waiting");
  assert.equal(stateOf({ published: { version: 1 }, unpublished_change: false }), "published");
  assert.equal(stateOf(FN), "edited");
  assert.equal(stateText(FN), "Version 2 published, edited since");
  assert.equal(stateText({ published: null }), "Waiting to be published");
  assert.deepEqual(publishAdvice(FN), { can: true, text: "" });
  assert.deepEqual(publishAdvice({ ...FN, may_publish: false, who_can_publish: ["Bob", "Cy"] }), { can: false, text: "Another person publishes it: Bob, Cy" });
  assert.deepEqual(publishAdvice({ ...FN, may_publish: false, who_can_publish: [] }), { can: false, text: "No one else may publish it yet" });
  assert.equal(publishAdvice({ ...FN, may_publish: false, problems: ["The input codes is not confirmed"] }).text, "The input codes is not confirmed");
  assert.equal(publishAdvice({ ...FN, may_publish: false, held: "You changed it, so another person publishes it." }).text, "You changed it, so another person publishes it.");
  assert.deepEqual(publishAdvice({ ...FN, unpublished_change: false, published: { version: 2 } }), { can: false, text: "Nothing to publish: the published version is the draft" });
});

test("the history lists each publish newest first, with who wrote it, who published it and which fields changed", () => {
  const lines = historyLines([
    { version: 1, confirmed_by: "Bob", proposed_by: "Ann", at: "2026-12-01T10:00:00+00:00", first: true, changed: [] },
    { version: 2, confirmed_by: "Bob", proposed_by: "Ann", at: "2026-12-03T10:00:00+00:00", first: false, changed: ["code", "model"], self_confirmed: true },
  ]);
  assert.deepEqual(lines.map((l) => l.title), ["Version 2", "Version 1"]);
  assert.equal(lines[0].who, "Written by Ann, published by Bob (their own change)");
  assert.equal(lines[0].changed, "Changed: code, model block");
  assert.equal(lines[1].changed, "First version");
  assert.deepEqual(historyLines(undefined), []);
});

test("an input is told as what it reads", () => {
  assert.equal(inputLine({ name: "orders", type: "order" }), "orders: object type order");
  assert.equal(inputLine({ name: "v", view: "late" }), "v: view late");
  assert.equal(inputLine({ name: "r", rule_items: "document:abc" }), "r: rule items of document:abc");
  assert.equal(inputLine(INPUTS[1]), "codes: meanings of order.status");
});

const RECORD = {
  ms: 2400, model_calls: 2, status: "ok", rows_out: 3, model_written: true,
  trace: {
    tool_calls: [{ tool: "read_type", input: "orders", kind: "type", rows: 160, ms: 12 }],
    model_calls: [{ step: "model", model: "recorded-model", ms: 800, outcome: "ok", tokens_in: 120, tokens_out: 18 }, { step: "model", model: "recorded-model", ms: 700, outcome: "request", tokens_in: null, tokens_out: null }],
    tokens: { in: 120, out: 18 },
    steps: [
      { id: "code", kind: "code", ms: 90, inputs: [{ name: "orders", rows: 160, sample: { columns: [{ name: "order_no" }], rows: [["A1"]] } }], output: { rows: 3, sample: { columns: [{ name: "order_no" }], rows: [["A1"], ["A2"]] } } },
      { id: "model", kind: "model", ms: 1500, calls: 2, prompt: "Say $order_no", column: "note", inputs: [{ name: "code", rows: 3, sample: { columns: [{ name: "order_no" }], rows: [["A1"]] } }],
        output: { rows: 3, sample: { columns: [{ name: "order_no" }, { name: "note", model_written: true }], rows: [["A1", "Fine."]] } } },
    ],
  },
};

test("a test run's time is said in ms below a second and in seconds above, and its summary leads with time, model calls, tokens and tool calls", () => {
  assert.equal(durationText(12), "12 ms");
  assert.equal(durationText(2400), "2.4 s");
  assert.deepEqual(summaryRows(RECORD).map((r) => [r.label, r.value]), [["Time", "2.4 s"], ["Model calls", "2"], ["Tokens in / out", "120 / 18"], ["Tool calls", "1"], ["Rows out", "3"]]);
  assert.deepEqual(summaryRows({ ms: 5, model_calls: 0, status: "failed", rows_out: null, trace: null }).map((r) => r.value), ["5 ms", "0", "0 / 0", "0", "-"]);
});

test("each model call, tool call and step is a row, and a failed call says so", () => {
  assert.deepEqual(modelCallRows(RECORD.trace), [
    { n: 1, model: "recorded-model", outcome: "Answered", ok: true, ms: "800 ms", tokens: "120 in, 18 out" },
    { n: 2, model: "recorded-model", outcome: "The model could not be reached", ok: false, ms: "700 ms", tokens: "-" },
  ]);
  assert.deepEqual(toolRows(RECORD.trace), [{ tool: "Read object type", input: "orders", rows: 160, ms: "12 ms" }]);
  assert.deepEqual(stepRows(RECORD.trace).map((s) => [s.id, s.label, s.ms]), [["code", "Code", "90 ms"], ["model", "Model block", "1.5 s"]]);
  assert.equal(stepRows(RECORD.trace)[1].detail, "2 calls");
  assert.deepEqual(modelCallRows(null), []);
  assert.deepEqual(stepRows(undefined), []);
});

test("a table keeps its model-written column marked in its head, so a sampled answer is never shown as the team's own", () => {
  const view = tableView(RECORD.trace.steps[1].output.sample);
  assert.deepEqual(view.head, ["order_no", "note (written by the model)"]);
  assert.deepEqual(view.rows, [["A1", "Fine."]]);
  assert.deepEqual(tableView(null), { head: [], rows: [] });
  assert.deepEqual(tableView({ columns: [{ name: "a" }], rows: [[null]] }).rows, [["-"]]);
});
