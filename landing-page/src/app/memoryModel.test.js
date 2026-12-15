import assert from "node:assert/strict";
import test from "node:test";

import { setLocale } from "./i18n/index.js";
import { actionsFor, againstForm, againstPayload, countsText, decisionPayload, groups, logLine, rivalOf, stateText } from "./memoryModel.js";

setLocale("en");

const item = (state, more = {}) => ({ id: 4, version: 2, kind: "knowledge", about: "order desk", text: "x", state, may_edit: true, ...more });

test("the list is grouped by what a person does with each item", () => {
  const by = groups([item("candidate"), item("conflict"), item("confirmed"), item("rejected"), item("superseded"), item("candidate")]);
  assert.deepEqual([by.candidate.length, by.conflict.length, by.confirmed.length, by.closed.length], [2, 1, 1, 2]);
});

test("a confirmed item names who confirmed it and the document version, and says when that document moved on", () => {
  const confirmed = item("confirmed", { confirmed_by: "Bob", against: { kind: "dataset", name: "orders", version: 3, current: 3, stale: false }, stale: false });
  assert.equal(stateText(confirmed), "Confirmed by Bob against orders, version 3");
  const moved = { ...confirmed, stale: true, against: { ...confirmed.against, current: 4 } };
  assert.match(stateText(moved), /that document is at version 4 now, so the note is not used/);
  assert.equal(stateText(item("conflict")), "Held for a decision");
});

test("a confirmation names a document and its version, or nothing is sent", () => {
  assert.equal(againstPayload({ kind: "dataset", name: "", version: "3" }), null);
  assert.equal(againstPayload({ kind: "dataset", name: "orders", version: "0" }), null);
  assert.deepEqual(againstPayload({ kind: "dataset", name: " orders ", version: "3" }), { dataset: "orders", version: 3 });
  assert.deepEqual(againstPayload({ kind: "convention", name: "lab", version: "2" }), { element: "convention:lab", version: 2 });
  assert.deepEqual(againstPayload({ kind: "type", name: "objtype:order", version: "1" }), { element: "objtype:order", version: 1 });
  const candidate = item("candidate", { against_choices: [{ dataset: "orders", version: 5 }] });
  assert.deepEqual(againstForm(candidate), { kind: "dataset", name: "orders", version: "5" });
  assert.deepEqual(decisionPayload(candidate, "confirm", againstForm(candidate)), { id: 4, version: 2, decision: "confirm", against: { dataset: "orders", version: 5 } });
  assert.equal(decisionPayload(candidate, "confirm", againstForm(item("candidate"))), null);
  assert.deepEqual(decisionPayload(candidate, "reject", {}), { id: 4, version: 2, decision: "reject" });
});

test("what is offered: a viewer decides nothing, a builder decides by state, a stale confirmed item can be confirmed again", () => {
  assert.deepEqual(actionsFor(item("candidate"), false), ["edit"]);
  assert.deepEqual(actionsFor(item("candidate", { may_edit: false }), false), []);
  assert.deepEqual(actionsFor(item("candidate"), true), ["confirm", "reject", "edit"]);
  assert.deepEqual(actionsFor(item("conflict"), true), ["replace", "keep", "edit"]);
  assert.deepEqual(actionsFor(item("confirmed", { stale: false }), true), ["edit"]);
  assert.deepEqual(actionsFor(item("confirmed", { stale: true }), true), ["confirm", "edit"]);
  assert.deepEqual(actionsFor(item("rejected"), true), []);
});

test("the counts and the log lines read in English", () => {
  assert.equal(countsText({ candidate: 2, conflict: 1, confirmed: 3 }), "2 to check, 1 held, 3 confirmed");
  assert.equal(logLine({ action: "confirmed", who: "Bob" }), "Bob confirmed it");
  assert.equal(logLine({ action: "kept_existing", who: "Bob" }), "Bob kept the confirmed note");
});

test("a held item shows its rival's words with the model's mark when the model wrote them", () => {
  assert.equal(rivalOf(item("candidate")), null);
  const held = item("conflict", { conflicts_with: { id: 1, about: "order desk", text: "Counted once per order.", from_model: true } });
  assert.deepEqual(rivalOf(held), { text: "Counted once per order.", about: "order desk", from_model: true });
  const typed = item("conflict", { conflicts_with: { id: 1, about: "a", text: "Typed by a person." } });
  assert.equal(rivalOf(typed).from_model, false);
});
