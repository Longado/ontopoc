import assert from "node:assert/strict";
import test from "node:test";
import { BACKUP_FILES, workspaceRows } from "./settingsModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("zh");   // these tests assert the Chinese words; the English ones are in english.test.js

const rowOf = (rows, key) => rows.find((r) => r.key === key);

test("the model row says whether questions can be answered, and what to do when not", () => {
  assert.equal(rowOf(workspaceRows({ modelReady: true }), "model").state, "ok");
  const no = rowOf(workspaceRows({ modelReady: false }), "model");
  assert.equal(no.state, "warn");
  assert.match(no.text, /没有配置/);
  assert.equal(rowOf(workspaceRows({ modelReady: null }), "model").state, "unknown");
});

test("the two-person row follows the rule and links to the users page", () => {
  const on = rowOf(workspaceRows({ twoPerson: { enabled: true, active: true, builders: 2 } }), "two");
  assert.equal(on.state, "ok");
  assert.equal(on.link.href, "#/users");
  const idle = rowOf(workspaceRows({ twoPerson: { enabled: true, active: false, builders: 1 } }), "two");
  assert.equal(idle.state, "warn");
  assert.equal(rowOf(workspaceRows({ twoPerson: { enabled: false, active: false, builders: 1 } }), "two").state, "warn");
  assert.equal(rowOf(workspaceRows({ twoPerson: null }), "two").state, "unknown");
});

test("the build row shows the running build and says when the files changed after start", () => {
  assert.match(rowOf(workspaceRows({ health: { running: "abc123", stale: false } }), "build").text, /abc123/);
  const stale = rowOf(workspaceRows({ health: { running: "abc123", stale: true } }), "build");
  assert.equal(stale.state, "warn");
  assert.match(stale.text, /重启/);
  assert.equal(rowOf(workspaceRows({ health: null }), "build").state, "unknown");
});

test("backup advice names the two files", () => {
  assert.deepEqual(BACKUP_FILES.map((f) => f.file), ["workspace.sqlite", "sources.key"]);
});

import { smtpForm, smtpPayload, smtpProblem, smtpStatus } from "./settingsModel.js";

test("the e-mail form starts from what is stored, with the password always blank", () => {
  assert.deepEqual(smtpForm(null), { host: "", port: "587", from_address: "", tls: "starttls", username: "", password: "", clear_password: false });
  const f = smtpForm({ configured: true, host: "mail.example.test", port: 465, from_address: "notices@example.test", tls: "ssl", username: "bot", has_password: true });
  assert.equal(f.port, "465");
  assert.equal(f.password, "");
});

test("a blank password keeps the stored one; removing it sends clear_password and no password", () => {
  const f = { host: " mail.example.test ", port: "587", from_address: "notices@example.test", tls: "starttls", username: "bot", password: "", clear_password: false };
  assert.deepEqual(smtpPayload(f), { host: "mail.example.test", port: 587, from_address: "notices@example.test", tls: "starttls", username: "bot" });
  assert.equal(smtpPayload({ ...f, password: "s3cret" }).password, "s3cret");
  assert.deepEqual(smtpPayload({ ...f, password: "s3cret", clear_password: true }), { host: "mail.example.test", port: 587, from_address: "notices@example.test", tls: "starttls", username: "bot", clear_password: true });
});

test("the e-mail form says what is missing, and the status says off or where mail goes out from", () => {
  const f = smtpForm(null);
  assert.ok(smtpProblem(f));
  assert.ok(smtpProblem({ ...f, host: "mail.example.test", port: "0", from_address: "a@b" }));
  assert.ok(smtpProblem({ ...f, host: "mail.example.test", from_address: "nobody" }));
  assert.equal(smtpProblem({ ...f, host: "mail.example.test", from_address: "notices@example.test" }), "");
  assert.equal(smtpStatus(null).state, "warn");
  assert.equal(smtpStatus({ configured: false }).state, "warn");
  const on = smtpStatus({ configured: true, host: "mail.example.test", port: 587, from_address: "notices@example.test", tls: "starttls", has_password: true });
  assert.equal(on.state, "ok");
  assert.match(on.text, /mail\.example\.test:587/);
  assert.match(on.text, /已保存密码/);
});
