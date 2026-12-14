import assert from "node:assert/strict";
import test from "node:test";

import { afterPreviewError, askFootKey, askNotes, changesExisting, pickHint, stageAll, stagedIds, uploadLimits, hasExcel, previewFormulaLines, movedLines, choiceProblem, filesProblem, firstChoice, resultLine, stagedPayload, stem, uploadPayload, uploadProblem, withKeyColumn, withKind, withTarget } from "./uploadModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("zh");   // these tests assert the Chinese words; the English ones are in english.test.js

const NAMES = ["订单", "客户"];
const file = (name, size = 100) => ({ name, size });

test("a free name starts as a new dataset; a taken name starts with nothing chosen", () => {
  assert.deepEqual(firstChoice("产品.xlsx", NAMES), { kind: "new", name: "产品", target: null, keyColumns: [] });
  assert.deepEqual(firstChoice("订单.xlsx", NAMES), { kind: null, name: "订单", target: "订单", keyColumns: [] });
  assert.deepEqual(firstChoice("订单-六月.csv", NAMES, "订单"), { kind: null, name: "订单-六月", target: "订单", keyColumns: [] });
});

test("an undecided taken name cannot be sent, and neither can a bare update or a new name that is taken", () => {
  const undecided = firstChoice("订单.xlsx", NAMES);
  assert.match(choiceProblem("订单.xlsx", undecided, NAMES), /新数据集、按主键更新或覆盖/);
  assert.match(choiceProblem("订单.xlsx", withKind(undecided, "new"), NAMES), /已经有叫“订单”的数据集/);
  assert.match(choiceProblem("订单.xlsx", withKind({ ...undecided, target: null }, "update_by_key"), NAMES), /选一个要更新的数据集/);
  assert.match(choiceProblem("订单.xlsx", withKind(undecided, "update_by_key"), NAMES), /选出主键列/);
  assert.equal(choiceProblem("订单.xlsx", withKind(undecided, "overwrite"), NAMES), "");
  assert.equal(choiceProblem("订单.xlsx", withKeyColumn(withKind(undecided, "update_by_key"), "订单号", true), NAMES), "");
  assert.equal(choiceProblem("产品.xlsx", firstChoice("产品.xlsx", NAMES), NAMES), "");
});

test("key columns are toggled without mutating, and a new target clears them", () => {
  const a = withKind(firstChoice("订单.xlsx", NAMES), "update_by_key");
  const b = withKeyColumn(withKeyColumn(a, "订单号", true), "承诺版本", true);
  assert.deepEqual([a.keyColumns, b.keyColumns], [[], ["订单号", "承诺版本"]]);
  assert.deepEqual(withKeyColumn(b, "订单号", false).keyColumns, ["承诺版本"]);
  assert.deepEqual(withTarget(b, "客户").keyColumns, []);
});

test("files are checked for type and total size before sending", () => {
  assert.equal(filesProblem([file("a.xlsx"), file("b.csv")]), "");
  assert.match(filesProblem([file("a.pdf")]), /只收 .xlsx 和 .csv/);
  assert.equal(filesProblem([file("a.xlsx", 6 * 1024 * 1024), file("b.xlsx", 6 * 1024 * 1024)]), "");   // the limit is each file's, as the service applies it
  assert.match(filesProblem([file("a.xlsx", 1024), file("大.csv", 11 * 1024 * 1024)]), /大\.csv.*11\.0 MB.*上限 10\.0 MB/);
  assert.equal(filesProblem([]), "先选择文件");
  assert.equal(stem("订单.2026.xlsx"), "订单.2026");
});

test("the size limit is the one the service says, when it says one", () => {
  const big = [file("a.csv", 150 * 1024 * 1024)];
  assert.match(filesProblem(big), /上限 10.0 MB/);
  assert.equal(filesProblem(big, 200 * 1024 * 1024), "");
  assert.match(filesProblem([file("a.csv", 250 * 1024 * 1024)], 200 * 1024 * 1024), /上限 200.0 MB/);
  assert.match(uploadProblem(big, [firstChoice("a.csv", NAMES)], NAMES), /上限 10.0 MB/);
  assert.equal(uploadProblem(big, [firstChoice("a.csv", NAMES)], NAMES, 200 * 1024 * 1024), "");
});

test("a staged file is named by its id, with the same target, way and name as before", () => {
  const files = [file("产品.xlsx"), file("订单.csv"), file("新.csv")];
  const choices = [
    firstChoice("产品.xlsx", NAMES),
    withKeyColumn(withKind(firstChoice("订单.csv", NAMES), "update_by_key"), "订单号", true),
    { ...firstChoice("新.csv", NAMES), name: " 新数据 " },
  ];
  const body = stagedPayload(" 小林 ", files, ["id1", "id2", "id3"], choices);
  assert.equal(body.who, "小林");
  assert.deepEqual(body.files, [
    { staged: "id1" },
    { staged: "id2", target: "订单", mode: "update_by_key", key_columns: ["订单号"] },
    { staged: "id3", name: "新数据" },
  ]);
  assert.equal(changesExisting(body), true);
});

test("above the old caps a refused preview becomes a question: no preview at this size, the overwrite warning, and the way on", () => {
  const over = stagedPayload("", [file("订单.csv")], ["id1"], [withKind(firstChoice("订单.csv", NAMES), "overwrite")]);
  const said = Object.assign(new Error("订单.csv：这么大的文件不能预览（超过 1,000,000 个单元格或 10 MB）：请直接上传"), { code: 400, previewUnavailable: true });
  const review = afterPreviewError(over, said);
  assert.deepEqual([review.payload, review.moved, review.boards, review.formulaNotes], [over, [], null, []]);
  const notes = askNotes(review);
  assert.equal(notes[0], said.message);
  assert.ok(notes.some((line) => /整表换成新文件/.test(line)), notes.join("\n"));   // the overwrite warning the pick step shows
  assert.equal(askFootKey(review), "data.upl.askFootUnavailable");
  assert.equal(askFootKey({ moved: [{}], boards: null }), "data.upl.askFoot");
  assert.equal(askFootKey({ moved: [], boards: null }), "data.upl.askFootFormulas");
  assert.deepEqual(askNotes({ moved: [], boards: null }), []);
  // update by key above the caps: the service refuses it in words, which stays an error on the pick step
  assert.equal(afterPreviewError(over, Object.assign(new Error("超过 1,000,000 个单元格的文件不能按主键更新"), { code: 400 })), null);
  // a new dataset is not previewed at all (a CSV that changes nothing that exists)
  assert.equal(changesExisting(stagedPayload("", [file("新.csv")], ["id2"], [firstChoice("新.csv", NAMES)])), false);
});

test("an Excel file past Excel's own cap, more files than one upload takes, or more bytes than one person may stage, are refused before sending", () => {
  const raised = 200 * 1024 * 1024;
  assert.match(filesProblem([file("大.xlsx", 12 * 1024 * 1024)], raised), /大\.xlsx.*12\.0 MB.*10\.0 MB/);
  assert.equal(filesProblem([file("大.csv", 12 * 1024 * 1024)], raised), "");
  assert.match(filesProblem([file("a.csv"), file("b.csv"), file("c.csv")], raised, { files: 2 }), /最多 2 个文件/);
  assert.match(filesProblem([file("a.csv", 6 * 1024 * 1024), file("b.csv", 6 * 1024 * 1024)], raised, { bytes: 10 * 1024 * 1024 }), /12\.0 MB.*10\.0 MB/);
  assert.equal(filesProblem([file("a.csv"), file("b.csv")], raised, { files: 2, bytes: raised }), "");
});

test("the pick hint says the limit is each file's, and Excel's own when the limit was raised", () => {
  assert.match(pickHint(10 * 1024 * 1024), /每个文件不超过 10\.0 MB/);
  assert.doesNotMatch(pickHint(10 * 1024 * 1024), /合计/);
  assert.match(pickHint(200 * 1024 * 1024), /200\.0 MB.*\.xlsx.*10\.0 MB/);
});

test("files are staged together; when one is refused the others are discarded and the refusal is said", async () => {
  const discarded = [];
  const stage = async (f) => (f.name === "bad.csv" ? Promise.reject(new Error("refused")) : { staged: `id-${f.name}` });
  await assert.rejects(stageAll([file("a.csv"), file("bad.csv"), file("c.csv")], stage, async (ids) => discarded.push(...ids)), /refused/);
  assert.deepEqual(discarded.sort(), ["id-a.csv", "id-c.csv"]);
  assert.deepEqual(await stageAll([file("a.csv")], stage, async () => assert.fail("nothing to discard")), ["id-a.csv"]);
  assert.deepEqual(stagedIds({ files: [{ staged: "x" }, { filename: "b.csv", content_base64: "" }] }), ["x"]);
  assert.deepEqual(stagedIds(null), []);
});

test("the limits read the same from the answer anyone gets and from an admin's, where each is {value, default, setting}", () => {
  const plain = { limits: { upload_max_bytes: 200 * 1024 * 1024, staged_files: 3, staged_bytes: 600 * 1024 * 1024 } };
  const admin = { limits: Object.fromEntries(Object.entries(plain.limits).map(([k, v]) => [k, { value: v, default: 1, setting: `ONTOPOC_${k.toUpperCase()}` }])) };
  for (const readiness of [plain, admin]) {
    const { maxBytes, quota } = uploadLimits(readiness);
    assert.deepEqual([maxBytes, quota], [200 * 1024 * 1024, { files: 3, bytes: 600 * 1024 * 1024 }]);
    assert.match(pickHint(maxBytes), /200\.0 MB/);
    assert.match(filesProblem([file("a.csv"), file("b.csv"), file("c.csv"), file("d.csv")], maxBytes, quota), /最多 3 个文件/);
    assert.match(filesProblem([file("a.csv", 250 * 1024 * 1024)], maxBytes, quota), /上限 200\.0 MB/);
  }
  assert.deepEqual(uploadLimits({}), { maxBytes: 10 * 1024 * 1024, quota: { files: undefined, bytes: undefined } });
  assert.deepEqual(uploadLimits(null).maxBytes, 10 * 1024 * 1024);
});

test("two files writing the same dataset are refused", () => {
  const files = [file("订单.xlsx"), file("订单-六月.csv")];
  const choices = files.map((f) => withKind(firstChoice(f.name, NAMES, "订单"), "overwrite"));
  assert.match(uploadProblem(files, choices, NAMES), /两个文件都要写入“订单”/);
  assert.equal(uploadProblem(files.slice(0, 1), choices.slice(0, 1), NAMES), "");
});

test("the request carries the target and way only for an update, and a name only when it was changed", () => {
  const files = [file("产品.xlsx"), file("订单.csv"), file("客户.csv"), file("新.csv")];
  const choices = [
    firstChoice("产品.xlsx", NAMES),
    withKeyColumn(withKind(firstChoice("订单.csv", NAMES), "update_by_key"), "订单号", true),
    withKind(firstChoice("客户.csv", NAMES), "overwrite"),
    { ...firstChoice("新.csv", NAMES), name: " 新数据 " },
  ];
  const body = uploadPayload(" 小林 ", files, ["a", "b", "c", "d"], choices);
  assert.equal(body.who, "小林");
  assert.deepEqual(body.files, [
    { filename: "产品.xlsx", content_base64: "a" },
    { filename: "订单.csv", content_base64: "b", target: "订单", mode: "update_by_key", key_columns: ["订单号"] },
    { filename: "客户.csv", content_base64: "c", target: "客户", mode: "overwrite" },
    { filename: "新.csv", content_base64: "d", name: "新数据" },
  ]);
});

test("each saved file reads as a sentence; a skipped update is plain and a failed key check is said", () => {
  const base = { name: "订单", version: 2, rows: 163, created_version: true, reused: false, mode: "update_by_key", changes: { changed: 2, added: 3, unchanged: 1 } };
  assert.equal(resultLine(base), "订单：按主键更新，改 2、增 3、未变 1；现在 163 行，第 2 版");
  assert.equal(resultLine({ ...base, created_version: false }), "订单：没有变化，没有新版本");
  const blank = { ...base, changes: { ...base.changes, blank_kept: 4 } };
  assert.equal(resultLine(blank), "订单：按主键更新，改 2、增 3、未变 1；现在 163 行，第 2 版；新文件里 4 个空格子，保留了原值");
  assert.equal(resultLine({ ...blank, created_version: false }), "订单：没有变化，没有新版本（新文件里 4 个空格子，保留了原值）");
  assert.match(resultLine({ ...base, key_check: { status: "failed" } }), /主键检查没通过$/);
  assert.equal(resultLine({ ...base, mode: "overwrite" }), "订单：已覆盖，现在 163 行，第 2 版");
  assert.equal(resultLine({ ...base, mode: "new", rows: 12 }), "订单：新建，12 行");
  assert.equal(resultLine({ ...base, mode: "overwrite", same_as: 1, version: 4 }), "订单：已覆盖，现在 163 行，第 4 版；内容同第 1 版");
  assert.equal(resultLine({ ...base, same_as: 1 }), "订单：按主键更新，改 2、增 3、未变 1；现在 163 行，第 2 版；内容同第 1 版");
  assert.equal(resultLine({ ...base, mode: "overwrite", created_version: false }), "订单：内容和当前版本完全一样，没有新版本");
});

test("an upload that changes a dataset that exists is the one worth asking about, and what it would send back is listed with each reason", () => {
  assert.equal(changesExisting({ files: [{ filename: "新.csv" }] }), false);
  assert.equal(changesExisting({ files: [{ filename: "新.csv" }, { filename: "订单.csv", mode: "overwrite" }] }), true);
  assert.equal(changesExisting({ files: [{ filename: "订单.csv", mode: "update_by_key" }] }), true);
  assert.deepEqual(movedLines([{ element: "objtype:order", kind: "type", title: "订单", reason: "数据变了" }, { element: "objview:v", kind: "view", title: "有效订单（订单的视图）", reason: "新值 3 算不算进来？" }]), [
    { key: "objtype:order", what: "对象类型「订单」", reason: "数据变了" },
    { key: "objview:v", what: "视图「有效订单（订单的视图）」", reason: "新值 3 算不算进来？" },
  ]);
});

test("an Excel file is read on a copy first, so what reading its formulas did is said before anything is written", () => {
  assert.equal(hasExcel([{ name: "a.csv" }, { name: "b.XLSX" }]), true);
  assert.equal(hasExcel([{ name: "a.csv" }]), false);
  const notes = previewFormulaLines({ lab: { formula_text: [{ sheet: "测量", row: 2, column: "测量值", cell: "C2", formula: "=B9*2" }], formula_text_count: 1 }, plain: { trimmed_cells: { a: 1 } } });
  assert.deepEqual(notes, ["lab：1 个公式格子没有存下计算结果，按公式原文读入：工作表“测量”第 2 行“测量值”列（C2）=B9*2"]);
  assert.deepEqual(previewFormulaLines(undefined), []);
});
