// An action over a set of objects, picked in the explorer: the selection, the count, the check before it is sent and the batch the service takes
// (POST /api/workspace/actions/batch). The service reads the set as the submitter's own rows, so a count here is only ever of rows this person may see.
import { composeReason, extraProblem } from "./actionSettingsModel.js";
import { t } from "./i18n/index.js";

export const MAX_BATCH = 1000;
export const MAX_PICKED = 100;   // a set of picked row numbers: the service takes at most this many in a query

/** Nothing selected: `picked` are row numbers of the explorer's table; `all` means every object the query matches. */
export const emptySelection = () => ({ all: false, picked: new Set() });

/** One row picked or let go; picking a row replaces "all that match" by the rows picked, and a full set takes no more. */
export function toggleOne(sel, n, on) {
  const picked = new Set(sel.picked);
  if (on) {
    if (!picked.has(n) && picked.size >= MAX_PICKED) return sel;
    picked.add(n);
  } else picked.delete(n);
  return { all: false, picked };
}

/** Every row of the page picked or let go (as many as fit). */
export function togglePage(sel, numbers, on) {
  const picked = new Set(sel.picked);
  for (const n of numbers) {
    if (!on) picked.delete(n);
    else if (picked.size < MAX_PICKED) picked.add(n);
  }
  return { all: false, picked };
}

/** With all matching on, a row is let go: only when the whole set is on this page (and fits a picked set) can the others be named; else nothing changes. */
export function uncheckFromAll(sel, n, numbers, total) {
  if (!sel.all || numbers.length !== total || total > MAX_PICKED) return sel;
  return { all: false, picked: new Set(numbers.filter((x) => x !== n)) };
}

export const selectAll = (sel, on) => (on ? { all: true, picked: new Set() } : emptySelection());

/** "none", "some" or "all" of this page's rows are in the selection, for the header box. */
export function pageState(sel, numbers) {
  if (!numbers.length) return "none";
  if (sel.all) return "all";
  const n = numbers.filter((x) => sel.picked.has(x)).length;
  return n === 0 ? "none" : n === numbers.length ? "all" : "some";
}

/** How many objects the selection stands for; `total` is the count of the query, as the service counted it for this person. */
export const setCount = (sel, total) => (sel.all ? total : sel.picked.size);

/** The query the batch is over: the explorer's own for all that match, else with the picked row numbers. */
export const selectionQuery = (query, sel) => (sel.all ? query : { ...query, rows: [...sel.picked].sort((a, b) => a - b) });

/** The count in words. For a person a row rule limits, `limited`, it says "your" objects and never the whole. */
export function countText(count, total, limited) {
  if (count === 0) return t("actions.set.none");
  const all = count === total;
  if (limited) return t(all ? "actions.set.yoursAll" : "actions.set.yours", { count });
  return t(all ? "actions.set.selectedAll" : "actions.set.selected", { count });
}

/** The actions that run over a set: confirmed edits and deletes this person may submit (a create or a chain is done one object at a time). */
export const batchActions = (actions) => actions.filter((a) => ["edit", "delete"].includes(a.kind) && a.state === "confirmed" && a.can_submit !== false);

/** The first thing missing before the batch can be sent; "" when it can. */
export function batchProblem(action, sel, total, values, reason, extra = []) {
  if (!action) return t("actions.set.problem.action");
  const count = setCount(sel, total);
  if (count === 0) return t("actions.set.problem.none");
  if (count > MAX_BATCH) return t("actions.set.problem.many");
  if (action.kind === "delete" && !String(reason ?? "").trim()) return t("actions.set.problem.reason");
  if (action.kind !== "delete" && action.parameters.some((p) => !String(values[p.column] ?? "").trim())) return t("actions.set.problem.fill");
  return extraProblem(extra, action.form, reason);
}

/** The batch the service takes: the same values for every object, a reason, and what to do when an object fails a check ("all": none goes in; "each": the ones that pass). */
export const batchPayload = (action, query, sel, values, reason, mode = "all", extra = []) => ({
  action: action.id,
  object_set: selectionQuery(query, sel),
  params: action.kind === "delete" ? {} : Object.fromEntries(action.parameters.map((p) => [p.column, String(values[p.column] ?? "").trim()])),
  reason: composeReason(reason, extra, action.form),
  mode,
});

/** What a batch the service took says: how many objects, and the ones it left out (mode "each") with their codes. */
export function batchResultText(result) {
  const skipped = result?.skipped ?? [];
  const left = skipped.length ? t("actions.set.skipped", { count: skipped.length, codes: [...new Set(skipped.map((s) => s.code ?? s.check ?? "")).values()].filter(Boolean).join(", ") }) : "";
  return left;
}
