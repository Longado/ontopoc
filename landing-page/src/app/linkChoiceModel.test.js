// 6.1, only objects with a link: what the page sends and says when a walk from one type to another keeps or leaves out the objects with no linked object.
import assert from "node:assert/strict";
import test from "node:test";

import { askPayload } from "./assistantModel.js";
import { chartSpec, leftOutLines, linkChoiceOptions, linkLines } from "./explorerModel.js";
import { setLocale } from "./i18n/index.js";
import { answerView } from "./qaModel.js";

setLocale("en");

test("a chart sends the choice only for a group through a relation, and only when it is made", () => {
  assert.deepEqual(chartSpec({ kind: "bar", group: "via:order_customer:name", links: "kept" }), { kind: "bar", group: "via:order_customer:name", measure: null, fn: "count", bins: 10, top: null, order: null, links: "kept" });
  assert.deepEqual(chartSpec({ kind: "bar", group: "via:order_customer:name", links: "" }), { kind: "bar", group: "via:order_customer:name", measure: null, fn: "count", bins: 10, top: null, order: null });   // not chosen: the spec is what it was
  assert.deepEqual(chartSpec({ kind: "bar", group: "status", links: "kept" }), { kind: "bar", group: "status", measure: null, fn: "count", bins: 10, top: null, order: null });   // a column of its own type has no link to choose
  assert.deepEqual(linkChoiceOptions().map(([value]) => value), ["inner", "kept"]);
});

test("a chart says how many objects it left out or kept apart", () => {
  const inner = { chart: { kind: "bar" }, groups_hidden: 0, links: { mode: "inner", kept_without_link: 0, left_out: 3, through: "customer" } };
  assert.deepEqual(linkLines(inner), ["3 rows have no linked object in “customer” and were left out"]);
  const kept = { chart: { kind: "bar" }, groups_hidden: 0, links: { mode: "kept", kept_without_link: 3, left_out: 0, through: "customer" } };
  assert.deepEqual(linkLines(kept), ["3 rows have no linked object in “customer”; they are kept as a group of their own"]);
  assert.deepEqual(linkLines({ chart: { kind: "bar" } }), []);
  assert.deepEqual(leftOutLines(inner), linkLines(inner));   // the lines under a chart carry it
});

test("an answer in the Q&A says which treatment ran and how many objects had no link", () => {
  const record = { status: "answered", types: [{ name: "customer" }], answer: { groups: [["north", 3]], total_groups: 1, without_value: 2, links: { mode: "kept", kept_without_link: 2, left_out: 0 } } };
  assert.match(answerView(record).note, /2 objects with no linked object were kept and counted/);
  const inner = { ...record, answer: { ...record.answer, without_value: 0, links: { mode: "inner", kept_without_link: 0, left_out: 2 } } };
  assert.match(answerView(inner).note, /only objects with a linked object: 2 left out/i);
  const plain = { ...record, answer: { groups: [["north", 3]], total_groups: 1, without_value: 2 } };
  assert.doesNotMatch(answerView(plain).note, /linked object/);   // nothing chosen: as it was
  const count = { status: "answered", types: [{ name: "customer" }], answer: { total: 6, links: { mode: "kept", kept_without_link: 1, left_out: 0 } } };
  assert.match(answerView(count).note, /1 object with no linked object was kept and counted/);
});

test("the page lets the question choose, and a payload without it is what it was", () => {
  assert.deepEqual(askPayload("how many?", { steps: true, conversation: "c1", links: true }), { question: "how many?", writes: "steps", conversation: "c1", links: "question" });
  assert.deepEqual(askPayload("how many?", { steps: true, conversation: "c1" }), { question: "how many?", writes: "steps", conversation: "c1" });
  assert.deepEqual(askPayload("how many?", { steps: false, links: true }), { question: "how many?" });
});
