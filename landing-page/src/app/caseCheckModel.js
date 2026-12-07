// Case check (case_check.py): a case set made elsewhere, held against a document's rule items. The service decides every verdict and every count; this only says them.
import { t } from "./i18n/index.js";

export const VERDICTS = ["passes", "fails", "needs_look"];
export const SOURCES = ["rule", "evidence", "default"];   // "evidence" is shown as "seen in a passed run"
export const LOW_LEVELS = ["none", "drafted"];   // "none": the verdict rests on no confirmed item, never shown as "confirmed"

const of = (part) => t("cases.of", { count: part.count, of: part.of });

const byKind = (part) => Object.entries(part.by_kind).filter(([, n]) => n > 0).map(([kind, n]) => `${kindWord(kind)} ${n}`).join(", ");

/** The lines that head a run, in this order: the defaults first, then the verdicts, the errors and the notes by kind, the omissions (with what a required check is), the check's known limit, the values without support and the level. A case fails only on an error; a note is shown and never fails it. */
export function headLines(run) {
  const errors = byKind(run.errors);
  const notes = byKind(run.notes);
  return [
    { key: "defaults", text: t("cases.head.defaults", { part: of(run.defaults) }), warn: run.defaults.count > 0 },
    { key: "verdicts", text: t("cases.head.verdicts", { passes: run.passes, fails: run.fails, needs_look: run.needs_look, cases: run.cases }) },
    { key: "errors", text: t("cases.head.errors", { count: run.errors.count, cases: run.errors.cases, of: run.errors.of_cases }) + (errors ? ` (${errors})` : ""), warn: run.errors.count > 0 },
    { key: "notes", text: t("cases.head.notes", { count: run.notes.count, cases: run.notes.cases, of: run.notes.of_cases }) + (notes ? ` (${notes})` : ""), muted: true },
    { key: "omissions", text: t("cases.head.omissions", { part: of(run.omissions) }), warn: run.omissions.count > 0 },
    { key: "required", text: t("cases.head.required"), muted: true },
    ...orderLines(run),
    { key: "limits", text: t("cases.head.limits"), muted: true },
    { key: "unsupported", text: t("cases.head.unsupported", { part: of(run.unsupported) }), warn: run.unsupported.count > 0 },
    { key: "level", text: t("cases.head.level", { level: levelWord(run.level) }), warn: LOW_LEVELS.includes(run.level) },
  ];
}

/** The order of an item whose results follow in order: a required check no case in the plain columns can cover, said once, with why. None when there is none. */
function orderLines(run) {
  const clauses = (run.omissions.missing ?? []).filter((m) => m.check === "order").map((m) => m.clause);
  return clauses.length ? [{ key: "order", text: t("cases.head.order", { clauses: clauses.join(", ") }), muted: true }] : [];
}

export const verdictWord = (verdict) => t(`cases.verdict.${verdict}`);
export const kindWord = (kind) => t(`cases.kind.${kind}`);
export const sourceWord = (source) => t(`cases.source.${source}`);
export const levelWord = (level) => t(`cases.level.${level}`);

/** A check's severity as the service gave it; a run kept before severities were stored has only ok, and a check that failed then is an error. */
const severityOf = (c) => (c.severity !== undefined ? c.severity : c.ok ? null : "error");

/** What to say under one verdict: why it needs another look, or the sentence of each error, the reasons it fails (the service wrote them in the page's language). */
export function reasonLines(verdict) {
  if (verdict.verdict === "needs_look") return [t("cases.foundThen", { verdict: verdictWord(verdict.found_then) }), ...verdict.why];
  return verdict.checks.filter((c) => severityOf(c) === "error").map((c) => `${kindWord(c.kind)}: ${c.says}`);
}

/** The notes under one verdict, shown apart from the errors: each says something to look at, and none fails the case. None while it needs another look. */
export function noteLines(verdict) {
  if (verdict.verdict === "needs_look") return [];
  return verdict.checks.filter((c) => severityOf(c) === "note").map((c) => t("cases.note", { kind: kindWord(c.kind), says: c.says }));
}

/** The column mappings the run read the cases and the records with, one line each ("field ← column"), as {key, text, warn}; none for a run kept before they
 * were stored. A line warns when the service found fields that each read the other's usual column (steps and observed swapped: allowed, as each reads its
 * own column, so the run could not refuse it), and says which. */
export function mappingLines(run) {
  const line = (key, name, mapping) => {
    const crossed = run.crossed?.[name] ?? [];
    const text = t(key, { pairs: Object.entries(mapping).map(([field, column]) => `${field} ← ${column}`).join(t("cases.mapping.sep")) });
    const warning = crossed.map((pair) => t("cases.mapping.crossed", { fields: pair.join(t("cases.mapping.and")) }));
    return { key: name, text: [text, ...warning].join(t("cases.mapping.then")), warn: crossed.length > 0 };
  };
  return [["cases.mapping.cases", "columns"], ["cases.mapping.records", "record_columns"]].filter(([, name]) => run[name]).map(([key, name]) => line(key, name, run[name]));
}

/** The run's request: the document and the two datasets picked, all three needed. */
export function runPayload(form) {
  if (!form.document || !form.cases || !form.records) return null;
  return { document: form.document, cases: form.cases, records: form.records };
}
