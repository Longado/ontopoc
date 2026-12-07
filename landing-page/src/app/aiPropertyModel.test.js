import assert from "node:assert/strict";
import test from "node:test";
import { aiBadge, aiCallsText, aiPayload, aiProblem, aiRowsHiddenText, aiValuesText, emptyAiForm } from "./aiPropertyModel.js";
import { setLocale } from "./i18n/index.js";

const form = (over = {}) => ({ ...emptyAiForm(), name: "工单类别", english_name: "issue_class", prompt: "这张工单属于哪一类：$问题描述", choices: "质量缺陷\n其他", ...over });

test("an AI property asks for a name, a prompt that uses a column it may send, and an output type it can be held to", () => {
  setLocale("zh");
  assert.equal(aiProblem(form(), ["问题描述"]), "");
  assert.match(aiProblem(form({ prompt: "" }), ["问题描述"]), /提示/);
  assert.match(aiProblem(form({ prompt: "看一下 $负责工程师" }), ["问题描述"]), /负责工程师/);   // a column marked don't-send is not offered and not accepted
  assert.match(aiProblem(form({ choices: "只有一个" }), ["问题描述"]), /至少 2 个/);
  assert.match(aiProblem(form({ outputKind: "number", min: "5", max: "1" }), ["问题描述"]), /范围/);
  assert.equal(aiProblem(form({ outputKind: "number", min: "1", max: "5" }), ["问题描述"]), "");
});

test("the payload sends the prompt, the output type and the pass mark, never the model (the service records the one it uses)", () => {
  assert.deepEqual(aiPayload("ticket", form()), {
    type: "ticket", english_name: "issue_class", name: "工单类别", description: "", prompt: "这张工单属于哪一类：$问题描述",
    output: { kind: "choice", choices: ["质量缺陷", "其他"] }, min_match: 16,
  });
  assert.deepEqual(aiPayload("ticket", form({ outputKind: "number", min: "1", max: "5" })).output, { kind: "number", min: 1, max: 5 });
  assert.deepEqual(aiPayload("ticket", form({ outputKind: "text", maxChars: "40" })).output, { kind: "text", max_chars: 40 });
});

test("the badge says AI-generated everywhere, and while unconfirmed it is grey and says who can confirm", () => {
  setLocale("zh");
  assert.deepEqual(aiBadge({ ai_generated: true, state: "confirmed" }), { text: "AI 生成", grey: false, waiting: "" });
  const waiting = aiBadge({ ai_generated: true, state: "checked", confirmers: ["Bob"] });
  assert.equal(waiting.grey, true);
  assert.match(waiting.waiting, /等待确认/);
  assert.match(waiting.waiting, /Bob/);
  assert.equal(aiBadge({ state: "confirmed" }), null);
  setLocale("en");
  assert.equal(aiBadge({ ai_generated: true, state: "confirmed" }).text, "AI-generated");
  assert.match(aiBadge({ ai_generated: true, state: "checked", confirmers: ["Bob"] }).waiting, /waiting for confirmation \(who can confirm: Bob\)/);
  setLocale("zh");
});

test("stale values say which version they were worked out on and ask for a recompute", () => {
  setLocale("zh");
  assert.match(aiValuesText({ stale: true, computed_on: { 售后工单: 1 }, now: { 售后工单: 2 } }), /第 1 版.*重新计算/);
  assert.match(aiValuesText({ stale: false, computed_on: null }), /还没有计算/);
  assert.equal(aiValuesText({ stale: false, computed_on: { 售后工单: 2 }, now: { 售后工单: 2 } }), "");
});

test("before the press, the page says how many model calls a recompute and a retry of the failed rows would make", () => {
  setLocale("zh");
  assert.match(aiCallsText({ to_ask: 45, to_retry: 0 }), /问模型 45 次/);
  assert.match(aiCallsText({ to_ask: 0, to_retry: 0 }), /不会问模型/);
  assert.equal(aiCallsText({ to_ask: null, to_retry: null }), "");
  setLocale("en");
  assert.match(aiCallsText({ to_ask: 3, to_retry: 0 }), /ask the model 3 times/);
  setLocale("zh");
});

test("labelled rows a person may not read are a number only", () => {
  setLocale("zh");
  assert.match(aiRowsHiddenText(11), /11 行.*看不到/);
  assert.equal(aiRowsHiddenText(0), "");
});
