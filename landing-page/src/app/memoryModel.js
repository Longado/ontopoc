// Memory items as plain functions of what the service sends (memory_items.py): the groups of the list, the words for a state, and what a decision sends.
import { t } from "./i18n/index.js";

export const KINDS = ["knowledge", "experience", "fact"];
export const ELEMENT_KINDS = ["dataset", "convention", "document", "type"];
const PREFIX = { convention: "convention:", document: "document:", type: "objtype:" };

/** The items by what a person does with them: candidates wait for a person, held ones wait for a decision, confirmed ones are in use. */
export const groups = (items) => ({
  candidate: items.filter((i) => i.state === "candidate"),
  conflict: items.filter((i) => i.state === "conflict"),
  confirmed: items.filter((i) => i.state === "confirmed"),
  closed: items.filter((i) => i.state === "rejected" || i.state === "superseded"),
});

/** One line for an item's state; a confirmed one names who confirmed it and the document version; one whose document moved on is not in use. */
export function stateText(item) {
  if (item.state === "confirmed") {
    const a = item.against;
    const line = a ? t("memory.state.confirmed", { who: item.confirmed_by, name: a.name, version: a.version }) : t("memory.state.confirmedBare", { who: item.confirmed_by });
    return item.stale ? `${line} · ${t("memory.state.stale", { now: a?.current ?? "-" })}` : line;
  }
  return t(`memory.state.${item.state}`);
}

/** What a person confirms an item against, as the service reads it: a dataset by name, or a convention, document or object type by its id, each with the version
 * the person read. Nothing is sent until both are filled in. */
export function againstPayload(form) {
  const name = (form.name ?? "").trim();
  const version = Number(form.version);
  if (!name || !Number.isInteger(version) || version < 1) return null;
  if (form.kind === "dataset") return { dataset: name, version };
  const id = name.includes(":") ? name : `${PREFIX[form.kind] ?? ""}${name}`;
  return { element: id, version };
}

/** The form a confirmation starts from: the first dataset the service offers, else empty. */
export const againstForm = (item) => {
  const first = (item.against_choices ?? [])[0];
  return first ? { kind: "dataset", name: first.dataset, version: String(first.version) } : { kind: "dataset", name: "", version: "" };
};

/** The body of a decision. confirm and replace name the document and its version; reject and keep need none. */
export function decisionPayload(item, decision, form) {
  const base = { id: item.id, version: item.version, decision };
  if (decision === "confirm" || decision === "replace") {
    const against = againstPayload(form);
    return against ? { ...base, against } : null;
  }
  return base;
}

/** What the page offers for an item this person reads: Confirm and Reject on a candidate, Replace and Keep on a held one, Edit when allowed. A viewer decides nothing. */
export function actionsFor(item, builder) {
  if (!builder) return item.may_edit && item.state !== "rejected" && item.state !== "superseded" ? ["edit"] : [];
  const out = item.state === "candidate" ? ["confirm", "reject"] : item.state === "conflict" ? ["replace", "keep"] : item.state === "confirmed" && item.stale ? ["confirm"] : [];
  return item.may_edit && item.state !== "rejected" && item.state !== "superseded" ? [...out, "edit"] : out;
}

/** The item a held one says otherwise than: its words, and whether the model wrote them (the page marks them so), or null when nothing is held. */
export const rivalOf = (item) => (item.conflicts_with ? { text: item.conflicts_with.text, about: item.conflicts_with.about, from_model: Boolean(item.conflicts_with.from_model) } : null);

/** The counts line: candidates, held and confirmed. */
export const countsText = (counts) => t("memory.counts", { candidate: counts.candidate ?? 0, conflict: counts.conflict ?? 0, confirmed: counts.confirmed ?? 0 });

/** Each log line of an item as a sentence: who did what, and for an edit the words before and after. */
export const logLine = (entry) => t(`memory.log.${entry.action}`, { who: entry.who });
