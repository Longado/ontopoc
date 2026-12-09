// Who may author what (rights.py): capability names, the line that replaces an Edit button, the Who can edit panel, a custom role's checkboxes.
import { t } from "./i18n/index.js";

export const CAPS = ["confirm", "edit_types", "edit_pipelines", "edit_actions", "decide_actions", "edit_boards", "edit_profiles", "edit_functions", "manage_sources",
  "manage_watches", "edit_rules", "ask", "subscribe", "admin"];
export const BASES = ["viewer", "builder"];   // a custom role narrows one of these; there is no custom admin role

export const capLabel = (cap) => t(`rights.cap.${cap}`);

const joined = (names) => (names ?? []).filter(Boolean).join(t("rights.sep"));

/** What stands in place of the Edit button when a custom role or an edit list keeps this person out: the service's sentence, then whom to ask. */
export function blockedLine(blocked) {
  if (!blocked?.text) return "";
  const ask = joined(blocked.ask);
  return ask ? `${blocked.text} ${t("rights.blocked.ask", { names: ask })}` : blocked.text;
}

/** The Who can edit panel in two lines: the owner, and who else (the kind's default when there is no list). */
export function editorsSummary(view) {
  if (!view) return { owner: "", line: "" };
  const owner = view.owner?.name ? t("rights.panel.owner", { name: view.owner.name }) : "";
  if (!view.listed) return { owner, line: t("rights.panel.default", { who: view.default }) };
  const names = joined([...(view.people ?? []), ...(view.roles ?? [])].map(entryLabel));
  return { owner, line: names ? t("rights.panel.listed", { names }) : t("rights.panel.onlyOwner") };
}

/** Every capability with whether a role on this base may tick it: only what the base itself holds (`capsByBase` is GET /api/users/roles' caps). */
export function roleCapsChoices(capsByBase, base) {
  const allowed = new Set(capsByBase?.[base] ?? []);
  return CAPS.map((cap) => ({ cap, label: capLabel(cap), allowed: allowed.has(cap) }));
}

/** The capabilities to send: the ticked ones the base allows, in the service's order. */
export function pickedCaps(capsByBase, base, ticked) {
  const allowed = new Set(capsByBase?.[base] ?? []);
  return CAPS.filter((c) => allowed.has(c) && ticked.includes(c));
}

/** A role's capabilities as one line. */
export const capsLine = (caps) => joined((caps ?? []).map(capLabel));

/** POST /api/workspace/editors body: people and roles, or both null for the default, and the version of the list as it was read (a profile's own version
 * for a profile): the service answers 409 when someone changed it since. */
export function editorsPayload(kind, id, { people, roles, useDefault }, version) {
  return { kind, id, ...(useDefault ? { people: null, roles: null } : { people, roles }), version };
}

/** A list entry as shown: a disabled person marked, a deleted person or role in the service's words. */
export const entryLabel = (entry) => (entry?.disabled ? t("rights.panel.disabled", { name: entry.name }) : entry?.name ?? "");

/** The entries of a list that are not among the choices (a disabled or deleted person, a deleted role): shown in the dialog so they can be taken off. */
export const staleEntries = (listed, choices) => (listed ?? []).filter((e) => !(choices ?? []).some((c) => c.id === e.id));
