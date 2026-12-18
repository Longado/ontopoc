// The words and payload of the 行为 tab and the approval cards, as plain functions of what the service sends, so they can be tested without a browser.
import { timeText } from "./format.js";
import { formatDateTime, t } from "./i18n/index.js";
import { countsText } from "./noticeModel.js";
import { chainProblem, chainSteps } from "./chainModel.js";
import { emptySettings, extraProblem, parameterColumns, settingsPayload, settingsProblem } from "./actionSettingsModel.js";

/** An object whose keys read their words from the dictionary at the moment they are read, so the words follow the language. */
const worded = (keys, prefix) => {
  const o = {};
  for (const k of keys) Object.defineProperty(o, k, { get: () => t(`${prefix}.${k}`), enumerable: true });
  return o;
};

export const RECORD_STATE = worded(["pending", "approved", "rejected", "withdrawn", "expired", "needs_look"], "actions.state");

/** A record's state in words; a pending one whose dataset moved says so, and one that undoes another names it. */
export const recordStateText = (r) =>
  (r.stale && r.state === "pending" ? t("actions.state.stale") : RECORD_STATE[r.state] ?? r.state) + (r.undo_of ? t("actions.state.undoes", { id: r.undo_of }) : "");

/** A fresh form: an edit, no name, nothing ticked, no condition, anyone who may see it may submit it. */
export const emptyActionForm = () => ({ kind: "edit", name: "", description: "", properties: [], conditions: [], choices: {}, submitters: [], steps: [], settings: emptySettings() });

export const emptyCondition = () => ({ column: "", op: "eq", value: "" });

/** The order between actions: "after" (that action was approved on this object first) or "not_after" (it has not been). They count among the five conditions. */
export const ORDER_OPS = ["after", "not_after"];
export const isOrder = (c) => ORDER_OPS.includes(c.op);
export const emptyOrderCondition = () => ({ column: "", op: "after", value: "", action: "" });

/** The words of each operator and kind, as the form shows them. */
export const OP_WORD = worded(["eq", "ne", "gt", "ge", "lt", "le", "in", "empty", "not_empty"], "actions.op");
export const KIND_WORD = worded(["edit", "create", "delete", "chain"], "actions.kind");
/** Every kind as a page names it: a chain (V2) is defined through the API, so the form above does not offer it, but its page says what it is. */
export const KIND_SHOWN = worded(["edit", "create", "delete", "chain"], "actions.kind");
const NO_VALUE = ["empty", "not_empty"];
const ORDERED = ["gt", "ge", "lt", "le"];

/** The operators a property offers: numbers and dates can be compared in order; a code column is a meaning, so it cannot. */
export const opsFor = (p) =>
  !p?.enum && ["integer", "decimal", "date", "datetime", "month"].includes(p?.type) ? ["eq", "ne", ...ORDERED, "in", ...NO_VALUE] : ["eq", "ne", "in", ...NO_VALUE];

/** The choices the service is sent: only those of a written property with both a type and a column. */
export const choicesPayload = (form) =>
  Object.fromEntries(Object.entries(form.choices ?? {}).filter(([c, s]) => form.properties.includes(c) && s.type && s.column.trim()).map(([c, s]) => [c, { type: s.type, column: s.column.trim() }]));

/** The first thing missing before the form can be sent; "" when it can. */
export function actionProblem(form) {
  if (!form.name.trim()) return t("actions.problem.name");
  if ((form.kind ?? "edit") === "edit" && !form.properties.length) return t("actions.problem.properties");
  if (form.kind === "chain") {
    const chain = chainProblem(form.steps ?? []);
    if (chain) return chain;
  }
  if (form.kind !== "create") {
    if ((form.conditions ?? []).length > 5) return t("actions.problem.conditionsMax");
    for (const c of form.conditions ?? []) {
      if (isOrder(c)) {
        if (!c.action) return t("actions.problem.orderAction");
        continue;
      }
      if (!c.column) return t("actions.problem.conditionColumn");
      if (!NO_VALUE.includes(c.op) && !String(c.value ?? "").trim()) return t("actions.problem.conditionValue");
    }
  }
  return form.settings ? settingsProblem(form.settings) : "";
}

/** One condition as the service takes it: "one of" is a list (split on commas), empty / not empty carry no value. */
const conditionPayload = (c) => {
  if (isOrder(c)) return { op: c.op, action: c.action };
  if (NO_VALUE.includes(c.op)) return { column: c.column, op: c.op };
  if (c.op === "in") return { column: c.column, op: c.op, value: String(c.value ?? "").split(/[,\uff0c\u3001]/).map((v) => v.trim()).filter(Boolean) };
  return { column: c.column, op: c.op, value: String(c.value ?? "").trim() };
};

export const actionPayload = (type, form, options = null) => {
  const kind = form.kind ?? "edit";
  const live = new Set(parameterColumns(form, options).map((p) => p.column));   // a group never names a parameter the action no longer asks for
  const settings = settingsPayload(form.settings && { ...form.settings, groups: form.settings.groups.map((g) => ({ ...g, columns: g.columns.filter((c) => live.has(c)) })) });
  return {
    name: form.name.trim(), type, kind, description: form.description.trim(), properties: kind === "delete" || kind === "chain" ? [] : form.properties,
    conditions: kind === "create" ? [] : (form.conditions ?? []).map(conditionPayload),
    ...(kind === "chain" ? { steps: chainSteps(form.steps ?? []) } : {}),
    ...(kind !== "delete" && kind !== "chain" && Object.keys(choicesPayload(form)).length ? { choices: choicesPayload(form) } : {}),
    ...(form.submitters?.length ? { submitters: form.submitters } : {}),
    form: settings,   // always sent, {} when nothing is set: that is how a saved form is cleared
  };
};

/** The object an objects-tab row stands for: its key {column: value} from the row and the columns the service sent, and a name for it. */
export function rowKey(columns, row) {
  const keys = columns.map((c, i) => [c, row[i]]).filter(([c]) => c.key);
  return { key: Object.fromEntries(keys.map(([c, v]) => [c.column, v])), text: keys.map(([, v]) => v).join(" + ") };
}

const plain = (v) => (v === null || v === undefined ? "" : String(v).trim());
/** A plain number as the service reads one: digits, an optional minus and decimals; a leading zero (007) keeps a code a code, and 1e3 or 0x10 are text. */
const isNumber = (t) => /^-?\d+(\.\d+)?$/.test(t) && !/^-?0\d/.test(t);
/** A value in the form it is matched in: a number by its value (1000.0 is 1000), anything else as written. */
const canonical = (v) => {
  const t = plain(v);
  if (!isNumber(t)) return t;
  const negative = t.startsWith("-");
  const [whole, fraction = ""] = t.replace(/^-/, "").split(".");   // on the digits as written: a long number keeps every digit
  const rest = fraction.replace(/0+$/, "");
  if (whole === "0" && !rest) return "0";
  return (negative ? "-" : "") + whole + (rest ? `.${rest}` : "");
};
const sameValue = (a, b) => canonical(a) === canonical(b);

/** Whether one condition holds for a value of the object, as the service decides it (the service checks again at submit). */
export function holds(cond, value) {
  const empty = plain(value) === "";
  if (cond.op === "empty") return empty;
  if (cond.op === "not_empty") return !empty;
  if (cond.op === "ne") return empty || !sameValue(value, cond.value);
  if (empty) return false;
  if (cond.op === "eq") return sameValue(value, cond.value);
  if (cond.op === "in") return (cond.value ?? []).some((v) => sameValue(value, v));
  const [x, y] = [plain(value), plain(cond.value)];
  if (isNumber(y) !== isNumber(x)) return false;   // a number against text is neither more nor less (the service checks the column's type)
  const [a, b] = isNumber(y) ? [Number(x), Number(y)] : [x, y];
  return { gt: a > b, ge: a >= b, lt: a < b, le: a <= b }[cond.op] ?? false;
}

/** Whether an object row meets all of the action's conditions, so its button is offered only where it would be allowed. A create is never run on a row. */
export const actionFits = (action, columns, row) => {
  if (action.kind === "create") return false;
  return (action.conditions ?? []).every((c) => {
    const i = columns.findIndex((col) => col.column === c.column);
    return i < 0 || holds(c, row[i]);
  });
};

/** What a run of the action sends besides its name and reason: a create's key apart from its values, a delete's no values. */
export function runPayload(action, values) {
  if (action.kind === "delete") return { params: {} };
  const trimmed = Object.fromEntries(action.parameters.map((p) => [p.column, plain(values[p.column])]));
  if (action.kind !== "create") return { params: trimmed };
  const key = action.parameters.filter((p) => p.key);
  return { key: Object.fromEntries(key.map((p) => [p.column, trimmed[p.column]])), params: Object.fromEntries(action.parameters.filter((p) => !p.key).map((p) => [p.column, trimmed[p.column]])) };
}

/** The first thing missing before a run can be sent; "" when it can. */
export function runProblem(action, values, reason, extra = []) {
  if (action.parameters.some((p) => !plain(values[p.column]))) return t("actions.problem.fill");
  if (action.kind === "delete" && !plain(reason)) return t("actions.problem.reason");
  return extraProblem(extra, action.form, reason);
}

/** A record's change in one line: a create or a delete says what it does, an edit reads before → after. */
export const recordChangeText = (r) => (r.kind === "create" || r.kind === "delete" || r.kind === "chain" ? r.change_text : `${r.before_text} → ${r.after_text}`);

/** One recipient of "批准后通知" from the form, or null while it is not complete: {kind: "attr", column, user_attr} or {kind: "via", relation, column, user_attr}. */
export function notifyRecipient({ kind, column, relation, attr }) {
  const name = (attr ?? "").trim();
  const col = (column ?? "").trim();
  if (!name || !col) return null;
  if (kind === "attr") return { kind, column: col, user_attr: name };
  if (kind === "via" && relation) return { kind, relation, column: col, user_attr: name };
  return null;
}


/** The last record of an action in one cell: who, when, how it stands. "" while the records are not read. */
export function lastRecordText(records) {
  if (!records) return "";
  if (!records.length) return t("actions.last.none");
  const [r] = records;
  return `${r.submitted_by} · ${formatDateTime(r.submitted_at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })} · ${recordStateText(r)}`;
}

/** An action as one row of the 行为 table. `records` are its records (newest first) or null; `mayBuild` whether this person builds. A create runs from here; an edit and a delete run from the object. */
export function actionRow(action, records, mayBuild) {
  return {
    id: action.id, name: action.name, kind: ["edit", "create", "delete", "chain"].includes(action.kind) ? t(`actions.short.${action.kind}`) : action.kind, says: action.says, state: action.state, last: lastRecordText(records),
    canRun: Boolean(mayBuild) && action.kind === "create" && action.state === "confirmed" && action.can_submit !== false,
  };
}

/** Whether the form's save is off, and the sentence that says why (shown beside the button, not only grey). */
export function saveBlock(form, busy) {
  if (busy) return { disabled: true, reason: t("actions.saving") };
  const reason = actionProblem(form);
  return { disabled: Boolean(reason), reason };
}

/** The aggregate functions and comparisons a notice condition over one relation takes (fn of a column at the other end, compared with a number). */
export const AGG_FNS = ["count", "sum", "avg", "min", "max"];
export const AGG_OPS = ["eq", "ne", "gt", "ge", "lt", "le"];

/** A fresh notice condition: on a column of the row ("column") or an aggregate over one relation ("aggregate"). */
export const emptyNoticeCondition = (kind = "column") =>
  kind === "aggregate" ? { kind, relation: "", fn: "count", column: "", op: "gt", value: "" } : { kind: "column", column: "", op: "eq", value: "" };

/** The service's notice conditions as form rows: "one of" is shown as a comma list, numbers as text. */
export const noticeConditionRows = (conditions) =>
  (conditions ?? []).map((c) => (c.aggregate
    ? { kind: "aggregate", relation: c.aggregate.relation ?? "", fn: c.aggregate.fn ?? "count", column: c.aggregate.column ?? "", op: c.op ?? "gt", value: c.value == null ? "" : String(c.value) }
    : { kind: "column", column: c.column ?? "", op: c.op ?? "eq", value: Array.isArray(c.value) ? c.value.join(", ") : c.value == null ? "" : String(c.value) }));

/** When a notice goes: after approval (the default), when an agent's request is received (said as reported, not approved), or both (two runs). */
export const NOTICE_WHENS = ["approved", "received", "both"];

/** The notice settings as the form starts them: the saved channel (in the app when none), when it goes (after approval when none) and conditions. */
export const noticeForm = (notify) => ({ channel: notify?.channel ?? "in_app", when: notify?.when ?? "approved", conditions: noticeConditionRows(notify?.conditions) });

/** The first thing missing before the notice settings can be saved; "" when they can. The service checks each condition again. */
export function noticeProblem(form) {
  for (const c of form.conditions ?? []) {
    if (c.kind === "aggregate") {
      if (!c.relation) return t("actions.notice.problem.relation");
      if (c.fn !== "count" && !c.column) return t("actions.notice.problem.aggColumn");
      if (!/^-?\d+(\.\d+)?$/.test(plain(c.value))) return t("actions.notice.problem.number");
    } else {
      if (!c.column) return t("actions.problem.conditionColumn");
      if (!NO_VALUE.includes(c.op) && !plain(c.value)) return t("actions.problem.conditionValue");
    }
  }
  return "";
}

/** One notice condition as the service takes it: a column condition as the action's own; an aggregate with no column for a count and its value as a number. */
const noticeConditionPayload = (c) =>
  c.kind === "aggregate"
    ? { aggregate: { relation: c.relation, fn: c.fn, column: c.fn === "count" ? null : c.column }, op: c.op, value: Number(plain(c.value)) }
    : conditionPayload(c);

/** What "save" sends: all four parts (and when it goes), since the route replaces them all. `recipients` defaults to the saved ones. */
export const noticePayload = (action, notify, form, recipients = notify?.recipients ?? []) => ({
  action, recipients, channel: form.channel, conditions: (form.conditions ?? []).map(noticeConditionPayload), ...(form.when ? { when: form.when } : {}),
});

/** What an approval says of the e-mails it queued ("E-mail queued (2)"); "" when none (or the service did not say: a condition the approver cannot read). The service sends them afterwards. */
export const emailQueuedText = (answer) => (answer?.email_queued > 0 ? t("actions.notice.emailQueued", { count: answer.email_queued }) : "");

const RUN_OUTCOMES = ["sent", "condition_false", "not_evaluated", "nobody"];
/** One notice run in one line: how it came out, then whom it reached or skipped ("Sent: 2 notified in the app, 1 skipped: no access"), then the service's reason. */
export function noticeRunText(run) {
  const outcome = RUN_OUTCOMES.includes(run?.outcome) ? t(`actions.notice.outcome.${run.outcome}`) : run?.outcome ?? "";
  const counts = countsText(run?.counts);
  const line = [counts ? t("actions.notice.runLine", { outcome, counts }) : outcome, run?.reason].filter(Boolean).join(" · ");
  return run?.trigger === "received" ? t("actions.notice.runReceived", { line }) : line;
}

/** One line of an action's log as a sentence: the service writes each as one (a chain's step is one line each: "#7 step 2: ..."). */
export const logLineText = (e) => e.text ?? e.change;
