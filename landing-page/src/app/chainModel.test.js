import assert from "node:assert/strict";
import test from "node:test";

import { MAX_STEPS, addStep, canAddStep, chainProblem, chainSteps, emptyStep, moveStep, removeStep, stepProblem, stepSaid } from "./chainModel.js";
import { actionPayload, actionProblem, emptyActionForm, emptyOrderCondition, KIND_WORD, logLineText } from "./actionModel.js";
import { setLocale } from "./i18n/index.js";

setLocale("en");

const names = (steps) => steps.map((s) => s.op);
const three = () => [
  { ...emptyStep("set"), properties: ["amount"] },
  { ...emptyStep("edit"), relation: "ticket_order", properties: ["state"] },
  { ...emptyStep("create"), relation: "commit_order", properties: ["qty"], copy: [{ to: "note", from: "memo" }] },
];

test("a chain is one of the kinds the form offers", () => {
  assert.ok(Object.keys(KIND_WORD).includes("chain"));
  assert.equal(emptyActionForm().steps.length, 0);
});

test("steps are added up to five and no more", () => {
  let steps = [];
  for (let i = 0; i < 7; i += 1) steps = addStep(steps, "set");
  assert.equal(steps.length, MAX_STEPS);
  assert.equal(MAX_STEPS, 5);
  assert.equal(canAddStep(steps), false);
  assert.equal(canAddStep(steps.slice(0, 4)), true);
  assert.deepEqual(names(addStep([], "edit")), ["edit"]);
  assert.equal(addStep([], "nonsense").length, 0);   // only set, edit and create are steps
});

test("a step is removed and moved up and down, and a move off either end changes nothing", () => {
  const steps = three();
  assert.deepEqual(names(removeStep(steps, 1)), ["set", "create"]);
  assert.deepEqual(names(moveStep(steps, 1, -1)), ["edit", "set", "create"]);
  assert.deepEqual(names(moveStep(steps, 1, 1)), ["set", "create", "edit"]);
  assert.deepEqual(names(moveStep(steps, 0, -1)), ["set", "edit", "create"]);
  assert.deepEqual(names(moveStep(steps, 2, 1)), ["set", "edit", "create"]);
  assert.equal(moveStep(steps, 0, -1), steps);   // the same list, so nothing re-renders
  assert.deepEqual(names(steps), ["set", "edit", "create"]);   // the list given is not changed
});

test("each step says what is missing", () => {
  assert.equal(stepProblem(emptyStep("set"), 1), "Step 1: choose at least one property to change");
  assert.equal(stepProblem({ ...emptyStep("edit"), properties: ["state"] }, 2), "Step 2: choose the relation to follow");
  assert.equal(stepProblem({ ...emptyStep("edit"), relation: "r" }, 2), "Step 2: choose at least one property to change or copy");
  assert.equal(stepProblem({ ...emptyStep("create"), relation: "r" }, 3), "");   // a create may take its key from the relation alone
  assert.equal(stepProblem({ ...emptyStep("edit"), relation: "r", copy: [{ to: "a", from: "" }] }, 2), "Step 2: each copy needs both properties");
  assert.equal(stepProblem({ ...emptyStep("edit"), relation: "r", copy: [{ to: "a", from: "b" }] }, 2), "");
  assert.equal(chainProblem([]), "A chain needs at least one step");
  assert.equal(chainProblem(three()), "");
  assert.equal(chainProblem([...three(), ...three()]), "A chain has at most 5 steps");
  assert.match(chainProblem([three()[0], emptyStep("set")]), /^Step 2:/);
});

test("the steps are sent as the service takes them: a set follows no relation, a copy is {to: from}", () => {
  assert.deepEqual(chainSteps(three()), [
    { op: "set", properties: ["amount"] },
    { op: "edit", relation: "ticket_order", properties: ["state"] },
    { op: "create", relation: "commit_order", properties: ["qty"], copy: { note: "memo" } },
  ]);
  const odd = chainSteps([{ ...emptyStep("set"), relation: "left over", properties: ["amount"], copy: [{ to: "x", from: "y" }] }]);
  assert.deepEqual(odd, [{ op: "set", properties: ["amount"] }]);
});

test("the form saves a chain with its steps, no properties of its own, and its conditions", () => {
  const form = { ...emptyActionForm(), kind: "chain", name: "Close out", steps: three(), conditions: [{ column: "state", op: "eq", value: "1" }] };
  assert.equal(actionProblem(form), "");
  const payload = actionPayload("order", form);
  assert.equal(payload.kind, "chain");
  assert.deepEqual(payload.properties, []);
  assert.equal(payload.steps.length, 3);
  assert.equal(payload.conditions.length, 1);
  assert.equal("choices" in payload, false);
  assert.match(actionProblem({ ...form, steps: [] }), /at least one step/);
  assert.match(actionProblem({ ...form, steps: [emptyStep("set")] }), /^Step 1:/);
});

test("a step is said in a line for the list of steps", () => {
  const relations = [{ id: "ticket_order", name: "Ticket belongs to order" }];
  assert.equal(stepSaid({ ...emptyStep("set"), properties: ["amount"] }, relations), "Change amount of this object");
  assert.equal(stepSaid({ ...emptyStep("edit"), relation: "ticket_order", properties: ["state"] }, relations), "Change state of every object reached through Ticket belongs to order");
  assert.equal(stepSaid({ ...emptyStep("create"), relation: "ticket_order" }, relations), "Create one object through Ticket belongs to order");
});

test("the log of a chain has one line per step, as the service wrote it", () => {
  const entry = { change: "action_step", who: "Bob", text: "#7 step 2: change state; orders v3" };
  assert.equal(logLineText(entry), "#7 step 2: change state; orders v3");
});

test("the order between actions is a condition of its own and counts among the five", () => {
  const order = { ...emptyOrderCondition(), action: "Set amount" };
  assert.deepEqual(order, { column: "", op: "after", value: "", action: "Set amount" });
  const form = { ...emptyActionForm(), name: "Ship", properties: ["status"], conditions: [order] };
  assert.equal(actionProblem(form), "");
  assert.deepEqual(actionPayload("order", form).conditions, [{ op: "after", action: "Set amount" }]);
  assert.equal(actionProblem({ ...form, conditions: [emptyOrderCondition()] }), "Choose the action that has to come first");
  const notAfter = { ...order, op: "not_after" };
  assert.deepEqual(actionPayload("order", { ...form, conditions: [notAfter] }).conditions, [{ op: "not_after", action: "Set amount" }]);
  assert.equal(actionProblem({ ...form, conditions: Array(6).fill({ column: "status", op: "not_empty", value: "" }) }), "At most 5 conditions");
});

test("two copies into the same property are stopped, not silently merged", () => {
  const step = { ...emptyStep("edit"), relation: "r", copy: [{ to: "note", from: "a" }, { to: "note", from: "b" }] };
  assert.equal(stepProblem(step, 2), "Step 2: a property is copied into twice");
});

test("a set step offers only the properties an action can change", async () => {
  const { writableRoot } = await import("./chainModel.js");
  const options = { properties: [{ column: "amount", key: false }, { column: "id", key: true }], condition_properties: [{ column: "amount" }, { column: "id" }, { column: "seen" }] };
  assert.deepEqual(writableRoot(options).map((p) => p.column), ["amount"]);
});
