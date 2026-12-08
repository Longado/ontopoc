// Low-code pages (app_pages.py): the editor's draft and the spec the service stores, a button's values, and the parts a hand-edited spec could not read.
// The service checks every spec again when it is saved and works every part out for whoever opens the page; nothing here decides what a reader sees.
import { t } from "./i18n/index.js";

export const KINDS = ["board", "object", "action"];
export const MAX_PARTS = 12;
export const MAX_COLUMNS = 3;
export const FILTER_OPS = ["eq", "ne", "contains", "gt", "ge", "lt", "le"];

export const emptyDraft = () => ({ name: "", columns: 2, components: [], scope: "private", visible_to: [], expires_at: "" });

const trimmed = (values) => Object.fromEntries(Object.entries(values ?? {}).map(([k, v]) => [k, String(v ?? "").trim()]).filter(([, v]) => v));

/** The next free part id, p1, p2…, after the highest one used. */
const nextId = (components) => `p${Math.max(0, ...components.map((c) => (/^p\d+$/.test(c.id ?? "") ? Number(c.id.slice(1)) : 0))) + 1}`;

/** A new part of a kind, with everything the editor's forms read. */
export const newPart = (kind, components) => ({ id: nextId(components), kind, span: 1, title: "", board: "", component: "", type: "", view: "", by: "filter", key: {}, filters: [], action: "", fixed: {} });

/** A saved page (its spec, which only its owner and admins are given) as the editor's draft. */
export const draftOf = (page) => ({
  name: page.name ?? "", columns: page.spec?.columns ?? 2, scope: page.scope ?? "private", visible_to: page.visible_to ?? [], expires_at: page.expires_at ?? "",
  components: (page.spec?.components ?? []).map((c) => ({ ...newPart(c.kind, []), ...c, title: c.title ?? "", view: c.view ?? "", board: c.board ?? "", key: c.key ?? {}, filters: c.filters ?? [],
    fixed: c.fixed ?? {}, by: Object.keys(c.key ?? {}).length ? "key" : "filter" })),
});

/** One part as the service stores it. */
export function partOf(c) {
  const base = { id: c.id, kind: c.kind };
  const title = (c.title ?? "").trim();
  if (c.kind === "board") return { ...base, board: Number(c.board), component: c.component, ...(title ? { title } : {}), span: c.span ?? 1 };
  if (c.kind === "object") {
    return { ...base, title, type: c.type, ...(c.view ? { view: c.view } : {}), key: c.by === "key" ? trimmed(c.key) : {},
      filters: c.by === "key" ? [] : (c.filters ?? []).filter((f) => f.field && (["empty", "filled"].includes(f.op) || String(f.value ?? "").trim())).map((f) => ({ field: f.field, op: f.op, value: String(f.value ?? "").trim() })),
      span: c.span ?? 1 };
  }
  return { ...base, ...(title ? { title } : {}), action: c.action, fixed: trimmed(c.fixed), span: c.span ?? 1 };
}

export const specOf = (draft) => ({ columns: draft.columns, components: draft.components.map(partOf) });

export const payloadOf = (draft) => ({ name: draft.name.trim(), spec: specOf(draft), scope: draft.scope, visible_to: draft.scope === "named" ? draft.visible_to : [], expires_at: draft.expires_at || null });

/** What is still missing before the page can be saved, in words; "" when nothing is. */
export function draftProblem(draft) {
  if (!draft.name.trim()) return t("pages.problem.name");
  if (!draft.components.length) return t("pages.problem.parts");
  for (const c of draft.components) {
    if (c.kind === "board" && (!c.board || !c.component)) return t("pages.problem.board", { id: c.id });
    if (c.kind === "object" && (!c.title.trim() || !c.type)) return t("pages.problem.object", { id: c.id });
    if (c.kind === "action" && !c.action) return t("pages.problem.action", { id: c.id });
  }
  if (draft.scope === "named" && !draft.visible_to.length) return t("pages.problem.people");
  return "";
}

/** The list with item i moved one place up (step -1) or down (step 1); the same list at either end. */
export function moved(list, i, step) {
  const j = i + step;
  if (j < 0 || j >= list.length) return list;
  const out = [...list];
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

/** How many of the page's columns a part takes: never more than the page has. */
export const spanOf = (part, columns) => Math.min(part.span ?? 1, columns);

/** What a button sends: the values typed for what it asks, trimmed; nothing it does not ask for. */
export const pressValues = (result, typed) => Object.fromEntries(result.inputs.map((i) => [i.column, String(typed?.[i.column] ?? "").trim()]).filter(([, v]) => v));

/** What is still missing before a button can be pressed; "" when nothing is. */
export function pressProblem(result, typed, reason) {
  const given = pressValues(result, typed);
  const missing = result.inputs.filter((i) => !given[i.column]);
  if (missing.length) return t("pages.button.missing", { names: missing.map((i) => i.name).join(t("ask.sep")) });
  if (result.needs_reason && !String(reason ?? "").trim()) return t("pages.button.needsReason");
  return "";
}

/** The parts a hand-edited spec could not read, one line each, with the reason. */
export const skippedLines = (skipped) => (skipped ?? []).map((s) => (s.position ? t("pages.skipped.line", { n: s.position, id: s.id ?? "?", reason: s.reason }) : s.reason));
