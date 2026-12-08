import assert from "node:assert/strict";
import test from "node:test";

import { draftOf, draftProblem, emptyDraft, moved, newPart, payloadOf, pressProblem, pressValues, skippedLines, spanOf, specOf } from "./pageModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("en");

const SAVED = {
  name: "Order desk", scope: "named", visible_to: [3], expires_at: "2027-01-01", version: 2,
  spec: { columns: 2, components: [
    { id: "valid", kind: "board", board: 4, component: "valid", span: 1 },
    { id: "one", kind: "object", title: "This order", type: "order", view: null, key: { order_id: "O0001" }, filters: [], span: 1 },
    { id: "busy", kind: "object", title: "In production", type: "order", view: "Valid orders", key: {}, filters: [{ field: "status_code", op: "eq", value: "1" }], span: 2 },
    { id: "done", kind: "action", title: "Mark delivered", action: "expedite", fixed: { status_code: "0" }, span: 1 }] },
};

test("a saved page reads back into the editor and out again as the same spec", () => {
  const draft = draftOf(SAVED);
  assert.equal(draft.name, "Order desk");
  assert.equal(draft.columns, 2);
  assert.deepEqual(draft.components.map((c) => [c.id, c.kind]), [["valid", "board"], ["one", "object"], ["busy", "object"], ["done", "action"]]);
  assert.equal(draft.components[1].by, "key");
  assert.equal(draft.components[2].by, "filter");
  assert.deepEqual(specOf(draft), {
    columns: 2, components: [
      { id: "valid", kind: "board", board: 4, component: "valid", span: 1 },
      { id: "one", kind: "object", title: "This order", type: "order", key: { order_id: "O0001" }, filters: [], span: 1 },
      { id: "busy", kind: "object", title: "In production", type: "order", view: "Valid orders", key: {}, filters: [{ field: "status_code", op: "eq", value: "1" }], span: 2 },
      { id: "done", kind: "action", title: "Mark delivered", action: "expedite", fixed: { status_code: "0" }, span: 1 }] });
  assert.deepEqual(payloadOf(draft), { name: "Order desk", spec: specOf(draft), scope: "named", visible_to: [3], expires_at: "2027-01-01" });
  assert.deepEqual(payloadOf({ ...draft, scope: "everyone", expires_at: "" }).visible_to, []);
  assert.equal(payloadOf({ ...draft, scope: "everyone", expires_at: "" }).expires_at, null);
});

test("an object view keeps only its key or only its filters, and empty values are dropped", () => {
  const draft = draftOf(SAVED);
  const asFilter = { ...draft.components[1], by: "filter", filters: [{ field: "amount", op: "gt", value: "10" }, { field: "", op: "eq", value: "" }] };
  assert.deepEqual(specOf({ ...draft, components: [asFilter] }).components[0].key, {});
  assert.deepEqual(specOf({ ...draft, components: [asFilter] }).components[0].filters, [{ field: "amount", op: "gt", value: "10" }]);
  const button = { ...draft.components[3], fixed: { status_code: " 0 ", order_id: "" }, title: " " };
  assert.deepEqual(specOf({ ...draft, components: [button] }).components[0], { id: "done", kind: "action", action: "expedite", fixed: { status_code: "0" }, span: 1 });
});

test("a new part gets the next free id, and what is missing is said before saving", () => {
  const draft = emptyDraft();
  assert.equal(draftProblem(draft), "Name the page");
  const named = { ...draft, name: "Desk" };
  assert.equal(draftProblem(named), "Add at least one part");
  const part = newPart("object", [{ id: "p1" }, { id: "p4" }, { id: "x" }]);
  assert.equal(part.id, "p5");
  assert.equal(part.kind, "object");
  assert.equal(draftProblem({ ...named, components: [part] }), "Part p5 needs a title and an object type");
  assert.equal(draftProblem({ ...named, components: [newPart("board", [])] }), "Part p1 needs a board and one of its components");
  assert.equal(draftProblem({ ...named, components: [newPart("action", [])] }), "Part p1 needs an action");
  assert.equal(draftProblem(draftOf(SAVED)), "");
});

test("parts move up and down, and a part is never wider than the page", () => {
  assert.deepEqual(moved(["a", "b", "c"], 1, -1), ["b", "a", "c"]);
  assert.deepEqual(moved(["a", "b", "c"], 2, 1), ["a", "b", "c"]);
  assert.deepEqual(moved(["a", "b", "c"], 0, -1), ["a", "b", "c"]);
  assert.equal(spanOf({ span: 3 }, 2), 2);
  assert.equal(spanOf({}, 3), 1);
});

test("a button sends only what it asks for, and says what is still missing", () => {
  const result = { kind: "edit", inputs: [{ column: "order_id", name: "Order" }, { column: "note", name: "Note" }], needs_reason: false };
  assert.deepEqual(pressValues(result, { order_id: " O1 ", note: "", status_code: "2" }), { order_id: "O1" });
  assert.equal(pressProblem(result, { order_id: "O1" }, ""), "Fill in Note");
  assert.equal(pressProblem(result, { order_id: "O1", note: "x" }, ""), "");
  assert.equal(pressProblem({ ...result, inputs: [], needs_reason: true }, {}, " "), "A delete needs a reason");
});

test("parts a hand-edited spec could not read are listed with their reason", () => {
  assert.deepEqual(skippedLines([{ position: 5, id: "x", reason: "kind" }, { position: null, id: null, reason: "cannot be read" }]), ["Part 5 (x): kind", "cannot be read"]);
  assert.deepEqual(skippedLines(undefined), []);
});
