import assert from "node:assert/strict";
import test from "node:test";

import { askPayload } from "./assistantModel.js";
import { setLocale } from "./i18n/index.js";
import { DEFAULT_ROW_CAP, capOk, capValue, charsLeft, editPayload, emptyForm, followUpsOf, formOf, functionLine, grantParts, grantSet, grantsText, hintFor, modelMark, importedSkills, offered, pickable, presetsOf, profileLine, profilePayload, pruned, skillDeletePayload, skillImportPayload, testPayload, toBase64 } from "./profileModel.js";

const CHOICES = {
  types: [{ id: "order", name: "Order" }, { id: "customer", name: "Customer" }, { id: "product", name: "Product" }],
  relations: [{ id: "order_customer", name: "Order of customer", from: "order", to: "customer" }, { id: "order_product", name: "Order of product", from: "order", to: "product" }],
  views: [{ id: "Open orders", name: "Open orders", type: "order" }],
  measures: [{ id: "customer:order_count", name: "Orders", type: "customer", types: ["customer", "order"], path: ["order_customer"] }],
};

test("the scope offers a relation only with both ends ticked, a measure only with its types and relations; unticking an end takes them out", () => {
  const scope = { types: ["order", "customer"], relations: ["order_customer"], views: [], measures: ["customer:order_count"] };
  const can = offered(CHOICES, scope);
  assert.deepEqual(can.relations.map((r) => r.id), ["order_customer"]);
  assert.deepEqual(can.views.map((v) => v.id), ["Open orders"]);
  assert.deepEqual(can.measures.map((m) => m.id), ["customer:order_count"]);
  assert.deepEqual(pruned(CHOICES, { ...scope, types: ["customer"] }), { types: ["customer"], relations: [], views: [], measures: [] });
});

test("a new profile is posted with its English name; an edit carries the version read and never renames", () => {
  const form = { ...emptyForm(), english_name: " sales_desk ", name: " Sales desk ", instructions: "Keep it short.", skills: ["documents", "ask_steps"] };
  assert.deepEqual(profilePayload(form), { english_name: "sales_desk", name: "Sales desk", instructions: "Keep it short.", scope: form.scope, style: { language: "", brevity: "normal", units: "" }, skills: ["ask_steps", "documents"] });
  const shown = { id: "sales_desk", version: 3, name: "Sales desk", instructions: "x", scope: { types: [{ id: "order", name: "Order", confirmed: true }], relations: [], views: [], measures: [] }, style: { language: "zh", brevity: "short", units: "CNY" }, skills: ["ask_steps"] };
  const edit = editPayload(shown, { ...formOf(shown), english_name: "other" });
  assert.equal(edit.english_name, undefined);
  assert.deepEqual([edit.id, edit.version, edit.scope.types, edit.style.units], ["sales_desk", 3, ["order"], "CNY"]);
  assert.equal(charsLeft("  abc \r\n", 4000), 3997);
});

test("the assistant offers confirmed profiles only, sends the one picked, and a test chat marks its question a test", () => {
  assert.deepEqual(pickable({ profiles: [{ id: "a", state: "confirmed" }, { id: "b", state: "checked" }] }).map((p) => p.id), ["a"]);
  assert.deepEqual(askPayload("how many?", { profile: "a" }), { question: "how many?", profile: "a" });
  assert.deepEqual(askPayload("how many?", { profile: "a", steps: true, conversation: "c1" }), { question: "how many?", profile: "a", conversation: "c1" });   // its skills say whether it answers in steps
  assert.deepEqual(askPayload("how many?"), { question: "how many?" });
  assert.deepEqual(testPayload("how many?", { id: "b" }), { question: "how many?", profile: "b", test: true });
  assert.deepEqual(testPayload("and of those?", { id: "b" }, "t1"), { question: "and of those?", profile: "b", test: true, conversation: "t1" });   // the test chat carries its conversation (W5)
});

test("an answer through a profile names it and its version in the trace, and says when it was a test", () => {
  setLocale("en");
  assert.equal(profileLine(null), "");
  assert.equal(profileLine({ id: "a", name: "Sales desk", version: 2, state: "confirmed", test: false }), "Asked through the agent \"Sales desk\", version 2");
  assert.equal(profileLine({ id: "b", name: "Desk", version: 1, state: "checked", test: true }), "Asked through the agent \"Desk\", version 1 · test, unconfirmed");
  setLocale("zh");
  assert.equal(profileLine({ id: "b", name: "Desk", version: 1, test: true }), "通过智能体“Desk”提问，第 1 版 · 测试，未确认");
  setLocale("en");
});

test("a skill folder is sent as a zip or as the files of a folder, against the version read; deleting one names it", () => {
  const profile = { id: "sales_desk", version: 4 };
  assert.deepEqual(skillImportPayload(profile, { zip: "UEsDBA==" }, false), { profile: "sales_desk", version: 4, zip_base64: "UEsDBA==" });
  const files = [{ path: "desk/SKILL.md", base64: "LS0t" }, { path: "desk/notes.md", base64: "IyBO" }];
  assert.deepEqual(skillImportPayload(profile, { files }, true), { profile: "sales_desk", version: 4, files: [{ path: "desk/SKILL.md", content_base64: "LS0t" }, { path: "desk/notes.md", content_base64: "IyBO" }], replace: true });
  assert.deepEqual(skillDeletePayload(profile, "desk"), { profile: "sales_desk", version: 4, name: "desk" });
  assert.equal(toBase64(new TextEncoder().encode("---\nname: desk\n").buffer), "LS0tCm5hbWU6IGRlc2sK");
  assert.equal(toBase64(new Uint8Array(70000).buffer).length, Math.ceil(70000 / 3) * 4);   // longer than one chunk
});

test("imported skills are listed as outside text with their files; a profile without them lists none", () => {
  setLocale("zh");
  assert.deepEqual(importedSkills({}), []);
  const shown = importedSkills({ imported_skills: [{ name: "desk", description: "d", outside: true, files: [{ path: "SKILL.md", text: "x", chars: 1, sha256: "a".repeat(64) }] }] });
  assert.deepEqual(shown.map((s) => [s.name, s.files.length, s.label]), [["desk", 1, "外来文字：从外部导入，确认之前请逐字读过"]]);
  setLocale("en");
  assert.equal(importedSkills({ imported_skills: [{ name: "desk", files: [] }] })[0].label, "Outside text: imported from elsewhere; read every word before confirming");
});

test("the settings are saved as the form says them: a new profile sends only what is not a default, an edit sends all three", () => {
  const form = { ...emptyForm(), english_name: "desk", name: "Desk", presets: [{ question: " 本月订单有多少？ ", hint: " 改月份 " }, { question: "  ", hint: "x" }], follow_ups: true, row_cap: 20, functions: ["a", "b@2", "a"] };
  const sent = profilePayload(form);
  assert.deepEqual(sent.presets, [{ question: "本月订单有多少？", hint: "改月份" }]);
  assert.deepEqual([sent.follow_ups, sent.row_cap, sent.functions], [true, 20, ["a", "b@2"]]);
  const plain = profilePayload({ ...emptyForm(), english_name: "desk", name: "Desk" });
  assert.deepEqual(["presets", "follow_ups", "row_cap", "functions"].filter((k) => k in plain), []);
  const shown = { id: "desk", version: 2, name: "Desk", instructions: "", scope: { types: [], relations: [], views: [], measures: [] }, style: {}, skills: ["ask_steps"], presets: [{ question: "q", hint: "h" }], follow_ups: true, row_cap: 7, functions: ["a@1"] };
  assert.deepEqual([formOf(shown).presets, formOf(shown).follow_ups, formOf(shown).row_cap, formOf(shown).functions], [[{ question: "q", hint: "h" }], true, 7, ["a@1"]]);
  const back = editPayload(shown, { ...formOf(shown), presets: [], follow_ups: false, row_cap: DEFAULT_ROW_CAP, functions: [] });   // taken back to defaults: said, or the service keeps them
  assert.deepEqual([back.presets, back.follow_ups, back.row_cap, back.functions], [[], false, 100, []]);
});

test("the cap is a whole number in range, and a grant is a name or name@version", () => {
  assert.deepEqual(["20", " 7 ", "2.5", "", "x"].map(capValue).map((n) => (Number.isNaN(n) ? null : n)), [20, 7, null, null, null]);
  assert.deepEqual([[0, 200], [1, 200], [200, 200], [201, 200], [Number.NaN, 200]].map(([v, m]) => capOk(v, m)), [false, true, true, false, false]);
  assert.deepEqual(grantParts("order_amounts@3"), { name: "order_amounts", version: 3 });
  assert.deepEqual(grantParts("order_amounts"), { name: "order_amounts", version: null });
  assert.deepEqual(grantSet(["a", "b@1"], "b", null), ["a", "b"]);
  assert.deepEqual(grantSet(["a", "b@1"], "a", 2), ["b@1", "a@2"]);
  assert.deepEqual(grantSet(["a", "b@1"], "a", undefined), ["b@1"]);
});

test("the chat offers the picked agent's presets with their hint, the model's follow-ups, and says which function answered", () => {
  setLocale("en");
  const profiles = [{ id: "desk", presets: [{ question: "How many orders?", hint: "change the month" }, { question: "Top customer?", hint: "" }] }, { id: "other" }];
  assert.deepEqual(presetsOf(profiles, "desk").map((p) => p.question), ["How many orders?", "Top customer?"]);
  assert.deepEqual([presetsOf(profiles, "other"), presetsOf(profiles, null), presetsOf(undefined, "desk")], [[], [], []]);
  assert.equal(hintFor(presetsOf(profiles, "desk"), "How many orders?"), "change the month");
  assert.equal(hintFor(presetsOf(profiles, "desk"), "How many orders? and"), "");
  assert.deepEqual(followUpsOf({ follow_ups: [{ text: "a", from_model: true }, { text: "" }] }).map((f) => f.text), ["a"]);
  assert.deepEqual(followUpsOf({}), []);
  assert.equal(functionLine({}), "");
  assert.equal(functionLine({ answer: { function: { id: "f", name: "F", version: 2, pinned: false } } }), "Answered by the function F, version 2.");
  assert.match(functionLine({ answer: { function: { id: "f", name: "F", version: 1, pinned: true, cut_at: 10, shown: 10, rows: 55 } } }), /pinned to version 1.*10 of 55 rows.*at most 10/);
  assert.deepEqual(grantsText({ functions: ["a", "b@2"] }), ["a (the version published last)", "b (version 2)"]);
});

test("a follow-up keeps its model mark so the chat can show it", () => {
  setLocale("en");
  assert.deepEqual(followUpsOf({ follow_ups: [{ text: "a", from_model: true }, { text: "b" }] }), [{ text: "a", model: true }, { text: "b", model: false }]);
  assert.equal(modelMark(true), "AI-written");
  setLocale("zh");
  assert.equal(modelMark(true), "AI 写的");
  setLocale("en");
});
