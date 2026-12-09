import assert from "node:assert/strict";
import test from "node:test";

import { answerDownloadHref, typeDownloadHref } from "./api.js";
import { setLocale } from "./i18n/index.js";
import { answerDownloads } from "./qaModel.js";

setLocale("zh");   // these tests assert the Chinese words, and the English ones once

test("a kept answer with a table offers its CSV and .xlsx; one without a table, unsaved or withheld offers none", () => {
  const listed = { id: 7, status: "answered", answer: { total: 2, objects: { columns: [], rows: [["a"], ["b"]], page: 1, pages: 1 } } };
  assert.deepEqual(answerDownloads(listed).map((d) => [d.href, d.label]), [
    ["/api/workspace/ask/7/download?format=csv", "下载 CSV"],
    ["/api/workspace/ask/7/download?format=xlsx", "下载 Excel（含出处）"],
  ]);
  assert.equal(answerDownloads({ id: 8, status: "answered", answer: { groups: [["华东", 3]], total_groups: 1 } }).length, 2);
  assert.deepEqual(answerDownloads({ id: 9, status: "answered", answer: { total: 16 } }), []);   // a count: no table
  assert.deepEqual(answerDownloads({ status: "answered", answer: listed.answer }), []);   // a query not kept: no id to download by
  assert.deepEqual(answerDownloads({ ...listed, withheld: { types: ["订单"] } }), []);
  assert.deepEqual(answerDownloads({ ...listed, rows_not_kept: true }), []);   // a list at the end of a plan in steps is not worked out again
  assert.deepEqual(answerDownloads({ id: 10, status: "refused" }), []);
  setLocale("en");
  assert.deepEqual(answerDownloads(listed).map((d) => d.label), ["Download CSV", "Download Excel (with provenance)"]);
  setLocale("zh");
});

test("a type's rows download as one .xlsx", () => {
  assert.equal(typeDownloadHref("order"), "/api/workspace/types/order/download");
  assert.equal(typeDownloadHref("a b"), "/api/workspace/types/a%20b/download");
  assert.equal(answerDownloadHref(3, "xlsx"), "/api/workspace/ask/3/download?format=xlsx");
});
