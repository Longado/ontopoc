// The canvas is another editor over the same saved JSON: what it changes must be exactly what the list editor (the step forms) changes.
// Invented data only: a shop's orders, tickets and customers.
import assert from "node:assert/strict";
import test from "node:test";

import { updateStep } from "./pipelineModel.js";

const canvas = () => import("./canvasModel.js");
const model = () => import("./pipelineModel.js");

const SPEC = {
  steps: [
    { id: "a", type: "input", dataset: "Orders" },
    { id: "b", type: "input", dataset: "Tickets" },
    { id: "t", type: "transform", from: "a", operators: [] },
    { id: "j", type: "join", left: "t", right: null, how: "left", on: [{ left: "", right: "" }], null_keys: "no_match" },
    { id: "o", type: "output", from: "j", name: "Order tickets", key: { columns: ["order_id"] } },
  ],
};
// the dry run's columns, which the join form reads to suggest a key
const NODES = {
  a: { id: "a", type: "input", column_types: [{ name: "order_id", type: "text" }, { name: "amount", type: "decimal" }] },
  b: { id: "b", type: "input", column_types: [{ name: "ticket_id", type: "text" }, { name: "order_id", type: "text" }] },
  t: { id: "t", type: "transform", column_types: [{ name: "order_id", type: "text" }, { name: "amount", type: "decimal" }] },
};
const json = (spec) => JSON.stringify(spec);

function memoryStorage() {
  const kept = new Map();
  return { getItem: (k) => (kept.has(k) ? kept.get(k) : null), setItem: (k, v) => kept.set(k, String(v)), removeItem: (k) => kept.delete(k) };
}

test("a drag edit saves the same JSON as the list editor: positions live beside the definition, never in it", async () => {
  const { canvasLink, placeNode, readPlaces, keepPlaces } = await canvas();
  const { readPatch } = await model();
  // on the canvas: drag the transform somewhere, then drag a link from Tickets into its in-port
  const places = placeNode(placeNode({}, "t", 403, 77), "b", -21, 190);
  const drawn = canvasLink(SPEC, "b", "t", "left", NODES);
  // in the list editor: the transform's "reads" picker set to Tickets
  const listed = updateStep(SPEC, "t", readPatch(SPEC.steps[2], "from", "b", NODES));
  assert.equal(json(drawn.spec), json(listed));
  assert.deepEqual(places, { t: { x: 400, y: 80 }, b: { x: -24, y: 192 } });   // on the 8px grid
  assert.deepEqual(Object.keys(drawn.spec), ["steps"]);   // no layout field: moving a card is not a definition change
  // a drag alone changes nothing that is saved
  assert.equal(json(SPEC), json({ steps: SPEC.steps }));
  // the places are kept per pipeline in this browser and come back when the canvas opens again; a removed step's place is dropped
  const storage = memoryStorage();
  keepPlaces(storage, "Order tickets", places);
  assert.deepEqual(readPlaces(storage, "Order tickets"), places);
  assert.deepEqual(readPlaces(storage, "Another pipeline"), {});
  assert.deepEqual(readPlaces(storage, "Order tickets", [{ id: "t" }]), { t: { x: 400, y: 80 } });
  // the output's form clears its kept columns and key when its source changes; the canvas does the same
  const relinked = canvasLink(SPEC, "t", "o", "left", NODES);
  assert.equal(json(relinked.spec), json(updateStep(SPEC, "o", readPatch(SPEC.steps[4], "from", "t", NODES))));
  assert.equal(relinked.spec.steps[4].key, undefined);
  // reordering on the canvas and in the steps list is one change to the same list
  const { moveStep } = await canvas();
  assert.deepEqual(moveStep(SPEC, "b", -1).spec.steps.map((s) => s.id), ["b", "a", "t", "j", "o"]);
});

test("connecting a join's second input sets the same fields the join form sets (the side, a suggested key, the right columns reset)", async () => {
  const { canvasLink } = await canvas();
  const { readPatch } = await model();
  const join = SPEC.steps[3];
  const drawn = canvasLink(SPEC, "b", "j", "right", NODES);
  const listed = updateStep(SPEC, "j", readPatch(join, "right", "b", NODES));
  assert.equal(json(drawn.spec), json(listed));
  assert.equal(drawn.spec.steps[3].right, "b");
  assert.deepEqual(drawn.spec.steps[3].on, [{ left: "order_id", right: "order_id" }]);   // what the form puts in: the same-named key on both sides
  // dropped on the upper half: the left side, as the form's left picker sets it
  assert.equal(json(canvasLink(SPEC, "b", "j", "left", NODES).spec), json(updateStep(SPEC, "j", readPatch(join, "left", "b", NODES))));
  // the form does not offer the left step as the right one; the canvas refuses it the same way
  assert.equal(canvasLink(SPEC, "t", "j", "right", NODES).error, "same");
});

test("a link that would make a loop is refused, and so is any order in which a step reads a later step (as check_pipeline refuses it)", async () => {
  const { canvasLink, moveStep, laterReads } = await canvas();
  assert.equal(canvasLink(SPEC, "j", "t", "left", NODES).error, "loop");
  assert.equal(canvasLink(SPEC, "o", "t", "left", NODES).error, "output");
  // a link from a step written later is kept in reading order, so the saved JSON never reads ahead
  const ahead = { steps: [...SPEC.steps.slice(0, 4), { id: "c", type: "input", dataset: "Customers" }, SPEC.steps[4]] };
  const linked = canvasLink(ahead, "c", "t", "left", NODES);
  assert.deepEqual(laterReads(linked.spec.steps), []);
  assert.deepEqual(linked.spec.steps.map((s) => s.id), ["a", "b", "c", "t", "j", "o"]);
  // moving a step above a step it reads is refused, the spec unchanged
  const moved = moveStep(SPEC, "t", -2);
  assert.equal(moved.error, "order");
  assert.equal(moved.spec, SPEC);
  assert.deepEqual(laterReads([{ id: "t", type: "transform", from: "a" }, { id: "a", type: "input", dataset: "Orders" }]), [{ id: "t", reads: "a" }]);
});

const DETAIL = {
  name: "Order tickets", definition_version: 4, state: "needs_look", cause: "data", via: "self", reason: "Orders changed from version 2 to version 3",
  inputs_now: { Orders: 3, Tickets: 1 },
  outputs: [{ dataset: "Order tickets", version: 2, run: 7, stale: true, cause: "data", word: "Data changed", reason: "Orders changed from version 2 to version 3, and this data was still worked out from the old data" }],
};
const LINKED = updateStep(SPEC, "j", { right: "b", on: [{ left: "order_id", right: "order_id" }] });

test("a stale node shows its cause: one of the four (data changed, definition changed, upstream, far upstream)", async () => {
  const { staleCauses } = await canvas();
  const run = { id: 7, definition_version: 4, input_versions: { Orders: 2, Tickets: 1 } };
  const stale = staleCauses({ steps: LINKED.steps, detail: DETAIL, datasets: [], run });
  assert.deepEqual(Object.fromEntries(Object.entries(stale).map(([id, s]) => [id, s.cause])), { a: "data", t: "parent", j: "ancestor", o: "data" });
  assert.equal(stale.a.word, "Data changed");
  assert.match(stale.a.reason, /Orders.*2.*3/);
  assert.equal(stale.t.word, "Upstream");
  assert.equal(stale.j.word, "Far upstream");
  assert.equal(stale.o.reason, DETAIL.outputs[0].reason);   // an output's own cause is the service's
  assert.equal(stale.b, undefined);
  // the definition changed since the run: the steps added or changed are the root
  const edited = staleCauses({ steps: LINKED.steps, detail: { ...DETAIL, definition_version: 5, inputs_now: { Orders: 2, Tickets: 1 }, outputs: [{ ...DETAIL.outputs[0], cause: "definition", word: "Definition changed", reason: "The definition changed" }] }, datasets: [], run, changed: ["t"] });
  assert.deepEqual(Object.fromEntries(Object.entries(edited).map(([id, s]) => [id, s.word])), { t: "Definition changed", j: "Upstream", o: "Definition changed" });
  // waiting_on names the pipeline that writes an input, but only as "unconfirmed": the service does not say it needs another look, so no card is marked
  const upDetail = { ...DETAIL, cause: "definition", via: "parent", inputs_now: { Orders: 2, Tickets: 1 }, outputs: [], waiting_on: [{ id: "pipeline:Ticket intake", name: "Ticket intake", state: "unconfirmed" }] };
  const upstream = staleCauses({ steps: LINKED.steps, detail: upDetail, datasets: [{ name: "Tickets", origin: "pipeline:Ticket intake@run3" }, { name: "Orders", origin: "upload" }], run });
  assert.deepEqual(upstream, {});
  const { upstreamNote } = await canvas();
  assert.match(upstreamNote(upDetail, upstream), /^May be out of date \(upstream\)/);
  // a pipeline-written input whose producer the service does not name is left alone
  const unnamed = staleCauses({ steps: LINKED.steps, detail: { ...upDetail, waiting_on: [] }, datasets: [{ name: "Tickets", origin: "pipeline:Ticket intake@run3" }], run });
  assert.deepEqual(unnamed, {});
  // nothing ran yet: nothing to be stale against
  assert.deepEqual(staleCauses({ steps: LINKED.steps, detail: { ...DETAIL, state: "proposed", via: null, outputs: [] }, datasets: [], run: null }), {});
});

const RUN = {
  id: 7, definition_version: 4, status: "success",
  nodes: [
    { id: "a", type: "input", rows_in: [160], rows_out: 160 },
    { id: "b", type: "input", rows_in: [45], rows_out: 45 },
    { id: "t", type: "transform", rows_in: [160], rows_out: 152, operators: [{ op: "filter", rows_in: 160, rows_out: 152 }], failures: {} },
    { id: "j", type: "join", rows_in: [152, 45], rows_out: 161, join: { how: "left", left_rows: 152, matched_left: 40, left_unmatched: 112, extra_rows: 9 } },
    { id: "s", type: "split", rows_in: [161], rows_out: 161, split: { branches: [{ id: "s_open", rows: 120 }, { id: "s_rest", rows: 38 }], unassigned: 3 } },
    { id: "o", type: "output", rows_in: [120], rows_out: 120 },
  ],
};

test("the counts on a node are the run record's: rows in and out, and the step's own counts (a split's branches, a join's fan-out)", async () => {
  const { nodeCounts, countsFrom } = await canvas();
  for (const node of RUN.nodes) {
    const c = nodeCounts(node);
    assert.deepEqual([c.into, c.out], [node.rows_in, node.rows_out], node.id);
  }
  assert.deepEqual(nodeCounts(RUN.nodes[3]).own.map((o) => [o.level, o.text]), [["warn", "Fan-out +9 rows"]]);
  assert.deepEqual(nodeCounts(RUN.nodes[4]).own.map((o) => [o.level, o.text]), [["info", "s_open 120"], ["info", "s_rest 38"], ["warn", "3 in no branch"]]);
  assert.deepEqual(nodeCounts(RUN.nodes[2]).own.map((o) => [o.level, o.text]), [["info", "−8 rows"]]);
  assert.deepEqual(nodeCounts(RUN.nodes[0]).own, []);
  // the cards read the run when it ran this definition and nothing is unsaved, otherwise the dry run of the draft
  const dry = { j: { id: "j", type: "join", rows_in: [150, 45], rows_out: 150 } };
  assert.deepEqual(countsFrom({ run: RUN, dry, version: 4, dirty: false }), { from: "run", run: 7, nodes: Object.fromEntries(RUN.nodes.map((n) => [n.id, n])) });
  assert.deepEqual(countsFrom({ run: RUN, dry, version: 5, dirty: false }), { from: "dry", run: null, nodes: dry });
  assert.deepEqual(countsFrom({ run: RUN, dry, version: 4, dirty: true }), { from: "dry", run: null, nodes: dry });
  assert.deepEqual(countsFrom({ run: { ...RUN, status: "failed" }, dry, version: 4, dirty: false }).from, "dry");
});

const VIEWS = {
  steps: [
    { id: "v1", type: "input", view: "Open orders" },
    { id: "v2", type: "input", view: "Closed orders" },
    { id: "u", type: "union", inputs: ["v1", "v2"], missing: "error" },
    { id: "o", type: "output", from: "u", name: "All orders" },
  ],
};
const UPSTREAM = { name: "All orders", definition_version: 2, state: "needs_look", cause: "definition", via: "parent", reason: "It uses the view Open orders, which needs review", inputs_now: {}, outputs: [] };

test("only the inputs the service names as waiting are marked upstream; otherwise the pipeline only may be out of date", async () => {
  const { staleCauses, upstreamNote } = await canvas();
  const run = { id: 3, definition_version: 2, input_versions: {} };
  // one view needs another look, the other is only proposed (never confirmed, so nothing went out of date): only the first input and what reads it
  const proposed = { id: "objview:Closed orders", name: "Closed orders", state: "proposed" };
  const one = staleCauses({ steps: VIEWS.steps, detail: { ...UPSTREAM, waiting_on: [{ id: "objview:Open orders", name: "Open orders", state: "needs_look" }, proposed] }, datasets: [], run });
  assert.deepEqual(Object.fromEntries(Object.entries(one).map(([id, s]) => [id, s.cause])), { v1: "parent", u: "parent", o: "ancestor" });
  assert.equal(upstreamNote({ ...UPSTREAM, waiting_on: [{ id: "objview:Open orders" }] }, one), "");
  // the root is a set of code meanings: no input can be named, so no card is marked and the pipeline says it may be out of date
  const meaning = { ...UPSTREAM, reason: "It uses the meanings of status, which need review", waiting_on: [{ id: "enum:order:status", name: "enum:order:status", state: "needs_look" }, proposed] };
  const none = staleCauses({ steps: VIEWS.steps, detail: meaning, datasets: [], run });
  assert.deepEqual(none, {});
  assert.match(upstreamNote(meaning, none), /^May be out of date \(upstream\)/);
  assert.equal(upstreamNote({ ...meaning, state: "confirmed", via: null }, none), "");
  // a producer this person may not see, or one no input's recorded origin matches, is never guessed onto a card: Q also writes Orders (whose recorded
  // origin is the visible P) and Tickets is the only hidden input, though its own producer is confirmed; nothing is marked and the note says so
  const steps = [{ id: "a", type: "input", dataset: "Orders" }, { id: "b", type: "input", dataset: "Tickets" }, { id: "o", type: "output", from: "b", name: "Out" }];
  const hidden = { ...UPSTREAM, waiting_on: [{ id: "pipeline:Q", name: "Q", state: "unconfirmed" }] };
  const datasets = [{ name: "Orders", origin: "pipeline:P@run2" }, { name: "Tickets", origin: "pipeline" }];
  const guessed = staleCauses({ steps, detail: hidden, datasets, run });
  assert.deepEqual(guessed, {});
  assert.match(upstreamNote(hidden, guessed), /^May be out of date \(upstream\)/);
});

test("while a link is drawn, a card lights up only when the canvas would take the link", async () => {
  const { canLink } = await canvas();
  const { linkSteps } = await model();
  const steps = [
    { id: "a", type: "input", dataset: "Orders" },
    { id: "s", type: "split", from: "a", branches: [{ id: "s_big", where: { all: [{ column: "amount", cmp: "ge", value: 500 }] } }, { id: "s_rest", rest: true }] },
    { id: "j", type: "join", left: "s_big", right: null, how: "left", on: [{ left: "", right: "" }] },
  ];
  assert.equal(linkSteps(steps, "s", "j", "right").error, undefined);   // the old check let it through
  assert.equal(canLink(steps, "s", "j", "right"), false);              // two branches of one split joined: refused, so not green
  assert.equal(canLink(steps, "a", "j", "right"), true);
  assert.equal(canLink(steps, "j", "a", "left"), false);
});
