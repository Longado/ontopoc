import assert from "node:assert/strict";
import test from "node:test";

import { MAX_BATCH, MAX_PICKED, batchActions, batchPayload, batchProblem, countText, emptySelection, pageState, selectAll, selectionQuery, setCount, toggleOne, togglePage } from "./actionSetModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("en");

const query = { type: "order", view: null, filters: [{ field: "region", op: "eq", value: "north" }], rows: null, pivot: null };

test("rows are picked one by one and by the page, up to the 100 the service takes", () => {
  let sel = emptySelection();
  sel = toggleOne(sel, 3, true);
  sel = toggleOne(sel, 5, true);
  assert.deepEqual([...sel.picked].sort(), [3, 5]);
  assert.deepEqual([...toggleOne(sel, 3, false).picked], [5]);
  assert.equal(pageState(sel, [3, 4, 5]), "some");
  assert.equal(pageState(sel, [3, 5]), "all");
  assert.equal(pageState(emptySelection(), [3]), "none");
  assert.equal(pageState(emptySelection(), []), "none");
  assert.deepEqual([...togglePage(sel, [3, 4, 5], true).picked].sort(), [3, 4, 5]);
  assert.deepEqual([...togglePage(togglePage(sel, [3, 4, 5], true), [3, 4, 5], false).picked], []);
  const many = togglePage(emptySelection(), Array.from({ length: 150 }, (_, i) => i + 1), true);
  assert.equal(many.picked.size, MAX_PICKED);
  assert.equal(MAX_PICKED, 100);
});

test("all matching is one switch that the rows picked then replace, and the count follows", () => {
  const all = selectAll(emptySelection(), true);
  assert.equal(all.all, true);
  assert.equal(setCount(all, 640), 640);
  assert.equal(setCount(toggleOne(emptySelection(), 4, true), 640), 1);
  assert.equal(toggleOne(all, 4, true).all, false);   // picking a row narrows the set to the picked rows
  assert.equal(setCount(emptySelection(), 640), 0);
});

test("the set sent is the explorer's query: its own filters for all matching, the picked row numbers otherwise", () => {
  const sel = toggleOne(toggleOne(emptySelection(), 9, true), 2, true);
  assert.deepEqual(selectionQuery(query, sel), { ...query, rows: [2, 9] });
  assert.deepEqual(selectionQuery(query, selectAll(emptySelection(), true)), query);
});

test("the count line says how many, and for a limited reader says only 'your' rows, never the whole", () => {
  assert.equal(countText(0, 0, false), "No objects selected");
  assert.equal(countText(1, 640, false), "1 object selected");
  assert.equal(countText(640, 640, false), "640 objects selected (all that match)");
  assert.equal(countText(12, 12, true), "12 of your objects selected (all that match)");
  assert.equal(countText(3, 12, true), "3 of your objects selected");
  assert.equal(countText(1001, 1001, false), "1001 objects selected (all that match)");
});

test("only a confirmed edit or delete the person may submit runs over a set", () => {
  const actions = [
    { id: "a", kind: "edit", state: "confirmed", can_submit: true },
    { id: "b", kind: "delete", state: "confirmed" },
    { id: "c", kind: "create", state: "confirmed" },
    { id: "d", kind: "chain", state: "confirmed" },
    { id: "e", kind: "edit", state: "checked" },
    { id: "f", kind: "edit", state: "confirmed", can_submit: false },
  ];
  assert.deepEqual(batchActions(actions).map((a) => a.id), ["a", "b"]);
});

test("a set over 1000 objects or none, or an action not picked, is stopped before it is sent", () => {
  const action = { id: "a", kind: "edit", parameters: [{ column: "status" }] };
  const sel = toggleOne(emptySelection(), 1, true);
  assert.equal(MAX_BATCH, 1000);
  assert.equal(batchProblem(null, sel, 5, { status: "1" }, ""), "Choose an action");
  assert.equal(batchProblem(action, emptySelection(), 5, { status: "1" }, ""), "Select at least one object");
  assert.equal(batchProblem(action, selectAll(emptySelection(), true), 1001, { status: "1" }, ""), "A batch takes at most 1000 objects: narrow the filters");
  assert.equal(batchProblem(action, sel, 5, { status: " " }, ""), "Fill in every value");
  assert.equal(batchProblem({ ...action, kind: "delete", parameters: [] }, sel, 5, {}, ""), "A delete needs a reason");
  assert.equal(batchProblem(action, sel, 5, { status: "1" }, ""), "");
});

test("the batch is sent with the set, the same values for every object, the reason and a mode", () => {
  const action = { id: "Set status", kind: "edit", parameters: [{ column: "status" }] };
  const sel = toggleOne(emptySelection(), 7, true);
  assert.deepEqual(batchPayload(action, query, sel, { status: " 2 " }, " why "), { action: "Set status", object_set: { ...query, rows: [7] }, params: { status: "2" }, reason: "why", mode: "all" });
  const del = { id: "Remove", kind: "delete", parameters: [] };
  assert.deepEqual(batchPayload(del, query, selectAll(emptySelection(), true), {}, "duplicate", "each"), { action: "Remove", object_set: query, params: {}, reason: "duplicate", mode: "each" });
});

test("with all matching on, unchecking a row on a one-page set keeps the others; otherwise the boxes stay as they are", async () => {
  const { uncheckFromAll } = await import("./actionSetModel.js");
  const all = selectAll(emptySelection(), true);
  const next = uncheckFromAll(all, 2, [1, 2, 3], 3);
  assert.equal(next.all, false);
  assert.deepEqual([...next.picked].sort(), [1, 3]);
  assert.equal(uncheckFromAll(all, 2, [1, 2, 3], 640), all);   // more than the page holds: the others cannot be named, so nothing changes
  assert.equal(uncheckFromAll(all, 2, Array.from({ length: 150 }, (_, i) => i + 1), 150), all);   // more than a picked set takes
});
