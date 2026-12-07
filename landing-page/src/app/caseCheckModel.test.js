import assert from "node:assert/strict";
import test from "node:test";

import { headLines, levelWord, mappingLines, reasonLines, runPayload, sourceWord } from "./caseCheckModel.js";
import { setLocale } from "./i18n/index.js";

const RUN = {
  defaults: { count: 2, of: 41 }, cases: 24, passes: 10, fails: 14, needs_look: 0,
  defects: { count: 14, cases_with_defects: 14, of_cases: 24, by_kind: { wrong_version: 3, unreadable: 0, rests_on_default: 2 } },
  omissions: { count: 55, of: 66 }, unsupported: { count: 4, of: 88 }, level: "confirmed",
};

test("the defaults head the run, and every count has its denominator", () => {
  setLocale("en");
  const lines = headLines(RUN);
  assert.equal(lines[0].key, "defaults");
  assert.deepEqual(lines.map((l) => l.text), [
    "Defaults: 2 of 41 expected values rest on a default",
    "10 pass, 14 fail, 0 need another look, of 24 cases",
    "Defects: 14, in 14 of 24 cases (Wrong version 3, Rests on a default 2)",
    "Omissions: 55 of 66 required checks that no passing case covers",
    "A required check is each confirmed item's positive case, plus one negative case for each of its conditions that must be able to fail.",
    "Values without justified support: 4 of 88",
    "Lowest level it rests on: confirmed",
  ]);
  setLocale("zh");
  assert.equal(headLines(RUN)[0].text, "默认值：41 个中的 2 个预期值靠默认值");
  setLocale("en");
});

test("a verdict says why it failed, or why it needs another look and what it was found to be then", () => {
  setLocale("en");
  const failed = { verdict: "fails", checks: [{ ok: true, kind: "wrong_version", says: "fine" }, { ok: false, kind: "rests_on_default", says: "Resting on a default: x=1 within 1 s" }] };
  assert.deepEqual(reasonLines(failed), ["Rests on a default: Resting on a default: x=1 within 1 s"]);
  assert.deepEqual(reasonLines({ verdict: "needs_look", found_then: "passes", why: ["R4.1 has changed"], checks: [] }), ["Found then: Passes", "R4.1 has changed"]);
  assert.equal(runPayload({ document: "document:x", cases: "c", records: "" }), null);
  assert.deepEqual(runPayload({ document: "document:x", cases: "c", records: "r" }), { document: "document:x", cases: "c", records: "r" });
});

test("the words are honest: a value a passed run showed is \"seen in a passed run\", and resting on nothing is never \"confirmed\"", () => {
  setLocale("en");
  assert.equal(sourceWord("evidence"), "seen in a passed run");
  assert.equal(levelWord("none"), "rests on no confirmed item");
  setLocale("zh");
  assert.equal(sourceWord("evidence"), "在通过的执行记录里见过");
  assert.equal(levelWord("none"), "没有依据任何已确认的条目");
  setLocale("en");
});

test("the column mappings a run read with are shown, one line each", () => {
  const run = { columns: { id: "id", steps: "Do", expected: "Then" }, record_columns: { id: "run", steps: "steps", observed: "observed" } };
  setLocale("en");
  assert.deepEqual(mappingLines(run), ["Case columns: id ← id, steps ← Do, expected ← Then", "Record columns: id ← run, steps ← steps, observed ← observed"]);
  setLocale("zh");
  assert.deepEqual(mappingLines(run), ["用例的列：id ← id，steps ← Do，expected ← Then", "执行记录的列：id ← run，steps ← steps，observed ← observed"]);
  setLocale("en");
  assert.deepEqual(mappingLines({}), []);   // a run kept before mappings were stored
});
