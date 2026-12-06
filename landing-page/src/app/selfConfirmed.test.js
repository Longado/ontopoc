import assert from "node:assert/strict";
import test from "node:test";

import { basisConfirmedText } from "./qaModel.js";
import { stateLine } from "./typeModel.js";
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
