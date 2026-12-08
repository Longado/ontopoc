import assert from "node:assert/strict";
import test from "node:test";
import { addStepGroups, capabilityOf, channelChoices, notSetUpText, READINESS_REASONS, ready, reasonText, setupRows } from "./readinessModel.js";
import { AREAS, setLocale } from "./i18n/index.js";

setLocale("zh");   // these tests assert the Chinese words; the English ones follow the same keys

const off = (key, reason, action, setting) => ({ capabilities: { [key]: { available: false, reason, action, ...(setting ? { setting } : {}) } } });

test("a capability the server is not set up for says so: the reason code to a builder, the setting to change to an admin", () => {
  const builder = off("rest_hosts", "no_hosts", "set_env");
  assert.equal(ready(builder, "rest_hosts"), false);
  assert.equal(ready(builder, "model"), true);   // not in the answer: the page offers it and the service decides
  assert.equal(ready(null, "rest_hosts"), true);   // not known yet: the same
  assert.equal(notSetUpText(capabilityOf(builder, "rest_hosts"), false), "这台服务器还没设置好，请找管理员（没有允许的主机）");
  const admin = off("rest_hosts", "no_hosts", "set_env", "ONTOPOC_REST_HOSTS");
  assert.equal(notSetUpText(capabilityOf(admin, "rest_hosts"), true), "这台服务器还没设置好：设置 ONTOPOC_REST_HOSTS");
  assert.equal(notSetUpText(capabilityOf(off("python_step", "switched_off", "switch_on", "python_steps"), "python_step"), true), "这个工作区还没打开：在设置里打开 Python 步骤");
  assert.equal(notSetUpText(capabilityOf(off("python_step", "demo", null), "python_step"), true), "这台服务器不提供（这是演示服务器）");
});

test("Python is left out of the Add-step menu where it cannot run; an admin sees it greyed, with what to do", () => {
  const groups = [["transform", ["join"]], ["code", ["python"]], ["output", ["output"]]];
  const shown = (r, admin) => addStepGroups(groups, r, admin).map(([g, kinds]) => [g, kinds.map((k) => [k.kind, k.off])]);
  assert.deepEqual(shown(off("python_step", "no_wasmtime", "install"), false), [["transform", [["join", null]]], ["output", [["output", null]]]]);
  assert.deepEqual(shown(off("python_step", "no_wasmtime", "install", "requirements/python-step.txt"), true),
    [["transform", [["join", null]]], ["code", [["python", "这台服务器还没设置好：安装 requirements/python-step.txt"]]], ["output", [["output", null]]]]);
  assert.deepEqual(shown({ capabilities: { python_step: { available: true, reason: null, action: null } } }, false),
    [["transform", [["join", null]]], ["code", [["python", null]]], ["output", [["output", null]]]]);
});

test("the server setup panel lists every capability in the service's order with its state", () => {
  const r = { capabilities: { model: { available: true, reason: null, action: null, setting: "DEEPSEEK_API_KEY, OPENROUTER_API_KEY" }, email: { available: false, reason: "no_mail_server", action: "set_up_email", setting: "smtp" } } };
  assert.deepEqual(setupRows(r).map((row) => [row.key, row.label, row.available, row.text]), [
    ["model", "回答用的模型", true, "可用"],
    ["email", "邮件通知", false, "这台服务器还没设置好：在设置里设好邮件"],
  ]);
  assert.deepEqual(setupRows(null), []);
});

test("e-mail channels are offered only once e-mail is set up, or when the saved choice already uses it", () => {
  const channels = ["in_app", "email", "both"];
  const noMail = off("email", "no_mail_server", "set_up_email");
  assert.deepEqual(channelChoices(channels, noMail, "in_app"), ["in_app"]);
  assert.deepEqual(channelChoices(channels, noMail, "both"), channels);
  assert.deepEqual(channelChoices(channels, { capabilities: { email: { available: true, reason: null, action: null } } }, "in_app"), channels);
  assert.deepEqual(channelChoices(channels, null, "in_app"), channels);
});

test("every reason code the service can answer with has words of its own in both languages (zh never falling back to en), and so has not_set_up on the outside-tools page", () => {
  for (const locale of ["en", "zh"]) {
    for (const code of READINESS_REASONS) assert.ok(AREAS[locale].settings[`setup.reason.${code}`], `${locale}: settings.setup.reason.${code}`);
    assert.ok(AREAS[locale].outside["code.not_set_up"], `${locale}: outside.code.not_set_up`);
  }
  setLocale("en");
  assert.equal(reasonText("no_hosts"), "no hosts allowed");
  assert.equal(reasonText("later_code"), "later_code");
  setLocale("zh");
});
