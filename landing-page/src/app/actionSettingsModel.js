// The settings of an action's form (parameters in groups, extra parameters, a submit label and a success message) as plain functions, and what the run form
// does with them. They are part of the action's definition (`form`); the service checks them again when the action is put forward.
import { t } from "./i18n/index.js";

export const MAX_GROUPS = 5;
export const MAX_EXTRA = 3;
export const MAX_TEXT = 40;
export const MAX_MESSAGE = 200;
export const MAX_REASON = 300;

export const emptySettings = () => ({ groups: [], extra: [], submit_label: "", success_message: "" });

/** The service's `form` as the form starts it. */
export const settingsOf = (form) => ({ ...emptySettings(), ...(form ?? {}), groups: (form?.groups ?? []).map((g) => ({ ...g })), extra: (form?.extra ?? []).map((e) => ({ ...e })) });

/** The settings as the service takes them: trimmed, without what is empty; {} when nothing is set. */
export function settingsPayload(s) {
  if (!s) return {};
  const out = {};
  const groups = (s.groups ?? []).map((g) => ({ title: String(g.title ?? "").trim(), columns: g.columns ?? [], open: Boolean(g.open) }));
  const extra = (s.extra ?? []).filter((e) => String(e.label ?? "").trim()).map((e) => ({ label: String(e.label).trim(), required: Boolean(e.required) }));
  if (groups.length) out.groups = groups;
  if (extra.length) out.extra = extra;
  if (String(s.submit_label ?? "").trim()) out.submit_label = s.submit_label.trim();
  if (String(s.success_message ?? "").trim()) out.success_message = s.success_message.trim();
  return out;
}

const repeated = (names) => { const seen = new Set(names.map((n) => String(n ?? "").trim().toLowerCase()).filter(Boolean)); return seen.size < names.filter((n) => String(n ?? "").trim()).length; };

/** The first thing wrong with the settings; "" when they can be saved. */
export function settingsProblem(s) {
  if ((s.groups ?? []).length > MAX_GROUPS) return t("actions.settings.problem.groups");
  if ((s.groups ?? []).some((g) => !String(g.title ?? "").trim())) return t("actions.settings.problem.groupTitle");
  if ((s.groups ?? []).some((g) => String(g.title).trim().length > MAX_TEXT)) return t("actions.settings.problem.groupLong");
  if (repeated((s.groups ?? []).map((g) => g.title))) return t("actions.settings.problem.groupSame");
  if ((s.extra ?? []).length > MAX_EXTRA) return t("actions.settings.problem.extra");
  if ((s.extra ?? []).some((e) => String(e.label ?? "").length > MAX_TEXT || (e.required && !String(e.label ?? "").trim()))) return t("actions.settings.problem.extraLabel");
  if (repeated((s.extra ?? []).map((e) => e.label))) return t("actions.settings.problem.extraSame");
  if (String(s.submit_label ?? "").trim().length > MAX_TEXT) return t("actions.settings.problem.submit");
  if (String(s.success_message ?? "").trim().length > MAX_MESSAGE) return t("actions.settings.problem.success");
  return "";
}

/** The run form's parameters in the order it shows them: those in no group first, then each group, with whether it starts open. A column the action no longer asks for is dropped. */
export function groupedParameters(params, settings) {
  const groups = settings?.groups ?? [];
  const placed = new Set(groups.flatMap((g) => g.columns));
  const loose = params.filter((p) => !placed.has(p.column));
  const out = loose.length ? [{ title: "", open: true, params: loose }] : [];
  for (const g of groups) {
    const inside = g.columns.map((c) => params.find((p) => p.column === c)).filter(Boolean);
    if (inside.length) out.push({ title: g.title, open: Boolean(g.open), params: inside });
  }
  return out;
}

/** The form's groups with `column` put in group `gi` (on) or taken out of every group (off): a parameter is in one group at most. */
groupedParameters.assign = (groups, gi, column, on) => groups.map((g, i) => ({ ...g, columns: [...g.columns.filter((c) => c !== column), ...(on && i === gi ? [column] : [])] }));

/** The words on the run form's button and under it after a submit. */
export const runWords = (form) => ({ submit: form?.submit_label || t("actions.run.send"), success: form?.success_message || "" });

const extras = (settings) => settings?.extra ?? [];

/** The reason with the extra parameters kept beside it on one line: "price fix · Ticket: T-9". */
/** Where each old step number goes when a step moves by `delta` (moveMap) or goes (removeMap): {oldNumber: newNumber | null}. */
export function moveMap(count, i, delta) {
  const map = Object.fromEntries(Array.from({ length: count }, (_, k) => [k + 1, k + 1]));
  const to = i + delta;
  if (i < 0 || i >= count || to < 0 || to >= count) return map;
  map[i + 1] = to + 1;
  map[to + 1] = i + 1;
  return map;
}
export const removeMap = (count, i) => Object.fromEntries(Array.from({ length: count }, (_, k) => [k + 1, k === i ? null : k < i ? k + 1 : k]));

/** The groups with each chain parameter "<step>:<column>" renumbered by the map; one whose step is gone leaves its group. */
export const remapGroups = (groups, map) =>
  groups.map((g) => ({
    ...g,
    columns: g.columns.map((c) => {
      const m = /^(\d+):(.*)$/.exec(c);
      if (!m) return c;
      const to = map[Number(m[1])];
      return to == null ? null : `${to}:${m[2]}`;
    }).filter((c) => c !== null),
  }));

export const composeReason = (reason, values, settings) =>
  [String(reason ?? "").trim(), ...extras(settings).map((e, i) => (String(values?.[i] ?? "").trim() ? `${e.label}: ${String(values[i]).trim()}` : ""))].filter(Boolean).join(" · ");

/** The first extra parameter missing, or the line being too long to keep; "" when the run can go. */
export function extraProblem(values, settings, reason = "") {
  const missing = extras(settings).find((e, i) => e.required && !String(values?.[i] ?? "").trim());
  if (missing) return t("actions.settings.extraRequiredProblem", { label: missing.label });
  return composeReason(reason, values, settings).length > MAX_REASON ? t("actions.settings.reasonLong") : "";
}

/** What the action's page says of its form settings in one line, or "". */
export function settingsLine(form) {
  const parts = [];
  if (form?.groups?.length) parts.push(t("actions.settings.partGroups", { count: form.groups.length }));
  if (form?.extra?.length) parts.push(t("actions.settings.partExtra", { count: form.extra.length }));
  if (form?.submit_label) parts.push(t("actions.settings.partSubmit", { label: form.submit_label }));
  if (form?.success_message) parts.push(t("actions.settings.partSuccess"));
  return parts.length ? t("actions.settings.shown", { parts: parts.join(", ") }) : "";
}

/** The parameters the action will ask for, as {column, name}: what the form's groups may hold. A chain's are "<step>:<column>" (a step's name is its column when it is written at the other end). */
export function parameterColumns(form, options) {
  const all = options?.condition_properties ?? options?.properties ?? [];
  const named = (c) => all.find((p) => p.column === c)?.name ?? c;
  if (form.kind === "chain") {
    return (form.steps ?? []).flatMap((s, i) => s.properties.map((c) => ({ column: `${i + 1}:${c}`, name: t("actions.settings.stepName", { n: i + 1, name: s.op === "set" ? named(c) : c }) })));
  }
  if (form.kind === "delete") return [];
  const key = form.kind === "create" ? all.filter((p) => p.key).map((p) => p.column) : [];
  return [...key, ...(form.properties ?? [])].map((c) => ({ column: c, name: named(c) }));
}
