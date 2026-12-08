import assert from "node:assert/strict";
import test from "node:test";

import { keyText, multiCheckText, percentText, typeLabel } from "./format.js";
import { diffRowLines, diffText, exportChangeText, formulaLines, headerLines, keyListText, modeLabel, noChangeText, timeline, versionChangeText, versionWay } from "./versionText.js";
import { setLocale } from "./i18n/index.js";

setLocale("zh");   // these tests assert the Chinese words; the English ones are in english.test.js

test("each version says what it did in its own mode", () => {
  assert.equal(versionChangeText({ mode: "new", rows: 160 }), "160 行");
  assert.equal(versionChangeText({ mode: "update_by_key", changed: 2, added: 3, unchanged: 1, rows: 163 }), "改 2，增 3，未变 1");
  assert.equal(versionChangeText({ mode: "update_by_key", changed: 0, added: 1, unchanged: 0, blank_kept: 3, rows: 4 }), "改 0，增 1，未变 0，3 个空格子保留原值");
  assert.equal(versionChangeText({ mode: "overwrite", replaced_rows: 160, rows: 2 }), "原 160 行，现 2 行");
  assert.equal(versionChangeText({ mode: "upload", rows: 31 }), "31 行");
  assert.equal(versionChangeText({ mode: "overwrite", replaced_rows: 163, rows: 160, same_as: 1 }), "原 163 行，现 160 行，内容同第 1 版");
  assert.equal(versionWay({ mode: "upload", origin: "建模运行" }), "建模运行");
  assert.equal(versionWay({ mode: "overwrite", origin: "upload" }), "覆盖");
  assert.deepEqual(["new", "update_by_key", "overwrite", "upload", "x"].map(modeLabel), ["新建", "按主键更新", "覆盖", "导入", "导入"]);
});

test("a list of keys says how many more there were than were kept", () => {
  assert.equal(keyListText(["A1", "A2"], 2), "A1、A2");
  assert.equal(keyListText(["A1", "A2"], 55), "A1、A2 等 55 行");
});

test("an update that changed nothing is one plain sentence", () => {
  assert.equal(noChangeText({ mode: "overwrite" }), "覆盖：内容和当前版本完全一样，没有新版本");
  assert.equal(noChangeText({ key_columns: ["订单号"] }), "按主键更新（订单号）：没有变化，没有新版本");
  assert.equal(noChangeText({ key_columns: ["订单号"], blank_kept: 2 }), "按主键更新（订单号）：没有变化，没有新版本（2 个空格子保留原值）");
});

test("versions and skipped updates share one list, newest first", () => {
  const versions = [{ version: 2, at: "2026-11-13T10:00:00+00:00" }, { version: 1, at: "2026-11-13T09:00:00+00:00" }];
  const skipped = [{ at: "2026-11-13T09:30:00+00:00", key_columns: ["a"] }, { at: "2026-11-13T10:00:00+00:00", key_columns: ["a"] }];
  const order = timeline(versions, skipped).map((r) => (r.type === "version" ? `v${r.version}` : "skip"));
  assert.deepEqual(order, ["skip", "v2", "skip", "v1"]);   // a skip in the same second as a version came after it
  assert.equal(versions.length, 2);
});

test("fill rate never rounds up to full, types read in Chinese", () => {
  assert.deepEqual([1, 0.9996, 0.5, null].map(percentText), ["100%", "99.9%", "50%", "—"]);
  assert.deepEqual(["integer", "date", "boolean", "weird"].map(typeLabel), ["整数", "日期", "是否", "weird"]);
});

test("a column's key cell reads the recorded check first, then the stored counts", () => {
  assert.equal(keyText({ possible_key: true, key_check: null }), "唯一，没有空值");
  assert.equal(keyText({ possible_key: false, key_check: null }), "—");
  assert.equal(keyText({ key_check: { status: "failed", violations: 1, null_key_rows: 0 } }), "主键检查没通过：重复 1 行");
  assert.equal(keyText({ key_check: { status: "passed" } }), "唯一，没有空值");
  assert.equal(keyText({ key_check: { status: "failed", violations: 0, null_key_rows: 0, rows_checked: 0 } }), "主键检查没通过：没有一行数据，查了 0 行不算通过");
  assert.equal(multiCheckText({ status: "failed", violations: 0, null_key_rows: 0, rows_checked: 0 }), "没有一行数据，查了 0 行不算通过");
  assert.equal(multiCheckText({ status: "failed", violations: 2, null_key_rows: 1, rows_checked: 9 }), "重复 2 行，空 1 行");
  assert.equal(multiCheckText({ status: "passed", violations: 0, null_key_rows: 0, rows_checked: 9 }), "没有重复，没有空值");
  const near = { repeated_values: 1, repeated_rows: 2, missing: 0, samples: [{ value: "KH012", rows: 2 }] };
  assert.equal(keyText({ possible_key: false, key_check: null, near_key: near }), "重复 1 个值（KH012，2 行）");
  assert.equal(keyText({ possible_key: false, key_check: null, near_key: { ...near, repeated_values: 5, missing: 2 } }), "重复 5 个值（KH012，2 行 等），空 2 行");
  const failed = { status: "failed", violations: 1, null_key_rows: 0 };
  assert.equal(keyText({ key_check: failed, near_key: near }), "主键检查没通过：重复 1 行；重复 1 个值（KH012，2 行）");   // a recorded check does not hide which values repeat
  assert.equal(keyText({ possible_key: false, key_check: null, near_key: { repeated_values: 0, repeated_rows: 0, missing: 3, samples: [] } }), "空 3 行");
});

test("a new version says what it added, changed and removed, and how the rows were paired", () => {
  const byKey = { by: "key", key_columns: ["样品编号"], added: 1, changed: 1, removed: 1, unchanged: 1, added_keys: ["S004"], removed_keys: ["S003"], changed_rows: [{ key: "S002", columns: ["测量值"] }] };
  assert.equal(diffText(byKey), "比上一版：+1 增，~1 改，−1 删，1 未变（按主键 样品编号 对行）");
  assert.deepEqual(diffRowLines(byKey), ["增的行：S004", "改的行：S002（测量值）", "删的行：S003"]);
  const byContent = { by: "content", added: 2, changed: 0, removed: 2, unchanged: 1, added_rows: [2, 3], removed_rows: [2, 3] };
  assert.equal(diffText(byContent), "比上一版：+2 增，~0 改，−2 删，1 未变（没有声明主键，按整行内容对行：改过的行算一删一增）");
  assert.deepEqual(diffRowLines(byContent), ["增的行（在新版里的行号）：2、3", "删的行（在上一版里的行号）：2、3"]);
  assert.match(diffText({ ...byContent, why: "key_not_unique", key_columns: ["样品编号"] }), /主键 样品编号 在某一版里缺列、有空值或重复/);
});

test("formula cells read from Excel are named by sheet, row and column", () => {
  const changes = { formula_text: [{ sheet: "测量", row: 2, column: "测量值", cell: "C2", formula: "=B9*2" }], formula_text_count: 3, formula_values: 2 };
  assert.deepEqual(formulaLines(changes), ["3 个公式格子没有存下计算结果，按公式原文读入：工作表“测量”第 2 行“测量值”列（C2）=B9*2 等，共 3 个", "2 个公式格子读的是 Excel 存下的计算结果"]);
  assert.deepEqual(formulaLines({ trimmed_cells: { a: 1 } }), []);
  assert.deepEqual(formulaLines(undefined), []);
  assert.deepEqual(formulaLines({ formula_text_count: 2 }), ["2 个公式格子没有存下计算结果，按公式原文读入"]);   // what a viewer is told: no cell
});

test("headers stored under another name are named", () => {
  assert.deepEqual(headerLines({ renamed_headers: [{ written: "oid", stored: "oid_2" }, { written: "name", stored: "name_2" }] }),
    ["表头换了名字存下：“oid”存为“oid_2”；“name”存为“name_2”（只差大小写的名字算同一个，rowid、_rowid_、oid 三个要留一个给行号；按主键更新时，文件里的表头也这样对上）"]);
  assert.deepEqual(headerLines({ formula_values: 2 }), []);
  assert.deepEqual(headerLines(undefined), []);
});

test("the Excel download says which cells it had to change", () => {
  assert.equal(exportChangeText({ cells: 3, first: [{ sheet: "样品", row: 3, column: "批次" }, { sheet: "样品", row: 3, column: "结论" }] }),
    "下载 Excel 时有 3 个格子去掉了 Excel 存不下的控制字符：工作表“样品”第 3 行“批次”列；工作表“样品”第 3 行“结论”列 等，共 3 个");
  assert.equal(exportChangeText({ cells: 1, first: [{ sheet: "样品", row: 2, column: "批次" }] }), "下载 Excel 时有 1 个格子去掉了 Excel 存不下的控制字符：工作表“样品”第 2 行“批次”列");
  assert.equal(exportChangeText(undefined), "");
});
