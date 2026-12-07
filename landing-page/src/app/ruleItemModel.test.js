import assert from "node:assert/strict";
import test from "node:test";

import { setLocale } from "./i18n/index.js";
import { DOCUMENT_TABS, ruleItemLine } from "./ruleItemModel.js";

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
