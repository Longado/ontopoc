// The chain editor as plain functions: an action of kind "chain" holds up to five ordered steps (set, edit or create through a relation, each with copies).
// The steps are a list in the form; the service checks each one again when the action is put forward.
import { t } from "./i18n/index.js";

export const MAX_STEPS = 5;
export const STEP_OPS = ["set", "edit", "create"];

/** A fresh step: `properties` are the columns it writes; `copy` rows are {to, from}: write `to` with this object's `from`. */
export const emptyStep = (op = "set") => ({ op, relation: "", properties: [], copy: [] });

export const canAddStep = (steps) => steps.length < MAX_STEPS;

/** The steps with one more of this kind at the end; the same list when it is full or the kind is not a step. */
export const addStep = (steps, op) => (STEP_OPS.includes(op) && canAddStep(steps) ? [...steps, emptyStep(op)] : steps);

export const removeStep = (steps, i) => steps.filter((_, j) => j !== i);

/** The steps with step `i` moved by `delta` places (-1 up, 1 down); the same list when it would leave either end. */
export function moveStep(steps, i, delta) {
  const to = i + delta;
  if (i < 0 || i >= steps.length || to < 0 || to >= steps.length) return steps;
  const next = [...steps];
  [next[i], next[to]] = [next[to], next[i]];
  return next;
}

/** The first thing missing in step `n` (counted from 1); "" when it can be sent. */
export function stepProblem(step, n) {
  if (step.op !== "set" && !step.relation) return t("actions.chain.problem.relation", { n });
  if (step.op === "set" && !step.properties.length) return t("actions.chain.problem.props", { n });
  if ((step.copy ?? []).some((c) => !c.to || !c.from)) return t("actions.chain.problem.copy", { n });
  if (new Set((step.copy ?? []).map((c) => c.to)).size < (step.copy ?? []).length) return t("actions.chain.problem.copyTwice", { n });
  if (step.op === "edit" && !step.properties.length && !(step.copy ?? []).length) return t("actions.chain.problem.propsOrCopy", { n });
  return "";
}

/** The first thing missing before the chain can be saved; "" when nothing is. */
export function chainProblem(steps) {
  if (!steps.length) return t("actions.chain.problem.none");
  if (steps.length > MAX_STEPS) return t("actions.chain.problem.many");
  for (let i = 0; i < steps.length; i += 1) {
    const problem = stepProblem(steps[i], i + 1);
    if (problem) return problem;
  }
  return "";
}

/** The steps as the service takes them: a set follows no relation and copies nothing; a copy is {property to write: property of this object}. */
export const chainSteps = (steps) =>
  steps.map((s) => {
    if (s.op === "set") return { op: "set", properties: s.properties };
    const copy = Object.fromEntries((s.copy ?? []).map((c) => [c.to, c.from]));
    return { op: s.op, relation: s.relation, properties: s.properties, ...(Object.keys(copy).length ? { copy } : {}) };
  });

/** A step in one line for the list: "Change state of every object reached through Ticket belongs to order". `names` maps a column to its name. */
export function stepSaid(step, relations, names = {}) {
  const said = (c) => names[c] ?? c;
  const props = step.properties.map(said).join(", ");
  if (step.op === "set") return props ? t("actions.chain.said.set", { props }) : t("actions.chain.said.setBare");
  const relation = relations.find((r) => r.id === step.relation)?.name ?? step.relation;
  const copied = (step.copy ?? []).filter((c) => c.to && c.from).map((c) => t("actions.chain.said.copy", { from: said(c.from), to: said(c.to) })).join("");
  if (step.op === "create") return (props ? t("actions.chain.said.createWith", { relation, props }) : t("actions.chain.said.create", { relation })) + copied;
  return (props ? t("actions.chain.said.edit", { relation, props }) : t("actions.chain.said.editBare", { relation })) + copied;
}

/** The properties of this object a set step may write: those an action can change (not the key, not a column only a condition reads). */
export const writableRoot = (options) => (options?.properties ?? []).filter((p) => !p.key);

/** The relations a step may follow from this type: one end is the type and the other is another type, and it does not go through a link table. */
export const stepRelations = (relations, typeId) => relations.filter((r) => !r.link && (r.from === typeId) !== (r.to === typeId));

/** The type at the other end of a relation seen from `typeId`. */
export const otherEnd = (relation, typeId) => (relation.from === typeId ? relation.to : relation.from);
