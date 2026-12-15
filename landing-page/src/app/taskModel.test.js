import assert from "node:assert/strict";
import test from "node:test";

import { anyRunning, askTaskView, durationText, taskRow } from "./taskModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("zh");   // these tests assert the Chinese words; the English ones are in english.test.js

const draft = (extra) => ({ kind: "draft", id: "abc", title: "订单.xlsx", state: "done", at: "2026-11-13T10:00:00+00:00", ended_at: "2026-11-13T10:01:30+00:00", ...extra });
const upload = (extra) => ({ kind: "upload", id: "订单@2", title: "订单", state: "done", at: "2026-11-13T10:00:00+00:00", who: "小王", mode: "update_by_key", version: 2, rows: 163, created_version: true, changes: { changed: 2, added: 3, unchanged: 1 }, ...extra });

test("durations read in minutes and seconds, and a missing end reads as nothing", () => {
  assert.equal(durationText("2026-11-13T10:00:00+00:00", "2026-11-13T10:01:30+00:00"), "1 分 30 秒");
  assert.equal(durationText("2026-11-13T10:00:00+00:00", "2026-11-13T10:00:05+00:00"), "5 秒");
  assert.equal(durationText("2026-11-13T10:00:00+00:00", null), "");
});

test("a modelling job says how long it took, why it failed, or that the restart cut it off", () => {
  assert.deepEqual([taskRow(draft()).kind, taskRow(draft()).state, taskRow(draft()).text, taskRow(draft()).bad], ["起草本体", "完成", "用了 1 分 30 秒", false]);
  const failed = taskRow(draft({ state: "failed", error: "建模时出错：x" }));
  assert.deepEqual([failed.state, failed.text, failed.bad], ["失败", "建模时出错：x", true]);
  const cut = taskRow(draft({ state: "interrupted", ended_at: null }));
  assert.deepEqual([cut.state, cut.bad], ["中断", true]);
  assert.equal(taskRow(draft({ state: "running", ended_at: null })).text, "");
});

test("an upload says what it did in the version list's words, and a skipped update is plain", () => {
  const made = taskRow(upload());
  assert.deepEqual([made.kind, made.href, made.who, made.text, made.bad], ["上传数据集", "#/datasets/%E8%AE%A2%E5%8D%95/versions", "小王", "按主键更新：改 2，增 3，未变 1，第 2 版", false]);
  assert.equal(taskRow(draft()).href, null);   // a modelling run belongs to the earlier screen: the team app does not link into it
  assert.equal(taskRow(upload({ created_version: false, version: null, rows: null })).text, "按主键更新：没有变化，没有新版本");
  assert.equal(taskRow(upload({ created_version: false, mode: "overwrite", version: null, rows: null })).text, "覆盖：内容和当前版本完全一样，没有新版本");
  assert.equal(taskRow(upload({ mode: "overwrite", rows: 160, version: 4, changes: { replaced_rows: 163, same_as: 1 } })).text, "覆盖：原 163 行，现 160 行，内容同第 1 版，第 4 版");
  const gone = taskRow(upload({ mode: "deleted", created_version: false, version: null, rows: null, changes: { versions: 2, rows: 163 } }));
  assert.deepEqual([gone.text, gone.href], ["已删除，原有 2 个版本、163 行", null]);
  assert.equal(taskRow(upload({ mode: "new", version: 1, rows: 160, changes: { changed: 0, added: 160, unchanged: 0 } })).text, "新建：160 行，第 1 版");
  assert.equal(taskRow(upload({ mode: "overwrite", version: 3, rows: 2, changes: { replaced_rows: 160 } })).text, "覆盖：原 160 行，现 2 行，第 3 版");
});

test("the list keeps refreshing only while something is running", () => {
  assert.equal(anyRunning([draft(), upload()]), false);
  assert.equal(anyRunning([draft({ state: "running" })]), true);
});

test("a suggestion task lists what the model proposed and what the checks dropped, and fails with the model's reason", () => {
  const done = taskRow({ kind: "suggest", id: "task:suggest:x", title: "订单、客户", state: "done", at: "2026-11-14T10:00:00+00:00", who: "Ann", proposed: [{ id: "order", name: "订单" }], rejected: [{ name: "客户", reason: "主键重复" }] });
  assert.deepEqual([done.kind, done.href, done.text], ["建议对象类型", "#/types", "提议了 订单，都是模型草稿；没通过检查的：客户"]);
  assert.equal(taskRow({ kind: "suggest", id: "y", title: "订单", state: "failed", at: "2026-11-14T10:00:00+00:00", error: "模型请求失败" }).text, "模型请求失败");
});

test("a question run in the background shows how far it is, then its steps, and opens its answer", () => {
  const ask = (extra) => ({ kind: "ask", id: "ask:3", title: "买过电机的客户有多少？", state: "running", at: "2026-12-15T10:00:00+00:00", ended_at: null, done: 0, current: null, question_id: null, error: null, ...extra });
  assert.deepEqual([taskRow(ask()).kind, taskRow(ask()).state, taskRow(ask()).text, taskRow(ask()).href], ["后台提问", "进行中", "正在开始", null]);
  assert.equal(taskRow(ask({ done: 1, current: 2 })).text, "已做完 1 步，正在做第 2 步");
  const done = taskRow(ask({ state: "done", done: 3, question_id: 9 }));
  assert.deepEqual([done.state, done.text, done.href], ["完成", "共 3 步", "#/qa/9"]);
  const held = taskRow(ask({ state: "withheld", done: 3 }));
  assert.deepEqual([held.state, held.href, held.bad], ["不显示", null, false]);
  assert.deepEqual([taskRow(ask({ state: "failed", error: "没有可用的模型" })).text, taskRow(ask({ state: "interrupted" })).bad], ["没有可用的模型", true]);
});

test("a question in the background is shown on the Q&A page by how far it is, and opens its answer when done", () => {
  const ask = (extra) => ({ id: 3, state: "running", question: "q", done: 0, current: null, question_id: null, error: null, ...extra });
  assert.deepEqual(askTaskView(ask({ done: 1, current: 2 })), { text: "已做完 1 步，正在做第 2 步", bad: false, running: true, href: null });
  assert.deepEqual(askTaskView(ask({ state: "done", done: 3, question_id: 9 })), { text: "共 3 步", bad: false, running: false, href: "#/qa/9" });
  assert.deepEqual(askTaskView(ask({ state: "withheld", done: 3 })).href, null);
  assert.equal(askTaskView(ask({ state: "failed", error: "没有可用的模型" })).bad, true);
});
