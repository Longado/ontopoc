import assert from "node:assert/strict";
import test from "node:test";

import { setLocale } from "./i18n/index.js";
import { attachable, canRun, editPayload, emptyForm, formOf, formProblem, groups, runLine, skillMd, skillPayload, stateText, toggled } from "./skillModel.js";

setLocale("en");

const skill = { id: "tone", name: "tone", scope: "space", version: 3, description: "How we word it", policy: "ask", has_script: true, may_use: true, state: "confirmed", published: { version: 2 },
  files: [{ path: "SKILL.md", text: "---\nname: tone\ndescription: How we word it\n---\n\nName the customer first.\n" }, { path: "ref.md", text: "# Words\n" }],
  script: { code: "def process(tables):\n    return []\n", inputs: [{ name: "orders", type: "order" }], columns: [{ name: "n", type: "text" }] } };

test("SKILL.md is written with the front matter the service reads", () => {
  const form = { ...emptyForm(), name: "tone", description: "How we word it", body: "Name the customer first." };
  assert.equal(skillMd(form), "---\nname: tone\ndescription: How we word it\n---\n\nName the customer first.\n");
});

test("a skill reads back into a form that keeps the other files and the script", () => {
  const form = formOf(skill);
  assert.equal(form.body, "Name the customer first.");
  assert.deepEqual(form.extra, [{ path: "ref.md", text: "# Words\n" }]);
  assert.equal(form.script, true);
  assert.deepEqual(form.inputs[0], { name: "orders", kind: "type", value: "order", column: "" });
  assert.equal(form.policy, "ask");
});

test("a script and its policy are sent only when there is a script", () => {
  const plain = { ...emptyForm(), name: "a", body: "x" };
  assert.deepEqual(skillPayload(plain), { scope: "space", files: [{ path: "SKILL.md", text: skillMd(plain) }] });
  const form = formOf(skill);
  const sent = skillPayload(form);
  assert.equal(sent.policy, "ask");
  assert.deepEqual(sent.script.inputs, [{ name: "orders", type: "order" }]);
  const edit = editPayload(skill, { ...form, script: false });
  assert.equal(edit.script, null);
  assert.equal(edit.policy, "off");
  assert.equal(edit.version, 3);
});

test("what is wrong is named before sending", () => {
  assert.notEqual(formProblem({ ...emptyForm(), name: "Bad Name", body: "x" }), "");
  assert.notEqual(formProblem({ ...emptyForm(), name: "ok-name", body: "" }), "");
  assert.equal(formProblem({ ...emptyForm(), name: "ok-name", body: "x" }), "");
  assert.notEqual(formProblem({ ...emptyForm(), name: "ok-name", body: "x", script: true }), "");
});

test("space skills and personal ones are told apart, and a state says which", () => {
  const g = groups([skill, { ...skill, id: "~mine", scope: "personal" }]);
  assert.deepEqual([g.space.length, g.personal.length], [1, 1]);
  assert.notEqual(stateText({ scope: "space", published: null }), stateText(skill));
  assert.notEqual(stateText({ scope: "personal" }), "");
});

test("Run is offered only for a script whose policy is not off", () => {
  assert.equal(canRun(skill), true);
  assert.equal(canRun({ ...skill, policy: "off" }), false);
  assert.equal(canRun({ ...skill, published: null }), false);
});

test("a profile is offered the confirmed space skills it may use, and keeps a held name that is gone", () => {
  const list = attachable([skill, { ...skill, name: "draft", published: null }, { ...skill, name: "no", may_use: false }], ["gone"]);
  assert.deepEqual(list.map((s) => s.name), ["tone", "gone"]);
  assert.deepEqual(toggled(["a"], "b", true), ["a", "b"]);
  assert.deepEqual(toggled(["a", "b"], "a", false), ["b"]);
});

test("a run line names the skill in every state, not the banner of the page", () => {
  for (const state of ["waiting", "approved", "rejected", "running", "ran", "failed"]) {
    const line = runLine({ state, skill: "calc", requester: "Ann", decided_by: "Bob", rows_out: 4 });
    assert.match(line, /calc/, state);
  }
});
