import assert from "node:assert/strict";
import test from "node:test";
import { setLocale } from "./i18n/index.js";
import { emptyWatchForm, lastValueText, measureChoices, viewChoices, watchForm, watchPayload, watchProblem, watchRunText, watchStateText, watchWhatText } from "./watchModel.js";

setLocale("en");

const watch = {
  id: 7, name: "Open orders above 50", owner: "ann", mine: true, type: "order", type_name: "Order", view: "open_orders", measure: null, measure_name: null, fn: "count",
  when: { op: "gt", value: 50 }, when_text: "goes above 50", channel: "both", recipients: [{ id: 2, name: "Ben" }], subscribed: false,
  state: "confirmed", waiting_text: null, last: { at: "2026-12-01T08:00:00Z", outcome: "nothing", value: 1234.5 }, version: 3,
};

test("a new watch is a count above a number, in the app, with nobody named; it cannot be saved until named, typed and given a number", () => {
  const f = emptyWatchForm();
  assert.equal(watchProblem(f), "Give the watch a name");
  assert.equal(watchProblem({ ...f, name: "x" }), "Choose an object type");
  assert.equal(watchProblem({ ...f, name: "x", type: "order" }), "Enter a number");
  assert.equal(watchProblem({ ...f, name: "x", type: "order", value: "50" }), "");
  assert.equal(watchProblem({ ...f, name: "x", type: "order", value: "50", fn: "sum" }), "Choose the number field to work out");
  assert.equal(watchProblem({ ...f, name: "x", type: "order", value: "-1", when: "changed" }), "A change is a number of zero or more");
});

test("what a watch sends: a count carries no measure, a threshold its value, a change its size; an edit its id and version", () => {
  const f = { ...emptyWatchForm(), name: " Big total ", type: "order", fn: "sum", measure: "amount", when: "le", value: "10.5", recipients: [2] };
  assert.deepEqual(watchPayload(f), { name: "Big total", type: "order", view: null, measure: "amount", fn: "sum", when: { op: "le", value: 10.5 }, channel: "in_app", recipients: [2] });
  assert.deepEqual(watchPayload({ ...f, fn: "count", when: "changed", value: "5" }).when, { op: "changed", by: 5 });
  assert.equal(watchPayload({ ...f, fn: "count" }).measure, null);
  const edit = watchPayload(watchForm(watch));
  assert.deepEqual(edit, { id: 7, version: 3, name: "Open orders above 50", type: "order", view: "open_orders", measure: null, fn: "count", when: { op: "gt", value: 50 }, channel: "both", recipients: [2] });
  assert.equal(watchForm({ ...watch, when: { op: "changed", by: 4 } }).value, "4");
});

test("the form offers the number fields and the confirmed views of the type", () => {
  const meta = { fields: [{ key: "amount", name: "Amount", numeric: true }, { key: "status", name: "Status", numeric: false }],
    views: [{ id: "open_orders", name: "Open orders", state: "confirmed" }, { id: "draft_view", name: "Draft view", state: "proposed" }] };
  assert.deepEqual(measureChoices(meta), [{ key: "amount", name: "Amount" }]);
  assert.deepEqual(viewChoices(meta), [{ id: "open_orders", name: "Open orders" }]);
  assert.deepEqual(measureChoices(null), []);
});

test("a watch in words: what it looks at, whether it is watching, its last value, and a run", () => {
  assert.equal(watchWhatText(watch), "Number of Order (view: open_orders)");
  assert.equal(watchWhatText({ ...watch, fn: "sum", measure: "amount", measure_name: "Amount", view: null }), "Sum of Amount · Order");
  assert.equal(watchStateText(watch), "Watching");
  assert.equal(watchStateText({ ...watch, state: "waiting", waiting_text: "Waits until the view is confirmed again" }), "Waits until the view is confirmed again");
  assert.equal(lastValueText(watch), "1,234.5");
  assert.equal(lastValueText({ ...watch, last: null }), "Not checked yet");
  assert.equal(lastValueText({ ...watch, last: { at: "x", outcome: "waiting", value: null } }), "No value");
  assert.equal(watchRunText({ outcome: "sent", counts: { in_app_sent: 2, skipped_no_access: 1 } }), "Notified: 2 notified in the app, 1 skipped: no access");
  assert.equal(watchRunText({ outcome: "nothing", counts: {} }), "Did not cross the line");
  assert.equal(watchRunText({ id: 3, at: "x", trigger: "manual" }), "Checked");   // a builder a row rule limits is not told what came of it
});
