// The Versions tab: each version's mode and counts in words, and the updates that wrote no version, in time order with them.
import { t } from "./i18n/index.js";

const MODES = ["new", "update_by_key", "overwrite", "upload"];

export const modeLabel = (mode) => t(`data.mode.${MODES.includes(mode) ? mode : "upload"}`);

/** How a version was made: by the old screen's modelling run (it never moves the current version) or the way it was uploaded. */
export const versionWay = (v) =>
  v.action ? t("data.way.action", { id: v.action.id, by: v.action.submitted_by, approver: v.action.approved_by }) : v.origin && v.origin !== "upload" ? t("data.origin.modeling") : modeLabel(v.mode);

const sameAs = (v) => (v.same_as ? t("data.sameAs", { n: v.same_as }) : "");

/** What a version changed, as the row of the version list says it. */
export function versionChangeText(v) {
  if (v.mode === "update_by_key") return `${t("data.change.update", { changed: v.changed, added: v.added, unchanged: v.unchanged })}${v.blank_kept ? t("data.change.blankKept", { count: v.blank_kept }) : ""}`;
  if (v.mode === "overwrite" && v.replaced_rows != null) return `${t("data.change.replaced", { before: v.replaced_rows, count: v.rows })}${sameAs(v)}`;
  return `${t("data.n.rows", { count: v.rows })}${sameAs(v)}`;
}

/** What a new version adds, changes and removes against the one before it (the service's diff), and how the rows were paired. */
export function diffText(d) {
  const how = d.by === "key" ? t("data.diff.byKey", { keys: d.key_columns.join(t("data.listSep")) }) : d.key_columns ? t("data.diff.keyUnusable", { keys: d.key_columns.join(t("data.listSep")) }) : t("data.diff.byContent");
  return t("data.diff.counts", { added: d.added, changed: d.changed, removed: d.removed, unchanged: d.unchanged, how });
}

/** The rows a diff names, one line for each kind that has some: keys by key, row numbers by content. */
export function diffRowLines(d) {
  const sep = t("data.listSep");
  if (d.by === "key")
    return [
      d.added_keys?.length ? t("data.diff.addedKeys", { keys: keyListText(d.added_keys, d.added) }) : null,
      d.changed_rows?.length ? t("data.diff.changedKeys", { keys: d.changed_rows.map((c) => t("data.diff.changedOne", { key: c.key, columns: c.columns.join(sep) })).join(t("data.semi")) + (d.changed > d.changed_rows.length ? t("data.keysMore", { total: d.changed }) : "") }) : null,
      d.removed_keys?.length ? t("data.diff.removedKeys", { keys: keyListText(d.removed_keys, d.removed) }) : null,
    ].filter(Boolean);
  return [
    d.added_rows?.length ? t("data.diff.addedRows", { rows: keyListText(d.added_rows.map(String), d.added) }) : null,
    d.removed_rows?.length ? t("data.diff.removedRows", { rows: keyListText(d.removed_rows.map(String), d.removed) }) : null,
  ].filter(Boolean);
}

/** What reading an Excel file did with its formula cells: those read as their formula's text (no value was saved with them), named by sheet, row and
 * column, and how many kept the value Excel saved. Empty when the file had none. */
export function formulaLines(changes) {
  if (!changes) return [];
  const named = (changes.formula_text ?? []).map((f) => t("data.formula.cell", { sheet: f.sheet, row: f.row, column: f.column, cell: f.cell, formula: f.formula }));
  return [
    !named.length && changes.formula_text_count ? t("data.formula.asTextCount", { count: changes.formula_text_count }) : null,   // a viewer: the count, no cell
    named.length ? t("data.formula.asText", { count: changes.formula_text_count, cells: named.join(t("data.semi")) + (changes.formula_text_count > named.length ? t("data.formula.more", { total: changes.formula_text_count }) : "") }) : null,
    changes.formula_values ? t("data.formula.values", { count: changes.formula_values }) : null,
  ].filter(Boolean);
}

/** The headers the upload stored under another name than the file wrote (read_changes.renamed_headers): a repeat apart from case, or the third of rowid,
 * _rowid_ and oid, goes in as name_2. One line, empty when none was. */
export function headerLines(changes) {
  const renamed = changes?.renamed_headers ?? [];
  return renamed.length ? [t("data.upl.renamedHeaders", { headers: renamed.map((h) => t("data.upl.renamedOne", h)).join(t("data.semi")) })] : [];
}

/** What the Excel download of a version changes (the service's xlsx_changes): the cells whose control characters Excel cannot hold were left out. */
export function exportChangeText(changes) {
  if (!changes?.cells) return "";
  const named = (changes.first ?? []).map((c) => t("data.export.cell", { sheet: c.sheet, row: c.row, column: c.column })).join(t("data.semi"));
  return t("data.export.changed", { count: changes.cells, cells: named }) + (changes.cells > (changes.first ?? []).length ? t("data.formula.more", { total: changes.cells }) : "");
}

/** The keys of the rows an update changed or added: the ones kept, and "and more" when there are more than were kept. */
export const keyListText = (keys, total) => keys.join(t("data.listSep")) + (total > keys.length ? t("data.keysMore", { total }) : "");

/** An update that matched every row and changed none: one plain sentence. */
export const noChangeText = (u) =>
  u.mode === "overwrite"
    ? t("data.noChange.overwrite")
    : `${t("data.noChange.update", { keys: (u.key_columns ?? []).join(t("data.listSep")) })}${u.blank_kept ? t("data.noChange.blank", { count: u.blank_kept }) : ""}`;

/** Versions and skipped updates as one list, newest first; an update skipped in the same second as a version comes first. */
export function timeline(versions, skipped) {
  const rows = [
    ...versions.map((v) => ({ type: "version", at: v.at, ...v })),
    ...skipped.map((u) => ({ type: "no_change", ...u })),
  ];
  const rank = (r) => (r.type === "no_change" ? 1 : 0);
  return rows.sort((a, b) => (a.at === b.at ? rank(b) - rank(a) || (b.version ?? 0) - (a.version ?? 0) : a.at < b.at ? 1 : -1));
}
