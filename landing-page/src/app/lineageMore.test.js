import assert from "node:assert/strict";
import test from "node:test";

import { gotoNote, pivotLines } from "./explorerModel.js";
import { KIND_LABEL, KIND_STYLE } from "./graphModel.js";
import { setLocale } from "./i18n/index.js";
import { KIND_SHAPE, cardFacts, cardOutline, mapLayout, touchLines, touchedSet } from "./lineageModel.js";

setLocale("en");

const node = (id, kind, extra = {}) => ({ id, kind, name: extra.name ?? id, ...extra });
const NEW_KINDS = ["document", "clause", "term", "rule_item", "case_set", "board"];

test("the new kinds of the lineage have their own colour, label and outline, in English and Chinese", () => {
  const plain = cardOutline("type", 192, 64);
  const outlines = new Set();
  for (const kind of NEW_KINDS) {
    assert.ok(KIND_STYLE[kind]?.colour && KIND_STYLE[kind]?.icon, kind);
    assert.ok(KIND_SHAPE[kind], kind);
    const outline = cardOutline(kind, 192, 64);
    assert.notEqual(outline, plain, kind);
    outlines.add(outline);
    assert.notEqual(KIND_LABEL[kind], `lineage.kind.${kind}`, kind);
  }
  assert.equal(outlines.size, NEW_KINDS.length);   // each its own shape
  assert.equal(KIND_LABEL.rule_item, "Rule item");
  assert.equal(KIND_LABEL.case_set, "Case set");
  setLocale("zh");
  assert.equal(KIND_LABEL.clause, "条款");
  assert.equal(KIND_LABEL.term, "词表用词");
  setLocale("en");
});

test("documents, clauses, rule items and case sets go left to right; a board stands after the types", () => {
  const nodes = [node("document:d1", "document"), node("clause:a1", "clause"), node("reqrule:a1-a", "rule_item"), node("caseset:cases", "case_set"),
    node("dataset:cases", "dataset"), node("objtype:term", "type"), node("term:term:p", "term"), node("board:1", "board")];
  const edges = [{ from: "document:d1", to: "clause:a1" }, { from: "clause:a1", to: "reqrule:a1-a" }, { from: "reqrule:a1-a", to: "caseset:cases" },
    { from: "dataset:cases", to: "caseset:cases" }, { from: "objtype:term", to: "term:term:p" }, { from: "term:term:p", to: "reqrule:a1-a" }, { from: "objtype:term", to: "board:1" }];
  const { positions } = mapLayout(nodes, edges);
  const x = (id) => positions[id].x;
  assert.ok(x("document:d1") < x("clause:a1"));
  assert.ok(x("clause:a1") < x("reqrule:a1-a"));
  assert.ok(x("objtype:term") < x("term:term:p"));
  assert.ok(x("term:term:p") < x("reqrule:a1-a"));
  assert.ok(x("reqrule:a1-a") < x("caseset:cases"));
  assert.ok(x("objtype:term") < x("board:1"));
});

test("a case set's card says its cases, what it cannot trace and the version it ran on; a rule item names its document", () => {
  const cases = cardFacts(node("caseset:cases", "case_set", { cases: 25, cant_trace_count: 1, ran_on: { dataset: "cases", version: 1, now: 2 } }));
  assert.deepEqual(cases.stats.map((s) => [s.key, s.n]), [["cases", 25], ["cant_trace", 1]]);
  assert.equal(cases.sub, "ran on v1 (now v2)");
  assert.equal(cardFacts(node("reqrule:x-a", "rule_item", { document_name: "Dosing spec", state: "confirmed" })).sub, "Dosing spec");
  assert.deepEqual(cardFacts(node("board:1", "board", { cards: 3 })).stats.map((s) => [s.key, s.n]), [["cards", 3]]);
});

test("what a change touches: the nodes to light, and lines naming the cases citing them and what cannot be traced", () => {
  const result = { touches: "clause:a1", touched: ["reqrule:a1-a", "reqrule:b-a", "caseset:cases"], cases: { cases: ["C05", "C06"] },
    cant_trace: [{ at: "caseset:cases", case: "X01", cited: "R99.9", reason: "No rule item had the clause R99.9" }] };
  assert.deepEqual([...touchedSet(result)].sort(), ["caseset:cases", "clause:a1", "reqrule:a1-a", "reqrule:b-a"]);
  const byId = { "reqrule:a1-a": node("reqrule:a1-a", "rule_item"), "reqrule:b-a": node("reqrule:b-a", "rule_item"), "caseset:cases": node("caseset:cases", "case_set") };
  assert.deepEqual(touchLines(result, byId), [
    "A change here touches 3: 2 rule items, 1 case set",
    "Cases citing them in cases: C05, C06",
    "Can't trace: X01 cites R99.9 (No rule item had the clause R99.9)",
  ]);
  assert.deepEqual(touchLines({ touches: "x", touched: [], cases: {}, cant_trace: [] }, {}), ["Nothing on the lineage reads it"]);
  assert.equal(touchedSet(null).size, 0);
});

test("the explorer offers a many-to-many pivot, and says who can confirm one that is not confirmed", () => {
  assert.equal(gotoNote({ cardinality: "many_to_many", confirmed: true, who_can_confirm: [] }), ", many to many");
  assert.equal(gotoNote({ cardinality: "many_to_one", confirmed: false, who_can_confirm: ["Bob", "Root"] }), ", relation not confirmed (who can confirm: Bob, Root)");
  assert.equal(gotoNote({ cardinality: "many_to_one", confirmed: true }), "");
});

test("a pivot's counts per side and its overlap, and a grey line while its relation waits", () => {
  const pivot = { name: "Article has tag", confirmed: true, who_can_confirm: [], cardinality: "many_to_many",
    sides: { source: { name: "Article", objects: 3, linked: 3 }, target: { name: "Tag", objects: 3 } }, overlap: { sources: 1, targets: 1, any: true } };
  assert.deepEqual(pivotLines(pivot), [
    { text: "3 Article objects picked, 3 of them linked; 3 Tag objects reached", grey: false },
    { text: "1 Article reaches more than one Tag, and 1 Tag is reached from more than one Article: totals added up per Article count them more than once", grey: false },
  ]);
  const waiting = pivotLines({ ...pivot, confirmed: false, who_can_confirm: ["Bob"], overlap: { sources: 0, targets: 0, any: false } });
  assert.deepEqual(waiting.at(-1), { text: "“Article has tag” is not confirmed yet, so this set is grey. Who can confirm it: Bob", grey: true });
  assert.equal(waiting.length, 2);
  assert.deepEqual(pivotLines(null), []);
  const one = pivotLines({ ...pivot, sides: { source: { name: "Article", objects: 1, linked: 1 }, target: { name: "Tag", objects: 1 } }, overlap: null });
  assert.equal(one[0].text, "1 Article object picked, 1 of them linked; 1 Tag object reached");
  setLocale("zh");
  assert.equal(pivotLines(pivot)[0].text, "选了 3 个Article，其中 3 个连上了；连到 3 个Tag");
  setLocale("en");
});

test("a watch is drawn with the uses, in its own shape, and says when it tells", () => {
  assert.ok(KIND_STYLE.watch?.colour && KIND_STYLE.watch?.icon);
  assert.equal(KIND_LABEL.watch, "Watch");
  const outlines = new Set([...NEW_KINDS, "watch"].map((k) => cardOutline(k, 192, 64)));
  assert.equal(outlines.size, NEW_KINDS.length + 1);
  const nodes = [node("objtype:a", "type"), node("derived:a:d", "derived", { type_name: "A" }), node("watch:1", "watch", { when_text: "above 1000" }), node("board:1", "board", { cards: 1 })];
  const edges = [{ from: "objtype:a", to: "derived:a:d" }, { from: "derived:a:d", to: "watch:1" }, { from: "derived:a:d", to: "board:1" }];
  const { positions } = mapLayout(nodes, edges);
  assert.equal(positions["watch:1"].x, positions["board:1"].x);   // the same column as the boards
  assert.equal(cardFacts(nodes[2]).sub, "above 1000");
  assert.deepEqual(touchLines({ touches: "derived:a:d", touched: ["watch:1"] }, { "watch:1": nodes[2] }), ["A change here touches 1: 1 watch"]);
  setLocale("zh");
  assert.equal(KIND_LABEL.watch, "提醒");
  setLocale("en");
});

test("an AI-generated derived property is drawn as derived and labelled AI", () => {
  const ai = node("derived:t:c", "derived", { type_name: "Ticket", derived_kind: "ai", ai_generated: true, state: "confirmed" });
  const plain = node("derived:t:n", "derived", { type_name: "Ticket", derived_kind: "function", state: "confirmed" });
  assert.equal(cardFacts(ai).sub, "Ticket · AI-generated");
  assert.equal(cardFacts(plain).sub, "Ticket");
  assert.equal(cardOutline(ai.kind, 192, 64), cardOutline(plain.kind, 192, 64));
  setLocale("zh");
  assert.match(cardFacts(ai).sub, /AI 生成/);
  setLocale("en");
});

test("each column heading names what sits in it and fits above its column", () => {
  const kinds = ["source", "document", "dataset", "clause", "pipeline", "type", "relation", "term", "derived", "action", "rule_item", "board", "watch", "case_set"];
  for (const locale of ["en", "zh"]) {
    setLocale(locale);
    const { columns } = mapLayout(kinds.map((k) => node(`${k}:1`, k)), []);
    for (const c of columns) {   // an upper-case Latin letter with the heading's spacing is about 7.4px at 11px, a Chinese character 11px; the count needs 16px
      const width = [...c.label].reduce((sum, ch) => sum + (ch.charCodeAt(0) > 255 ? 11 : 7.4), 0);
      assert.ok(width <= c.w - 16, `${locale}: ${c.label}`);
    }
    const derived = columns.find((c) => c.key === "derived").label;
    assert.match(derived, locale === "en" ? /rules/i : /规则/);
  }
  setLocale("en");
});
