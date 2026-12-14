import assert from "node:assert/strict";
import test from "node:test";

import { composeReason, emptySettings, groupedParameters, runWords, settingsPayload, settingsProblem, extraProblem, MAX_EXTRA, MAX_GROUPS } from "./actionSettingsModel.js";
import { actionPayload, emptyActionForm, runProblem } from "./actionModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("en");

const params = [{ column: "amount", name: "Amount" }, { column: "status", name: "Status" }, { column: "note", name: "Note" }];

test("settings start empty and an empty one sends nothing", () => {
  assert.deepEqual(emptySettings(), { groups: [], extra: [], submit_label: "", success_message: "" });
  assert.equal("form" in actionPayload("order", { ...emptyActionForm(), name: "A", properties: ["status"] }), false);
});

test("settings are sent trimmed, without empty parts", () => {
  const s = { groups: [{ title: " Price ", columns: ["amount"], open: true }], extra: [{ label: " Ticket ", required: true }, { label: "  ", required: false }], submit_label: " Fix ", success_message: "" };
  assert.deepEqual(settingsPayload(s), { groups: [{ title: "Price", columns: ["amount"], open: true }], extra: [{ label: "Ticket", required: true }], submit_label: "Fix" });
  const form = { ...emptyActionForm(), name: "A", properties: ["status"], settings: s };
  assert.equal(actionPayload("order", form).form.submit_label, "Fix");
});

test("what is wrong with the settings is said before they are saved", () => {
  const s = emptySettings();
  assert.equal(settingsProblem(s), "");
  assert.equal(settingsProblem({ ...s, groups: [{ title: " ", columns: [], open: false }] }), "Each group needs a title");
  assert.equal(settingsProblem({ ...s, groups: Array(MAX_GROUPS + 1).fill({ title: "G", columns: [], open: false }) }), "At most 5 groups");
  assert.equal(settingsProblem({ ...s, extra: Array(MAX_EXTRA + 1).fill({ label: "E", required: false }) }), "At most 3 extra parameters");
  assert.equal(settingsProblem({ ...s, submit_label: "x".repeat(41) }), "The submit label is at most 40 characters");
  assert.equal(settingsProblem({ ...s, success_message: "x".repeat(201) }), "The success message is at most 200 characters");
});

test("a parameter is in one group at most: ticking it in another group moves it", () => {
  const groups = [{ title: "A", columns: ["amount"], open: false }, { title: "B", columns: [], open: false }];
  const moved = groupedParameters.assign(groups, 1, "amount", true);
  assert.deepEqual(moved.map((g) => g.columns), [[], ["amount"]]);
  assert.deepEqual(groupedParameters.assign(moved, 1, "amount", false).map((g) => g.columns), [[], []]);
});

test("a run form shows ungrouped parameters first and each group folded or open as set", () => {
  const settings = { groups: [{ title: "Price", columns: ["amount"], open: true }, { title: "More", columns: ["note", "gone"], open: false }], extra: [], submit_label: "", success_message: "" };
  const shown = groupedParameters(params, settings);
  assert.deepEqual(shown.map((g) => [g.title, g.open, g.params.map((p) => p.column)]), [["", true, ["status"]], ["Price", true, ["amount"]], ["More", false, ["note"]]]);
  assert.deepEqual(groupedParameters(params, null).map((g) => g.params.length), [3]);   // no settings: one plain list
});

test("the run form says its submit label and success message, or the plain words", () => {
  assert.deepEqual(runWords(null), { submit: "Submit for approval", success: "" });
  assert.deepEqual(runWords({ submit_label: "Fix price", success_message: "Sent." }), { submit: "Fix price", success: "Sent." });
});

test("extra parameters are kept with the reason on one line and may be required", () => {
  const settings = { extra: [{ label: "Ticket", required: true }, { label: "Cause", required: false }] };
  assert.equal(composeReason("price fix", ["T-9", ""], settings), "price fix · Ticket: T-9");
  assert.equal(composeReason("", ["T-9", "late"], settings), "Ticket: T-9 · Cause: late");
  assert.equal(composeReason("price fix", [], null), "price fix");
  assert.equal(extraProblem(["", ""], settings), "Ticket is required");
  assert.equal(extraProblem(["T-9", ""], settings), "");
  assert.equal(extraProblem(["x".repeat(400), ""], settings), "Reason and extra parameters together are at most 300 characters");
  const action = { kind: "edit", parameters: [{ column: "status" }], form: settings };
  assert.equal(runProblem(action, { status: "1" }, "", ["", ""]), "Ticket is required");
  assert.equal(runProblem(action, { status: "1" }, "", ["T-9", ""]), "");
});

test("the parameters a group may hold are what the action will ask for: its properties, a create's key first, a chain's by step", async () => {
  const { parameterColumns } = await import("./actionSettingsModel.js");
  const options = { condition_properties: [{ column: "id", name: "Id", key: true }, { column: "amount", name: "Amount" }, { column: "status", name: "Status" }] };
  assert.deepEqual(parameterColumns({ kind: "edit", properties: ["amount"] }, options), [{ column: "amount", name: "Amount" }]);
  assert.deepEqual(parameterColumns({ kind: "create", properties: ["status"] }, options).map((p) => p.column), ["id", "status"]);
  assert.deepEqual(parameterColumns({ kind: "delete", properties: [] }, options), []);
  const chain = { kind: "chain", steps: [{ op: "set", properties: ["amount"] }, { op: "edit", relation: "r", properties: ["state"] }] };
  assert.deepEqual(parameterColumns(chain, options).map((p) => [p.column, p.name]), [["1:amount", "Step 1 · Amount"], ["2:state", "Step 2 · state"]]);
});

test("a group left naming a parameter the action no longer asks for is sent without it", async () => {
  const { actionPayload, emptyActionForm } = await import("./actionModel.js");
  const form = { ...emptyActionForm(), name: "A", properties: ["status"], settings: { ...emptySettings(), groups: [{ title: "G", columns: ["status", "amount"], open: false }] } };
  assert.deepEqual(actionPayload("order", form).form.groups, [{ title: "G", columns: ["status"], open: false }]);
});
