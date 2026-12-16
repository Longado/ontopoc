// 6b row 23, a relation's stored default for objects with no link: the form sends it, the answer and the chart say it came from the relation, the toggle shows the truth.
import assert from "node:assert/strict";
import test from "node:test";

import { linkLines, pressedChoice } from "./explorerModel.js";
import { setLocale } from "./i18n/index.js";
import { answerView } from "./qaModel.js";
import { linkDefaultLine, linkDefaultOptions, relationPayload } from "./relationModel.js";

setLocale("en");

const form = { english: "order_customer", name: "Order of customer", description: "", from: "order", to: "customer", cardinality: "many_to_one", fromColumn: ["customer_id"], toColumn: ["customer_id"], link: null };

test("the relation form sends the default only when it is in the form, and empty takes it away", () => {
  assert.equal("link_default" in relationPayload(form), false);
  assert.equal(relationPayload({ ...form, linkDefault: "inner" }).link_default, "inner");
  assert.equal(relationPayload({ ...form, linkDefault: "" }).link_default, "");
  assert.deepEqual(linkDefaultOptions().map(([v]) => v), ["", "inner", "kept"]);
});

test("the relation page says its default, or nothing", () => {
  assert.equal(linkDefaultLine({}), "");
  assert.match(linkDefaultLine({ link_default: "inner" }), /only objects with a link/i);
  assert.match(linkDefaultLine({ link_default: "kept" }), /kept and counted/i);
});

test("a chart that applied the relation's default says so, and the toggle shows the treatment that runs", () => {
  const result = { chart: { kind: "bar" }, groups_hidden: 0, links: { mode: "kept", kept_without_link: 3, left_out: 0, through: "customer", from: "relation" } };
  assert.match(linkLines(result)[0], /default of the relation/);
  assert.equal(pressedChoice({}, { }), "inner");   // nothing chosen, no default: the chart draws only the objects with a link
  assert.equal(pressedChoice({}, { link_default: "kept" }), "kept");
  assert.equal(pressedChoice({ links: "inner" }, { link_default: "kept" }), "inner");   // a choice made wins
});

test("an answer from a relation's default says so, and a mixed one says both counts", () => {
  const base = { status: "answered", types: [{ name: "order" }] };
  const kept = answerView({ ...base, answer: { total: 6, links: { mode: "kept", kept_without_link: 1, left_out: 0, from: "relation", by: [{ relation: "order_customer", mode: "kept" }] } } });
  assert.match(kept.note, /1 object with no linked object was kept and counted/);
  assert.match(kept.note, /default of the relation/);
  const mixed = answerView({ ...base, answer: { total: 6, links: { mode: "mixed", kept_without_link: 2, left_out: 3, from: "relation", by: [] } } });
  assert.match(mixed.note, /3 left out/);
  assert.match(mixed.note, /2 .*kept and counted/);
});
