import assert from "node:assert/strict";
import test from "node:test";

import { modelView, costText, choiceBody, monthView, limitsBody, limitsNote, callsHref } from "./modelModel.js";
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

const MONTH = { month: "2026-12", used: 1250000, held: 5000, cap: 5000000, share_pct: 20, off: false, valid: true };

test("this month's use is shown against the limit, with a person's share and whether model use is on", () => {
  const v = monthView(MONTH);
  assert.equal(v.state, "ok");
  assert.equal(v.used, "1,250,000");
  assert.equal(v.limit, "5,000,000");
  assert.equal(v.percent, 25);
  assert.equal(v.share, "20%");
  assert.equal(v.shareTokens, "1,000,000");
  assert.equal(v.on, true);
  assert.equal(v.onText, "On");
  assert.equal(v.monthLabel, "2026-12");
});

test("no limit is said in words, the switch off is said, and a month with no body is nothing", () => {
  const v = monthView({ ...MONTH, cap: null, off: true });
  assert.equal(v.limit, "No limit");
  assert.equal(v.percent, null);
  assert.equal(v.shareTokens, null);
  assert.equal(v.on, false);
  assert.equal(v.onText, "Off");
  assert.equal(monthView(null).state, "none");
  assert.equal(monthView(undefined).state, "none");
});

test("a stored limit that is not valid is said, and the admin is told to set it again", () => {
  const v = monthView({ ...MONTH, cap: null, valid: false });
  assert.equal(v.state, "invalid");
  assert.match(v.invalidText, /not valid/);
  assert.match(v.invalidText, /again/);
});

test("the view carries the month through modelView, and the form starts from what is stored", () => {
  const v = modelView({ ...BODY, month: MONTH });
  assert.equal(v.month.state, "ok");
  assert.deepEqual(v.month.form, { cap: "5000000", noLimit: false, share: "20", off: false });
  assert.deepEqual(monthView({ ...MONTH, cap: null }).form, { cap: "", noLimit: true, share: "20", off: false });
  assert.equal(modelView(BODY).month.state, "none");
});

test("the controls send the cap, the switch and the share, and nothing else", () => {
  assert.deepEqual(limitsBody({ cap: "5000000", noLimit: false, share: "30", off: false }), { cap_tokens: 5000000, off: false, share_pct: 30 });
  assert.deepEqual(limitsBody({ cap: "5,000", noLimit: true, share: "100", off: true }), { cap_tokens: null, off: true, share_pct: 100 });
  assert.deepEqual(limitsBody({ cap: "", noLimit: true, share: "1", off: false, extra: "x" }), { cap_tokens: null, off: false, share_pct: 1 });
});

test("a cap or share that cannot be a whole number in range is caught before it is sent", () => {
  for (const form of [{ cap: "abc", noLimit: false, share: "20", off: false }, { cap: "0", noLimit: false, share: "20", off: false }, { cap: "1.5", noLimit: false, share: "20", off: false },
    { cap: "", noLimit: false, share: "20", off: false }, { cap: "10", noLimit: false, share: "0", off: false }, { cap: "10", noLimit: false, share: "101", off: false }, { cap: "10", noLimit: false, share: "x", off: false }]) {
    assert.throws(() => limitsBody(form), (e) => e instanceof Error && e.message.length > 0, JSON.stringify(form));
  }
});

test("the route's refusal is shown as it came, and a save is said once", () => {
  assert.deepEqual(limitsNote(new Error("cap_tokens is a whole number from 1 to 1000000000000, or null (no cap)")), { text: "cap_tokens is a whole number from 1 to 1000000000000, or null (no cap)", bad: true });
  assert.deepEqual(limitsNote(null), { text: "Saved. The limits apply to the next call.", bad: false });
});

test("the download's address carries the dates and the format, and only valid ones", () => {
  assert.equal(callsHref({ from: "2026-12-01", to: "2026-12-19", format: "csv" }), "/api/workspace/model/calls?from=2026-12-01&to=2026-12-19&format=csv");
  assert.equal(callsHref({ from: "", to: "", format: "json" }), "/api/workspace/model/calls?format=json");
  assert.equal(callsHref({ from: "", to: "2026-12-19", format: "xml" }), "/api/workspace/model/calls?to=2026-12-19&format=csv");
  assert.throws(() => callsHref({ from: "not a date", to: "", format: "csv" }), Error);
  assert.throws(() => callsHref({ from: "2026-12-20", to: "2026-12-19", format: "csv" }), Error);
});
