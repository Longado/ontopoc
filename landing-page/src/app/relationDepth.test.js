import assert from "node:assert/strict";
import test from "node:test";

import { relationPayload } from "./relationModel.js";
import { editPayload, emptyForm, formOf, profilePayload } from "./profileModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("en");

test("a relation's reverse name is sent trimmed when the form has one, and an emptied one is sent empty to take it away", () => {
  const form = { english: "article_tag", name: "Article has tag", description: "", from: "article", to: "tag", cardinality: "many_to_one", fromColumn: "tag", toColumn: "tag" };
  assert.equal("reverse_name" in relationPayload(form), false);   // a form without the field: as before
  assert.equal(relationPayload({ ...form, reverseName: " Tagged articles " }).reverse_name, "Tagged articles");
  assert.equal(relationPayload({ ...form, reverseName: "" }).reverse_name, "");
});

test("a profile's access list: none by default, sent when chosen, and cleared on an edit that takes it away", () => {
  const form = { ...emptyForm(), english_name: "desk", name: "Desk" };
  assert.equal(form.access, null);
  assert.equal("access" in profilePayload(form), false);
  assert.deepEqual(profilePayload({ ...form, access: { people: [3], roles: ["viewer"] } }).access, { people: [3], roles: ["viewer"] });
  const shown = { id: "desk", version: 2, name: "Desk", instructions: "", scope: { types: [], relations: [], views: [], measures: [] }, style: {}, skills: ["ask_steps"],
    access: { people: [{ id: 3, name: "Cy" }], roles: ["viewer"] } };
  assert.deepEqual(formOf(shown).access, { people: [3], roles: ["viewer"] });
  assert.deepEqual(editPayload(shown, formOf(shown)).access, { people: [3], roles: ["viewer"] });
  assert.equal(editPayload(shown, { ...formOf(shown), access: null }).access, null);   // everyone again
  assert.equal("access" in editPayload({ ...shown, access: undefined }, { ...formOf(shown), access: null }), false);
});
