import assert from "node:assert/strict";
import test from "node:test";

import { askPayload } from "./assistantModel.js";
import { setLocale } from "./i18n/index.js";
import { charsLeft, editPayload, emptyForm, formOf, importedSkills, offered, pickable, profileLine, profilePayload, pruned, skillDeletePayload, skillImportPayload, testPayload, toBase64 } from "./profileModel.js";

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
