import assert from "node:assert/strict";
import test from "node:test";

import { setLocale } from "./i18n/index.js";
import { chatTurn, staleCauses, threadLine, threadPayload, turnTag } from "./threadModel.js";

setLocale("en");

test("a thread line names its first question, who started it, its turns and when it moved", () => {
  const line = threadLine({ id: 3, question: "How many orders?", started_by: "Ann", turns: 2, last_at: "x", may_delete: true }, (x) => `at ${x}`);
  assert.deepEqual(line, { id: 3, question: "How many orders?", meta: "Ann · 2 turns · at x", mayDelete: true });
  assert.equal(threadLine({ id: 4, turns: 1, may_delete: false }, () => "").meta, "1 turn");
});

test("each turn says how it is shown to this reader", () => {
  assert.equal(turnTag({ shown: "kept" }), "");
  assert.equal(turnTag({ shown: "kept", kept_for: "Ann" }), "As Ann saw it");
  assert.equal(turnTag({ shown: "again" }), "Worked out for you");
  assert.equal(turnTag({ shown: "hidden" }), "Not visible to you");
});

test("a hidden turn becomes a withheld card with only its reason and question, never an answer", () => {
  const turn = chatTurn({ n: 1, question_id: 9, question: "q", asked_by: "Ann", asked_at: "t", shown: "hidden", hidden: true, reason: "Not visible to you: …", answer: { total: 36 } });
  assert.deepEqual(turn.record, { withheld: { types: [] }, reason: "Not visible to you: …", question: "q", asked_at: "t", status: null });
  assert.equal(turn.meta, "Ann · Not visible to you");
  assert.equal(turn.text, "q");
  const shown = chatTurn({ n: 2, question_id: 10, question: "q2", asked_by: "Vera", shown: "again", status: "answered", answer: { total: 11 } });
  assert.equal(shown.record.answer.total, 11);
  assert.equal(shown.record.id, 10);
});

test("a definition that went back is said with its cause; one confirmed again is left to the answer's own note", () => {
  const causes = staleCauses({ changed: [{ name: "Order", state: "needs_look", stale_word: "definition changed" }, { name: "Customer", state: "confirmed" }, { name: "View", state: "needs_look" }] });
  assert.deepEqual(causes, ["Stale: Order changed (definition changed)", "Stale: View changed"]);
});

test("an ask in a thread starts one or continues it", () => {
  assert.deepEqual(threadPayload("q"), { question: "q", thread: "new" });
  assert.deepEqual(threadPayload("q", 4, "desk"), { question: "q", thread: 4, profile: "desk" });
});
