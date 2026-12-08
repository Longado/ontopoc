import assert from "node:assert/strict";
import test from "node:test";

import { KIND_LABEL, KIND_STYLE } from "./graphModel.js";
import { setLocale } from "./i18n/index.js";
import { KIND_SHAPE, cardFacts, cardOutline, mapLayout, touchLines } from "./lineageModel.js";

setLocale("en");

const node = (id, kind, extra = {}) => ({ id, kind, name: extra.name ?? id, ...extra });

test("a page and an agent profile each have their own colour, label and outline, in English and Chinese", () => {
  const outlines = new Set(["document", "clause", "term", "rule_item", "case_set", "board", "watch", "page", "profile"].map((k) => cardOutline(k, 192, 64)));
  assert.equal(outlines.size, 9);
  for (const kind of ["page", "profile"]) {
    assert.ok(KIND_STYLE[kind]?.colour && KIND_STYLE[kind]?.icon, kind);
    assert.ok(KIND_SHAPE[kind], kind);
  }
  assert.equal(KIND_LABEL.page, "Page");
  assert.equal(KIND_LABEL.profile, "Agent");
  setLocale("zh");
  assert.equal(KIND_LABEL.page, "页面");
  assert.equal(KIND_LABEL.profile, "智能体");
  setLocale("en");
});

test("pages and agents stand after the boards they hold, in a column of their own", () => {
  const nodes = [node("objtype:a", "type"), node("objaction:x", "action", { type_name: "A" }), node("board:1", "board", { cards: 2 }),
    node("page:1", "page", { parts: 3 }), node("agentprofile:desk", "profile", { skills: ["ask_steps"] })];
  const edges = [{ from: "objtype:a", to: "objaction:x" }, { from: "objtype:a", to: "board:1" }, { from: "board:1", to: "page:1" }, { from: "objaction:x", to: "page:1" },
    { from: "objtype:a", to: "agentprofile:desk" }];
  const { positions, columns } = mapLayout(nodes, edges);
  assert.ok(positions["board:1"].x < positions["page:1"].x);
  assert.equal(positions["page:1"].x, positions["agentprofile:desk"].x);
  const last = columns.at(-1);
  assert.equal(last.label, "Pages and agents");
  setLocale("zh");
  assert.equal(mapLayout(nodes, edges).columns.at(-1).label, "页面和智能体");
  setLocale("en");
});

test("a page's card counts its parts and what it cannot trace; an agent's card names its skills, imported skills and outside tools", () => {
  assert.deepEqual(cardFacts(node("page:1", "page", { parts: 4, cant_trace: [{ card: "x", reason: "r" }] })).stats.map((s) => [s.key, s.n]), [["parts", 4], ["cant_trace", 1]]);
  const agent = cardFacts(node("agentprofile:desk", "profile", { skills: ["ask_steps", "documents"], imported_skills: 1, tools: 2, state: "confirmed" }));
  assert.deepEqual(agent.stats.map((s) => [s.key, s.n]), [["skills", 3], ["tools", 2]]);
  assert.equal(agent.sub, "Ask in steps, Document answers");
  setLocale("zh");
  assert.equal(cardFacts(node("agentprofile:desk", "profile", { skills: ["ask_steps"], imported_skills: 0, tools: 0 })).sub, "分几步回答");
  setLocale("en");
});

test("what a change touches counts pages and agents, and names a page part it cannot trace", () => {
  const byId = { "page:1": node("page:1", "page"), "agentprofile:desk": node("agentprofile:desk", "profile") };
  const result = { touches: "objtype:a", touched: ["page:1", "agentprofile:desk"], cases: {}, cant_trace: [{ at: "page:1", card: "x", reason: "The kind is wrong" }] };
  assert.deepEqual(touchLines(result, byId), ["A change here touches 2: 1 page, 1 agent", "Can't trace: card “x” (The kind is wrong)"]);
  setLocale("zh");
  assert.match(touchLines(result, byId)[0], /1 个页面/);
  assert.match(touchLines(result, byId)[0], /1 个智能体/);
  setLocale("en");
});
