import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { getLocale, setLocale } from "./i18n/index.js";
import { reasonSource, refusalBranch, stepSource } from "./qaModel.js";

// A refusal of a kind the card has no branch for says why in the service's own sentence (in the asker's language), so a new kind is never a bare "No answer".
test("a refusal whose kind has no branch of its own shows the service's reason, in either language", () => {
  const zh = "“amount”是管道“P1”关联后写出的数：关联把一行变成了几行，这个数重复了，加起来会把同一笔算好几次，所以不算。";
  const before = getLocale();
  const en = "\"amount\" was written by the pipeline \"P1\" after a join turned one row into several: the figure repeats, and adding it up would count the same amount several times";
  for (const language of ["zh", "en"]) {
    setLocale(language);
    const reason = language === "zh" ? zh : en;
    for (const refusal of [{ kind: "repeated" }, { kind: "not_measured", dataset: "line_amounts", version: 1 }, { kind: "unwalkable" }, { kind: "a_kind_not_written_yet" }, undefined]) {
      assert.deepEqual(refusalBranch({ status: "query_limit", reason, refusal }), { kind: "reason", text: reason }, JSON.stringify(refusal));
    }
    for (const kind of ["unsettled", "not_in_scope", "definition_unmet"]) {
      assert.equal(refusalBranch({ status: "refused", reason, refusal: { kind } }).kind, kind);
    }
  }
  setLocale(before);
});

test("a refusal whose reason is the model's own words says so, on the card and on the step; a reason the service found does not", () => {
  const before = getLocale();
  for (const [language, words] of [["zh", "模型"], ["en", "model's reading"]]) {
    setLocale(language);
    assert.ok(reasonSource({ status: "query_limit", reason: "r", reason_from_model: true }).includes(words));
    assert.equal(reasonSource({ status: "query_limit", reason: "r" }), null);
    assert.equal(reasonSource({ status: "query_limit", reason: "r", reason_from_model: false }), null);
    assert.ok(stepSource({ name: "Result", text: "r", failed: true, from_model: true }).includes(words));
    assert.equal(stepSource({ name: "Result", text: "r", failed: true }), null);
    const quoted = reasonSource({ status: "refused", reason: "r", refusal: { kind: "action_check" }, quotes_model: true });   // the service's sentence, the model's names in it
    assert.ok(quoted.includes(language === "zh" ? "模型写的" : "the model wrote") && quoted !== reasonSource({ reason: "r", reason_from_model: true }));
    assert.ok(stepSource({ name: "Check", text: "r", failed: true, quotes_model: true }).includes(language === "zh" ? "模型写的" : "the model wrote"));
  }
  setLocale(before);
  const page = readFileSync(new URL("./QaPage.jsx", import.meta.url), "utf8");
  const card = page.slice(page.indexOf("function Refusal("), page.indexOf("export function Answer("));
  assert.equal(card.match(/reasonSource\(record\) && /g).length, 2);   // beside both places the card prints record.reason as the refusal's reason
  assert.match(page, /stepSource\(s\)/);
});

test("the Q&A refusal card reads its branch from the model: no kind falls through without a reason", () => {
  const page = readFileSync(new URL("./QaPage.jsx", import.meta.url), "utf8");
  const card = page.slice(page.indexOf("function Refusal("), page.indexOf("export function Answer("));
  assert.match(card, /refusalBranch\(record\)/);
  assert.doesNotMatch(card, /\{!r && /);
});

test("a refusal that carries the model's reason beside the service's prints it under its own label", () => {
  const page = readFileSync(new URL("./QaPage.jsx", import.meta.url), "utf8");
  const card = page.slice(page.indexOf("function Refusal("), page.indexOf("export function Answer("));
  assert.match(card, /r\?\.reason_from_model === true && r\.reason && /);   // the service's reason is record.reason; the model's is the refusal's own reason
  assert.match(card, /reasonSource\(r\)/);
  assert.match(card, /\{r\.reason\}/);
  const before = getLocale();
  setLocale("en");
  assert.equal(reasonSource({ reason: "r", reason_from_model: true }), reasonSource({ status: "query_limit", reason: "r", reason_from_model: true }));
  setLocale(before);
});

test("under an empty lookup's note the line about the model's words points up, in either language", () => {
  const before = getLocale();
  for (const [language, up, down] of [["zh", "上面", "下面"], ["en", "above", "below"]]) {
    setLocale(language);
    for (const label of [{ quotes_model: true }, { reason_from_model: true }]) {
      const record = { status: "no_data", reason: "r", ...label };
      assert.ok(reasonSource(record, "above").includes(up) && !reasonSource(record, "above").includes(down), JSON.stringify(label));
      assert.ok(reasonSource(record).includes(down), JSON.stringify(label));   // the refusal card prints it above the reason
    }
    assert.equal(reasonSource({ status: "no_data", reason: "r" }, "above"), null);
  }
  setLocale(before);
  const page = readFileSync(new URL("./QaPage.jsx", import.meta.url), "utf8");
  const answer = page.slice(page.indexOf("export function Answer("));
  assert.match(answer, /view\.note && reasonSource\(record, "above"\) && <p className="muted small">\{reasonSource\(record, "above"\)\}<\/p>/);   // it comes after the note
});

// The first-hour walk (2026-12-08): nothing confirmed to answer from. The service names what is missing and the page it is made on (refusal.next: [{href, text}]);
// the card shows each as a link.
test("a refusal with nothing in scope links each next step the service names", () => {
  const page = readFileSync(new URL("./QaPage.jsx", import.meta.url), "utf8");
  const card = page.slice(page.indexOf("function Refusal("), page.indexOf("export function Answer("));
  const scope = card.slice(card.indexOf('r?.kind === "not_in_scope"'), card.indexOf('r?.kind === "definition_unmet"'));
  assert.match(scope, /r\.next\??\.map\(/);
  assert.match(scope, /href=\{n\.href\}/);
  assert.match(scope, /\{n\.text\}/);
});
