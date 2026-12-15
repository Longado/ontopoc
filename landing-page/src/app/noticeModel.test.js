import assert from "node:assert/strict";
import test from "node:test";
import { noticeLink } from "./noticeModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("zh");   // these tests assert the Chinese words; the English ones are in english.test.js

test("a notice about a definition that went back links to it: to confirm it when this person may, else only to open it", () => {
  assert.deepEqual(noticeLink({ definition: { kind: "type", id: "order", state: "needs_look", can_confirm: true } }), { href: "#/types/order/props", label: "去确认" });
  assert.deepEqual(noticeLink({ definition: { kind: "meaning", id: "order", column: "状态码", state: "needs_look", can_confirm: false } }), { href: "#/types/order/props", label: "打开看看" });
  assert.equal(noticeLink({ definition: { kind: "relation", id: "order_customer", can_confirm: true } }).href, "#/relations/order_customer");
  assert.equal(noticeLink({ definition: { kind: "view", id: "order", can_confirm: false } }).href, "#/types/order/views");
  assert.equal(noticeLink({ definition: { kind: "pipeline", id: "清洗订单", can_confirm: true } }).href, `#/pipelines/${encodeURIComponent("清洗订单")}/confirm`);
});

test("a notice from an action carries no link", () => {
  assert.equal(noticeLink({ action: "改交付天数", record: 3, text: "…" }), null);
  assert.equal(noticeLink({ action: "改交付天数", record: 3, definition: null }), null);
});

import { channelText, countsText } from "./noticeModel.js";

test("a notice from a watch links to the watch", () => {
  const link = noticeLink({ watch: { id: 4, name: "未完成订单" }, action: null, record: null });
  assert.equal(link.href, "#/watches/4");
  assert.match(link.label, /未完成订单/);
});

test("counts read only what is above zero, and channels have words", () => {
  setLocale("en");
  try {
    assert.equal(countsText({ in_app_sent: 1, email_sent: 2, email_failed: 0 }), "1 notified in the app, 2 e-mails sent");
    assert.equal(countsText(null), "");
    assert.equal(channelText("both"), "In the app and by e-mail");
  } finally {
    setLocale("zh");
  }
});

test("a notice from an action whose text has a button links to the object on its type's objects tab, worded as the button", () => {
  assert.deepEqual(noticeLink({ action: "改交付天数", record: 3, link: { label: "打开订单", type: "order", q: "DD1" } }), { href: "#/types/order/objects?q=DD1", label: "打开订单" });
});

test("a notice that a question run in the background has ended opens its answer, and links nowhere when the result is not shown", () => {
  assert.deepEqual(noticeLink({ ask: { task: 3, state: "done", question_id: 9 } }), { href: "#/qa/9", label: "打开看答案" });
  assert.equal(noticeLink({ ask: { task: 3, state: "withheld", question_id: null } }), null);
});
