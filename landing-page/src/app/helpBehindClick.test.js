import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { AREAS } from "./i18n/index.js";

// Help is one click away, never on the page by default: the long paragraphs of these pages sit behind a "?" (ui/Help.jsx).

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

/** A key event that records whether the handler kept it from the page (as a modal dialog's Escape would need). */
const keyEvent = (key) => {
  const event = { key, prevented: false, stopped: false };
  event.preventDefault = () => { event.prevented = true; };
  event.stopPropagation = () => { event.stopped = true; };
  return event;
};

test("from the keyboard: Tab reaches the native button and Enter or Space opens it (a click); Escape closes it; other keys do nothing", () => {
  const calls = [];
  const closed = HelpButton({ open: false, onToggle: (v) => calls.push(v), topic: "T", controls: "x" });
  assert.equal(closed.type, "button");   // a real <button>: focusable, and the browser turns Enter and Space into a click
  assert.equal(closed.props.type, "button");   // never submits a form it sits in (the attributes dialog)
  assert.equal(closed.props.tabIndex, undefined);
  closed.props.onKeyDown(keyEvent("Escape"));   // closed already: nothing to do
  closed.props.onClick();   // what Enter and Space fire
  const open = HelpButton({ open: true, onToggle: (v) => calls.push(v), topic: "T", controls: "x" });
  open.props.onKeyDown(keyEvent("Enter"));   // the click that follows toggles it; the key itself must not toggle twice
  open.props.onKeyDown(keyEvent("Escape"));
  assert.deepEqual(calls, [true, false]);
});

test("Escape on an open help closes only the help: the key goes no further, so a dialog around it (the attributes dialog) stays open", () => {
  const open = HelpButton({ open: true, onToggle: () => {}, topic: "T", controls: "x" });
  const escape = keyEvent("Escape");
  open.props.onKeyDown(escape);
  assert.equal(escape.prevented, true);
  assert.equal(escape.stopped, true);
  // closed, or another key: the event is left alone, so Escape still closes the dialog and Enter still clicks
  const closed = HelpButton({ open: false, onToggle: () => {}, topic: "T", controls: "x" });
  const second = keyEvent("Escape");
  closed.props.onKeyDown(second);
  assert.deepEqual([second.prevented, second.stopped], [false, false]);
  const enter = keyEvent("Enter");
  open.props.onKeyDown(enter);
  assert.deepEqual([enter.prevented, enter.stopped], [false, false]);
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

// Paragraphs longer than one reason, which used to render on every visit: each is now rendered only inside a help.
const MOVED = {
  "AgentsPage.jsx": ["agents.sub", "agents.tokens.text", "agents.tools.noteRead", "agents.tools.noteAll", "agents.skill.snapshot", "agents.skill.live", "agents.standing.text", "agents.schema.text"],
  "PermissionsPage.jsx": ["users.perm.rowRulesText", "users.perm.rowRulesNote", "users.perm.colVisibilityText"],
  "TypeForm.jsx": ["types.rules.formHint", "types.rules.note"],
  "HomePage.jsx": ["home.tally.note"],
  "TypePage.jsx": ["types.conflicts.hint"],
  "UsersPage.jsx": ["users.attrs.text"],
};

/** The index just past the bracket that closes the one at `from` ("(" or "{"), or of the ">" ending a JSX tag opened at `from`; braces inside count. */
function closing(source, from) {
  const tag = source[from] === "<";
  let depth = 0;
  for (let i = from + 1; i < source.length; i += 1) {
    const c = source[i];
    if (c === "{" || c === "(") depth += 1;
    else if (c === "}" || c === ")") {
      if (depth === 0) return i + 1;
      depth -= 1;
    } else if (tag && c === ">" && depth === 0) return i + 1;
  }
  return source.length;
}

/** Whether the text at `at` in a page's source is a help's hidden text: a child of <Help …>…</Help> (not its always-shown `head`),
 * inside the brackets of a `help.panel(…)`, or the value of a page header's `help={…}`. */
function inHelp(source, at) {
  const open = source.lastIndexOf("<Help ", at);
  if (open !== -1) {
    const body = closing(source, open);   // end of the opening tag, after head={…}
    if (body <= at && source.indexOf("</Help>", body) > at) return true;
  }
  const panel = source.lastIndexOf("help.panel(", at);
  if (panel !== -1 && closing(source, panel + "help.panel".length) > at) return true;
  const header = source.lastIndexOf(" help={", at);
  return header !== -1 && closing(source, header + " help=".length) > at && /<PageHeader\b[^>]*$/.test(source.slice(source.lastIndexOf("\n", header) + 1, header));
}

/** Whether any <Help …> opening tag in a page's source carries defaultOpen, wherever it sits among the attributes (head={…} may hold ">"). */
function openedByDefault(source) {
  for (const m of source.matchAll(/<Help\b/g)) {
    if (/\bdefaultOpen\b/.test(source.slice(m.index, closing(source, m.index)))) return true;
  }
  return false;
}

test("each listed paragraph renders only inside a help, never as a page paragraph", () => {
  for (const [file, keys] of Object.entries(MOVED)) {
    const source = readFileSync(new URL(`./${file}`, import.meta.url), "utf8");
    for (const key of keys) {
      const uses = [...source.matchAll(new RegExp(`t\\("${key.replaceAll(".", "\\.")}"`, "g"))].map((m) => m.index);
      assert.ok(uses.length > 0, `${file}: ${key} is still shown somewhere`);
      for (const at of uses) assert.ok(inHelp(source, at), `${file}: ${key} is on the page by default`);
    }
    assert.equal(openedByDefault(source), false, `${file}: a help opened by default`);
    assert.doesNotMatch(source, /useHelp\((?:[^()]|\([^()]*\))*,/, `${file}: a help opened by default`);
  }
});

test("the placement check itself: a listed paragraph in a help's head, after a panel, or in an open help counts as on the page", () => {
  const key = 't("agents.tokens.text")';
  const at = (source) => source.indexOf(key);
  assert.equal(inHelp('<Help head={<p>{t("agents.tokens.lead")}</p>} topic={x}><p>{' + key + '}</p></Help>', at('<Help head={<p>{t("agents.tokens.lead")}</p>} topic={x}><p>{' + key + '}</p></Help>')), true);
  const inHead = '<Help head={<p>{' + key + '}</p>} topic={x}><p>{t("agents.tokens.lead")}</p></Help>';
  assert.equal(inHelp(inHead, at(inHead)), false);
  const afterPanel = '{help.panel(null)}<p>{' + key + '}</p>';
  assert.equal(inHelp(afterPanel, at(afterPanel)), false);
  const inPanel = '{help.panel(<p>{' + key + '}</p>)}';
  assert.equal(inHelp(inPanel, at(inPanel)), true);
  const header = '<PageHeader title={t("agents.title")} help={' + key + '} />';
  assert.equal(inHelp(header, at(header)), true);
  assert.equal(openedByDefault('<Help head={<p className="x">{t("a")}</p>} topic={t("b")} defaultOpen><p>{t("c")}</p></Help>'), true);
  assert.equal(openedByDefault('<Help defaultOpen head={<p>{t("a")}</p>}><p>{t("c")}</p></Help>'), true);
  assert.equal(openedByDefault('<Help head={<p className="x">{t("a")}</p>} topic={t("b")}><p>{t("defaultOpen")}</p></Help>'), false);
});

test("the six new lines kept visible beside a '?' are each one short sentence (≤ 90 characters) in both languages", () => {
  const short = [["agents", "tools.short"], ["agents", "tokens.lead"], ["agents", "skill.snapshotShort"], ["users", "perm.rowRulesShort"], ["users", "attrs.lead"], ["types", "rules.formLead"]];
  for (const language of ["en", "zh"]) {
    for (const [area, key] of short) {
      const text = AREAS[language][area][key];
      assert.ok(text, `${language} ${area}.${key}`);
      assert.ok([...text.replace("{count}", "12")].length <= 90, `${language} ${area}.${key} is ${text.length} long`);
    }
  }
});
