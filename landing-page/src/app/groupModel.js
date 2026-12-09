// Groups on object types (GET /api/workspace/type-groups, type_groups.py): how the types list, the relation map's filter and the Q&A scope picker arrange
// what they show. A group grants nothing: the listing holds only the types this person may see, and nothing here hides or shows a type.
import { t } from "./i18n/index.js";

/** The items (anything with an id, or what `idOf` reads) in sections: one per group of the listing that holds one of them, in the listing's order, then the
 * rest under no name. With no listing, or no group holding any of them, one section under no name: the plain list. */
export function groupSections(items, listing, idOf = (x) => x.id) {
  const groupOf = new Map();
  for (const g of listing?.groups ?? []) for (const id of g.types) groupOf.set(id, g.name);
  const sections = (listing?.groups ?? []).map((g) => ({ name: g.name, items: items.filter((x) => groupOf.get(idOf(x)) === g.name) })).filter((s) => s.items.length > 0);
  const rest = items.filter((x) => !groupOf.has(idOf(x)));
  return rest.length || !sections.length ? [...sections, { name: null, items: rest }] : sections;
}

/** The map's filter: the whole map, then each group with how many of its types this person may see. */
export const groupFilterOptions = (listing) => [
  { value: "", label: t("types.groups.all") },
  ...(listing?.groups ?? []).map((g) => ({ value: g.name, label: t("types.groups.option", { name: g.name, count: g.count }) })),
];

/** The group a type is in, as this person sees it; null when none. */
export const groupOfType = (listing, id) => (listing?.groups ?? []).find((g) => g.types.includes(id))?.name ?? null;

/** What a group is, said wherever groups are offered. */
export const groupsNote = () => t("types.groups.note");
