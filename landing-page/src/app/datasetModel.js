// The dataset list and page, as plain functions: search, sort, and where a dataset comes from and who uses it, as links.
import { t } from "./i18n/index.js";
import { PIPELINE_READER } from "./serverWords.js";
import { sourceOrigin } from "./sourceModel.js";

const enc = encodeURIComponent;

const sourceText = (origin) => {
  const s = sourceOrigin(origin);
  if (s) return `${s.source} ${s.table}`;
  const p = /^pipeline:(.+?)(?:@run\d+)?$/.exec(origin ?? "");
  return p ? p[1] : origin === "upload" ? t("data.origin.upload") : "";
};

/** The datasets whose name or source contains what was typed (case ignored); nothing typed keeps them all. */
export function filterDatasets(list, query) {
  const q = String(query ?? "").trim().toLowerCase();
  if (!q) return list;
  return list.filter((d) => `${d.name} ${sourceText(d.origin)}`.toLowerCase().includes(q));
}

/** A sorted copy. `key`: name, rows, columns, version, updated_at (the time text of the service sorts as text); `dir`: asc or desc. */
export function sortDatasets(list, key, dir = "asc") {
  const sign = dir === "desc" ? -1 : 1;
  const cmp = key === "name" ? (a, b) => a.name.localeCompare(b.name, "zh")
    : key === "updated_at" ? (a, b) => String(a.updated_at ?? "").localeCompare(String(b.updated_at ?? ""))
      : (a, b) => (a[key] ?? 0) - (b[key] ?? 0);
  return [...list].sort((a, b) => sign * cmp(a, b));
}

/** The line beside the download links: for a version the case drafter wrote (drafted_by_model) the file is the model's draft; for any other version with columns that
 * hold what a model wrote (model_written: a pipeline's AI step, or a person's upload over such columns, with who edited it), which columns say so; null for the rest. */
export function downloadNote(page) {
  if (page?.drafted_by_model === true) return t("data.preview.drafted");
  if (page?.model_written !== true) return null;
  const edited = page.model_edited_by?.length ? t("data.preview.editedBy", { who: page.model_edited_by.join(t("data.listSep")) }) : "";
  return t("data.preview.modelWritten", { edited });
}

/** The badge beside a column whose cells a model wrote (the service marks it model_written; the mark travels with the data): null for any other, and for an
 * AI-generated property, whose own badge says so already. */
export const modelWrittenBadge = (column) => (column?.model_written === true && !column.ai_generated ? t("data.modelWritten.badge") : null);

/** The columns whose model-written words the uploader may ask to own: on a person's upload (never the drafter's or a pipeline's own version), the marked columns
 * with at least one cell they changed (model_changed), or marked only by matching another column on this upload (model_matched), with the count. Empty while a
 * request waits. The service decides who may; this only offers the choice. */
export function ownableColumns(page) {
  if (page?.model_written !== true || page.drafted_by_model === true || page.origin !== "upload" || page.own_request) return [];
  const matched = new Set(page.model_matched ?? []);
  return Object.entries(page.model_changed ?? {}).filter(([column, n]) => n > 0 || matched.has(column)).map(([column, changed]) => ({ column, changed }));
}

/** A request to own named columns, waiting for a second person: the line the page shows; null when none waits. */
export function ownPendingText(page) {
  const asked = page?.own_request;
  if (!asked) return null;
  return t("data.preview.ownPending", { who: asked.who, columns: asked.columns.join(t("data.listSep")) });
}

/** Whether to offer Confirm on a waiting request: to anyone but the person who asked (the service refuses them, and a token, all the same). */
export const mayConfirmOwn = (page) => Boolean(page?.own_request) && page.own_request.mine !== true;

/** The line under a chart, a board card or an answer whose groups are values a model wrote (groups_model_written); null otherwise. What code counted is not. */
export const groupsNote = (result) => (result?.groups_model_written === true ? t("data.modelWritten.groups") : null);

/** Where a dataset came from: {kind: upload | source | pipeline | other, label, href}. href is null where there is no page to go to (an upload; a pipeline the person may not see). */
export function originLink(origin) {
  if (origin === "upload") return { kind: "upload", label: t("data.origin.upload"), href: null };
  const s = sourceOrigin(origin);
  if (s) return { kind: "source", label: t("data.origin.source", { source: s.source, table: s.table }), href: `#/sources/${enc(s.source)}` };
  if (origin === "pipeline") return { kind: "pipeline", label: t("data.origin.pipelineHidden"), href: null };
  const p = /^pipeline:(.+?)(?:@run(\d+))?$/.exec(origin ?? "");
  if (p) return { kind: "pipeline", label: t(p[2] ? "data.origin.pipelineRun" : "data.origin.pipeline", { name: p[1], run: p[2] }), href: `#/pipelines/${enc(p[1])}` };
  const d = /^case_drafter:([^:]+):(.*)$/.exec(origin ?? "");   // a case set the model drafted (case_drafter.py): its cases are the model's words, at level drafted
  if (d) return { kind: "drafted", label: t("data.origin.drafted", { prompt: d[1], model: d[2] }), href: "#/cases" };
  return { kind: "other", label: t("data.origin.modeling"), href: null };
}

/** The things that read a dataset ({kind: the service's word for a pipeline or an object type, name}) with the page each opens. A type is found by its id, which `typeIds` maps from its name; an unknown one has no link. */
export function readerLinks(readers, typeIds = {}) {
  return readers.map((r) => {
    if (r.kind === PIPELINE_READER) return { ...r, href: `#/pipelines/${enc(r.name)}` };
    const id = typeIds[r.name];
    return { ...r, href: id ? `#/types/${enc(id)}/props` : null };
  });
}
