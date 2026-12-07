// Case check (case_check.py): a case set made elsewhere, held against a document's rule items. The service decides every verdict and every count; this only says them.
import { t } from "./i18n/index.js";

export const VERDICTS = ["passes", "fails", "needs_look"];
export const SOURCES = ["rule", "evidence", "default"];   // "evidence" is shown as "seen in a passed run"
export const LOW_LEVELS = ["none", "drafted"];   // "none": the verdict rests on no confirmed item, never shown as "confirmed"

const of = (part) => t("cases.of", { count: part.count, of: part.of });

/** The lines that head a run, in this order: the defaults first, then the verdicts, the defects by kind, the omissions (with what a required check is), the values without support and the level. */
export function headLines(run) {
  const kinds = Object.entries(run.defects.by_kind).filter(([, n]) => n > 0).map(([kind, n]) => `${kindWord(kind)} ${n}`).join(", ");
  return [
    { key: "defaults", text: t("cases.head.defaults", { part: of(run.defaults) }), warn: run.defaults.count > 0 },
    { key: "verdicts", text: t("cases.head.verdicts", { passes: run.passes, fails: run.fails, needs_look: run.needs_look, cases: run.cases }) },
    { key: "defects", text: t("cases.head.defects", { count: run.defects.count, cases: run.defects.cases_with_defects, of: run.defects.of_cases }) + (kinds ? ` (${kinds})` : ""), warn: run.defects.count > 0 },
    { key: "omissions", text: t("cases.head.omissions", { part: of(run.omissions) }), warn: run.omissions.count > 0 },
    { key: "required", text: t("cases.head.required"), muted: true },
    { key: "unsupported", text: t("cases.head.unsupported", { part: of(run.unsupported) }), warn: run.unsupported.count > 0 },
    { key: "level", text: t("cases.head.level", { level: levelWord(run.level) }), warn: LOW_LEVELS.includes(run.level) },
  ];
}

export const verdictWord = (verdict) => t(`cases.verdict.${verdict}`);
export const kindWord = (kind) => t(`cases.kind.${kind}`);
export const sourceWord = (source) => t(`cases.source.${source}`);
export const levelWord = (level) => t(`cases.level.${level}`);

/** What to say under one verdict: why it needs another look, or the sentence of each check that failed (the service wrote them in the page's language). */
export function reasonLines(verdict) {
  if (verdict.verdict === "needs_look") return [t("cases.foundThen", { verdict: verdictWord(verdict.found_then) }), ...verdict.why];
  return verdict.checks.filter((c) => !c.ok).map((c) => `${kindWord(c.kind)}: ${c.says}`);
}

/** The column mappings the run read the cases and the records with, one line each ("field ← column"); none for a run kept before they were stored. */
export function mappingLines(run) {
  const line = (key, mapping) => t(key, { pairs: Object.entries(mapping).map(([field, column]) => `${field} ← ${column}`).join(t("cases.mapping.sep")) });
  return [["cases.mapping.cases", run.columns], ["cases.mapping.records", run.record_columns]].filter(([, m]) => m).map(([key, m]) => line(key, m));
}

/** The run's request: the document and the two datasets picked, all three needed. */
export function runPayload(form) {
  if (!form.document || !form.cases || !form.records) return null;
  return { document: form.document, cases: form.cases, records: form.records };
}
