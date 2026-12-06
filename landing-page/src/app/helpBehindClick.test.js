import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { AREAS } from "./i18n/index.js";

// HANDOFF §14 rule 4: help is one click away, never on the page by default. The long paragraphs of these pages sit behind a "?" (ui/Help.jsx).

// Render the real JSX with the same React instance as the server renderer; the bundle carries its own i18n, so its setLocale comes along.
const built = buildSync({
  stdin: { contents: 'export * from "./ui/Help.jsx"; export { PageHeader } from "./ui/PageHeader.jsx"; export { setLocale } from "./i18n/index.js";', resolveDir: fileURLToPath(new URL(".", import.meta.url)), loader: "js" },
  platform: "node", format: "cjs", bundle: true, write: false, external: ["react"],
  define: { "import.meta.env.DEV": "false" },
});
const bundle = { exports: {} };
new Function("require", "module", "exports", built.outputFiles[0].text)(createRequire(import.meta.url), bundle, bundle.exports);
const { Help, HelpButton, HelpPanel, PageHeader, setLocale } = bundle.exports;
const h = React.createElement;

const TEXT = "A paragraph long enough to need a reason to be read, kept behind the question mark.";
const render = (el) => renderToStaticMarkup(el);

test("a help is closed by default: the '?' is a native button that says it is collapsed, and its text is not on the page", () => {
  setLocale("en");
  const html = render(h(Help, { head: h("h2", null, "Row rules"), topic: "Row rules" }, h("p", null, TEXT)));
  assert.match(html, /<h2>Row rules<\/h2><button type="button" class="help help-btn" aria-expanded="false" aria-label="Help: Row rules"/);
  assert.doesNotMatch(html, /A paragraph long enough/);
  assert.doesNotMatch(html, /aria-controls/);   // nothing to point at while closed
});

test("a click opens the help and a second click closes it; the open button points at the text it shows", () => {
  let open = false;
  const onToggle = (next) => { open = next; };
  HelpButton({ open, onToggle, topic: "Tokens", controls: "h1" }).props.onClick();
  assert.equal(open, true);
  const button = HelpButton({ open, onToggle, topic: "Tokens", controls: "h1" });
  assert.equal(button.props["aria-expanded"], true);
  assert.equal(button.props["aria-controls"], "h1");
  const panel = render(h(HelpPanel, { open, id: "h1" }, h("p", null, TEXT)));
  assert.equal(panel, `<div id="h1" class="help-body"><p>${TEXT}</p></div>`);
  button.props.onClick();
  assert.equal(open, false);
  assert.equal(render(h(HelpPanel, { open, id: "h1" }, h("p", null, TEXT))), "");
});

test("from the keyboard: Tab reaches the native button and Enter or Space opens it (a click); Escape closes it; other keys do nothing", () => {
  const calls = [];
  const closed = HelpButton({ open: false, onToggle: (v) => calls.push(v), topic: "T", controls: "x" });
  assert.equal(closed.type, "button");   // a real <button>: focusable, and the browser turns Enter and Space into a click
  assert.equal(closed.props.type, "button");   // never submits a form it sits in (the attributes dialog)
  assert.equal(closed.props.tabIndex, undefined);
  closed.props.onKeyDown({ key: "Escape" });   // closed already: nothing to do
  closed.props.onClick();   // what Enter and Space fire
  const open = HelpButton({ open: true, onToggle: (v) => calls.push(v), topic: "T", controls: "x" });
  open.props.onKeyDown({ key: "Enter" });   // the click that follows toggles it; the key itself must not toggle twice
  open.props.onKeyDown({ key: "Escape" });
  assert.deepEqual(calls, [true, false]);
});

test("a page header keeps what the page is for behind a '?' after the title, in either language", () => {
  for (const [language, label] of [["en", "Help: AI tool access"], ["zh", "说明：AI tool access"]]) {
    setLocale(language);
    const html = render(h(PageHeader, { title: "AI tool access", help: TEXT }));
    assert.ok(html.includes(`aria-expanded="false" aria-label="${label}"`), html);
    assert.doesNotMatch(html, /A paragraph long enough/);
  }
  setLocale("en");
  assert.doesNotMatch(render(h(PageHeader, { title: "Plain" })), /help-btn/);   // no help given: no button
});

// The paragraphs PROJECT-REVIEW-2026-12-06 item 10 found on every visit: each is now rendered only inside a help.
const MOVED = {
  "AgentsPage.jsx": ["agents.sub", "agents.tokens.text", "agents.tools.noteRead", "agents.tools.noteAll", "agents.skill.snapshot", "agents.standing.text", "agents.schema.text"],
  "PermissionsPage.jsx": ["users.perm.rowRulesText", "users.perm.rowRulesNote", "users.perm.colVisibilityText"],
  "TypeForm.jsx": ["types.rules.formHint", "types.rules.note"],
  "HomePage.jsx": ["home.tally.note"],
  "TypePage.jsx": ["types.conflicts.hint"],
  "UsersPage.jsx": ["users.attrs.text"],
};

/** Whether the text at `at` in a page's source sits in a help: inside <Help>…</Help>, in a `help.panel(…)`, or in a header's `help=`. */
function inHelp(source, at) {
  const open = source.lastIndexOf("<Help ", at);
  if (open !== -1 && source.indexOf("</Help>", open) > at) return true;
  const line = source.slice(source.lastIndexOf("\n", at) + 1, at);
  return /help\.panel\(/.test(line) || /\bhelp=\{$/.test(line);
}

test("each listed paragraph renders only inside a help, never as a page paragraph", () => {
  for (const [file, keys] of Object.entries(MOVED)) {
    const source = readFileSync(new URL(`./${file}`, import.meta.url), "utf8");
    for (const key of keys) {
      const uses = [...source.matchAll(new RegExp(`t\\("${key.replaceAll(".", "\\.")}"`, "g"))].map((m) => m.index);
      assert.ok(uses.length > 0, `${file}: ${key} is still shown somewhere`);
      for (const at of uses) assert.ok(inHelp(source, at), `${file}: ${key} is on the page by default`);
    }
  }
});

test("the line kept visible beside a '?' is one short sentence (≤ 90 characters) in both languages", () => {
  const short = [["agents", "tools.short"], ["agents", "tokens.lead"], ["agents", "skill.snapshotShort"], ["users", "perm.rowRulesShort"], ["users", "attrs.lead"], ["types", "rules.formLead"]];
  for (const language of ["en", "zh"]) {
    for (const [area, key] of short) {
      const text = AREAS[language][area][key];
      assert.ok(text, `${language} ${area}.${key}`);
      assert.ok([...text.replace("{count}", "12")].length <= 90, `${language} ${area}.${key} is ${text.length} long`);
    }
  }
});
