// C1: the change walk on a document's page, held against what POST /api/workspace/change-walk answered on the dosing fixture
// (tests/fixtures/dosing/page-c1.json, which tests/test_rule_items_page.py checks against the service itself).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { confirmerLines, conflictLines, referrerLines, walkClauses, walkCounts, walkHead } from "./changeWalkModel.js";
import { setLocale } from "./i18n/index.js";

const { service } = JSON.parse(readFileSync(new URL("../../../tests/fixtures/dosing/page-c1.json", import.meta.url), "utf8"));
const WALK = service.walk;
const sorted = (xs) => [...xs].sort();

test("every count the walk page shows equals what POST /change-walk returned on the dosing fixture", () => {
  for (const lang of ["en", "zh"]) {
    setLocale(lang);
    const counts = walkCounts(WALK);
    assert.deepEqual(Object.fromEntries(counts.map((c) => [c.key, c.n])), WALK.counts);
    for (const c of counts) assert.ok(c.text.includes(String(c.n)), c.text);
    const view = walkClauses(WALK);
    assert.equal(view.clauses.length, WALK.counts.changes);
    assert.equal(view.other.length, WALK.counts.other_text);
    const items = [...view.clauses.flatMap((c) => c.items), ...view.rest];
    assert.deepEqual(sorted(items.map((i) => i.id)), sorted(WALK.touched.map((t) => t.id)));   // every item sent back is shown once
    assert.equal(items.length, WALK.counts.touched);
    assert.equal(items.filter((i) => i.changed).length, WALK.counts.clause_changed);
    assert.equal(items.flatMap((i) => i.siblings).length, WALK.counts.siblings);
    assert.equal(referrerLines(WALK).length, WALK.counts.referrers);
    const conflicts = conflictLines(WALK);
    assert.deepEqual([conflicts.added.length, conflicts.removed.length], [WALK.counts.conflicts_added, WALK.counts.conflicts_removed]);
    assert.equal(confirmerLines(WALK).length, WALK.packets.length);
  }
  setLocale("en");
});

test("per clause: the kind of change, the items citing it with their label, their siblings and who confirms them", () => {
  setLocale("en");
  const view = walkClauses(WALK);
  const kinds = view.clauses.map((c) => [c.from, c.to, c.kind]);
  assert.deepEqual(kinds, [["DP-20", "DP-20", "value"], ["R2.3", "R2.4", "renumber"], ["R4.1", null, "removed"], ["R11.1", "R11.1", "structural"], ["R11.2", "R11.2", "value"]]);
  const r111 = view.clauses.find((c) => c.from === "R11.1");
  assert.equal(r111.kindWord, "Structure changed");
  const [item] = r111.items;
  assert.equal(item.labelWord, "Clause changed");
  assert.equal(item.siblings.length, WALK.siblings.filter((s) => s.item === item.id).length);
  assert.ok(item.siblings.every((s) => s.text.includes("negative may flip")));
  assert.deepEqual(item.confirmers, WALK.packets.filter((p) => p.touched.some((t) => t.id === item.id)).map((p) => p.person));
  assert.ok(item.confirmers.includes("Bob"));
  const r23 = view.clauses.find((c) => c.from === "R2.3");
  assert.deepEqual(r23.items.map((i) => [i.labelWord, i.changed]), [["Clause unchanged", false]]);
  assert.ok(view.rest.every((i) => !i.changed));
  assert.equal(confirmerLines(WALK).find((p) => p.person === "Bob").text, "28 items sent back, 4 siblings, 2 referrers, 1 conflict pair");
});

test("the head says which versions are compared and that a preview wrote nothing", () => {
  setLocale("en");
  assert.deepEqual(walkHead(WALK), { versions: "Version 1 → version 2", preview: "A preview: nothing was written.", unanchored: "" });
  assert.deepEqual(walkHead({ ...WALK, from: null, preview: false }), { versions: "Only one version: nothing to compare.", preview: "", unanchored: "" });
  assert.match(walkHead({ ...WALK, anchored: false }).unanchored, /earlier version/);
});
