import assert from "node:assert/strict";
import test from "node:test";
import { setLocale } from "./i18n/index.js";

import { groupFilterOptions, groupLabel, groupSections, groupOfType, groupsNote } from "./groupModel.js";

setLocale("en");

// The lab's shape: 35 types in 5 groups of 7.
const GROUP_NAMES = ["Equipment", "People", "Samples", "Standards", "Tests"];
const TYPES = Array.from({ length: 35 }, (_, i) => ({ id: `t${String(i).padStart(2, "0")}`, name: `Type ${i}` }));
const LISTING = {
  groups: GROUP_NAMES.map((name, g) => ({ id: g + 1, name, types: TYPES.filter((_, i) => i % 5 === g).map((ty) => ty.id), count: 7 })),
  ungrouped: [],
  note: "A group only arranges lists: it grants no access and changes no answer.",
};

test("35 types in 5 groups read as 5 sections of 7, in the listing's order, each type once", () => {
  const sections = groupSections(TYPES, LISTING);
  assert.deepEqual(sections.map((s) => s.name), GROUP_NAMES);
  assert.deepEqual(sections.map((s) => s.items.length), [7, 7, 7, 7, 7]);
  assert.equal(new Set(sections.flatMap((s) => s.items.map((ty) => ty.id))).size, 35);
  assert.deepEqual(sections[1].items.map((ty) => ty.id), ["t01", "t06", "t11", "t16", "t21", "t26", "t31"]);   // the list's own order within a group
});

test("types in no group come last, under no name; with no groups the list is one plain section", () => {
  const listing = { groups: [{ id: 4, name: "Sales", types: ["order"], count: 1 }], ungrouped: ["part"] };
  const sections = groupSections([{ id: "part" }, { id: "order" }, { id: "draft" }], listing);
  assert.deepEqual(sections.map((s) => [s.name, s.items.map((x) => x.id)]), [["Sales", ["order"]], [null, ["part", "draft"]]]);   // a type the listing does not name (a new draft) is ungrouped
  assert.deepEqual(groupSections([{ id: "a" }], { groups: [], ungrouped: ["a"] }).map((s) => s.name), [null]);
  assert.deepEqual(groupSections([{ id: "a" }], null).map((s) => s.name), [null]);   // the listing not loaded yet: the plain list
});

test("a group with none of the shown items is not a section (the Q&A scope holds only confirmed types)", () => {
  const listing = { groups: [{ id: 1, name: "Drafts", types: ["draft"], count: 1 }, { id: 2, name: "Sales", types: ["order"], count: 1 }], ungrouped: [] };
  assert.deepEqual(groupSections([{ id: "order" }], listing).map((s) => s.name), ["Sales"]);
});

test("the map filter offers every group with its count, after the whole map", () => {
  const options = groupFilterOptions(LISTING);
  assert.equal(options.length, 6);
  assert.deepEqual(options[0], { value: "", label: "All object types" });
  assert.deepEqual(options[1], { value: "1", label: "Equipment (7)" });   // by id: two groups may share a name
});

test("a type's group, and the note that a group grants nothing", () => {
  assert.equal(groupOfType(LISTING, "t03").name, "Standards");
  assert.equal(groupOfType(LISTING, "nothing"), null);
  assert.match(groupsNote(LISTING), /grants no access/);
  assert.match(groupsNote(null), /grants no access/);   // said even before the listing arrives
});

test("two groups of one name are two sections and two options, each told apart by its place among them", () => {
  const listing = { groups: [{ id: 3, name: "Vault", types: ["part"], count: 1 }, { id: 7, name: "Vault", types: ["secret"], count: 1 }, { id: 8, name: "Sales", types: ["order"], count: 1 }], ungrouped: [] };
  const sections = groupSections([{ id: "part" }, { id: "secret" }, { id: "order" }], listing);
  assert.deepEqual(sections.map((s) => [s.id, s.label, s.items.map((x) => x.id)]), [[3, "Vault (1)", ["part"]], [7, "Vault (2)", ["secret"]], [8, "Sales", ["order"]]]);
  assert.deepEqual(groupFilterOptions(listing).slice(1).map((o) => [o.value, o.label]), [["3", "Vault (1) (1)"], ["7", "Vault (2) (1)"], ["8", "Sales (1)"]]);
  assert.equal(groupLabel(listing, listing.groups[2]), "Sales");   // a name no other group has is shown as it is
  setLocale("zh");
  assert.equal(groupLabel(listing, listing.groups[1]), "Vault（2）");
  setLocale("en");
});

test("the labels a reader sees do not show the ids: a hidden group of the same name, made in between, changes none of them", () => {
  // the same two groups this reader sees; in the second state another Vault they may not see was made between them, so the second one's id is higher
  const without = { groups: [{ id: 3, name: "Vault", types: ["part"], count: 1 }, { id: 4, name: "Vault", types: ["bolt"], count: 1 }], ungrouped: [] };
  const withHidden = { groups: [{ id: 3, name: "Vault", types: ["part"], count: 1 }, { id: 5, name: "Vault", types: ["bolt"], count: 1 }], ungrouped: [] };
  const labels = (listing) => [...listing.groups.map((g) => groupLabel(listing, g)), ...groupFilterOptions(listing).map((o) => o.label),
    ...groupSections([{ id: "part" }, { id: "bolt" }], listing).map((s) => s.label)];
  assert.deepEqual(labels(withHidden), labels(without));
  assert.ok(labels(without).every((l) => !/#|3|4|5/.test(l)), labels(without));   // no id shown
  const reversed = { ...without, groups: [...without.groups].reverse() };   // the place is by id, not by the order sent
  assert.deepEqual(reversed.groups.map((g) => groupLabel(reversed, g)), ["Vault (2)", "Vault (1)"]);
});
