// The workspace audit page (audit_log.py): the filter as a query, each log line as the list shows it, where its element's page is, and the admin's chain check
// in words. The service decides who reads which line, hides addresses and row numbers from those who may not see them, and checks every filter again.
import { formatDateTime, formatNumber, t } from "./i18n/index.js";
import { hrefFor } from "./routeModel.js";

/** The filter bar's fields, in order: person id, token id, element id, kind (the line's change), from and to (dates). */
export const FILTERS = ["who", "token", "element", "kind", "from", "to"];
const NUMBERED = ["who", "token"];
const DATED = ["from", "to"];
const DATE = /^\d{4}-\d{2}-\d{2}$/;

export const emptyFilters = () => Object.fromEntries(FILTERS.map((k) => [k, ""]));

/** The filters that hold something, trimmed: {who: "3", from: "2026-12-01"}. */
export const usedFilters = (filters) => Object.fromEntries(FILTERS.map((k) => [k, String(filters?.[k] ?? "").trim()]).filter(([, v]) => v));

/** What is plainly wrong with the filter before it is sent ("" when nothing); the service checks it again and says why it refuses one. */
export function filterProblem(filters) {
  const used = usedFilters(filters);
  for (const k of NUMBERED) if (used[k] && !/^\d+$/.test(used[k])) return t(`audit.problem.${k}`);
  for (const k of DATED) if (used[k] && !DATE.test(used[k])) return t("audit.problem.date");
  if (used.from && used.to && used.from > used.to) return t("audit.problem.order");
  return "";
}

/** The query string of a filter ("" when it holds nothing), with the cursor of the next page when given. */
export function auditQuery(filters, after = null) {
  const params = new URLSearchParams(usedFilters(filters));
  if (after) params.set("after", after);
  const text = params.toString();
  return text ? `?${text}` : "";
}

export const listPath = (filters, after = null) => `/api/workspace/audit${auditQuery(filters, after)}`;
/** The CSV of the same filter: every line the list would show, on every page. */
export const exportHref = (filters) => `/api/workspace/audit/export${auditQuery(filters)}`;
export const VERIFY_PATH = "/api/workspace/audit/verify";

/** For each view and action this person may see, the type it is on ({"objview:big_orders": "orders"}), from the relation graph's type nodes. */
export function homesOf(graph) {
  const homes = {};
  for (const node of graph?.nodes ?? []) {
    if (node.kind !== "type" || !node.key) continue;
    for (const item of [...(node.views ?? []), ...(node.actions ?? [])]) if (item?.id) homes[item.id] = node.key;
  }
  return homes;
}

/** Whether any line names a view or an action: only then is the type each is on looked up. */
export const needsHomes = (lines) => (lines ?? []).some((l) => /^(objview|objaction):/.test(String(l?.element_id ?? "")));

const after = (id, prefix) => id.slice(prefix.length);

/** Where an element's own page is, or null: a type (or one of its meanings or derived properties), a view or an action on its type's page (when `homes`
 * knows the type), a relation, a pipeline, a dataset. Anything else (an account, a setting, a removed dataset) has no page to open. */
export function elementHref(id, homes = {}) {
  if (typeof id !== "string" || !id) return null;
  const part = (prefix) => (id.startsWith(prefix) && id.length > prefix.length ? after(id, prefix) : null);
  let name;
  if ((name = part("objtype:"))) return hrefFor({ page: "type", id: name, tab: "props" });
  if ((name = part("enum:"))) return hrefFor({ page: "type", id: name.split(":")[0], tab: "props" });
  if ((name = part("derived:"))) return hrefFor({ page: "type", id: name.split(":")[0], tab: "derived" });
  if (part("objview:")) return homes[id] ? hrefFor({ page: "type", id: homes[id], tab: "views" }) : null;
  if (part("objaction:")) return homes[id] ? hrefFor({ page: "type", id: homes[id], tab: "actions" }) : null;
  if ((name = part("relation:"))) return hrefFor({ page: "relation", id: name });
  if ((name = part("pipeline:"))) return hrefFor({ page: "pipeline", name, view: "edit" });
  if ((name = part("dataset:"))) return hrefFor({ page: "dataset", name, tab: "fields" });
  return null;
}

const SECONDS = { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: "UTC", timeZoneName: "short" };   // in UTC, as the date filters read it

/** One line as the list shows it. `key` is unique within a listing (the row number for an admin, else its place). The time to the second; the text is left
 * out when it only repeats the kind (a dataset's import line says itself in its kind). */
export function lineView(line, index = 0, homes = {}) {
  const who = line?.who ?? "";
  return {
    key: line?.n != null ? `n${line.n}` : `${line?.at ?? ""}#${index}`,
    when: formatDateTime(line?.at, SECONDS) || String(line?.at ?? ""), at: line?.at ?? "",
    who, userId: line?.user_id ?? null, removed: line?.account_removed === true,
    whoText: line?.account_removed === true ? t("audit.who.removed", { who }) : who,
    token: line?.token?.label ?? "", tokenId: line?.token?.id ?? null,
    element: line?.element_id ?? "", href: elementHref(line?.element_id, homes),
    kind: line?.change ?? "", text: line?.text && line.text !== line?.change ? line.text : "",
    ip: line?.ip ?? "", n: line?.n ?? null,
  };
}

/** The kinds the loaded lines hold, once each, sorted: what the kind field offers to pick. */
export const kindsOf = (lines) => [...new Set((lines ?? []).map((l) => l?.change).filter(Boolean))].sort();

/** The line under the title: whose lines this person reads. */
export const scopeText = (role) => t(`audit.scope.${["admin", "builder"].includes(role) ? role : "viewer"}`);

/** The chain check's answer in words: {ok, title, facts: [[label, value]]}. `head` is shown by its first 12 characters. */
export function verifyView(result) {
  const breaks = Number(result?.breaks ?? 0);
  const first = result?.first_break ?? null;
  const ok = first == null && breaks === 0;
  const head = String(result?.head ?? "");
  return {
    ok,
    title: ok ? t("audit.verify.ok") : t("audit.verify.broken", { n: first ?? "?" }),
    facts: [
      [t("audit.verify.lines"), formatNumber(Number(result?.lines ?? 0))],
      [t("audit.verify.head"), head ? head.slice(0, 12) : t("audit.verify.noHead")],
      [t("audit.verify.firstBreak"), first == null ? t("audit.verify.noBreak") : t("audit.verify.row", { n: first })],
      [t("audit.verify.breaks"), formatNumber(breaks)],
      [t("audit.verify.sealed"), formatNumber(Number(result?.sealed_at_upgrade ?? 0))],
    ],
  };
}
