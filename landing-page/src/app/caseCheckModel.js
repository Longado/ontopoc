// Case check (case_check.py): a case set made elsewhere, held against a document's rule items. The service decides every verdict and every count; this only says them.
import { stateOf } from "./caseTemplateModel.js";
import { t } from "./i18n/index.js";

export const VERDICTS = ["passes", "fails", "needs_look", "needs_runs"];   // needs_runs: needs a look, each with its reason (no run evidence, or D37) (never a pass)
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
    ...noRecordsLines(run.records_dataset),
    { key: "verdicts", text: t("cases.head.verdicts", { passes: run.passes, fails: run.fails, needs_look: run.needs_look, cases: run.cases }) },
    ...(run.needs_runs > 0 ? [{ key: "needsRuns", text: t("cases.head.needsRuns", { count: run.needs_runs, cases: run.cases }), warn: true }] : []),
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

/** A run or a set with no executed records (the service keeps null; a run or set kept before records were optional has a name): one line saying no run
 * evidence was used and what adding records would add. None otherwise. */
function noRecordsLines(records) {
  return records === null ? [{ key: "noRecords", text: t("cases.noRecords"), warn: true }] : [];
}

/** The title of a run: the document, the case set and the executed records, or that there were none. */
export function runTitle(run) {
  const name = run.document_name ?? run.document;
  return run.records_dataset === null ? t("cases.head.titleNoRecords", { name, cases: run.cases_dataset }) : t("cases.head.title", { name, cases: run.cases_dataset, records: run.records_dataset });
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

/** What a verdict that needs a run could not settle, one sentence each, as the service wrote them (the page's language). None for any other verdict. */
export function noRunLines(verdict) {
  return (verdict.no_runs ?? []).map((n) => n.says);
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

// --- a case set the model drafted (case_drafter.py): the service drafts, checks and counts; this only says it ---------------------------------------------

const listOf = (xs) => xs.join(t("cases.set.sep"));

/** The lines that head a drafted set, the defaults first (grouped by value, the most frequent first, as the service counted them), then, when it was drafted
 * with no executed records, that no run evidence was used, then who drafted it with
 * which model and prompt at which level, the citations that fail and those that cannot be checked by name (notes), the clauses a reply cut off did not reach, the points left to be confirmed, the calls that brought nothing back and the case check's
 * result. Each {key, text, warn}. */
export function setHeadLines(set) {
  const byValue = set.defaults.by_value ?? [];
  const values = byValue.length ? t("cases.set.defaultsBy", { values: listOf(byValue.map((v) => `${v.value} × ${v.count}`)) }) : "";
  const check = set.check ?? {};
  const failedClauses = (set.failed ?? []).filter((f) => f.pass !== "interactions").flatMap((f) => f.clauses ?? []);
  return [
    { key: "defaults", text: t("cases.head.defaults", { part: of(set.defaults) }) + values, warn: set.defaults.count > 0 },
    ...noRecordsLines(set.records),
    { key: "drafted", text: t("cases.set.drafted", { model: set.model, prompt: set.prompt_version, by: set.by, kept: set.cases.length, refused: set.refused.length,
                                                     calls: set.calls, max: set.max_calls, level: levelWord(set.level) }), warn: true },
    { key: "citations", text: t("cases.set.citations", { count: set.citation_failures }), warn: set.citation_failures > 0 },
    ...(set.citation_notes ? [{ key: "citationNotes", text: t("cases.set.citationNotes", { count: set.citation_notes }) }] : []),
    ...(set.not_returned?.length ? [{ key: "notReturned", text: t("cases.set.notReturned", { clauses: listOf(set.not_returned) }), warn: true }] : []),
    ...(set.to_be_confirmed ? [{ key: "open", text: t("cases.set.open", { count: set.to_be_confirmed }) }] : []),
    ...(failedClauses.length ? [{ key: "failed", text: t("cases.set.failed", { clauses: listOf(failedClauses) }), warn: true }] : []),
    ...((set.failed ?? []).some((f) => f.pass === "interactions") ? [{ key: "failedInteractions", text: t("cases.set.failedInteractions"), warn: true }] : []),
    ...(set.cut ?? []).map((c, i) => (c.pass === "interactions"
      ? { key: `cut${i}`, text: t("cases.set.cutInteractions"), warn: true }
      : { key: `cut${i}`, text: t("cases.set.cut", { clauses: listOf(c.clauses) }), warn: true })),
    check.refused ? { key: "check", text: t("cases.set.unchecked", { reason: check.reason }), warn: true }
      : { key: "check", text: t(check.needs_runs > 0 ? "cases.set.checkNeedsRuns" : "cases.set.check", { passes: check.passes, fails: check.fails, needs_runs: check.needs_runs,
                                                                                                         errors: check.errors, notes: check.notes }),
          warn: check.fails > 0 || check.needs_runs > 0 },
  ];
}

/** The coverage report: the required checks and the clauses covered as code counts them, the AI's own claim beside them when it differs, and the sentences
 * of its report (contradictions, decisions, steps it cannot automate), each said as the AI's. Each {key, text, warn}. */
export function coverageLines(set) {
  const c = set.coverage;
  const claimed = c.claimed?.uncovered ?? [];
  const lines = [];
  if (c.required) lines.push({ key: "required", text: t("cases.set.required", { part: of({ count: c.required.covered, of: c.required.of }) }), warn: c.required.covered < c.required.of });
  lines.push({ key: "clauses", text: t("cases.set.clauses", { part: of({ count: c.covered.length, of: c.asked.length }) }) + (c.uncovered.length ? t("cases.set.uncovered", { clauses: listOf(c.uncovered) }) : ""),
               warn: c.uncovered.length > 0 });
  if (c.differs) lines.push({ key: "claim", text: claimed.length ? t("cases.set.claimSome", { clauses: listOf(claimed) }) : t("cases.set.claimNone"), warn: true });
  if (c.report_problem) lines.push({ key: "report", text: t("cases.set.reportProblem"), warn: true });
  const cannot = c.claimed?.cannot_read ?? [];
  if (cannot.length) lines.push({ key: "cannot", text: t("cases.set.cannotRead", { clauses: listOf(cannot.map((x) => (x.why ? `${x.clause} (${x.why})` : x.clause))) }) });
  for (const [key, label] of [["contradictions", "cases.set.contradictions"], ["decisions", "cases.set.decisions"], ["not_automatable", "cases.set.notAutomatable"]]) {
    if (c[key]?.length) lines.push({ key, text: t(label, { said: c[key].join("; ") }) });
  }
  return lines;
}

/** One expected cell of a drafted case: its value, where the case check traced it (rule with the clauses, seen in a passed run, or default), and the AI's own
 * claim when the check differs from it or could not trace the cell. */
export function cellLine(cell) {
  const claim = cell.claimed && (cell.differs || !cell.label) ? t("cases.set.claimed", { source: sourceWord(cell.claimed) }) : "";
  if (!cell.label) return `${cell.cell} · ${t("cases.set.notChecked")}${claim}`;
  return `${cell.cell} · ${sourceWord(cell.label)}${cell.by?.length ? ` (${cell.by.join(", ")})` : ""}${claim}`;
}

/** The draft's request: the document picked, and the executed records when picked (optional: without them the cases are drafted from the confirmed
 * clauses alone; the case set picked is not needed: the AI writes it), and the clauses, the vocabulary and the state map a person picked; what they left
 * empty is left to the service. */
export function draftPayload(form) {
  if (!form.document) return null;
  return {
    document: form.document,
    ...(form.records ? { records: form.records } : {}),
    ...(form.clauses?.length ? { clauses: form.clauses } : {}),
    ...(form.vocabulary ? { vocabulary: form.vocabulary } : {}),
    ...(form.states ? { states: stateOf(form.states) } : {}),
  };
}
