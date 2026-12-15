// The words of the relation, review queue and permission pages, as plain functions of what the service sends, so they can be tested without a browser.
import { t } from "./i18n/index.js";
import { hrefFor } from "./routeModel.js";
import { joinList, selfTag } from "./typeModel.js";

export const CARDINALITY_LABEL = {};
for (const k of ["many_to_one", "one_to_many", "one_to_one", "many_to_many"]) Object.defineProperty(CARDINALITY_LABEL, k, { get: () => t(`relations.card.${k}`), enumerable: true });

/** "157 / 160", or "—" when the check could not run. */
export const connectedText = (numbers) => (numbers ? `${numbers.matched} / ${numbers.rows}` : "—");

/** One column, or several joined in pair order: "site + slot". */
export const columnsText = (c) => (Array.isArray(c) ? c.join(" + ") : c ?? "");

/** The sentence a relation's two ends make: "Order.customer_id = Customer.customer_id", "Parcel.site + slot = Slot.site + slot", or through a link table
 * "Article.id = article_tags.article · article_tags.tag = Tag.tag". */
export function keyPairText(r) {
  const link = r.link;
  if (!link) return `${r.from_name}.${columnsText(r.from_column)} = ${r.to_name}.${columnsText(r.to_column)}`;
  return `${r.from_name}.${columnsText(r.from_column)} = ${link.dataset}.${columnsText(link.from_column)} · ${link.dataset}.${columnsText(link.to_column)} = ${r.to_name}.${columnsText(r.to_column)}`;
}

/** The lines of a many-to-many check, one per side, then the link rows that find neither end; [] for a relation with no sides. `check` is a relation's
 * check or a preview. */
export function sideLines(check) {
  const sides = check?.sides;
  if (!sides) return [];
  const link = check.link;
  const out = ["from", "to"].map((end) => {
    const s = sides[end];
    const other = sides[end === "from" ? "to" : "from"].name;
    const head = link
      ? (s.unmatched || s.empty ? t("relations.side.linkSome", { name: s.name, matched: s.matched, rows: s.rows }) : t("relations.side.linkAll", { name: s.name, rows: s.rows }))
      : (s.unmatched || s.empty ? t("relations.side.sharedSome", { name: s.name, matched: s.matched, rows: s.rows, other }) : t("relations.side.sharedAll", { name: s.name, rows: s.rows, other }));
    const parts = [head];
    if (s.unmatched) parts.push(t("relations.side.miss", { count: s.unmatched, keys: s.samples?.length ? t("relations.preview.samples", { keys: joinList(s.samples.slice(0, 3).map((x) => x.key)) }) : "" }));
    if (s.if_trimmed) parts.push(t("relations.side.near", { count: s.if_trimmed }));
    if (s.respelled) parts.push(t("relations.side.respelled", { count: s.respelled }));
    if (s.empty) parts.push(t("relations.side.empty", { count: s.empty }));
    if (s.unlinked) parts.push(t("relations.side.unlinked", { count: s.unlinked, name: s.name }));
    return parts.join("; ");
  });
  if (link?.neither) out.push(t("relations.side.neither", { count: link.neither }));
  return out;
}

/** The note under an answer whose groups were reached across a many-to-many relation: one object in several groups. "" when there is none. */
export function overlapNote(record) {
  const o = record?.evidence?.overlap;
  if (!o) return "";
  return t("relations.overlap", { count: o.objects, start: o.start, relations: joinList(o.relations), examples: o.examples?.length ? ` (${o.examples.join(", ")})` : "" });
}

/** What stops a relation or a type being confirmed yet, for the reader who would otherwise look for a button; "" when nothing does. */
export function waitingText(r) {
  if (r.waiting_on?.length) return t("relations.waiting.types", { names: joinList(r.waiting_on.map((x) => t("relations.waiting.type", { name: x.name }))) });
  if (r.meanings_blocking?.length) return t("relations.waiting.meanings", { names: joinList(r.meanings_blocking.map((c) => `“${c}”`)) });
  return "";
}

/** What a relation's line says: its own short name, or how many relations the line stands for. The match rate is in the drawer, not on the line. */
export function lineLabel(group) {
  if (group.edges.length > 1) return t("relations.line.count", { count: group.edges.length });
  const name = [...(group.edges[0].name ?? "")];
  return name.length > 12 ? `${name.slice(0, 11).join("")}…` : name.join("");
}

/** The match rate of a relation as the drawer says it: "157 / 160 rows connected (98%)". */
export function matchRateText(edge) {
  if (edge.connected == null) return t("relations.match.none");
  const share = edge.of ? t("relations.match.share", { percent: Math.round((edge.connected / edge.of) * 100) }) : "";
  return t("relations.match.rate", { yours: edge.rows_limited ? t("relations.match.yours") : "", connected: edge.connected, of: edge.of, share });
}

/** The preview a new relation shows before it is saved, in a sentence; "" until there is one. `p` is what /relations/preview sends. */
export function previewText(p) {
  if (!p) return "";
  const rest = p.rows - p.matched;
  if (rest <= 0) return t("relations.preview.all", { rows: p.rows, count: p.rows });
  const parts = [t("relations.preview.matched", { matched: p.matched, rows: p.rows })];
  if (p.unmatched > 0) parts.push(t("relations.preview.unmatched", { count: p.unmatched, samples: p.samples?.length ? t("relations.preview.samples", { keys: joinList(p.samples.slice(0, 3).map((s) => s.key)) }) : "" }));
  if (p.empty > 0) parts.push(t("relations.preview.empty", { count: p.empty }));
  return parts.join(t("types.comma"));
}

const asList = (c) => (Array.isArray(c) ? c : c ? [c] : []);
/** A side's columns as the service stores them: one column as itself, several as a list. */
const stored = (c) => { const list = asList(c); return list.length === 1 ? list[0] : list; };
const filled = (c) => asList(c).length > 0 && asList(c).every(Boolean);
const usesLink = (form) => form.cardinality === "many_to_many" && Boolean(form.link?.dataset);

/** The link part of a payload: {dataset, from_column, to_column}, for a many-to-many relation through a link table. */
const linkPayload = (form) => (usesLink(form) ? { link: { dataset: form.link.dataset, from_column: stored(form.link.fromColumn), to_column: stored(form.link.toColumn) } } : {});

/** What the preview is asked with, or null while a type or a column is not picked yet. */
export function previewPayload(form) {
  if (!form.from || !form.to || !filled(form.fromColumn) || !filled(form.toColumn)) return null;
  if (usesLink(form) && (!filled(form.link.fromColumn) || !filled(form.link.toColumn))) return null;
  return { from: form.from, to: form.to, cardinality: form.cardinality, from_column: stored(form.fromColumn), to_column: stored(form.toColumn), ...linkPayload(form) };
}

/** The line for a definition that was sent back: "Sent back" and the reason when there is one; "" for anything else. */
export function sentBackLine(item) {
  if (item.state !== "rejected") return "";
  return item.reason ? t("relations.sentBackWhy", { reason: item.reason }) : t("relations.sentBack");
}

/** The payload that creates or changes a relation, from the form. */
export function relationPayload(form) {
  return {
    english_name: form.english.trim(), name: form.name.trim(), description: form.description.trim(), from: form.from, to: form.to,
    cardinality: form.cardinality, from_column: stored(form.fromColumn), to_column: stored(form.toColumn), ...linkPayload(form),
    ...("reverseName" in form ? { reverse_name: String(form.reverseName ?? "").trim() } : {}),   // how it reads from the far end; "" takes it away
    ...("linkDefault" in form ? { link_default: form.linkDefault || "" } : {}),   // what a question does with an object that has no link when it chooses nothing; "" takes it away
  };
}

/** The default a relation can store for objects with no linked object: none (each question chooses), or one of the two treatments. */
export const linkDefaultOptions = () => [["", t("relations.form.linkDefaultNone")], ["inner", t("relations.form.linkDefaultInner")], ["kept", t("relations.form.linkDefaultKept")]];

/** The sentence on a relation's page about its stored default; "" when it has none. */
export const linkDefaultLine = (r) => (r.link_default ? t(`relations.detail.linkDefault.${r.link_default}`) : "");

/** The columns a new relation starts with once both types are picked: the key of the one side (the end that is not "many"), and the many side's column of the
 * same name when it has one. A join on the one side's key is what keeps it from repeating. */
export function suggestedColumns(fromType, toType, cardinality = "many_to_one") {
  if (!fromType || !toType) return { fromColumn: "", toColumn: "" };
  if (cardinality === "many_to_many") return { fromColumn: stored(fromType.key), toColumn: stored(toType.key) };   // through a link table: each side's key
  const [one, many] = cardinality === "one_to_many" ? [fromType, toType] : [toType, fromType];
  const oneColumn = one.key[0];
  const manyColumn = many.columns.some((c) => c.name === oneColumn) ? oneColumn : "";
  return cardinality === "one_to_many" ? { fromColumn: oneColumn, toColumn: manyColumn } : { fromColumn: manyColumn, toColumn: oneColumn };
}

/** Whether the form can be sent, and the first thing missing. */
export function relationProblem(form, editing) {
  if (!form.name.trim()) return t("relations.problem.name");
  if (!editing && !form.english.trim()) return t("relations.problem.english");
  if (!form.from || !form.to) return t("relations.problem.types");
  if (!filled(form.fromColumn) || !filled(form.toColumn)) return t("relations.problem.columns");
  if (asList(form.fromColumn).length !== asList(form.toColumn).length) return t("relations.problem.pairs");
  if (usesLink(form)) {
    if (!filled(form.link.fromColumn) || !filled(form.link.toColumn)) return t("relations.problem.link");
    if (asList(form.link.fromColumn).length !== asList(form.fromColumn).length || asList(form.link.toColumn).length !== asList(form.toColumn).length) return t("relations.problem.pairs");
  }
  return "";
}

/** The page an item of the queue leads to. */
export function itemHref(item) {
  if (item.kind === "relation") return hrefFor({ page: "relation", id: item.id });
  if (item.kind === "pipeline") return hrefFor({ page: "pipeline", name: item.id, view: "confirm" });   // a pipeline is confirmed on its own screen, after reading what changed
  if (item.kind === "view") return hrefFor({ page: "type", id: item.id, tab: "views" });
  if (item.kind === "derived") return hrefFor({ page: "type", id: item.id, tab: "derived" });
  if (item.kind === "skill_run") return hrefFor({ page: "skills" });
  if (item.kind === "action" || item.kind === "approval" || item.kind === "batch_approval") return hrefFor({ page: "type", id: item.id, tab: "actions" });
  return hrefFor({ page: "type", id: item.id, tab: "props" });
}

/** What the person can do with a queue item, in one word: confirm it, wait for someone else, put it forward again, or something else first. */
export function itemAction(item) {
  if (item.can_confirm) return "confirm";
  if (item.kind === "meaning" && item.state === "needs_look") return "repropose";
  if (item.waiting_on?.length || item.meanings_blocking?.length) return "blocked";
  return "wait";
}

/** The count on the navigation item: nothing when there is nothing to do. */
export const countText = (count) => (count > 0 ? String(count) : "");

/** The people a restricted type names, for the permissions table: ids -> a set, so a checkbox can be tested and changed without touching the list. */
export function toggled(ids, id, on) {
  const rest = ids.filter((i) => i !== id);
  return on ? [...rest, id] : rest;
}

// ---- the relation cards (R15 B) ----

/** The sentence a relation makes, in four pieces so the two type names can be set in bold: ["Each ", "Order", " belongs to one ", "Customer"]. */
export const sentenceParts = (r) => [t("relations.sentence.each"), r.from_name, t(`relations.sentence.mid.${r.cardinality}`), r.to_name];

/** The ends of a relation by role: the "many" side is the one whose rows are counted. */
export const manyOne = (r) => (r.cardinality === "many_to_many" ? { many: r.from_name, one: r.to_name } : r.cardinality === "one_to_many" ? { many: r.to_name, one: r.from_name } : { many: r.from_name, one: r.to_name });

/** How well the relation matches the data, from its numbers alone: "ok" (every row connects, nothing repeats), "warn" (a few rows don't, or keys repeat), "bad" (under 90% connect), "unknown" (no check). */
export function healthOf(r) {
  const n = r.numbers;
  if (!n || !n.rows) return "unknown";
  if (n.matched / n.rows < 0.9) return "bad";
  return n.unmatched > 0 || n.fan_keys > 0 || n.many_repeats > 0 || n.matched < n.rows ? "warn" : "ok";
}

/** The line under the sentence: "157 of 160 Order find their Customer · 3 don't (KH099)". `samples` are the unmatched keys the relation's own page knows, or []. */
export function matchLine(r, samples = []) {
  const n = r.numbers;
  if (!n) return t("relations.check.cannot");
  if (r.cardinality === "many_to_many") return r.link ? t("relations.health.manyLink", { matched: n.matched, rows: n.rows }) : t("relations.health.manyShared", { matched: n.matched, rows: n.rows });
  const { many, one } = manyOne(r);
  const head = n.matched >= n.rows ? t("relations.health.all", { rows: n.rows, many, one }) : t("relations.health.some", { matched: n.matched, rows: n.rows, many, one });
  const missing = n.rows - n.matched;
  if (missing <= 0) return head;
  return head + (samples.length ? t("relations.health.missKeys", { count: missing, keys: joinList(samples.slice(0, 3).map((s) => s.key)) }) : t("relations.health.miss", { count: missing }));
}

const ATTENTION = { rejected: 0, needs_look: 0 };
/** 0 needs a look now, 1 has rows that don't match, 2 is waiting for confirmation, 3 is fine. */
function rank(r) {
  const health = healthOf(r);
  if (r.state in ATTENTION || health === "bad") return 0;
  if (health === "warn") return 1;
  return r.state === "confirmed" ? 3 : 2;
}

/** The problems first, each rank keeping the order the service gave. */
export const sortProblemsFirst = (relations) => relations.map((r, i) => [r, i]).sort((a, b) => rank(a[0]) - rank(b[0]) || a[1] - b[1]).map(([r]) => r);

/** The relations grouped by the type they start from, the groups by name: [{id, name, items}]. */
export function groupByType(relations) {
  const groups = new Map();
  for (const r of relations) {
    if (!groups.has(r.from)) groups.set(r.from, { id: r.from, name: r.from_name, items: [] });
    groups.get(r.from).items.push(r);
  }
  return [...groups.values()].sort((a, b) => a.name.localeCompare(b.name));
}

/** The numbers over the whole list: how many relations, how many match fully, how many need a look. */
export function summarise(relations) {
  const out = { total: relations.length, healthy: 0, attention: 0 };
  for (const r of relations) {
    if (rank(r) <= 1) out.attention += 1;
    else if (healthOf(r) === "ok") out.healthy += 1;
  }
  return out;
}

/** Who confirmed a relation, as its card in the list says it, with the tag when it was their own proposal; "" when nobody has. */
export const confirmedByWho = (r) => (r.confirmed_by ? t("relations.list.confirmedByWho", { who: r.confirmed_by }) + selfTag(r) : "");
