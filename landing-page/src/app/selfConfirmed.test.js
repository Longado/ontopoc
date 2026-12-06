import assert from "node:assert/strict";
import test from "node:test";

import { basisConfirmedText, besideView } from "./qaModel.js";
import { confirmedByWho } from "./relationModel.js";
import { derivedConfirmedLine, stateLine } from "./typeModel.js";
import { setLocale } from "./i18n/index.js";

// A definition its own proposer confirmed (two-person confirmation off, or one person who can confirm) says so wherever the page names who confirmed it.
const byBob = { state: "confirmed", confirmed_by: "Bob", confirmed_at: "2026-11-14T08:30:00+00:00", confirmed_on: { 订单: 1 } };
const own = { ...byBob, confirmed_by: "Ann", self_confirmed: true };

test("a second person's confirmation reads as before, with no tag, in both languages", () => {
  setLocale("zh");
  assert.match(stateLine(byBob, "x"), /^Bob 于 .+ 确认，依据 订单 第 1 版$/);
  assert.match(basisConfirmedText(byBob), /^Bob 于 .+ 确认$/);
  setLocale("en");
  assert.match(stateLine(byBob, "x"), /^Confirmed by Bob on .+, based on 订单 v1$/);
  assert.match(basisConfirmedText(byBob), /^confirmed by Bob on [^(]+$/);
  assert.equal(basisConfirmedText({ kind: "type" }), "");
});

test("a self-confirmation carries the short tag on the type page's standing and on the answer card, in both languages", () => {
  setLocale("zh");
  assert.match(stateLine(own, "x"), /^Ann 于 .+ 确认，依据 订单 第 1 版（自己提出，没有第二个人）$/);
  assert.match(basisConfirmedText(own), /^Ann 于 .+ 确认（自己提出，没有第二个人）$/);
  setLocale("en");
  assert.match(stateLine(own, "x"), /^Confirmed by Ann on .+, based on 订单 v1 \(own proposal, no second person\)$/);
  assert.match(basisConfirmedText(own), /^confirmed by Ann on .+ \(own proposal, no second person\)$/);
  setLocale("zh");
});

test("the views beside an answer, the relations list and a derived property's confirmation history carry the tag only on a self-confirmation", () => {
  const record = { types: [{ name: "订单" }], answer: { total: 150 }, beside: { views: [{ all_rows: true, name: "订单", answer: { total: 150 } }, { id: "objview:a", name: "有效订单", confirmed_by: "Bob", answer: { total: 107 } }, { id: "objview:b", name: "大额订单", confirmed_by: "Ann", self_confirmed: true, answer: { total: 9 } }] } };
  const history = { confirmed_by: "Ann", confirmed_at: "2026-11-14T08:30:00+00:00", says: "count" };
  setLocale("zh");
  assert.equal(besideView(record).lines[0].by, "");
  assert.ok(!besideView(record).lines[1].by.includes("没有第二个人"));
  assert.ok(besideView(record).lines[2].by.endsWith("（自己提出，没有第二个人）"));
  assert.equal(confirmedByWho({ confirmed_by: "Bob" }), " · Bob 已确认");
  assert.equal(confirmedByWho({ confirmed_by: "Ann", self_confirmed: true }), " · Ann 已确认（自己提出，没有第二个人）");
  assert.equal(confirmedByWho({}), "");
  assert.match(derivedConfirmedLine(history), /^Ann 于 .+ 确认：count$/);
  assert.match(derivedConfirmedLine({ ...history, self_confirmed: true }), /^Ann（自己提出，没有第二个人） 于 .+ 确认：count$/);
  setLocale("en");
  assert.ok(!besideView(record).lines[1].by.includes("no second person"));
  assert.ok(besideView(record).lines[2].by.endsWith(" (own proposal, no second person)"));
  assert.equal(confirmedByWho({ confirmed_by: "Bob" }), " · confirmed by Bob");
  assert.equal(confirmedByWho({ confirmed_by: "Ann", self_confirmed: true }), " · confirmed by Ann (own proposal, no second person)");
  assert.match(derivedConfirmedLine({ ...history, self_confirmed: true }), /^Ann \(own proposal, no second person\) confirmed on .+: count$/);
  setLocale("zh");
});
