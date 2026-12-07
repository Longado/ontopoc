import assert from "node:assert/strict";
import test from "node:test";

import { setLocale } from "./i18n/index.js";
import { CARDINALITY_LABEL, keyPairText, overlapNote, previewPayload, relationPayload, relationProblem, sentenceParts, sideLines } from "./relationModel.js";
import { rangeNotes } from "./qaModel.js";

setLocale("en");

const form = { english: "article_tag", name: "Article has tag", description: "", from: "article", to: "tag", cardinality: "many_to_many", fromColumn: "id", toColumn: "tag",
  link: { dataset: "article_tags", fromColumn: "article", toColumn: "tag" } };

test("many to many is a cardinality the form offers, and reads as a sentence", () => {
  assert.equal(CARDINALITY_LABEL.many_to_many, "Many to many");
  assert.deepEqual(sentenceParts({ cardinality: "many_to_many", from_name: "Article", to_name: "Tag" }), ["Each ", "Article", " links to many ", "Tag"]);
});

test("a relation through a link table, and one on several columns, read as the columns they join", () => {
  assert.equal(keyPairText({ from_name: "Article", to_name: "Tag", from_column: "id", to_column: "tag", link: { dataset: "article_tags", from_column: "article", to_column: "tag" } }),
    "Article.id = article_tags.article · article_tags.tag = Tag.tag");
  assert.equal(keyPairText({ from_name: "Parcel", to_name: "Slot", from_column: ["site", "slot"], to_column: ["site", "slot"] }), "Parcel.site + slot = Slot.site + slot");
  assert.equal(keyPairText({ from_name: "Order", from_column: "customer_id", to_name: "Customer", to_column: "customer_id" }), "Order.customer_id = Customer.customer_id");   // one pair, as before
});

test("the form sends a link table and several column pairs in the service's field names, and one pair as a plain column", () => {
  assert.deepEqual(relationPayload(form), { english_name: "article_tag", name: "Article has tag", description: "", from: "article", to: "tag", cardinality: "many_to_many",
    from_column: "id", to_column: "tag", link: { dataset: "article_tags", from_column: "article", to_column: "tag" } });
  const shared = { ...form, link: null, fromColumn: ["variable", "value"], toColumn: ["variable", "value"] };
  assert.deepEqual(relationPayload(shared).from_column, ["variable", "value"]);
  assert.equal("link" in relationPayload(shared), false);
  assert.deepEqual(relationPayload({ ...shared, fromColumn: ["variable"], toColumn: ["variable"] }).from_column, "variable");
  assert.equal("link" in relationPayload({ ...form, cardinality: "many_to_one" }), false);   // a link only goes with many to many
  assert.deepEqual(previewPayload(form).link, { dataset: "article_tags", from_column: "article", to_column: "tag" });
});

test("the form says when the column pairs do not line up or the link table is half picked", () => {
  assert.equal(relationProblem(form, false), "");
  assert.equal(relationProblem({ ...form, fromColumn: ["site", "slot"], toColumn: ["site"] }, false), "Pick the same number of columns on each side");
  assert.equal(relationProblem({ ...form, link: { dataset: "article_tags", fromColumn: "", toColumn: "tag" } }, false), "Choose the link table's column for each side");
  assert.equal(previewPayload({ ...form, link: { dataset: "article_tags", fromColumn: "", toColumn: "tag" } }), null);
});

test("a many-to-many check reads as one line per side, with the near misses and the link rows that match neither", () => {
  const check = {
    link: { dataset: "article_tags", version: 1, rows: 7, neither: 1 },
    sides: {
      from: { name: "Article", rows: 7, matched: 5, unmatched: 2, empty: 0, if_trimmed: 1, respelled: 0, unlinked: 1, samples: [{ key: "A8" }, { key: "A9" }] },
      to: { name: "Tag", rows: 7, matched: 5, unmatched: 2, empty: 0, if_trimmed: 0, respelled: 0, unlinked: 1, samples: [{ key: "T8" }, { key: "T9" }] },
    },
  };
  assert.deepEqual(sideLines(check), [
    "Article: 5 of 7 link rows find one; 2 do not (A8, A9); 1 of them would match if letter case and spaces were ignored; 1 Article is named by no link row",
    "Tag: 5 of 7 link rows find one; 2 do not (T8, T9); 1 Tag is named by no link row",
    "1 link row finds neither end",
  ]);
  const shared = { sides: { from: { name: "Answer", rows: 6, matched: 4, unmatched: 2, empty: 0, if_trimmed: 1, respelled: 1, samples: [] }, to: { name: "Label", rows: 6, matched: 6, unmatched: 0, empty: 0, if_trimmed: 0, respelled: 0, samples: [] } } };
  assert.deepEqual(sideLines(shared), [
    "Answer: 4 of 6 rows have a match in Label; 2 do not; 1 of them would match if letter case and spaces were ignored; 1 matched only when read as a key (outer spaces trimmed, numbers by value)",
    "Label: all 6 rows have a match in Answer",
  ]);
  assert.deepEqual(sideLines({ numbers: { rows: 3 } }), []);   // a relation with one key pair has no sides
});

test("an answer whose groups overlap across a many-to-many relation says so under the answer", () => {
  const record = { evidence: { overlap: { objects: 2, start: "Answer", relations: ["Answer reads as label"], examples: ["a1", "a2"] } } };
  assert.equal(overlapNote(record), "2 Answer objects fall in more than one group through Answer reads as label (a1, a2): each group is right on its own, but the groups add up to more than the total");
  assert.ok(rangeNotes(record).includes(overlapNote(record)));
  assert.equal(overlapNote({ evidence: {} }), "");
});
