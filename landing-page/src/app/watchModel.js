// The Watches page as plain functions of what the service sends: the form, what it sends, and the words of a watch and its runs, so they can be tested without a browser.
// A watch works a number out over one type (optionally one view) after each new data version and tells people when it crosses a line. It never changes data.
import { formatNumber, t } from "./i18n/index.js";
import { countsText } from "./noticeModel.js";

/** What a watch works out over the objects, and how it compares; "changed" is "changed by more than N" since the last check. */
export const WATCH_FNS = ["count", "sum", "avg", "min", "max"];
export const WATCH_WHEN = ["gt", "ge", "lt", "le", "changed"];
export const fnText = (fn) => (WATCH_FNS.includes(fn) ? t(`watches.fn.${fn}`) : fn ?? "");
export const whenText = (op) => (WATCH_WHEN.includes(op) ? t(`watches.when.${op}`) : op ?? "");

/** A fresh form: a count, above a number, in the app, nobody named yet. */
export const emptyWatchForm = () => ({ name: "", type: "", view: "", measure: "", fn: "count", when: "gt", value: "", channel: "in_app", recipients: [] });

/** A watch as the edit form starts it (its id and version ride along, for the update). */
export function watchForm(w) {
  const changed = w.when?.op === "changed";
  const n = changed ? w.when?.by : w.when?.value;
  return {
    id: w.id, version: w.version, name: w.name ?? "", type: w.type ?? "", view: w.view ?? "", measure: w.measure ?? "", fn: w.fn ?? "count",
    when: w.when?.op ?? "gt", value: n == null ? "" : String(n), channel: w.channel ?? "in_app", recipients: (w.recipients ?? []).map((r) => r.id),
  };
}

const NUMBER = /^-?\d+(\.\d+)?$/;

/** The first thing missing before the form can be sent; "" when it can. The service checks everything again. */
export function watchProblem(f) {
  if (!f.name.trim()) return t("watches.problem.name");
  if (!f.type) return t("watches.problem.type");
  if (f.fn !== "count" && !f.measure) return t("watches.problem.measure");
  const v = f.value.trim();
  if (!NUMBER.test(v)) return t("watches.problem.number");
  if (f.when === "changed" && Number(v) < 0) return t("watches.problem.by");
  return "";
}

/** What "save" sends: a count has no measure; "changed" carries `by`, the others `value`. An edit adds its id and version. */
export function watchPayload(f) {
  const n = Number(f.value.trim());
  return {
    ...(f.id != null ? { id: f.id, version: f.version } : {}),
    name: f.name.trim(), type: f.type, view: f.view || null, measure: f.fn === "count" ? null : f.measure || null, fn: f.fn,
    when: f.when === "changed" ? { op: "changed", by: n } : { op: f.when, value: n },
    channel: f.channel, recipients: f.recipients,
  };
}

/** The number fields a watch can work out (number columns and derived properties of the type), and the confirmed views it can be limited to, from the explorer's meta. */
export const measureChoices = (meta) => (meta?.fields ?? []).filter((x) => x.numeric).map((x) => ({ key: x.key, name: x.name }));
export const viewChoices = (meta) => (meta?.views ?? []).filter((v) => v.state === "confirmed").map((v) => ({ id: v.id, name: v.name }));

/** What the watch looks at, in one line: "Sum of Amount · Order (view: Open orders)". */
export function watchWhatText(w) {
  const what = w.fn === "count" ? t("watches.what.count", { type: w.type_name ?? w.type }) : t("watches.what.measure", { fn: fnText(w.fn), measure: w.measure_name ?? w.measure, type: w.type_name ?? w.type });
  return w.view ? t("watches.what.inView", { what, view: w.view }) : what;
}

/** Whether the watch is running, in words: confirmed means it is checked after each new version; waiting says on what (the service's own sentence). */
export const watchStateText = (w) => (w.state === "waiting" ? w.waiting_text || t("watches.state.waiting") : t("watches.state.confirmed"));

/** The last number worked out for this reader, or what is there instead. */
export function lastValueText(w) {
  if (!w.last) return t("watches.last.never");
  if (w.last.value == null) return t("watches.last.none");
  return typeof w.last.value === "number" ? formatNumber(w.last.value) : String(w.last.value);
}

const RUN_OUTCOMES = ["sent", "nothing", "waiting", "still_waiting"];
const TRIGGERS = ["new_version", "manual"];
/** One run of a watch in one line: how it came out, then whom it reached or skipped. */
export function watchRunText(run) {
  if (run && run.outcome == null) return t("watches.outcome.checked");   // the service tells what came of a run only to who may read every row it reads
  const outcome = RUN_OUTCOMES.includes(run?.outcome) ? t(`watches.outcome.${run.outcome}`) : run?.outcome ?? "";
  const counts = countsText(run?.counts);
  return counts ? t("watches.runLine", { outcome, counts }) : outcome;
}
export const triggerText = (trigger) => (TRIGGERS.includes(trigger) ? t(`watches.trigger.${trigger}`) : trigger ?? "");

/** The people a watch tells, by name ("" for none). */
export const recipientsText = (w) => (w.recipients ?? []).map((r) => r.name).join(t("watches.listSep"));
