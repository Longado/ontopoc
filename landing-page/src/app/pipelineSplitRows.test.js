import assert from "node:assert/strict";
import test from "node:test";
import { setLocale } from "./i18n/index.js";
import { OPERATOR_PARAMS, OP_NAME, columnFrom, newOperator, operatorTitle, splitRowsProblems, stepIssues, stepTitle } from "./pipelineModel.js";

const OP = { op: "split_rows", column: "ingredients", separator: "、", trim: true, drop_empty: true };
const STEP = { id: "t", type: "transform", from: "in", operators: [OP] };

test("split_rows starts with trimming and dropping empty parts on, and says what is still missing, in both languages", () => {
  assert.deepEqual(newOperator("split_rows"), { op: "split_rows", column: "", separator: "", trim: true, drop_empty: true });
  setLocale("zh");
  assert.deepEqual(stepIssues({ ...STEP, operators: [newOperator("split_rows")] }), ["拆成多行：还没选列", "拆成多行：还没写分隔符"]);
  assert.deepEqual(stepIssues(STEP), []);
  setLocale("en");
  assert.deepEqual(stepIssues({ ...STEP, operators: [newOperator("split_rows")] }), ["Split into rows: choose a column", "Split into rows: write the separator"]);
});

test("split_rows is named and said in a sentence in both languages: the column, the separator as written, trimming and empty parts", () => {
  setLocale("zh");
  assert.equal(OP_NAME.split_rows, "拆成多行");
  assert.equal(stepTitle(STEP), "拆成多行");
  assert.equal(operatorTitle(OP), "「ingredients」按“、”拆成每个值一行（去掉每段两头的空格，去掉空段）");
  assert.equal(operatorTitle({ ...OP, trim: false, drop_empty: false }), "「ingredients」按“、”拆成每个值一行");
  assert.equal(OPERATOR_PARAMS.split_rows.length, 3);
  assert.match(OPERATOR_PARAMS.split_rows.join(" "), /原样/);
  setLocale("en");
  assert.equal(OP_NAME.split_rows, "Split into rows");
  assert.equal(operatorTitle(OP), "“ingredients” split on “、”, one row per value (each part trimmed, empty parts dropped)");
  assert.equal(operatorTitle({ ...OP, trim: false }), "“ingredients” split on “、”, one row per value (empty parts dropped)");
  assert.match(OPERATOR_PARAMS.split_rows.join(" "), /literal/);
});

test("the form refuses what the service refuses before it is sent: a separator of 1 to 10 characters", () => {
  setLocale("en");
  assert.deepEqual(splitRowsProblems(OP), []);
  assert.deepEqual(splitRowsProblems({ ...OP, separator: "x".repeat(11) }), ["The separator is 1 to 10 characters"]);
  assert.deepEqual(splitRowsProblems({ ...OP, separator: " " }), []);   // a space is a separator like any other
  setLocale("zh");
  assert.deepEqual(splitRowsProblems({ ...OP, separator: "" }), []);   // not written yet: stepIssues says so
});

test("a column split into rows says where its values came from", () => {
  const split = { name: "ingredients", type: "text", split: { column: "ingredients", origin: "recipes.ingredients", separator: "、" } };
  setLocale("zh");
  assert.equal(columnFrom(split), "recipes.ingredients 按“、”拆开的每个值");
  assert.equal(columnFrom({ ...split, split: { ...split.split, origin: null } }), "ingredients 按“、”拆开的每个值");
  setLocale("en");
  assert.equal(columnFrom(split), "each value of recipes.ingredients split on “、”");
});
