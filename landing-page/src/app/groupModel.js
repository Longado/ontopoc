// Groups on object types (GET /api/workspace/type-groups, type_groups.py): how the types list, the relation map's filter and the Q&A scope picker arrange
// what they show. A group grants nothing: the listing holds only the types this person may see, and nothing here hides or shows a type. A group is known
// by its id, which is for addressing only and never shown: two groups this person sees may share a name, and then each is shown with its place among
// them (by id), so a group they may not see changes no label.
import { t } from "./i18n/index.js";

/** The name a group is shown by: its name, or, when other groups of the listing have the same name, its name and its place among them, by id. */
export function groupLabel(listing, group) {
  const same = (listing?.groups ?? []).filter((g) => g.name === group.name).map((g) => g.id).sort((a, b) => a - b);
  return same.length > 1 ? t("types.groups.same", { name: group.name, n: same.indexOf(group.id) + 1 }) : group.name;
}

/** The items (anything with an id, or what `idOf` reads) in sections: one per group of the listing that holds one of them, in the listing's order, then the
 * rest under no name. With no listing, or no group holding any of them, one section under no name: the plain list. */
export function groupSections(items, listing, idOf = (x) => x.id) {
  const groupOf = new Map();
  for (const g of listing?.groups ?? []) for (const id of g.types) groupOf.set(id, g.id);
  const sections = (listing?.groups ?? []).map((g) => ({ id: g.id, name: g.name, label: groupLabel(listing, g), items: items.filter((x) => groupOf.get(idOf(x)) === g.id) }))
    .filter((s) => s.items.length > 0);
  const rest = items.filter((x) => !groupOf.has(idOf(x)));
  return rest.length || !sections.length ? [...sections, { id: null, name: null, label: null, items: rest }] : sections;
}

/** The map's filter: the whole map, then each group (by id) with how many of its types this person may see. */
export const groupFilterOptions = (listing) => [
  { value: "", label: t("types.groups.all") },
  ...(listing?.groups ?? []).map((g) => ({ value: String(g.id), label: t("types.groups.option", { name: groupLabel(listing, g), count: g.count }) })),
];

/** The group a type is in, as this person sees it ({id, name, ...}); null when none. */
export const groupOfType = (listing, id) => (listing?.groups ?? []).find((g) => g.types.includes(id)) ?? null;

/** What a group is, said wherever groups are offered. */
export const groupsNote = () => t("types.groups.note");
