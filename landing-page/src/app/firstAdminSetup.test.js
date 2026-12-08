import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

// The first admin made from the page: before any account exists, the sign-in page becomes a setup screen that asks for the one-time setup code the service wrote
// to its log and to the file first-admin-code, a name and a password (twice). The terminal command stays, named on the same screen.

// Render the real JSX with the same React instance as the server renderer; the bundle carries its own i18n, so its setLocale comes along.
const built = buildSync({
  stdin: {
    contents: 'export { LoginPage } from "./LoginPage.jsx"; export { FirstAdminSetup } from "./FirstAdminSetup.jsx"; export { firstAdminProblem } from "./authModel.js"; export { setLocale } from "./i18n/index.js";',
    resolveDir: fileURLToPath(new URL(".", import.meta.url)), loader: "js",
  },
  platform: "node", format: "cjs", bundle: true, write: false, external: ["react"], loader: { ".css": "empty" },
  define: { "import.meta.env.DEV": "false" },
});
const bundle = { exports: {} };
new Function("require", "module", "exports", built.outputFiles[0].text)(createRequire(import.meta.url), bundle, bundle.exports);
const { LoginPage, FirstAdminSetup, firstAdminProblem, setLocale } = bundle.exports;
const h = React.createElement;
const text = (html) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

test("before the first account the sign-in page is the setup screen, in English", () => {
  setLocale("en");
  const html = renderToStaticMarkup(h(LoginPage, { setup: "There are no accounts yet.", onSignedIn: () => {} }));
  const words = text(html);
  assert.match(words, /Create the first admin/);
  assert.match(words, /Setup code/);
  assert.match(words, /first-admin-code/);   // where the code is
  assert.match(words, /create-admin/);   // the terminal way stays
  assert.doesNotMatch(words, /Sign in /);   // nothing to sign in to yet
  assert.match(html, /autoComplete="off"|autocomplete="off"/);   // the code is not kept by the browser
  assert.equal((html.match(/type="password"/g) || []).length, 2);   // the password, and once more
  assert.match(html, /autoComplete="new-password"|autocomplete="new-password"/);
});

test("the setup screen in Chinese", () => {
  setLocale("zh");
  const words = text(renderToStaticMarkup(h(FirstAdminSetup, { onDone: () => {} })));
  assert.match(words, /创建第一个管理员/);
  assert.match(words, /设置码/);
  assert.match(words, /first-admin-code/);
  assert.match(words, /create-admin/);
  setLocale("en");
});

test("the submit waits for every field, and a second password that differs is said before anything is sent", () => {
  const filled = { code: "ABCD-EFGH", username: "alice", password: "correct horse battery", again: "correct horse battery" };
  for (const language of ["en", "zh"]) {
    setLocale(language);
    assert.equal(firstAdminProblem(filled), "");
    for (const key of ["code", "username", "password", "again"]) assert.equal(firstAdminProblem({ ...filled, [key]: "  " }), "empty", key);
    const differ = firstAdminProblem({ ...filled, again: "correct horse batterY" });
    assert.equal(differ, language === "en" ? "The two passwords are not the same" : "两次输入的密码不一样");
  }
  setLocale("en");
});
