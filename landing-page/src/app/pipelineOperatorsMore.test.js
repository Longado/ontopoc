import assert from "node:assert/strict";
import test from "node:test";
import { setLocale } from "./i18n/index.js";
import { OPERATOR_PARAMS, OP_NAME, columnFrom, failureLine, newOperator, operatorTitle, splitColumnsProblems, stepIssues } from "./pipelineModel.js";

const KINDS = ["latest", "split_columns", "select_columns", "json_extract", "json_explode", "constant"];
const step = (op) => ({ id: "t", type: "transform", from: "in", operators: [op] });

test("each new operator has a name, a sentence of its parameters and a starting value, in both languages", () => {
  for (const locale of ["zh", "en"]) {
    setLocale(locale);
    for (const kind of KINDS) {
      assert.ok(OP_NAME[kind] && OP_NAME[kind] !== kind, `${locale} ${kind}`);
      assert.ok(OPERATOR_PARAMS[kind].length >= 2, `${locale} ${kind}`);
      assert.equal(newOperator(kind).op, kind);
    }
  }
  assert.deepEqual(newOperator("latest"), { op: "latest", keys: [], order_by: "" });
  assert.deepEqual(newOperator("split_columns"), { op: "split_columns", column: "", separator: "", into: ["", ""] });
  assert.deepEqual(newOperator("select_columns"), { op: "select_columns", columns: [] });
  assert.deepEqual(newOperator("json_extract"), { op: "json_extract", column: "", path: "$.", as: "" });
  assert.deepEqual(newOperator("json_explode"), { op: "json_explode", column: "", path: "$" });
  assert.deepEqual(newOperator("constant"), { op: "constant", value: "run_time", as: "" });
});

test("what is still missing is said before the service is asked", () => {
  setLocale("en");
  assert.deepEqual(stepIssues(step(newOperator("latest"))), ["Latest row per group: choose the key columns", "Latest row per group: choose the column that orders the rows"]);
  assert.deepEqual(stepIssues(step(newOperator("constant"))), ["Insert a constant: name the new column"]);
  assert.deepEqual(stepIssues(step(newOperator("select_columns"))), ["Choose and rename columns: keep at least one column"]);
  assert.deepEqual(stepIssues(step({ op: "latest", keys: ["station"], order_by: "at" })), []);
  setLocale("zh");
  assert.deepEqual(stepIssues(step(newOperator("json_extract"))), ["取 JSON 字段：还没选列", "取 JSON 字段：还没写新列的名字"]);
});

test("each operator is said in a sentence, the tie-break and the run time included", () => {
  setLocale("en");
  assert.equal(operatorTitle({ op: "latest", keys: ["station"], order_by: "at" }), "The latest row of each station by “at” (a tie keeps the row later in the table)");
  assert.equal(operatorTitle({ op: "constant", value: "run_time", as: "loaded_at" }), "“loaded_at” = the time of the run (different on every run)");
  assert.equal(operatorTitle({ op: "constant", value: "row_number", as: "n" }), "“n” = the row number, from 1");
  assert.equal(operatorTitle({ op: "select_columns", columns: [{ column: "note", as: "remark" }, { column: "id" }] }), "Keep 2 columns: note → remark, id");
  assert.equal(operatorTitle({ op: "json_extract", column: "doc", path: "$.a.b", as: "b" }), "$.a.b of “doc” into “b”");
  assert.equal(operatorTitle({ op: "json_explode", column: "doc", path: "$.tags" }), "One row per item of $.tags in “doc”");
  assert.equal(operatorTitle({ op: "split_columns", column: "code", separator: "-", into: ["a", "b"] }), "“code” split on “-” into a, b");
  assert.equal(operatorTitle({ op: "split_columns", column: "code", widths: [2, 3], into: ["a", "b"] }), "“code” cut at widths 2, 3 into a, b");
  setLocale("zh");
  assert.equal(operatorTitle({ op: "latest", keys: ["station"], order_by: "at" }), "每个 station 按「at」留最新的一行（并列时留表里靠后的一行）");
  assert.equal(operatorTitle({ op: "constant", value: "run_time", as: "loaded_at" }), "「loaded_at」= 运行的时间（每次运行都不同）");
});

test("a split into columns refuses before it is sent what the service refuses", () => {
  setLocale("en");
  assert.deepEqual(splitColumnsProblems({ op: "split_columns", column: "c", separator: "-", into: ["a", "b"] }), []);
  assert.deepEqual(splitColumnsProblems({ op: "split_columns", column: "c", separator: "-", into: ["a", "a"] }), ["The new columns need different names"]);
  assert.deepEqual(splitColumnsProblems({ op: "split_columns", column: "c", widths: [2, 0], into: ["a", "b"] }), ["Each width is a whole number from 1 to 1000, one per new column"]);
  assert.deepEqual(splitColumnsProblems({ op: "split_columns", column: "c", widths: [2], into: ["a", "b"] }), ["Each width is a whole number from 1 to 1000, one per new column"]);
});

test("where a new column came from, and the new failures, in words", () => {
  setLocale("en");
  assert.equal(columnFrom({ name: "b", json: { column: "doc", origin: "docs.doc", path: "$.a.b" } }), "$.a.b of docs.doc");
  assert.equal(columnFrom({ name: "a", cut: { column: "code", origin: null, part: 1 } }), "part 1 of code");
  assert.equal(columnFrom({ name: "loaded_at", constant: "run_time" }), "the time of the run");
  assert.equal(failureLine("bad_json", 2), "2 cells are not valid JSON");
  assert.equal(failureLine("too_few_parts", 1), "1 row has too few parts");
  setLocale("zh");
  assert.equal(failureLine("bad_json", 2), "2 个单元格不是有效的 JSON");
});

test("the rows an operator listed are shown in the step's report and the run log", async () => {
  const { exampleLines } = await import("./pipelineModel.js");
  setLocale("en");
  const op = { bad_json: 3, bad_json_examples: [{ row: 2, value: "{bad" }, { row: 5, value: "x".repeat(100) }], too_few: 1, too_few_examples: [{ row: 4, value: "CD-34", parts: 2 }],
    too_many: 1, too_many_examples: [{ row: 3, value: "EF-56-Y-9", parts: 4 }] };
  assert.deepEqual(exampleLines(op), ["Row 2 is not valid JSON: {bad", `Row 5 is not valid JSON: ${"x".repeat(60)}…`, "and 1 more",
    "Row 4 has 2 parts, too few: CD-34", "Row 3 has 4 parts, too many: EF-56-Y-9"]);
  assert.deepEqual(exampleLines({ text: "nothing listed" }), []);
  setLocale("zh");
  assert.deepEqual(exampleLines({ bad_json: 1, bad_json_examples: [{ row: 2, value: "{bad" }] }), ["第 2 行不是有效的 JSON：{bad"]);
});
