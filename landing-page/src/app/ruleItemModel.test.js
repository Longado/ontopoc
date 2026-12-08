import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { setLocale, t } from "./i18n/index.js";
import { DOCUMENT_TABS, draftSummary, panelActions, parseClauses, parseStates, ruleItemLine } from "./ruleItemModel.js";

const ITEM = {
  id: "reqrule:0123456789ab-a", clause: "R1.1", quote: "When start_cmd changes from 0 to 1", state: "checked", forms: ["edge", "reach"],
  says: "Event rule. When start_cmd changes from 0 to 1: enter Priming.", questions: [{ key: "near:a|b", says: "one character apart" }], problems: ["The object type \"term\" is not confirmed"],
};

test("a rule item shows its clause, what the service says it means, its forms, its open questions and what holds it back", () => {
  for (const lang of ["zh", "en"]) {
    setLocale(lang);
    const line = ruleItemLine(ITEM);
    assert.equal(line.says, ITEM.says);   // the service's own sentence, never rewritten here
    assert.match(line.clause, /R1\.1/);
    assert.match(line.forms, /edge, reach/);
    assert.deepEqual(line.questions, ["one character apart"]);
    assert.equal(line.held, "The object type \"term\" is not confirmed");
    assert.equal(line.reason, "");
  }
});

test("a confirmed item has no open questions; one that needs another look says why; one with no form says so", () => {
  setLocale("en");
  assert.deepEqual(ruleItemLine({ ...ITEM, state: "confirmed" }).questions, []);
  assert.equal(ruleItemLine({ ...ITEM, state: "needs_look", reason: "The document was sent back" }).reason, "The document was sent back");
  assert.equal(ruleItemLine({ ...ITEM, forms: [], clause: null }).forms, "No form yet");
  assert.equal(ruleItemLine({ ...ITEM, clause: null }).clause, "No clause number");
  assert.deepEqual(DOCUMENT_TABS, ["passages", "rules", "changes"]);
});

test("an item the model drafted says so: the agent, the model, the prompt version and who pressed the button", () => {
  for (const lang of ["zh", "en"]) {
    setLocale(lang);
    const drafted = { agent: "rule_drafter", model: "fake-drafter-1", prompt_version: "rule_drafter.v1", by: "Ann" };
    const line = ruleItemLine({ ...ITEM, drafted });
    assert.match(line.drafted, /fake-drafter-1/);
    assert.match(line.drafted, /rule_drafter\.v1/);
    assert.match(line.drafted, /Ann/);
    assert.equal(ruleItemLine(ITEM).drafted, "");   // a person's own item carries no mark
  }
});

test("a draft's outcome is said clause by clause from what the service counted; nothing is worked out here", () => {
  setLocale("en");
  const result = {
    calls: 2, max_calls: 3, model: "fake-drafter-1", prompt_version: "rule_drafter.v1",
    drafted: [{ id: "reqrule:0123456789ab-m1", clause: "R1.1" }], covered: [{ clause: "R2.1", by: "reqrule:0123456789ab-a" }],
    dropped: [{ clause: "R4.2", said: "made-up words", reason: "The quote is not word for word in the clause", quotes_model: true }],
    refused: [{ clause: "R2.3", reason: "\"dose_mod\" is not in the vocabulary", near: ["dose_mode"], quotes_model: true }],
    questions: [{ clause: "R12.2", item: "reqrule:0123456789ab-m1" }], failed: [], empty: ["R7.1"],
  };
  const lines = draftSummary(result);
  assert.match(lines.head, /1 drafted/);
  assert.match(lines.head, /2 of at most 3 model calls/);
  assert.deepEqual(lines.notes.map((n) => n.kind), ["covered", "dropped", "refused", "question", "empty"]);
  assert.match(lines.notes.find((n) => n.kind === "refused").text, /dose_mode/);
  assert.match(lines.notes.find((n) => n.kind === "dropped").text, /R4\.2/);
  assert.equal(lines.notes.find((n) => n.kind === "dropped").fromModel, true);   // the model's words are shown as the model's
  setLocale("zh");
  assert.ok(draftSummary(result).head);
  assert.deepEqual(parseClauses(" R1.1, R1.2  R2.1,,"), ["R1.1", "R1.2", "R2.1"]);
  assert.deepEqual(parseStates("pump_state_map.pump_state"), { type: "pump_state_map", column: "pump_state" });
  assert.equal(parseStates(""), null);
  setLocale("en");
});

test("clauses a reply cut off at the model's output limit did not reach are named, apart from clauses with nothing to draft", () => {
  for (const lang of ["en", "zh"]) {
    setLocale(lang);
    const lines = draftSummary({ drafted: [], calls: 1, max_calls: 3, failed: [], empty: ["R7.1"], not_returned: ["R1.3", "R2.1"] });
    assert.deepEqual(lines.notes.map((n) => n.kind), ["empty", "not_returned"]);
    const cut = lines.notes.find((n) => n.kind === "not_returned");
    assert.match(cut.text, /R1\.3/);
    assert.match(cut.text, /R2\.1/);
    assert.equal(cut.fromModel, false);
  }
  setLocale("en");
});

test("Draft with AI sits in the Rule items panel beside propose, for a builder on a confirmed document only", () => {
  const confirmed = { id: "document:1", state: "confirmed" };
  assert.deepEqual(panelActions({ role: "builder" }, confirmed), { propose: true, draft: true });
  assert.deepEqual(panelActions({ role: "builder" }, { ...confirmed, state: "checked" }), { propose: false, draft: false });
  assert.deepEqual(panelActions({ role: "viewer" }, confirmed), { propose: false, draft: false });
  assert.deepEqual(panelActions(null, confirmed), { propose: false, draft: false });
  const panel = readFileSync(new URL("./RuleItemsPanel.jsx", import.meta.url), "utf8");
  const actions = panel.slice(panel.indexOf("export function RuleItemsPanel"), panel.indexOf("function ItemCard"));
  assert.ok(actions.includes('t("documents.rules.propose")') && actions.includes('t("documents.draft.button")'), "both buttons in the panel's actions");
  assert.ok(actions.includes("panelActions(user, doc)"));
  assert.ok(panel.includes("draftRuleItems("), "the panel's form sends the draft");
  const page = readFileSync(new URL("./DocumentsPage.jsx", import.meta.url), "utf8");
  assert.ok(!page.includes("draftRuleItems") && !page.includes("DraftForm"), "not in the old tab spot");
  for (const lang of ["en", "zh"]) {
    setLocale(lang);
    assert.notEqual(t("documents.draft.button"), "documents.draft.button");
    assert.notEqual(t("documents.rules.propose"), "documents.rules.propose");
  }
  setLocale("en");
});

// The first-hour walk (2026-12-08): drafting asked for the vocabulary type by name. The confirmed vocabulary types the service lists
// (GET /api/workspace/rule-items/vocabularies) are a pick list, labelled in the page's language; typing a name stays as the last choice.
test("the vocabulary pick list labels each confirmed type in the page's language and keeps typing a name as the last choice", async () => {
  const { vocabularyOptions, TYPED_VOCABULARY } = await import("./ruleItemModel.js");
  const listed = [{ vocabulary: "term", labels: { en: "term", zh: "术语" } }, { vocabulary: "signal", labels: { en: "signal", zh: "signal" } }];
  setLocale("en");
  assert.deepEqual(vocabularyOptions(listed).map((o) => [o.value, o.label]), [["term", "term (术语)"], ["signal", "signal"], [TYPED_VOCABULARY, t("documents.draft.vocabularyTyped")]]);
  setLocale("zh");
  assert.deepEqual(vocabularyOptions(listed).map((o) => [o.value, o.label]), [["term", "术语（term）"], ["signal", "signal"], [TYPED_VOCABULARY, t("documents.draft.vocabularyTyped")]]);
  assert.notEqual(t("documents.draft.vocabularyTyped"), "documents.draft.vocabularyTyped");
  assert.deepEqual(vocabularyOptions([]).map((o) => o.value), [TYPED_VOCABULARY]);
  const panel = readFileSync(new URL("./RuleItemsPanel.jsx", import.meta.url), "utf8");
  const form = panel.slice(panel.indexOf("function DraftForm("), panel.indexOf("function", panel.indexOf("function DraftForm(") + 10));
  assert.match(form, /getRuleVocabularies/);
  assert.match(form, /vocabularyOptions\(/);
  assert.match(form, /<select/i);
  assert.match(form, /TYPED_VOCABULARY/);   // the typed name, when that choice is picked
});
