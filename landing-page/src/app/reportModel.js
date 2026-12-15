// The Report templates page as plain functions of what the service sends: the form and what it sends, the words of a section's status and of what it read, and the
// convention sections an answer cites. A template is an outline of sections; each is a question (asked through the Q&A) or a query (no model).
import { t } from "./i18n/index.js";

export const KINDS = ["question", "query"];
export const SCOPES = ["private", "everyone"];
export const MAX_SECTIONS = 10;

/** A section as the form holds it. */
export const emptySection = () => ({ heading: "", kind: "question", text: "", groupBy: "", periodField: "", periodFrom: "", periodTo: "", filters: [] });

/** A fresh template form: private (a draft) with one section. */
export const emptyForm = () => ({ name: "", scope: "private", sections: [emptySection()] });

/** A template the service sent (whole, for a person who may change it) as the form starts it; its id and version ride along. */
export function templateForm(tpl) {
  return {
    id: tpl.id, version: tpl.version, name: tpl.name, scope: tpl.scope === "everyone" || tpl.scope === "named" ? tpl.scope : "private",   // a named audience stays what it is
    sections: tpl.sections.map((s) => {
      const d = s.dimensions ?? {};
      return { heading: s.heading, kind: "query" in s ? "query" : "question", text: s.query ?? s.question ?? "", groupBy: d.group_by ?? "", periodField: d.period?.field ?? "",
        periodFrom: d.period?.from ?? "", periodTo: d.period?.to ?? "", filters: (d.filters ?? []).map((f) => ({ field: f.field, value: f.value })) };
    }),
  };
}

function dimensions(s) {
  const out = {};
  if (s.groupBy.trim()) out.group_by = s.groupBy.trim();
  if (s.periodField.trim() || s.periodFrom || s.periodTo) out.period = { field: s.periodField.trim(), from: s.periodFrom, to: s.periodTo };
  const filters = s.filters.filter((f) => f.field.trim() || f.value.trim());
  if (filters.length) out.filters = filters.map((f) => ({ field: f.field.trim(), value: f.value.trim() }));
  return out;
}

/** What "save" sends. A query section carries no dimensions (they are in its query). */
export function templatePayload(f) {
  const sections = f.sections.map((s) => (s.kind === "query" ? { heading: s.heading.trim(), query: s.text.trim() } : { heading: s.heading.trim(), question: s.text.trim(), dimensions: dimensions(s) }));
  return { ...(f.id != null ? { id: f.id, version: f.version } : {}), name: f.name.trim(), ...(f.scope === "named" ? {} : { scope: f.scope }), sections };   // a named audience is kept by the service: not sent back as private
}

/** The first thing missing before the form can be sent; "" when it can. The service checks everything again. */
export function templateProblem(f) {
  if (!f.name.trim()) return t("reports.problem.name");
  if (!f.sections.length || f.sections.length > MAX_SECTIONS) return t("reports.problem.count", { max: MAX_SECTIONS });
  if (f.sections.some((s) => !s.heading.trim())) return t("reports.problem.heading");
  if (f.sections.some((s) => !s.text.trim())) return t("reports.problem.text");
  return "";
}

/** A section's status in words. */
export const statusText = (status) => t(`reports.status.${status}`);

/** What a section read, in one line: its types and properties ("" when it names none: a closed section names nothing). */
export function readLine(sources) {
  const types = sources?.types ?? [];
  const props = sources?.properties ?? [];
  if (!types.length) return "";
  return props.length ? t("reports.read.both", { types: types.join(", "), props: props.join(", ") }) : t("reports.read.types", { types: types.join(", ") });
}

/** The convention sections an answer cited, one line each: the skill's file and the heading ([] when none). */
export const citedLines = (said) => (said?.cited ?? []).map((c) => (c.heading ? t("reports.cited.line", { file: c.file, heading: c.heading }) : c.file));
