// Published functions (published_functions.py): a builder's code over confirmed definitions, tried at the page, published by another person, with each version's
// history and a debugger for a test run. The service checks every field, who may edit or publish and what a reader may read; this only shapes the form and
// says what the service said.
import { formatDateTime, t } from "./i18n/index.js";
import { modelWrittenBadge } from "./datasetModel.js";

export const INPUT_KINDS = ["type", "view", "rule_items", "meanings"];
export const PYTHON_TYPES = ["text", "integer", "decimal", "boolean", "date", "datetime"];
const NAME = /^[A-Za-z][A-Za-z0-9_]{0,39}$/;
const DEFAULT_CODE = "def process(tables):\n    return [dict(row) for row in tables['input']]\n";

/** An empty input as the form holds it: a name, what it reads (`kind`), the thing's name (`value`: for meanings the object type) and, for meanings, the column. */
export const emptyInput = () => ({ name: "", kind: "type", value: "", column: "" });

/** A new function's form: one input, one output column, no model block. */
export const emptyForm = () => ({
  english_name: "", name: "", description: "", code: DEFAULT_CODE, inputs: [{ ...emptyInput(), name: "input" }], columns: [{ name: "", type: "text" }], model: null,
});

const kindOf = (spec) => INPUT_KINDS.find((k) => k in spec) ?? "type";

/** An input as the service holds it, as the form holds it. */
const inputForm = (spec) => {
  const kind = kindOf(spec);
  return { name: spec.name, kind, value: kind === "meanings" ? spec.meanings.type : spec[kind], column: kind === "meanings" ? spec.meanings.column : "" };
};

/** The form of a function as this person reads it: its draft when they may see it (a builder), else what is published. */
export const formOf = (fn) => {
  const side = fn.draft ?? fn.published ?? {};
  return {
    english_name: fn.id, name: side.name ?? "", description: side.description ?? "", code: side.code ?? "", inputs: (side.inputs ?? []).map(inputForm),
    columns: (side.columns ?? []).map((c) => ({ name: c.name, type: c.type })), model: side.model?.prompt !== undefined ? { prompt: side.model.prompt, column: side.model.column } : null,
  };
};

const inputBody = (i) => ({ name: i.name.trim(), [i.kind]: i.kind === "meanings" ? { type: i.value.trim(), column: i.column.trim() } : i.value.trim() });
const modelBody = (m) => (m ? { prompt: m.prompt.trim(), column: m.column.trim() } : null);

/** The body of a new function. */
export const functionPayload = (form) => ({
  english_name: form.english_name.trim(), name: form.name.trim(), description: form.description.trim(), code: form.code,
  inputs: form.inputs.map(inputBody), columns: form.columns.map((c) => ({ name: c.name.trim(), type: c.type })), ...(form.model ? { model: modelBody(form.model) } : {}),
});

/** The body of an edit: what the form says now, against the version that was read. The English name does not change; no model block is said as null. */
export const editPayload = (fn, form) => {
  const { english_name: _, model: __, ...rest } = functionPayload(form);
  return { id: fn.id, version: fn.version, ...rest, model: modelBody(form.model) };
};

/** What is wrong with the form before it is sent, in words; "" when nothing is. The service checks all of it again. */
export function formProblem(form, limits) {
  if (!NAME.test(form.english_name.trim())) return t("functions.problem.englishName");
  if (!form.code.trim()) return t("functions.problem.code");
  const most = limits?.inputs ?? 3;
  if (!form.inputs.length || form.inputs.length > most) return t("functions.problem.inputCount", { most });
  if (form.inputs.some((i) => !NAME.test(i.name.trim()) || !i.value.trim() || (i.kind === "meanings" && !i.column.trim()))) return t("functions.problem.input");
  if (new Set(form.inputs.map((i) => i.name.trim())).size !== form.inputs.length) return t("functions.problem.inputTwice");
  if (!form.columns.length || form.columns.some((c) => !c.name.trim())) return t("functions.problem.column");
  const names = form.columns.map((c) => c.name.trim());
  if (form.model && (!form.model.prompt.trim() || !NAME.test(form.model.column.trim()) || names.includes(form.model.column.trim()))) return t("functions.problem.model");
  return "";
}

/** "waiting" (never published), "published", or "edited" (published, and the draft has moved on). */
export const stateOf = (fn) => (!fn.published ? "waiting" : fn.unpublished_change ? "edited" : "published");

/** The state in words. */
export const stateText = (fn) => (fn.published ? t(`functions.state.${stateOf(fn)}`, { n: fn.published.version }) : t("functions.state.waiting"));

/** Whether Publish may be pressed, and when not, why: what holds an input back, what the service says of who may publish, or that there is nothing to publish. */
export function publishAdvice(fn) {
  if (fn.published && !fn.unpublished_change) return { can: false, text: t("functions.advice.nothing") };
  if (fn.may_publish) return { can: true, text: "" };
  if (fn.problems?.length) return { can: false, text: fn.problems.join("; ") };
  if (fn.held) return { can: false, text: fn.held };
  const others = fn.who_can_publish ?? [];
  return { can: false, text: others.length ? t("functions.advice.others", { names: others.join(", ") }) : t("functions.advice.nobody") };
}

/** The history, newest first: who wrote and published each version, when, and which fields changed from the one before. */
export const historyLines = (history) => [...(history ?? [])].reverse().map((h) => ({
  id: h.version,
  title: t("functions.history.version", { n: h.version }),
  who: (h.proposed_by ? t("functions.history.who", { by: h.confirmed_by ?? "", writer: h.proposed_by }) : t("functions.history.whoOnly", { by: h.confirmed_by ?? "" })) + (h.self_confirmed ? t("functions.history.own") : ""),
  at: h.at ? formatDateTime(h.at) : "",
  changed: h.first ? t("functions.history.first") : h.changed?.length ? t("functions.history.changed", { fields: h.changed.map((f) => t(`functions.field.${f}`)).join(", ") }) : t("functions.history.same"),
}));

/** An input, told as what it reads. */
export const inputLine = (spec) => {
  const kind = kindOf(spec);
  return `${spec.name}: ${t(`functions.input.${kind}`, { value: kind === "meanings" ? `${spec.meanings.type}.${spec.meanings.column}` : spec[kind] })}`;
};

// --- the debugger ---------------------------------------------------------------------------------------------------------------------------------

/** A time: milliseconds below a second, seconds with one decimal above. */
export const durationText = (ms) => (ms < 1000 ? t("functions.debug.ms", { n: ms }) : t("functions.debug.s", { n: (ms / 1000).toFixed(1) }));

/** The summary of a run, in the order the debugger leads with: its time, the model's calls, tokens in and out, tool calls, the rows it gave. */
export const summaryRows = (record) => [
  { key: "time", label: t("functions.debug.time"), value: durationText(record.ms) },
  { key: "model", label: t("functions.debug.modelCalls"), value: String(record.model_calls ?? 0) },
  { key: "tokens", label: t("functions.debug.tokens"), value: `${record.trace?.tokens?.in ?? 0} / ${record.trace?.tokens?.out ?? 0}` },
  { key: "tools", label: t("functions.debug.toolCalls"), value: String(record.trace?.tool_calls?.length ?? 0) },
  { key: "rows", label: t("functions.debug.rowsOut"), value: record.rows_out ?? "-" },
].map((r) => ({ ...r, value: String(r.value) }));

const OUTCOMES = ["ok", "request", "not_json", "unanswered", "off_list", "failed"];

/** One row per model call: its number, the model, what came of it, its time and its tokens. */
export const modelCallRows = (trace) => (trace?.model_calls ?? []).map((c, i) => ({
  n: i + 1, model: c.model ?? "-", outcome: t(`functions.debug.outcome.${OUTCOMES.includes(c.outcome) ? c.outcome : "failed"}`), ok: c.outcome === "ok", ms: durationText(c.ms),
  tokens: c.tokens_in == null && c.tokens_out == null ? "-" : t("functions.debug.tokenPair", { in: c.tokens_in ?? 0, out: c.tokens_out ?? 0 }),
}));

/** One row per tool call (a read of an input): what was read, how many rows and how long it took. */
export const toolRows = (trace) => (trace?.tool_calls ?? []).map((c) => ({ tool: t(`functions.debug.tool.${c.kind}`), input: c.input, rows: c.rows, ms: durationText(c.ms) }));

/** A table as a step sampled it, or the result of a run: its head (a model-written column says so) and its cells. */
export const tableView = (table) => ({
  head: (table?.columns ?? []).map((c) => (modelWrittenBadge(c) ? `${c.name} (${modelWrittenBadge(c)})` : c.name)),
  rows: (table?.rows ?? []).map((row) => row.map((v) => (v === null || v === undefined ? "-" : String(v)))),
});

const stepTable = (side) => ({ name: side.name, rows: side.rows, sampled: Boolean(side.sample), table: tableView(side.sample) });

/** The steps of a run in order, each with its time and what went in and came out (a few sampled rows, kept only for the person who ran it). */
export const stepRows = (trace) => (trace?.steps ?? []).map((s) => ({
  id: s.id, label: t(`functions.debug.step.${s.kind}`), ms: durationText(s.ms), detail: s.kind === "model" ? t("functions.debug.calls", { count: s.calls }) : "",
  prompt: s.prompt ?? null, column: s.column ?? null,
  inputs: (s.inputs ?? []).map(stepTable), output: { rows: s.output?.rows ?? null, sampled: Boolean(s.output?.sample), table: tableView(s.output?.sample) },
}));
