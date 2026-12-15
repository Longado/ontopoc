import assert from "node:assert/strict";
import test from "node:test";

import { modelView, costText, choiceBody } from "./modelModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("en");

const BODY = {
  service: { configured: true, model: "deepseek-flash", provider: "deepseek", reads_images: false, prices_set: true, last_call: { at: "2026-12-15T10:00:00+00:00", agent: "question_writer", outcome: "ok", http_status: null }, last_ok: { at: "2026-12-15T10:00:00+00:00" } },
  places: [
    { agent: "question_writer", label: "出题员", model: "deepseek-flash", last_model: "deepseek-flash", calls: 4, last_at: "2026-12-15T10:00:00+00:00", last_outcome: "ok", choice: "alt-model" },
    { agent: "variant_matcher", label: "名称对应员", model: "deepseek-flash", last_model: null, calls: 0, last_at: null, last_outcome: null, choice: null },
  ],
  limits: { token_hourly: 60, person_hourly: 60, guest_hourly: 10, demo_daily: 200, window_seconds: 3600, calls_per_question: 3, steps_per_question: 5, outside_tool_calls_per_question: 3, calls_per_pipeline_run: 500 },
  recent: [{ at: "2026-12-15T10:00:00+00:00", agent: "question_writer", label: "出题员", prompt_version: "company_questions.v7", model: "deepseek-flash", ms: 1200, outcome: "ok", tokens_in: 1000, tokens_out: 500, cost: 0.002 },
    { at: "2026-12-15T09:00:00+00:00", agent: "table_modeller", label: "表格建模员", prompt_version: "v4", model: null, ms: 80, outcome: "request", tokens_in: null, tokens_out: null, cost: null }],
  models: [{ name: "deepseek-flash", group: "", tags: [], default: true }, { name: "alt-model", group: "Fast", tags: ["cheap", "quick"], default: false }],
  totals: { calls: 2, failed: 1, tokens_in: 1000, tokens_out: 500, cost: 0.002, costed: 1 },
  api_key: "sk-must-not-pass", secret: "x",
};

test("a place is named in English from its agent, with its model and call count", () => {
  const v = modelView(BODY);
  assert.equal(v.places[0].name, "Q&A planner");
  assert.equal(v.places[0].model, "deepseek-flash");
  assert.equal(v.places[1].calls, 0);
  assert.equal(v.places[1].lastText, "—");
});

test("the service says configured or not, never more", () => {
  assert.equal(modelView(BODY).configured, true);
  const off = modelView({ ...BODY, service: { configured: false, model: null, provider: null, reads_images: false, prices_set: false, last_call: null, last_ok: null }, places: [], recent: [] });
  assert.equal(off.configured, false);
  assert.equal(off.facts.find(([k]) => k === "Model")[1], "—");
});

test("a cost shows as a number when the operator gave prices and as a dash when not", () => {
  assert.equal(costText(0.002), "0.0020");
  assert.equal(costText(null), "—");
  assert.equal(modelView(BODY).recent[1].costText, "—");
  assert.equal(modelView(BODY).recent[0].costText, "0.0020");
});

test("a failed call shows its outcome in words, and a refused account its status", () => {
  const v = modelView({ ...BODY, service: { ...BODY.service, last_call: { at: "2026-12-15T10:00:00+00:00", agent: "x", outcome: "request", http_status: 402 } } });
  assert.match(v.lastText, /402/);
  assert.equal(v.recent[1].outcomeText, "Request failed");
});

test("the limits are listed with their numbers", () => {
  const v = modelView(BODY);
  assert.deepEqual(v.limits.map((l) => l.value), ["60", "60", "10", "200", "3", "5", "3", "500"]);
});

test("only the known fields are carried: nothing else the body holds reaches the view", () => {
  const text = JSON.stringify(modelView(BODY));
  assert.ok(!text.includes("sk-must-not-pass") && !text.includes("api_key") && !text.includes("secret"));
});

test("the models are listed with their group and tags, the default marked", () => {
  const v = modelView(BODY);
  assert.deepEqual(v.models.map((m) => [m.name, m.group, m.tagsText, m.isDefault]), [["deepseek-flash", "—", "—", true], ["alt-model", "Fast", "cheap, quick", false]]);
});

test("each place has a selector over the models, set to its choice or the default", () => {
  const v = modelView(BODY);
  assert.deepEqual(v.places[0].options.map((o) => o.value), ["", "alt-model"]);   // the default first, then the other models
  assert.equal(v.places[0].selected, "alt-model");
  assert.equal(v.places[1].selected, "");
  assert.equal(v.places[1].options[0].label, "Default (deepseek-flash)");
});

test("a choice goes out as the place and the model name only; the default is null", () => {
  assert.deepEqual(choiceBody("question_writer", "alt-model"), { place: "question_writer", model: "alt-model" });
  assert.deepEqual(choiceBody("question_writer", ""), { place: "question_writer", model: null });
});
