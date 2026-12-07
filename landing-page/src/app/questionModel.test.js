import assert from "node:assert/strict";
import test from "node:test";

import { byOwner, cannotTellLines, optionsOf, reachLines, reachWhy, rerunLines, rulePayload, rulingLine, statementOf } from "./questionModel.js";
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
  const reach = { from: { n: 1 }, to: { n: 2 }, counts: { affected: 19, cannot_tell: 1, unaffected: 86, of: 106, silent_flip: 1, expectation_may_change: 10, obsolete: 5, renumber_only: 3 }, unread: [{ clause: "R11.1", held_in: ["TC-053"] }] };
  assert.deepEqual(reachLines(reach), [
    "Version 1 to 2: 19 of 106 cases affected, 1 can't tell, 86 unaffected",
    "Silent flip 1 · Expectation may change 10 · Obsolete 5 · Renumber only 3",
    "No rule item reads the new words of R11.1 yet: not held against it. Its old reading held in TC-053",
  ]);
  setLocale("zh");
  assert.equal(reachLines(reach)[0], "第 1 版到第 2 版：106 个用例中 19 个受影响，1 个说不准，86 个不受影响");
  setLocale("en");
});

test("a case check run on an older version is named, to be run again, in the page's language", () => {
  const reruns = [{ document: "document:a", name: "Dosing spec", run_version: 1, current_version: 2, says: { en: "Dosing spec: the case check ran on version 1; run it again", zh: "Dosing spec：用例核对是在第 1 版上跑的；请再跑一次" } }];
  setLocale("zh");
  assert.deepEqual(rerunLines({ reruns }), ["Dosing spec：用例核对是在第 1 版上跑的；请再跑一次"]);
  setLocale("en");
  assert.deepEqual(rerunLines({ reruns }), ["Dosing spec: the case check ran on version 1; run it again"]);
  assert.deepEqual(rerunLines({}), []);
});

test("cases the reach cannot tell about are listed, before the unaffected ones, each saying which clause to check by hand", () => {
  const reach = { cannot_tell: [{ id: "TC-053", says: { en: "Can't tell: clause R11.1 changed in a way OntoPoc can't read; check by hand", zh: "说不准：条款 R11.1 的改动 OntoPoc 读不出来；请人工核对" } }] };
  setLocale("zh");
  assert.deepEqual(cannotTellLines(reach), ["TC-053 · 说不准：条款 R11.1 的改动 OntoPoc 读不出来；请人工核对"]);
  setLocale("en");
  assert.deepEqual(cannotTellLines(reach), ["TC-053 · Can't tell: clause R11.1 changed in a way OntoPoc can't read; check by hand"]);
  assert.deepEqual(cannotTellLines({}), []);
});

test("every reason the reach gives is said in words, an unread clause among them", () => {
  for (const locale of ["en", "zh"]) {
    setLocale(locale);
    for (const kind of ["renumbered", "changed", "removed", "reference", "flip", "unread"]) {
      const [line] = reachWhy({ why: [{ kind, clause: "R3.1", to: "R3.2", via: ["R4.1"] }] });
      assert.ok(line.includes("R3.1") && !line.includes("questions."), `${locale} ${kind}: ${line}`);
    }
  }
  setLocale("en");
});

test("a sentence that fits no form has its own source word in both languages", async () => {
  const { sourceWord } = await import("./questionModel.js");
  const { setLocale } = await import("./i18n/index.js");
  for (const lang of ["en", "zh"]) {
    setLocale(lang);
    assert.notEqual(sourceWord("no_form"), "questions.source.no_form");
  }
  setLocale("en");
});
