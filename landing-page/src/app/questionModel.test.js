import assert from "node:assert/strict";
import test from "node:test";

import { byOwner, optionsOf, reachLines, rulePayload, rulingLine, statementOf } from "./questionModel.js";
import { setLocale } from "./i18n/index.js";

const Q = (over) => ({
  id: "q:1", source: "conflict", status: "open", owner: "Bob", clauses: ["R3.1", "R3.2"], cases: [], basis: "b1",
  statement: { en: "R3.1 and R3.2 set inlet_valve_cmd to two values", zh: "R3.1 和 R3.2 把 inlet_valve_cmd 定成两个值" },
  options: [{ key: "a", says: { en: "R3.1 wins", zh: "R3.1 优先" } }, { key: "b", says: { en: "R3.2 wins", zh: "R3.2 优先" } }],
  ruling: null, reopened: null, ...over,
});

test("open questions come first, grouped by owner; the service's order is kept within", () => {
  const groups = byOwner([Q({ id: "q:r", status: "ruled", owner: "Ann" }), Q({ id: "q:2", owner: "Carl" }), Q({ id: "q:3" }), Q({ id: "q:s", status: "superseded" }), Q({ id: "q:4", owner: null })]);
  assert.deepEqual(groups.map((g) => [g.status, g.owner, g.questions.map((q) => q.id)]), [
    ["open", "Carl", ["q:2"]], ["open", "Bob", ["q:3"]], ["open", null, ["q:4"]], ["ruled", "Ann", ["q:r"]], ["superseded", "Bob", ["q:s"]],
  ]);
});

test("the sentence and the options are said in the page's language", () => {
  setLocale("zh");
  assert.equal(statementOf(Q()), "R3.1 和 R3.2 把 inlet_valve_cmd 定成两个值");
  assert.deepEqual(optionsOf(Q()).map((o) => o.label), ["R3.1 优先", "R3.2 优先"]);
  setLocale("en");
  assert.equal(statementOf(Q()), "R3.1 and R3.2 set inlet_valve_cmd to two values");
});

test("a ruling says who, when, which option and why; one made through choose says so", () => {
  setLocale("en");
  const ruled = Q({ status: "ruled", ruling: { by: "Carl", at: "2026-12-07 10:00:00", option: "a", reason: "R3.1 protects the pump", via: "queue" } });
  assert.equal(rulingLine(ruled), "Ruled by Carl, 2026-12-07 10:00:00: R3.1 wins. Why: R3.1 protects the pump");
  const picked = Q({ source: "reading", status: "ruled", ruling: { by: "Bob", at: null, option: "b", reason: null, via: "choose" } });
  assert.equal(rulingLine(picked), "Picked by Bob through choose: R3.2 wins");
  assert.equal(rulingLine(Q()), null);
});

test("a ruling needs an option and a one-line reason; the basis read goes with it", () => {
  assert.equal(rulePayload(Q(), "", "x"), null);
  assert.equal(rulePayload(Q(), "a", "  "), null);
  assert.equal(rulePayload(Q(), "a", "two\nlines"), null);
  assert.deepEqual(rulePayload(Q(), "a", " because "), { id: "q:1", basis: "b1", option: "a", reason: "because" });
});

test("the change reach heads with its counts, silent flips said first", () => {
  setLocale("en");
  const reach = { from: { n: 1 }, to: { n: 2 }, counts: { affected: 19, unaffected: 87, of: 106, silent_flip: 1, expectation_may_change: 10, obsolete: 5, renumber_only: 3 }, unread: [{ clause: "R11.1", held_in: ["TC-053"] }] };
  assert.deepEqual(reachLines(reach), [
    "Version 1 to 2: 19 of 106 cases affected, 87 unaffected",
    "Silent flip 1 · Expectation may change 10 · Obsolete 5 · Renumber only 3",
    "No rule item reads the new words of R11.1 yet: not held against it. Its old reading held in TC-053",
  ]);
  setLocale("zh");
  assert.equal(reachLines(reach)[0], "第 1 版到第 2 版：106 个用例中 19 个受影响，87 个不受影响");
  setLocale("en");
});
