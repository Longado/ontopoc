import test from "node:test";
import assert from "node:assert/strict";
import { blockedLine, capsLine, editorsPayload, editorsSummary, entryLabel, pickedCaps, roleCapsChoices, staleEntries } from "./rightsModel.js";
import { setLocale } from "./i18n/index.js";

const ASK = ["Ann", "Root"];
const SAID = {   // what the service says for each reason (rights.py), in each language
  en: { base: "Viewers read boards; editing needs a builder.", role: "Your role, Modeller (no confirm), does not include confirming.",
    list: "Only Ann (owner), Catalog desk and admins edit this type.", token: "A token cannot do this; sign in at the page." },
  zh: { base: "查看者只能看看板，改要建设者。", role: "你的角色「Modeller (no confirm)」不含确认。", list: "只有 Ann（主人）、Catalog desk 和管理员能改这个类型。",
    token: "令牌不能做这个，请本人登录页面来做。" },
};

test("the line in place of the Edit button says why and whom to ask, for each reason, in English and Chinese", () => {
  for (const [lang, ask] of [["en", "Ask: Ann, Root"], ["zh", "可以找：Ann、Root"]]) {
    setLocale(lang);
    for (const code of ["base", "role", "list", "token"]) {
      assert.equal(blockedLine({ code, text: SAID[lang][code], ask: ASK }), `${SAID[lang][code]} ${ask}`, `${lang} ${code}`);
      assert.equal(blockedLine({ code, text: SAID[lang][code] }), SAID[lang][code]);
    }
    assert.equal(blockedLine(undefined), "");
  }
});

test("the Who can edit panel names the owner and who else, or the default", () => {
  setLocale("en");
  const owner = { id: 2, name: "Ann" };
  assert.deepEqual(editorsSummary({ owner, listed: false, default: "Every builder", people: [], roles: [] }), { owner: "Owner: Ann", line: "Every builder (default)" });
  assert.deepEqual(editorsSummary({ owner, listed: true, people: [{ id: 3, name: "Bob" }], roles: [{ id: "role:1", name: "Catalog desk" }] }),
    { owner: "Owner: Ann", line: "The owner, admins and Bob, Catalog desk" });
  assert.equal(editorsSummary({ owner: null, listed: true, people: [], roles: [] }).line, "Only the owner and admins");
  setLocale("zh");
  assert.deepEqual(editorsSummary({ owner, listed: true, people: [{ id: 3, name: "Bob" }], roles: [] }), { owner: "主人：Ann", line: "主人、管理员和Bob" });
  assert.equal(editorsSummary({ owner, listed: false, default: "每位建设者" }).line, "每位建设者（默认）");
});

test("a custom role ticks only what its base holds", () => {
  setLocale("en");
  const caps = { viewer: ["ask", "subscribe"], builder: ["confirm", "edit_types", "ask", "subscribe"] };
  const viewer = roleCapsChoices(caps, "viewer");
  assert.deepEqual(viewer.filter((c) => c.allowed).map((c) => c.cap), ["ask", "subscribe"]);
  assert.equal(viewer.find((c) => c.cap === "confirm").label, "Confirm");
  assert.deepEqual(pickedCaps(caps, "viewer", ["confirm", "subscribe"]), ["subscribe"]);
  assert.deepEqual(pickedCaps(caps, "builder", ["ask", "edit_types"]), ["edit_types", "ask"]);
  assert.equal(capsLine(["confirm", "ask"]), "Confirm, Ask questions");
  setLocale("zh");
  assert.equal(capsLine(["confirm", "ask"]), "确认、提问");
});

test("the edit list is sent as people and roles, both null for the default, with the version of the list as it was read", () => {
  assert.deepEqual(editorsPayload("type", "article", { people: [3], roles: ["role:1"] }, 2), { kind: "type", id: "article", people: [3], roles: ["role:1"], version: 2 });
  assert.deepEqual(editorsPayload("board", 4, { useDefault: true }, 0), { kind: "board", id: 4, people: null, roles: null, version: 0 });
  assert.deepEqual(editorsPayload("profile", "desk", { people: [], roles: [] }, 7), { kind: "profile", id: "desk", people: [], roles: [], version: 7 });
});

test("a disabled person or a deleted role on a list is named as such, so it can be taken off", () => {
  setLocale("en");
  assert.equal(entryLabel({ id: 4, name: "Carl", disabled: true }), "Carl (disabled)");
  assert.equal(entryLabel({ id: "role:2", name: "Deleted role", gone: true }), "Deleted role");
  assert.equal(entryLabel({ id: 5, name: "Bob" }), "Bob");
  assert.deepEqual(staleEntries([{ id: 4, name: "Carl", disabled: true }, { id: 5, name: "Bob" }], [{ id: 5 }]), [{ id: 4, name: "Carl", disabled: true }]);
  setLocale("zh");
  assert.equal(entryLabel({ id: 4, name: "Carl", disabled: true }), "Carl（已停用）");
});
