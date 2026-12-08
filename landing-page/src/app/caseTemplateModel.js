// What a case draft picks (case_drafter.choices), the past sets (case_drafter.history) and a lab's Excel template with its column mapping (case_template.py).
// The service reads the template, proposes the mapping, decides what blocks an export and labels every cell; this only says it and sends what a person picked.
import { downloadNote } from "./datasetModel.js";
import { formatDateTime, t } from "./i18n/index.js";

/** The fields a template column may take, as the service lists them (case_template.FIELDS); the page uses the list the service sends when it has it. */
export const FIELDS = ["id", "title", "preconditions", "steps", "expected", "clauses", "sources", "method", "to_be_confirmed", "defaults", "level", "document"];
export const UNMAPPED = "?";   // a select's value for "no mapping": sent as null

/** A state map as a select's value ("type:column"), and back. */
export const stateKey = (s) => (s ? `${s.type}:${s.column}` : "");
export function stateOf(key) {
  if (!key) return null;
  const at = key.indexOf(":");
  return { type: key.slice(0, at), column: key.slice(at + 1) };
}

/** What a draft starts from: the clauses, the vocabulary and the state map the service says the document's rule items use. */
export function picked(choices) {
  return { clauses: [...(choices.default_clauses ?? [])], vocabulary: choices.defaults?.vocabulary ?? "", states: stateKey(choices.defaults?.states) };
}

/** The clauses as options: the clause's own words, cut to 90 characters. */
export const clauseOptions = (choices) => (choices.clauses ?? []).map((c) => ({ value: c.id, label: c.text.length > 90 ? `${c.text.slice(0, 89)}…` : c.text }));

/** One past set: its number, document, cases, defaults, who and when, and whether a newer version of its cases has been drafted since. */
export function historyLine(set) {
  const when = formatDateTime(set.at) || set.at;
  return [`#${set.id}`, set.document_name ?? set.document, t("cases.history.cases", { count: set.cases }), t("cases.history.defaults", { count: set.defaults.count, of: set.defaults.of }),
    set.by ?? "", when, ...(set.current ? [] : [t("cases.history.older")])].join(" · ");
}

/** The sheet that takes the cases; null when none does. */
export const casesSheet = (template) => template.sheets.find((s) => s.use === "cases") ?? null;

/** The choices of a column's select: no mapping, leave empty, then each field. */
export const fieldOptions = (fields = FIELDS) => [
  { value: UNMAPPED, label: t("cases.template.unmapped") },
  { value: "", label: t("cases.template.leaveEmpty") },
  ...fields.map((f) => ({ value: f, label: t(`cases.field.${f}`) })),
];

/** A column's field as its select shows it. */
export const fieldValue = (column) => (column.field === null || column.field === undefined ? UNMAPPED : column.field);

/** The change a person made: the columns of the cases sheet ({header: field, "" or "?"}), or another sheet chosen to take the cases. */
export function mappingPayload(template, columns, casesOn) {
  const base = { id: template.id, version: template.version };
  if (casesOn) return { ...base, sheets: { [casesOn]: { use: "cases" } } };
  const sent = Object.fromEntries(Object.entries(columns).map(([header, field]) => [header, field === UNMAPPED ? null : field]));
  return { ...base, sheets: { [casesSheet(template).name]: { columns: sent } } };
}

/** The lines under a template: who put it forward or confirmed it, what blocks it (each column without a mapping, by name), its formula cells with their
 * text, its links to other workbooks (the export writes neither) and what else the export leaves out, by kind and count. */
export function templateLines(template) {
  const lines = [];
  lines.push(template.state === "confirmed"
    ? { key: "state", text: t("cases.template.confirmed", { by: template.confirmed_by ?? "", version: template.version }) }
    : { key: "state", text: [t("cases.template.waiting", { by: template.proposed_by ?? "", version: template.version }), template.held].filter(Boolean).join(" "), warn: true });
  if (template.problems?.length) lines.push({ key: "problems", text: t("cases.template.problems", { list: template.problems.join("; ") }), warn: true });
  const count = template.formula_count ?? template.formulas?.length ?? 0;
  if (count) lines.push({ key: "formulas", text: t("cases.template.formulas", { count, cells: template.formulas.map((f) => `${f.sheet}!${f.cell} ${f.formula}`).join("; ") }) });
  if (template.external_links?.length) lines.push({ key: "links", text: t("cases.template.links", { count: template.external_links.length, list: template.external_links.join("; ") }), warn: true });
  if (template.left_out?.length) lines.push({ key: "leftOut", text: t("cases.template.leftOut", { list: template.left_out.map((k) => `${k.label}: ${k.count}`).join("; ") }) });
  return lines;
}

/** The upload's request: the demo file as base64, under an English name. */
export const uploadPayload = (englishName, name, filename, contentBase64) => ({ english_name: englishName, name, filename, content_base64: contentBase64 });

/** The address that downloads a drafted set in a template. */
export const exportHref = (setId, templateId) => `/api/workspace/case-sets/export?set=${encodeURIComponent(setId)}&template=${encodeURIComponent(templateId)}`;

/** The line beside a set's export link: the drafted download's own note (datasetModel.downloadNote) for a set the case drafter wrote, as its origin says; null otherwise. */
export const exportNote = (set) => downloadNote({ drafted_by_model: /^case_drafter:/.test(set?.origin ?? "") });
