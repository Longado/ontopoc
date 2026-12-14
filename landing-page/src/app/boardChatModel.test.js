import assert from "node:assert/strict";
import test from "node:test";

import { acceptPayload, canMakeBoard, carry, editTilePayload, leftToDecide, markedTiles, proposalRows, proposePayload, queryMarked, refusedLines, saveBoardPayload, sourceRows, startPayload, stateAfter, tileReads } from "./boardChatModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("en");

const STATE = {
  title: "Orders by status", title_model_written: false, marked: ["c2"],
  spec: { components: [{ id: "c1", title: "Orders by status" }, { id: "c2", title: "Order amount, all statuses" }], filters: [], params: [] },
  tiles: [{ id: "c1", title: "Orders by status", model_written: false }, { id: "c2", title: "Order amount, all statuses", model_written: true }],
};

test("make this a board is offered on a saved answer that has a query, to someone who may build", () => {
  const answer = { id: 4, status: "answered", query_text: "SELECT count(o) FROM (o:order)" };
  assert.equal(canMakeBoard(answer, true), true);
  assert.equal(canMakeBoard(answer, false), false);   // a viewer cannot save a board
  assert.equal(canMakeBoard({ ...answer, id: null }, true), false);   // an answer that was not kept has no number to start from
  assert.equal(canMakeBoard({ ...answer, query_text: "" }, true), false);
  assert.equal(canMakeBoard({ ...answer, status: "refused" }, true), false);
  assert.equal(canMakeBoard({ ...answer, withheld: { types: ["order"] } }, true), false);
  assert.deepEqual(startPayload(answer), { question_id: 4 });
});

test("each turn carries the board as it stands and asks for one thing", () => {
  assert.deepEqual(carry(STATE), { spec: STATE.spec, title: "Orders by status", marked: ["c2"] });
  assert.deepEqual(proposePayload(STATE, "  add the order count "), { spec: STATE.spec, title: "Orders by status", marked: ["c2"], message: "add the order count" });
  const change = { op: "remove_tile", tile: "c2", from_model: true };
  assert.deepEqual(acceptPayload(STATE, { n: 1, change }), { spec: STATE.spec, title: "Orders by status", marked: ["c2"], change });
});

test("a person's own edit of a caption is a change without the model's mark", () => {
  assert.deepEqual(editTilePayload(STATE, "c2", "  Total amount "), { spec: STATE.spec, title: "Orders by status", marked: ["c2"], change: { op: "rename_tile", tile: "c2", caption: "Total amount" } });
});

test("a proposal is listed as the sentence code wrote, with the model's caption marked and the query code reads it as", () => {
  const rows = proposalRows({ proposals: [
    { n: 1, op: "add_tile", summary: "Add a tile: Order amount", caption: "Order amount", query_text: "SELECT sum(o.amount)\nFROM (o:order)", sources: { types: ["order"], properties: ["amount"] }, change: { op: "add_tile" } },
    { n: 2, op: "rename_board", summary: "Rename the board to \"Orders\"", title: "Orders", change: { op: "rename_board" } },
  ] });
  assert.deepEqual(rows.map((r) => [r.key, r.text, r.byAi, r.query, r.reads]), [
    ["p1", "Add a tile: Order amount", true, "SELECT sum(o.amount)\nFROM (o:order)", "order: amount"],
    ["p2", "Rename the board to \"Orders\"", true, "", ""],
  ]);
});

test("a change left out says only code's sentence, and the others stand until decided", () => {
  const body = { proposals: [{ n: 1, change: {} }, { n: 3, change: {} }], refused: [{ n: 2, reason: "This change reads something you cannot see" }] };
  assert.deepEqual(refusedLines(body), ["This change reads something you cannot see"]);
  assert.deepEqual(leftToDecide(body.proposals, [1]).map((p) => p.n), [3]);
  assert.deepEqual(leftToDecide(body.proposals, []).map((p) => p.n), [1, 3]);
});

test("the model's captions are listed as written by AI until a person edits them, and the board's name too", () => {
  assert.deepEqual(markedTiles(STATE), ["Order amount, all statuses"]);
  assert.deepEqual(markedTiles({ ...STATE, title_model_written: true }), ["Orders by status", "Order amount, all statuses"]);
  assert.deepEqual(markedTiles({ ...STATE, title_model_written: true, marked: [] , tiles: []}), ["Orders by status"]);
});

test("the state after a change is what the service returned, and a refusal leaves the board as it was", () => {
  const next = { ...STATE, title: "Overview" };
  assert.equal(stateAfter(STATE, next), next);
  assert.equal(stateAfter(STATE, null), STATE);
});

test("saving is an ordinary private board named and made of what the chat holds", () => {
  assert.deepEqual(saveBoardPayload(STATE), { name: "Orders by status", spec: STATE.spec, scope: "private", visible_to: [], expires_at: null, refresh_seconds: 0 });
});

test("the sources of a saved board are listed per tile with the types and properties it reads", () => {
  assert.deepEqual(sourceRows({ sources: [{ id: "c1", title: "Orders by status", query_text: "SELECT 1", types: ["order", "customer"], properties: ["status", "name"] }] }),
    [{ key: "c1", title: "Orders by status", query: "SELECT 1", types: "order, customer", properties: "status, name" }]);
  assert.deepEqual(sourceRows({ sources: [] }), []);
  assert.deepEqual(sourceRows(null), []);
});

test("a proposal whose query holds a value the model wrote shows the AI mark on its query", () => {
  const rows = proposalRows({ proposals: [
    { n: 1, op: "filter", summary: "Filter it", query_text: "SELECT 1 WHERE x = 'v'", query_model_written: true, sources: { types: ["order"], properties: ["id"] }, change: {} },
    { n: 2, op: "set_kind", summary: "Draw it as a pie", query_text: "SELECT 2", query_model_written: false, change: {} },
  ] });
  assert.deepEqual(rows.map((r) => [r.queryByAi, r.byAi]), [[true, false], [false, false]]);
});

test("a tile's reads are listed only when it has sources", () => {
  assert.equal(tileReads({ unreadable: false, sources: { types: ["order"], properties: ["amount", "status"] } }), "order: amount, status");
  assert.equal(tileReads({ unreadable: true, sources: { types: [], properties: [] } }), "");
  assert.equal(tileReads({ unreadable: false }), "");   // a text tile or one without sources
  assert.equal(tileReads({}), "");
});

test("a draft tile shows the mark on its query when the board holds values the model may have written", () => {
  assert.equal(queryMarked({ query_model_written: true }), true);
  assert.equal(queryMarked({ query_model_written: false }), false);
  assert.equal(queryMarked(null), false);
});
