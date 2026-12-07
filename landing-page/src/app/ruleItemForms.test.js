// C1: the rule item forms on a document's page, held against what the service answered (tests/fixtures/dosing/page-c1.json, which
// tests/test_rule_items_page.py checks against the service itself). `page` is what the page sends from a form; `service` is what came back.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { setLocale } from "./i18n/index.js";
import { choosePayload, clauseSentences, confirmPayload, itemCard, noFormPayload, proposalPayload, refusalField } from "./ruleItemModel.js";

const { page, service } = JSON.parse(readFileSync(new URL("../../../tests/fixtures/dosing/page-c1.json", import.meta.url), "utf8"));
const VIEWER = { id: 9, display_name: "Vera", role: "viewer" };

test("an item proposed in the page is the request the service took, and shows drafted with its use check and who put it forward", () => {
  setLocale("en");
  assert.deepEqual(proposalPayload(page.propose.form), page.propose.payload);
  const answer = service.propose.answer;
  const card = itemCard(answer, service.users.ann);
  assert.equal(card.level.key, "drafted");
  assert.equal(card.level.word, "Drafted");
  assert.match(card.level.note, /validated by use/);   // its own level, held lower by what it reads (not yet confirmed)
  assert.equal(card.useCheck.status, "passed");
  assert.equal(card.useCheck.word, "Use check passed");
  assert.deepEqual(card.useCheck.lines.map((l) => l.says), answer.use_check.conditions.map((c) => c.says));
  assert.equal(card.proposedBy, "Put forward by Ann");
  assert.deepEqual(card.problems, answer.problems);   // what holds it back, in the service's words
  assert.equal(card.confirm.may, false);
  setLocale("zh");
  const zh = itemCard(answer, service.users.ann);
  assert.notEqual(zh.level.word, "Drafted");
  assert.notEqual(zh.useCheck.word, "Use check passed");
  setLocale("en");
});

test("the proposer and a token can't confirm it, as the service refuses both; another builder signed in can", () => {
  setLocale("en");
  const { ann_view: annView, bob_view: bobView } = service.confirm;
  assert.deepEqual([service.confirm.proposer.status, service.confirm.token.status], [403, 403]);   // the service is the authority; the page only mirrors it
  const byAnn = itemCard(annView, service.users.ann);
  assert.equal(byAnn.confirm.may, false);
  assert.equal(byAnn.confirm.why, "You put it forward: someone else confirms it.");
  const byToken = itemCard(bobView, service.users.bob_token);
  assert.equal(byToken.confirm.may, false);
  assert.match(byToken.confirm.why, /signed in/);
  assert.equal(itemCard(bobView, VIEWER).confirm.may, false);
  const byBob = itemCard(bobView, service.users.bob);
  assert.equal(byBob.confirm.may, true);
  assert.equal(byBob.whoCanConfirm, "Who can confirm: Bob, Carl, 管理员");
  assert.deepEqual(confirmPayload(bobView, []), service.confirm.payload);
  const done = itemCard(service.confirm.answer, service.users.bob);
  assert.equal(done.level.key, "confirmed");
  assert.equal(done.confirmedBy, "Confirmed by Bob");
  assert.equal(done.confirm.may, false);
});

test("an open question must be answered before confirming; the answered keys go with it", () => {
  setLocale("en");
  const item = { ...service.confirm.bob_view, questions: [{ key: "near:dose-mode|dose_mode", kind: "near_miss", terms: ["dose-mode", "dose_mode"], says: "one character apart" }] };
  const card = itemCard(item, service.users.bob);
  assert.deepEqual(card.confirm.questions, [{ key: "near:dose-mode|dose_mode", says: "one character apart" }]);
  assert.equal(confirmPayload(item, []), null);   // not sent until every question is answered
  assert.deepEqual(confirmPayload(item, ["near:dose-mode|dose_mode"]).answered, ["near:dose-mode|dose_mode"]);
});

test("a choice between written readings is sent as the page shows it, and the item then says who picked", () => {
  setLocale("en");
  const before = itemCard(service.choose.before, service.users.bob);
  assert.equal(before.readings.length, 2);
  assert.deepEqual(before.readings.map((r) => r.says), service.choose.before.readings.map((r) => r.says));
  assert.equal(before.picked, "");
  assert.equal(before.mayPick, true);
  assert.deepEqual(choosePayload(service.choose.before, page.choose.reading), service.choose.payload);
  const after = itemCard(service.choose.after, service.users.bob);
  assert.equal(after.picked, "Reading 2 picked by Bob");
  assert.deepEqual(after.readings.map((r) => r.chosen), [false, true]);
  assert.equal(itemCard(service.choose.before, VIEWER).mayPick, false);
  assert.equal(after.pickLabel, "Pick this reading");
  assert.equal(itemCard({ ...service.choose.after, state: "confirmed" }, service.users.bob).pickLabel, "Pick this reading (sends it back for review)");   // a change like any other
});

test("a sentence that fits no form raises a question instead: drafted, its use check skipped", () => {
  setLocale("en");
  assert.deepEqual(noFormPayload(page.no_form.form, page.no_form.note), page.no_form.payload);
  assert.equal(noFormPayload(page.no_form.form, "  "), null);
  const card = itemCard(service.no_form.answer, service.users.ann);
  assert.equal(card.level.key, "drafted");
  assert.equal(card.useCheck.status, "skipped");
  assert.deepEqual(card.confirm.questions.map((q) => q.key), ["no_form"]);
});

test("each refusal of the service shows at the field it is about, in English and in Chinese", () => {
  page.refusals.forEach((r, n) => {
    setLocale(r.lang);
    assert.deepEqual(proposalPayload(r.form), r.payload, r.about);
    assert.equal(service.refusals[n].status, 400, r.about);
    assert.equal(refusalField(service.refusals[n].error, r.form), r.field, `${r.about} (${r.lang}): ${service.refusals[n].error}`);
  });
  setLocale("en");
  assert.equal(refusalField("Something else went wrong", page.propose.form), "form");
});

test("a passage offers its sentences to quote, split where the service splits a clause", () => {
  assert.deepEqual(clauseSentences("R1.2 When the flow rate is above 5.5 L/h, enter Dosing. Then wait! 再看。好"), ["R1.2 When the flow rate is above 5.5 L/h, enter Dosing.", "Then wait!", "再看。", "好"]);
  assert.deepEqual(clauseSentences(""), []);
});
