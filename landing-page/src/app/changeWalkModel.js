// The change walk of a document's new version (change_walk.py), as plain functions of what the service sends: GET /api/workspace/change-walk for the
// latest change, POST for a file tried as the next version (worked out on a copy, nothing written). The service decides every label and every count; this
// only says them and puts each item under the clause it cites. Nothing is counted here.
import { t } from "./i18n/index.js";

export const WALK_COUNTS = ["changes", "clause_changed", "touched", "siblings", "referrers", "conflicts_added", "conflicts_removed", "other_text", "copies", "copy_check_not_run"];

/** The counts at the top of the walk, each the service's own number: [{key, n, text}]. */
export function walkCounts(walk) {
  const counts = walk?.counts ?? {};
  const keys = [...WALK_COUNTS.filter((k) => k in counts), ...Object.keys(counts).filter((k) => !WALK_COUNTS.includes(k))];
  return keys.map((key) => ({ key, n: counts[key], text: WALK_COUNTS.includes(key) ? t(`documents.walk.count.${key}`, { count: counts[key] }) : `${key}: ${counts[key]}` }));
}

/** {versions, preview, unanchored}: which versions are compared, whether this is a preview, and whether the earlier text was not kept. */
export function walkHead(walk) {
  return {
    versions: walk?.from ? t("documents.walk.versions", { from: walk.from.n, to: walk.to?.n }) : t("documents.walk.oneVersion"),
    preview: walk?.preview ? t("documents.walk.preview") : "",
    unanchored: walk?.anchored === false ? t("documents.walk.unanchored") : "",
  };
}

const kindWord = (kind) => (kind ? t(`documents.walk.kind.${kind}`) : "");
const confirmersOf = (walk, id) => (walk.packets ?? []).filter((p) => (p.touched ?? []).some((x) => x.id === id)).map((p) => p.person);

function siblingLines(walk, id) {
  return (walk.siblings ?? []).filter((s) => s.item === id).map((s) => ({ key: `${s.item}:${s.path}`, says: s.says, text: t("documents.walk.sibling", { says: s.says, group: t(`documents.walk.group.${s.group}`) }) }));
}

function itemLine(walk, x) {
  return {
    id: x.id, clause: x.clause ?? "", state: x.state, changed: x.label === "clause_changed", labelWord: t(`documents.walk.label.${x.label}`),
    changeWord: kindWord(x.change), alsoAt: (x.also_at ?? []).length ? t("documents.walk.alsoAt", { at: x.also_at.join(", ") }) : "",
    siblings: siblingLines(walk, x.id), confirmers: confirmersOf(walk, x.id),
  };
}

function clauseLine(c, n) {
  return {
    key: `${n}`, kind: c.kind, kindWord: kindWord(c.kind), from: c.old?.label ?? null, to: c.new?.label ?? null,
    oldText: c.old?.text ?? "", newText: c.new?.text ?? "", where: (c.old ?? c.new)?.where ?? "",
    alsoAt: (c.also_at ?? []).length ? t("documents.walk.alsoAt", { at: c.also_at.join(", ") }) : "", items: [],
  };
}

/** {clauses, other, unplaced, rest}: each changed numbered clause with the items citing it (their label, change, siblings and confirmers), the changes outside
 * numbered clauses, the items the service labels clause changed that fit no changed clause here (the earlier text was not kept, their sentence was not found
 * in it, or their clause has a number the item does not carry), and the items the service labels clause unchanged (the document changed around them). Which
 * group an item is in follows the service's label, never where the page could place it. Every item the service sent back is in exactly one place. */
export function walkClauses(walk) {
  const clauses = (walk?.changes ?? []).map(clauseLine);
  const other = (walk?.other_text ?? []).map(clauseLine);
  const unplaced = [];
  const rest = [];
  for (const x of walk?.touched ?? []) {
    const line = itemLine(walk, x);
    const home = clauses.find((c) => c.from !== null && c.from === x.clause);
    (home ? home.items : line.changed ? unplaced : rest).push(line);
  }
  return { clauses, other, unplaced, rest };
}

const clauseOfId = (walk, id) => ([...(walk.touched ?? []), ...(walk.referrers ?? [])].find((x) => x.id === id)?.clause) || id;

/** The items that refer or link to a changed one (and to those), with how and how far. */
export function referrerLines(walk) {
  return (walk?.referrers ?? []).map((r) => ({
    id: r.id, state: r.state,
    text: t("documents.walk.referrer", { clause: r.clause || r.id, via: t(`documents.walk.via.${r.via}`), of: clauseOfId(walk, r.of), depth: r.depth }),
  }));
}

function conflictLine(c) {
  return { key: c.items.join("|"), text: t("documents.walk.conflict", { a: c.clauses[0] ?? c.items[0], b: c.clauses[1] ?? c.items[1], term: c.term, x: c.values[0], y: c.values[1] }) + (c.projected ? t("documents.walk.projected") : "") };
}

/** {added, removed}: the conflict pairs among state rules the new version adds and removes. */
export function conflictLines(walk) {
  return { added: (walk?.conflicts?.added ?? []).map(conflictLine), removed: (walk?.conflicts?.removed ?? []).map(conflictLine) };
}

/** One line per confirmer: the part of the walk on the items they may confirm or confirmed last (a viewer is sent none). */
export function confirmerLines(walk) {
  return (walk?.packets ?? []).map((p) => {
    const conflicts = (p.conflicts?.added ?? []).length + (p.conflicts?.removed ?? []).length;
    const parts = [t("documents.walk.packet.touched", { count: p.touched.length }), t("documents.walk.packet.siblings", { count: p.siblings.length }),
      t("documents.walk.packet.referrers", { count: p.referrers.length }), t("documents.walk.packet.conflicts", { count: conflicts })];
    return { person: p.person, text: parts.join(t("ask.sep")) };
  });
}
