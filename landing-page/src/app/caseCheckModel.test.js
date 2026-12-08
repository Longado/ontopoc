import assert from "node:assert/strict";
import test from "node:test";

import { cellLine, coverageLines, draftPayload, headLines, kindWord, levelWord, mappingLines, noRunLines, noteLines, reasonLines, runPayload, runTitle, setHeadLines, sourceWord, verdictWord } from "./caseCheckModel.js";
import { setLocale } from "./i18n/index.js";

const RUN = {
  defaults: { count: 2, of: 41 }, cases: 24, passes: 16, fails: 8, needs_look: 0,
  errors: { count: 8, cases: 8, of_cases: 24, by_kind: { wrong_version: 3, unreadable: 0, negative_cannot_fail: 3, rests_on_default: 2 } },
  notes: { count: 6, cases: 6, of_cases: 24, by_kind: { value_never_seen: 2, effect_not_asserted: 2, purpose_terms_differ: 2, contradicts_rule: 0 } },
  omissions: { count: 38, of: 67 }, unsupported: { count: 4, of: 88 }, level: "confirmed",
};

test("the defaults head the run, then the errors and the notes apart, and every count has its denominator", () => {
  setLocale("en");
  const lines = headLines(RUN);
  assert.equal(lines[0].key, "defaults");
  assert.deepEqual(lines.map((l) => l.key).slice(0, 4), ["defaults", "verdicts", "errors", "notes"]);
  assert.deepEqual(lines.map((l) => l.text), [
    "Defaults: 2 of 41 expected values rest on a default",
    "16 pass, 8 fail, 0 need another look, of 24 cases",
    "Errors: 8, in 8 of 24 cases (a case fails only on an error) (Wrong version 3, Negative cannot fail 3, Rests on a default 2)",
    "Notes: 6, in 6 of 24 cases (shown to look at; a note never fails a case) (Value never seen 2, Effect not asserted 2, Purpose names other terms or values 2)",
    "Omissions: 38 of 67 required checks that no case covers with a correct expectation",
    "A required check is each confirmed item's positive case, plus one negative case for each of its conditions that must be able to fail.",
    "A limit: a latch excuses any of its causes. Which came first is the case's reading, so a cause the steps never made is a note at most (a leak, then first_fault=no_flow, passes).",
    "Values without justified support: 4 of 88",
    "Lowest level it rests on: confirmed",
  ]);
  assert.equal(lines.find((l) => l.key === "errors").warn, true);
  assert.equal(lines.find((l) => l.key === "notes").warn, undefined);   // a note is not a warning
  setLocale("zh");
  assert.equal(headLines(RUN)[0].text, "默认值：41 个中的 2 个预期值靠默认值");
  assert.equal(headLines(RUN)[2].text, "错误：8 处，在 24 个用例中的 8 个里（只有错误会让用例不通过） (版本不对 3, 反例不会失败 3, 靠默认值 2)");
  assert.equal(headLines(RUN)[3].text.startsWith("提示：6 处，在 24 个用例中的 6 个里"), true);
  assert.equal(headLines(RUN).find((l) => l.key === "limits").text.startsWith("局限：锁存会认它列出的任何一个原因"), true);
  setLocale("en");
});

test("an order no case can cover is said once, with why, under the omissions", () => {
  setLocale("en");
  const run = { ...RUN, omissions: { count: 1, of: 67, missing: [{ item: "reqrule:x-a", clause: "R5.1", check: "order", why: "no_order_grammar" }] } };
  const line = headLines(run).find((l) => l.key === "order");
  assert.equal(line.text, "Not coverable: the order of R5.1's results. The plain columns cannot state an order; it needs a grammar with per-output timing or sequence.");
  assert.equal(headLines(RUN).find((l) => l.key === "order"), undefined);   // none when no item has an order
  setLocale("zh");
  assert.equal(headLines(run).find((l) => l.key === "order").text, "覆盖不了：R5.1 各结果的先后顺序。普通的列写不出顺序，要用能给每个输出写时间或先后的用例格式。");
  setLocale("en");
});

test("the recall checks have their words: a positive that cannot fail, and results in order whose order is not checked", () => {
  setLocale("en");
  assert.equal(kindWord("positive_cannot_fail"), "Positive cannot fail");
  assert.equal(kindWord("order_not_checked"), "Order not checked");
  setLocale("zh");
  assert.equal(kindWord("positive_cannot_fail"), "正例不会失败");
  assert.equal(kindWord("order_not_checked"), "没有核对顺序");
  setLocale("en");
});

test("a verdict says why it failed, or why it needs another look and what it was found to be then", () => {
  setLocale("en");
  const failed = { verdict: "fails", checks: [{ ok: true, severity: null, kind: "wrong_version", says: "fine" }, { ok: false, severity: "error", kind: "rests_on_default", says: "Resting on a default: x=1 within 1 s" },
    { ok: true, severity: "note", kind: "purpose_terms_differ", says: "The purpose names x=0; the case uses x=1" }] };
  assert.deepEqual(reasonLines(failed), ["Rests on a default: Resting on a default: x=1 within 1 s"]);   // the errors: why it fails
  assert.deepEqual(noteLines(failed), ["Note, Purpose names other terms or values: The purpose names x=0; the case uses x=1"]);   // the notes, apart
  assert.deepEqual(reasonLines({ verdict: "fails", checks: [{ ok: false, kind: "unreadable", says: "x" }] }), ["Unreadable: x"]);   // a run kept before severities: a failed check is an error
  setLocale("zh");
  assert.deepEqual(noteLines(failed), ["提示，目的写的项或值和用例不同：The purpose names x=0; the case uses x=1"]);
  setLocale("en");
  assert.deepEqual(noteLines({ verdict: "needs_look", found_then: "passes", why: [], checks: failed.checks }), []);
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
  assert.deepEqual(mappingLines(run).map((l) => l.text), ["Case columns: id ← id, steps ← Do, expected ← Then", "Record columns: id ← run, steps ← steps, observed ← observed"]);
  assert.deepEqual(mappingLines(run).map((l) => l.warn), [false, false]);
  setLocale("zh");
  assert.deepEqual(mappingLines(run).map((l) => l.text), ["用例的列：id ← id，steps ← Do，expected ← Then", "执行记录的列：id ← run，steps ← steps，observed ← observed"]);
  setLocale("en");
  assert.deepEqual(mappingLines({}), []);   // a run kept before mappings were stored
});

test("steps and observed swapped: the mapping line warns and says which fields each read the other's column, not muted", () => {
  const run = { columns: { id: "id" }, record_columns: { id: "run", steps: "observed", observed: "steps" }, crossed: { columns: [], record_columns: [["steps", "observed"]] } };
  setLocale("en");
  const [cases, records] = mappingLines(run);
  assert.equal(cases.warn, false);
  assert.equal(records.warn, true);
  assert.equal(records.text, "Record columns: id ← run, steps ← observed, observed ← steps. steps and observed each read the other's usual column: check they are not swapped");
  setLocale("zh");
  assert.equal(mappingLines(run)[1].text, "执行记录的列：id ← run，steps ← observed，observed ← steps。steps 和 observed 各读了对方通常的那一列：看看是不是对调了");
  setLocale("en");
  assert.equal(mappingLines({ ...run, crossed: undefined })[1].warn, false);   // a run kept before the service said so: no warning
});

// --- the case drafter (case_drafter.py): a set the model drafted, checked by code ---------------------------------------------------------------------

const DRAFTED = {
  defaults: { count: 70, of: 120, by_value: [{ value: "within 500 ms", count: 68 }, { value: "pump_state=Fault", count: 2 }], basis: "checked" },
  level: "drafted", model: "deepseek-v4.1-flash", prompt_version: "case_drafter.v1", by: "Ann", calls: 3, max_calls: 3, citation_failures: 4, citation_notes: 2,
  not_returned: ["R9.1", "R9.2"], settings: { max_tokens: 16000, reasoning: { max_tokens: 3000 } },
  cases: [{ id: "AI-001" }, { id: "AI-002" }], refused: [{ reason: "x" }], failed: [],
  coverage: { asked: ["R1.1", "R1.2", "R2.1"], covered: ["R1.1"], uncovered: ["R1.2", "R2.1"], claimed: { uncovered: [], covered: ["R1.1", "R1.2", "R2.1"], cannot_read: [] },
              differs: true, contradictions: ["R1.3 and R4.1 both reach Fault"], decisions: [], not_automatable: ["a leak on the bench"], required: { covered: 20, of: 66 } },
  check: { run: 4, passes: 1, fails: 1, errors: 3, notes: 2 },
};

test("a drafted set is headed by its defaults, grouped by value, then says who drafted it at which level", () => {
  setLocale("en");
  const lines = setHeadLines(DRAFTED);
  assert.equal(lines[0].key, "defaults");
  assert.equal(lines[0].text, "Defaults: 70 of 120 expected values rest on a default (within 500 ms × 68, pump_state=Fault × 2)");
  assert.equal(lines[0].warn, true);
  assert.ok(lines.some((l) => l.text === "Drafted by AI (deepseek-v4.1-flash, case_drafter.v1) for Ann: 2 cases kept, 1 refused, 3 of 3 model calls. Level: drafted; a person rules on each."));
  assert.ok(lines.some((l) => l.text === "Citations that fail: 4" && l.warn));
  assert.ok(lines.some((l) => l.text === "Citations that can't be checked by name (the clause names no term): 2" && !l.warn));
  assert.ok(lines.some((l) => l.text === "Cut off at the output limit before these clauses: R9.1, R9.2" && l.warn));
  assert.ok(!setHeadLines({ ...DRAFTED, citation_notes: 0, not_returned: [] }).some((l) => l.key === "citationNotes" || l.key === "notReturned"));
  const cut = setHeadLines({ ...DRAFTED, cut: [{ pass: "clauses", clauses: ["R1.1", "R1.2"] }, { pass: "interactions", clauses: ["R1.1", "R1.2", "R2.1"] }] });
  assert.ok(cut.some((l) => l.text === "Cut off at the output limit while drafting R1.1, R1.2: its last cases may be missing" && l.warn));
  assert.ok(cut.some((l) => l.text === "Cut off at the output limit while drafting how the clauses act together: its last cases may be missing" && l.warn));
  assert.ok(!setHeadLines({ ...DRAFTED, cut: [] }).some((l) => l.key.startsWith("cut")));
  const failed = setHeadLines({ ...DRAFTED, failed: [{ pass: "interactions", clauses: [], reason: "x" }] });
  assert.ok(failed.some((l) => l.text === "No cases came back for how the clauses act together" && l.warn));
  setLocale("zh");
  assert.equal(setHeadLines(DRAFTED)[0].text, "默认值：120 个中的 70 个预期值靠默认值（within 500 ms × 68、pump_state=Fault × 2）");
  setLocale("en");
});

test("uncovered clauses are code's, and a claim that differs is shown beside them", () => {
  setLocale("en");
  const lines = coverageLines(DRAFTED);
  assert.deepEqual(lines.map((l) => l.text).slice(0, 3), [
    "Required checks covered: 20 of 66",
    "Clauses covered: 1 of 3. Not covered (worked out by code): R1.2, R2.1",
    "The AI said it left none uncovered: its claim differs from the cases it wrote",
  ]);
  assert.equal(lines[2].warn, true);
  assert.ok(lines.some((l) => l.text === "Contradictions it saw: R1.3 and R4.1 both reach Fault"));
  assert.ok(lines.some((l) => l.text === "Steps it says cannot be automated: a leak on the bench"));
  assert.equal(coverageLines({ ...DRAFTED, coverage: { ...DRAFTED.coverage, differs: false, claimed: { uncovered: ["R1.2", "R2.1"] } } }).some((l) => l.warn && l.key === "claim"), false);
});

test("each expected cell says where its value comes from, and the AI's own claim when it differs", () => {
  setLocale("en");
  assert.equal(cellLine({ cell: "pump_state=Priming", label: "rule", by: ["R1.1"], claimed: "rule", differs: false }), "pump_state=Priming · rule (R1.1)");
  assert.equal(cellLine({ cell: "pump_state=Priming within 500 ms", label: "default", by: [], claimed: "rule", differs: true }),
               "pump_state=Priming within 500 ms · default (the AI said: rule)");
  assert.equal(cellLine({ cell: "leak_alarm=1", label: null, by: [], claimed: "evidence", differs: false }), "leak_alarm=1 · not checked (the AI said: seen in a passed run)");
});

test("drafting needs a document; the executed records are optional, and a case set is not needed", () => {
  assert.equal(draftPayload({ document: "", cases: "", records: "runs" }), null);
  assert.deepEqual(draftPayload({ document: "document:x", cases: "", records: "" }), { document: "document:x" });
  assert.deepEqual(draftPayload({ document: "document:x", cases: "c", records: "runs" }), { document: "document:x", records: "runs" });
});

test("a set drafted with no executed records says so plainly, and what adding them would add, in both languages", () => {
  setLocale("en");
  const alone = setHeadLines({ ...DRAFTED, records: null });
  const line = alone.find((l) => l.key === "noRecords");
  assert.equal(line.text, "No run evidence was used: no executed records were picked, so every expected value rests on a cited clause's rule item or counts as a default, and none is \"seen in a passed run\". Adding executed records would let a value seen in a passed run count as evidence (fewer defaults) and show the AI the values each term was observed at.");
  assert.equal(line.warn, true);
  assert.equal(alone.indexOf(line), 1);   // right under the defaults
  assert.ok(!setHeadLines(DRAFTED).some((l) => l.key === "noRecords"));   // a set kept before records were optional, or drafted with them: no line
  assert.ok(!setHeadLines({ ...DRAFTED, records: "runs" }).some((l) => l.key === "noRecords"));
  const run = headLines({ ...RUN, records_dataset: null });
  assert.equal(run[1].key, "noRecords");
  assert.ok(!headLines({ ...RUN, records_dataset: "runs" }).some((l) => l.key === "noRecords"));
  setLocale("zh");
  assert.equal(setHeadLines({ ...DRAFTED, records: null })[1].text, "没有用运行证据：没有选执行记录，所以每个预期值要么来自所引条款的规则条目，要么算作默认值，没有一个是“通过的运行里见过”。加上执行记录后，通过的运行里见过的值可以算作证据（默认值会少一些），AI 也能看到每个词实际观察到的取值。");
  setLocale("en");
});

test("the title of a run with no executed records says so instead of naming none", () => {
  setLocale("en");
  assert.equal(runTitle({ document_name: "spec.md", cases_dataset: "drafted", records_dataset: null }), "spec.md: drafted, with no executed records");
  assert.equal(runTitle({ document_name: "spec.md", cases_dataset: "drafted", records_dataset: "runs" }), "spec.md: drafted against runs");
  setLocale("zh");
  assert.equal(runTitle({ document_name: "spec.md", cases_dataset: "drafted", records_dataset: null }), "《spec.md》：drafted，没有执行记录");
  setLocale("en");
});

test("verdicts that need a run say so apart from passes, and the page says which checks could not be made", () => {
  setLocale("en");
  const run = headLines({ ...RUN, records_dataset: null, needs_runs: 3, evidence: false });
  const line = run.find((l) => l.key === "needsRuns");
  assert.equal(line.text, "Needs a look, no run evidence: 3 of 24 cases. With no passed run the check cannot tell what an output rests at before the trigger (so whether a positive case can fail), nor whether a run goes against a value a case reads; these verdicts are weaker than with records, and none of them is a pass.");
  assert.equal(line.warn, true);
  assert.ok(!headLines(RUN).some((l) => l.key === "needsRuns"));
  assert.equal(verdictWord("needs_runs"), "Needs a look: no run evidence");
  const set = setHeadLines({ ...DRAFTED, records: null, check: { ...DRAFTED.check, needs_runs: 2 } });
  assert.equal(set.find((l) => l.key === "check").text, "Case check: 1 pass, 1 fail, 2 need a look (no run evidence); 3 errors, 2 notes (the run below)");
  assert.equal(setHeadLines(DRAFTED).find((l) => l.key === "check").text, "Case check: 1 pass, 1 fail; 3 errors, 2 notes (the run below)");
  assert.deepEqual(noRunLines({ no_runs: [{ check: "positives_fail", says: "a" }, { check: "values_seen", says: "b" }] }), ["a", "b"]);
  setLocale("zh");
  assert.equal(verdictWord("needs_runs"), "要看一眼：没有运行证据");
  assert.ok(headLines({ ...RUN, needs_runs: 3 }).find((l) => l.key === "needsRuns").text.startsWith("要看一眼、没有运行证据：24 个用例中的 3 个"));
  setLocale("en");
});
