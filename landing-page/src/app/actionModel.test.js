import assert from "node:assert/strict";
import test from "node:test";

import { actionFits, actionPayload, actionProblem, emptyActionForm, emptyCondition, holds, opsFor, recordChangeText, recordStateText, rowKey, runPayload, runProblem } from "./actionModel.js";
import { notifyRecipient, choicesPayload } from "./actionModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("zh");   // these tests pin the Chinese wording; the English is in modelingEnglish.test.js

test("an action form needs a name, a property for an edit, and a value for each condition that takes one", () => {
  const form = emptyActionForm();
  assert.equal(form.kind, "edit");
  assert.equal(actionProblem(form), "要写行为的名字");
  assert.equal(actionProblem({ ...form, name: "改订单状态" }), "要选至少一个要改的属性");
  assert.equal(actionProblem({ ...form, name: "新建订单", kind: "create" }), "");   // a create may ask for the key alone
  assert.equal(actionProblem({ ...form, name: "删除订单", kind: "delete" }), "");
  const named = { ...form, name: "改订单状态", properties: ["状态码"] };
  assert.equal(actionProblem({ ...named, conditions: [{ ...emptyCondition(), column: "" }] }), "每个条件要选属性");
  assert.equal(actionProblem({ ...named, conditions: [{ column: "状态码", op: "eq", value: " " }] }), "条件要写取值，或者去掉这个条件");
  assert.equal(actionProblem({ ...named, conditions: [{ column: "金额", op: "empty", value: "" }] }), "");
  assert.equal(actionProblem(named), "");
});

test("the payload carries the kind, the conditions in the service's form, and no property for a delete or condition for a create", () => {
  const form = { ...emptyActionForm(), name: " 改金额 ", properties: ["金额"],
    conditions: [{ column: "状态码", op: "eq", value: " 1 " }, { column: "金额", op: "gt", value: "3000" }, { column: "客户编号", op: "in", value: "KH001，KH002, KH003、" }, { column: "备注", op: "empty", value: "x" }] };
  assert.deepEqual(actionPayload("order", form), {
    name: "改金额", type: "order", kind: "edit", description: "", properties: ["金额"],
    conditions: [{ column: "状态码", op: "eq", value: "1" }, { column: "金额", op: "gt", value: "3000" }, { column: "客户编号", op: "in", value: ["KH001", "KH002", "KH003"] }, { column: "备注", op: "empty" }], form: {},
  });
  assert.deepEqual(actionPayload("order", { ...form, kind: "delete" }).properties, []);
  assert.deepEqual(actionPayload("order", { ...form, kind: "create" }).conditions, []);
  assert.deepEqual(actionPayload("order", { ...form, submitters: [3, 5] }).submitters, [3, 5]);
});

test("a property offers the operators that make sense for it", () => {
  assert.deepEqual(opsFor({ type: "integer", enum: false }), ["eq", "ne", "gt", "ge", "lt", "le", "in", "empty", "not_empty"]);
  assert.deepEqual(opsFor({ type: "date", enum: false }), ["eq", "ne", "gt", "ge", "lt", "le", "in", "empty", "not_empty"]);
  assert.deepEqual(opsFor({ type: "text", enum: false }), ["eq", "ne", "in", "empty", "not_empty"]);
  assert.deepEqual(opsFor({ type: "integer", enum: true }), ["eq", "ne", "in", "empty", "not_empty"]);   // a code is a meaning, not an amount
});

test("a row's key comes from the key columns only", () => {
  const columns = [{ column: "订单号", key: true }, { column: "金额", key: false }, { column: "状态码", key: false }];
  assert.deepEqual(rowKey(columns, ["DD1", "10", "1"]), { key: { 订单号: "DD1" }, text: "DD1" });
});

test("a record that undoes another says which, after its state", () => {
  assert.equal(recordStateText({ state: "pending", undo_of: 7 }), "等批准（撤销 #7）");
  assert.equal(recordStateText({ state: "approved", undo_of: 7 }), "已批准（撤销 #7）");
  assert.equal(recordStateText({ state: "approved" }), "已批准");
});

test("a pending record whose data moved says so", () => {
  assert.equal(recordStateText({ state: "pending", stale: false }), "等批准");
  assert.equal(recordStateText({ state: "pending", stale: true }), "等批准（数据已变）");
  assert.equal(recordStateText({ state: "needs_look" }), "需再看");
});

test("an action is offered only on rows that meet all its conditions, and a create on none", () => {
  const columns = [{ column: "订单号" }, { column: "状态码" }, { column: "金额" }, { column: "客户编号" }];
  const action = { kind: "edit", conditions: [{ column: "状态码", op: "eq", value: "1" }, { column: "金额", op: "gt", value: "3000" }, { column: "客户编号", op: "in", value: ["KH001", "KH002"] }] };
  assert.equal(actionFits(action, columns, ["DD1", "1", "4600", "KH001"]), true);
  assert.equal(actionFits(action, columns, ["DD2", "1", "2080", "KH001"]), false);   // 2080 is not more than 3000 (as numbers, not as text)
  assert.equal(actionFits(action, columns, ["DD3", "1", "4600", "KH009"]), false);
  assert.equal(actionFits(action, columns, ["DD4", "0", "4600", "KH001"]), false);
  assert.equal(actionFits({ kind: "edit", conditions: [{ column: "客户编号", op: "empty" }] }, columns, ["DD5", "1", "1", ""]), true);
  assert.equal(actionFits({ kind: "edit", conditions: [{ column: "客户编号", op: "ne", value: "KH001" }] }, columns, ["DD5", "1", "1", null]), true);
  assert.equal(actionFits({ kind: "edit", conditions: [] }, columns, ["DD2", "0"]), true);
  assert.equal(actionFits({ kind: "create", conditions: [] }, columns, ["DD2", "0"]), false);   // a create is run from the type, not on an object
});

test("running a create sends the key apart from the values; a delete sends no values and needs a reason", () => {
  const create = { kind: "create", parameters: [{ column: "订单号", key: true }, { column: "金额", key: false }] };
  assert.deepEqual(runPayload(create, { 订单号: " DD9 ", 金额: "10" }), { key: { 订单号: "DD9" }, params: { 金额: "10" } });
  assert.equal(runProblem(create, { 订单号: "DD9", 金额: " " }, ""), "每一项都要填");
  assert.equal(runProblem(create, { 订单号: "DD9", 金额: "10" }, ""), "");
  const drop = { kind: "delete", parameters: [] };
  assert.deepEqual(runPayload(drop, {}), { params: {} });
  assert.equal(runProblem(drop, {}, " "), "删除要写理由");
  assert.equal(runProblem(drop, {}, "客户撤单"), "");
  assert.deepEqual(runPayload({ kind: "edit", parameters: [{ column: "状态码" }] }, { 状态码: "0" }), { params: { 状态码: "0" } });
});

test("a create or a delete record reads as what it does, an edit as before → after", () => {
  assert.equal(recordChangeText({ kind: "create", change_text: "新建：金额 1200", before_text: "（还没有）", after_text: "金额 1200" }), "新建：金额 1200");
  assert.equal(recordChangeText({ kind: "delete", change_text: "删除：金额 1", before_text: "金额 1", after_text: "（删除）" }), "删除：金额 1");
  assert.equal(recordChangeText({ kind: "edit", before_text: "状态码 生产中", after_text: "状态码 已交付" }), "状态码 生产中 → 状态码 已交付");
  assert.equal(recordChangeText({ before_text: "a", after_text: "b" }), "a → b");
  assert.equal(recordChangeText({ kind: "chain", change_text: "1. 订单 1 个，改成 交付天数 40；2. 售后工单 2 个，改成 处理状态 已关闭", before_text: "交付天数 36", after_text: "交付天数 40" }), "1. 订单 1 个，改成 交付天数 40；2. 售后工单 2 个，改成 处理状态 已关闭");
});

test("a notice recipient from the form is whole or nothing", () => {
  assert.deepEqual(notifyRecipient({ kind: "attr", column: "客户编号", attr: " 负责客户 " }), { kind: "attr", column: "客户编号", user_attr: "负责客户" });
  assert.deepEqual(notifyRecipient({ kind: "via", relation: "order_customer", column: "城市", attr: "城市" }), { kind: "via", relation: "order_customer", column: "城市", user_attr: "城市" });
  assert.equal(notifyRecipient({ kind: "via", relation: "", column: "城市", attr: "城市" }), null);
  assert.equal(notifyRecipient({ kind: "attr", column: "", attr: "部门" }), null);
});

test("only whole choices of a written property are sent", () => {
  const form = { properties: ["客户编号"], choices: { 客户编号: { type: "customer", column: " 客户编号 " }, 金额: { type: "customer", column: "x" }, 数量: { type: "", column: "y" } } };
  assert.deepEqual(choicesPayload(form), { 客户编号: { type: "customer", column: "客户编号" } });
  assert.deepEqual(choicesPayload({ properties: [], choices: undefined }), {});
});

test("a condition reads numbers the way the service does (found in the review of R12a)", () => {
  assert.equal(holds({ op: "eq", value: "1000" }, "1e3"), false);   // written that way it is text, not 1000
  assert.equal(holds({ op: "eq", value: "1000" }, "1000.0"), true);
  assert.equal(holds({ op: "eq", value: "-7" }, "-007"), false);   // a leading zero keeps a code a code
  assert.equal(holds({ op: "in", value: ["16"] }, "0x10"), false);
  assert.equal(holds({ op: "gt", value: "5" }, "abc"), false);   // not a number: not more than 5
  assert.equal(holds({ op: "gt", value: "2026-01-01" }, "2026-03-20"), true);   // dates compare as written
});

test("long numbers keep every digit, as the service keeps them", () => {
  assert.equal(holds({ op: "eq", value: "123456789012345678" }, "123456789012345679"), false);
  assert.equal(holds({ op: "eq", value: "12.50" }, "12.5"), true);
  assert.equal(holds({ op: "eq", value: "-0.0" }, "0"), true);
});

import { NOTICE_WHENS, emptyNoticeCondition, noticeForm, noticePayload, noticeProblem, noticeRunText } from "./actionModel.js";

test("notice settings start from what is saved: the channel (in the app when none) and the conditions as form rows", () => {
  assert.deepEqual(noticeForm(undefined), { channel: "in_app", when: "approved", conditions: [] });
  const notify = { recipients: [{ kind: "attr", column: "region", user_attr: "region" }], channel: "both",
    conditions: [{ column: "grade", op: "in", value: ["A", "B"] }, { aggregate: { relation: "order_line", fn: "count", column: null }, op: "gt", value: 3 }] };
  assert.deepEqual(noticeForm(notify).conditions, [
    { kind: "column", column: "grade", op: "in", value: "A, B" },
    { kind: "aggregate", relation: "order_line", fn: "count", column: "", op: "gt", value: "3" },
  ]);
});

test("saving notice settings sends all four parts; a count has no column and an aggregate compares with a number", () => {
  const notify = { recipients: [{ kind: "attr", column: "region", user_attr: "region" }], channel: "in_app", conditions: [] };
  const form = { channel: "email", conditions: [
    { kind: "column", column: "grade", op: "in", value: "A, B" },
    { kind: "column", column: "note", op: "empty", value: "x" },
    { kind: "aggregate", relation: "order_line", fn: "count", column: "qty", op: "gt", value: " 3 " },
    { kind: "aggregate", relation: "order_line", fn: "sum", column: "qty", op: "le", value: "12.5" },
  ] };
  assert.deepEqual(noticePayload("raise_grade", notify, form), {
    action: "raise_grade", recipients: notify.recipients, channel: "email", conditions: [
      { column: "grade", op: "in", value: ["A", "B"] },
      { column: "note", op: "empty" },
      { aggregate: { relation: "order_line", fn: "count", column: null }, op: "gt", value: 3 },
      { aggregate: { relation: "order_line", fn: "sum", column: "qty" }, op: "le", value: 12.5 },
    ],
  });
  assert.deepEqual(noticePayload("raise_grade", notify, { channel: "in_app", conditions: [] }, []).recipients, []);
});

test("notice settings with a half-filled condition are not sent, and say what is missing", () => {
  assert.equal(noticeProblem({ channel: "in_app", conditions: [] }), "");
  assert.ok(noticeProblem({ conditions: [emptyNoticeCondition("column")] }));
  assert.ok(noticeProblem({ conditions: [emptyNoticeCondition("aggregate")] }));
  assert.ok(noticeProblem({ conditions: [{ ...emptyNoticeCondition("aggregate"), relation: "order_line", fn: "sum", value: "3" }] }));   // a sum needs its column
  assert.ok(noticeProblem({ conditions: [{ ...emptyNoticeCondition("aggregate"), relation: "order_line", value: "many" }] }));
  assert.equal(noticeProblem({ conditions: [{ ...emptyNoticeCondition("aggregate"), relation: "order_line", value: "-2" }] }), "");
});

test("a notice run reads as its outcome, then whom it reached or skipped", () => {
  setLocale("en");
  try {
    assert.equal(noticeRunText({ outcome: "sent", counts: { in_app_sent: 2, skipped_no_access: 1, email_sent: 0 } }), "Sent: 2 notified in the app, 1 skipped: no access");
    assert.equal(noticeRunText({ outcome: "condition_false", counts: {} }), "Condition false, nobody notified");
    assert.equal(noticeRunText({ outcome: "nobody", counts: { skipped_no_address: 1 } }), "Nobody notified: 1 skipped: no e-mail address");
    assert.equal(noticeRunText({ outcome: "not_evaluated", reason: "The row is gone" }), "Not evaluated · The row is gone");
  } finally {
    setLocale("zh");
  }
});

import { emailQueuedText } from "./actionModel.js";

test("an approval says how many e-mails it queued, in both languages, and nothing when none or when the service does not say", () => {
  assert.equal(emailQueuedText({ state: "approved", email_queued: 2 }), "邮件已排队（2）");
  assert.equal(emailQueuedText({ state: "approved", email_queued: 0 }), "");
  assert.equal(emailQueuedText({ state: "approved", email_queued: null }), "");   // a condition the approver cannot read: the number would say whether it held
  assert.equal(emailQueuedText(undefined), "");
  setLocale("en");
  try {
    assert.equal(emailQueuedText({ email_queued: 3 }), "E-mail queued (3)");
  } finally {
    setLocale("zh");
  }
});

test("the notice says when it goes: after approval unless the action says otherwise, or when an agent's request is received, or both", () => {
  assert.deepEqual(NOTICE_WHENS, ["approved", "received", "both"]);
  assert.equal(noticeForm({ channel: "in_app", when: "both", conditions: [] }).when, "both");
  assert.equal(noticeForm({ channel: "in_app", conditions: [] }).when, "approved");   // an action saved before `when` goes at approval
  const notify = { recipients: [], channel: "in_app", conditions: [] };
  assert.equal(noticePayload("raise_grade", notify, { channel: "in_app", when: "received", conditions: [] }).when, "received");
  assert.equal("when" in noticePayload("raise_grade", notify, { channel: "in_app", conditions: [] }), false);   // a form without it leaves the one on file
});

test("a run told at receipt says so in its line, one told at approval reads as before", () => {
  const run = { outcome: "sent", counts: { in_app_sent: 1 } };
  setLocale("en");
  try {
    assert.equal(noticeRunText({ ...run, trigger: "approved" }), noticeRunText(run));
    assert.match(noticeRunText({ ...run, trigger: "received" }), /^Received: Sent: /);
  } finally {
    setLocale("zh");
  }
});
