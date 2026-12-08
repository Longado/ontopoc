import assert from "node:assert/strict";
import test from "node:test";
import { filterDatasets, originLink, readerLinks, sortDatasets } from "./datasetModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("zh");   // these tests assert the Chinese words; the English ones are in english.test.js

const list = [
  { name: "订单", rows: 160, columns: 8, version: 2, updated_at: "2026-11-15T10:00:00", origin: "upload" },
  { name: "客户", rows: 30, columns: 5, version: 1, updated_at: "2026-11-16T09:00:00", origin: "source:erp/public.customer" },
  { name: "工单关联订单", rows: 90, columns: 4, version: 3, updated_at: "2026-11-14T09:00:00", origin: "pipeline:工单关联订单@run3" },
];

test("search matches the name or the source, ignoring case", () => {
  assert.deepEqual(filterDatasets(list, "客").map((d) => d.name), ["客户"]);
  assert.deepEqual(filterDatasets(list, "ERP").map((d) => d.name), ["客户"]);
  assert.equal(filterDatasets(list, "  ").length, 3);
  assert.equal(filterDatasets(list, "没有").length, 0);
});

test("sorting by rows or updated time, both ways, without changing the list", () => {
  assert.deepEqual(sortDatasets(list, "rows", "desc").map((d) => d.rows), [160, 90, 30]);
  assert.deepEqual(sortDatasets(list, "updated_at", "desc").map((d) => d.name), ["客户", "订单", "工单关联订单"]);
  assert.deepEqual(sortDatasets(list, "name", "asc").map((d) => d.name), [...list.map((d) => d.name)].sort((a, b) => a.localeCompare(b, "zh")));
  assert.equal(list[0].name, "订单");
});

test("an origin becomes a label and, where there is a page, a link", () => {
  assert.deepEqual(originLink("upload"), { kind: "upload", label: "上传", href: null });
  assert.deepEqual(originLink("source:erp/public.customer"), { kind: "source", label: "数据源 erp（表 public.customer）", href: "#/sources/erp" });
  assert.deepEqual(originLink("pipeline:工单关联订单@run3"), { kind: "pipeline", label: "管道 工单关联订单（第 3 次运行）", href: "#/pipelines/%E5%B7%A5%E5%8D%95%E5%85%B3%E8%81%94%E8%AE%A2%E5%8D%95" });
  assert.deepEqual(originLink("pipeline"), { kind: "pipeline", label: "管道（你没有权限看）", href: null });
  assert.equal(originLink("something").kind, "other");
  assert.deepEqual(originLink("case_drafter:case_drafter.v1:deepseek/deepseek-v4.1-flash"),
                   { kind: "drafted", label: "AI 起草的用例（deepseek/deepseek-v4.1-flash，case_drafter.v1），级别：草稿", href: "#/cases" });
});

test("readers link to their page: pipelines by name, types by the id found from their name", () => {
  const links = readerLinks([{ kind: "管道", name: "p1" }, { kind: "对象类型", name: "订单" }, { kind: "对象类型", name: "未知" }], { 订单: "order" });
  assert.deepEqual(links, [
    { kind: "管道", name: "p1", href: "#/pipelines/p1" },
    { kind: "对象类型", name: "订单", href: "#/types/order/props" },
    { kind: "对象类型", name: "未知", href: null },
  ]);
});

// The first-hour walk (2026-12-08): the download of a set the case drafter wrote went out with nothing beside it saying the cases are the model's.
test("the download links of a set the model drafted say the file is the model's draft, in both languages; any other set's say nothing", async () => {
  const { readFileSync } = await import("node:fs");
  const { getLocale, t } = await import("./i18n/index.js");
  const { downloadNote } = await import("./datasetModel.js");
  const before = getLocale();
  for (const [language, word] of [["zh", "AI 起草"], ["en", "drafted by AI"]]) {
    setLocale(language);
    assert.ok(downloadNote({ drafted_by_model: true }).includes(word), language);
    assert.equal(downloadNote({ drafted_by_model: false }), null);
    assert.equal(downloadNote({}), null);
    assert.notEqual(t("data.preview.drafted"), "data.preview.drafted");
  }
  setLocale(before);
  const page = readFileSync(new URL("./DatasetPage.jsx", import.meta.url), "utf8");
  const preview = page.slice(page.indexOf("function Preview("), page.indexOf("function", page.indexOf("function Preview(") + 10));
  assert.match(preview, /downloadNote\(page\)/);
});

// D-1, the mark travels with the data: a pipeline's AI step, or a person's edited re-upload of a drafted set, still holds the model's words.
test("a version with model-written columns says which, and who edited them; a column says AI-written; owning words takes a request and a second person", async () => {
  const { readFileSync } = await import("node:fs");
  const { getLocale } = await import("./i18n/index.js");
  const { downloadNote, groupsNote, mayConfirmOwn, modelWrittenBadge, ownPendingText, ownableColumns } = await import("./datasetModel.js");
  const before = getLocale();
  for (const [language, word, edited] of [["zh", "AI 写的", "Ann 改过"], ["en", "AI-written", "edited by Ann"]]) {
    setLocale(language);
    assert.ok(downloadNote({ model_written: true, model_edited_by: [] }).includes(word), language);
    assert.ok(downloadNote({ model_written: true, model_edited_by: ["Ann"] }).includes(edited), language);
    assert.ok(!downloadNote({ model_written: true }).includes(edited), language);
    assert.equal(modelWrittenBadge({ name: "purpose", model_written: true }), word);
    const pending = ownPendingText({ own_request: { who: "Ann", columns: ["purpose", "steps"] } });
    assert.ok(pending.includes("Ann") && pending.includes("purpose"), language);
    assert.ok(groupsNote({ groups_model_written: true }).includes(language === "zh" ? "模型写的" : "a model wrote"), language);
  }
  setLocale(before);
  assert.ok(downloadNote({ drafted_by_model: true, model_written: true }).includes("AI 起草"));   // the drafter's own version says it was drafted
  assert.equal(downloadNote({ model_written: false }), null);
  assert.equal(modelWrittenBadge({ name: "purpose" }), null);
  assert.equal(modelWrittenBadge({ name: "label", model_written: true, ai_generated: true }), null);   // an AI-generated property has its own badge
  const changed = { purpose: 1, steps: 0 };
  assert.deepEqual(ownableColumns({ model_written: true, origin: "upload", model_changed: changed }), [{ column: "purpose", changed: 1 }]);   // an untouched column cannot be owned
  assert.deepEqual(ownableColumns({ model_written: true, origin: "upload", model_changed: { ...changed, my_refs: 0 }, model_matched: ["my_refs"] }),
    [{ column: "purpose", changed: 1 }, { column: "my_refs", changed: 0 }]);   // marked only by matching on this upload: ownable unchanged, by two people
  assert.deepEqual(ownableColumns({ model_written: true, drafted_by_model: true, origin: "case_drafter:v1:m", model_changed: changed }), []);
  assert.deepEqual(ownableColumns({ model_written: true, origin: "pipeline:p@run3", model_changed: changed }), []);
  assert.deepEqual(ownableColumns({ model_written: true, origin: "upload", model_changed: changed, own_request: { who: "Ann", columns: ["purpose"] } }), []);   // one waits
  assert.equal(ownPendingText({}), null);
  assert.equal(mayConfirmOwn({ own_request: { who: "Ann", columns: ["purpose"], mine: true } }), false);   // the person who asked cannot confirm
  assert.equal(mayConfirmOwn({ own_request: { who: "Ann", columns: ["purpose"], mine: false } }), true);
  assert.equal(groupsNote({}), null);
  const page = readFileSync(new URL("./DatasetPage.jsx", import.meta.url), "utf8");
  const preview = page.slice(page.indexOf("function Preview("), page.indexOf("function", page.indexOf("function Preview(") + 10));
  assert.match(preview, /modelWrittenBadge\(c\)/);
  assert.match(preview, /<OwnWords page=\{page\}/);
  assert.match(readFileSync(new URL("./ChartView.jsx", import.meta.url), "utf8"), /groupsNote\(result\)/);
  for (const name of ["Explorer.jsx", "ChartView.jsx", "ObjectPage.jsx"]) {
    assert.match(readFileSync(new URL(`./${name}`, import.meta.url), "utf8"), /<ModelWrittenBadge item=\{c\} \/>/, name);
  }
  assert.match(readFileSync(new URL("./PipelinePanel.jsx", import.meta.url), "utf8"), /modelWrittenBadge\(c\)/);
});
