// The words of a document's rule items, as plain functions of what the service sends (rule_items.py). The service writes what an item says and its
// questions in the asker's language; this only lays them out.
import { t } from "./i18n/index.js";

/** One rule item in a document's list: its clause, what it says, its forms, its state, its open questions and, when it needs another look, why. */
export function ruleItemLine(item) {
  const open = item.state === "confirmed" ? [] : (item.questions ?? []).map((q) => q.says);
  return {
    id: item.id, state: item.state, says: item.says ?? "", quote: item.quote ?? "",
    clause: item.clause ? t("documents.rules.clause", { clause: item.clause }) : t("documents.rules.noClause"),
    forms: (item.forms ?? []).length ? t("documents.rules.forms", { forms: item.forms.join(", ") }) : t("documents.rules.noForms"),
    questions: open, reason: item.state === "needs_look" && item.reason ? item.reason : "",
    held: (item.problems ?? []).join(t("ask.sep")),
    drafted: item.drafted ? t("documents.rules.drafted", { model: item.drafted.model ?? "", version: item.drafted.prompt_version ?? "", by: item.drafted.by ?? "" }) : "",
  };
}

/** Clause numbers as a person types them: separated by commas or spaces, each once. */
export function parseClauses(text) {
  return [...new Set(String(text ?? "").split(/[\s,\uFF0C\u3001]+/).map((c) => c.trim()).filter(Boolean))];
}

/** A state map typed as "type.column" ({type, column}); null when left empty. */
export function parseStates(text) {
  const given = String(text ?? "").trim();
  if (!given) return null;
  const at = given.indexOf(".");
  return at > 0 ? { type: given.slice(0, at), column: given.slice(at + 1) } : { type: given, column: "" };
}

/** What one draft action came to, as the service counted it: a head line and one note per clause outcome. The model's own words (a quote dropped, a
 * refusal that quotes it) are marked fromModel, so the page shows them as the model's. */
export function draftSummary(result) {
  const r = result ?? {};
  const head = t("documents.draft.head", { drafted: (r.drafted ?? []).length, calls: r.calls ?? 0, max: r.max_calls ?? 3, model: r.model ?? "", version: r.prompt_version ?? "" });
  const notes = [
    ...(r.covered ?? []).map((c) => ({ kind: "covered", text: t("documents.draft.covered", { clause: c.clause, by: c.by }), fromModel: false })),
    ...(r.dropped ?? []).map((d) => ({ kind: "dropped", text: t("documents.draft.dropped", { clause: d.clause, reason: d.reason, said: d.said ?? "" }), fromModel: true })),
    ...(r.refused ?? []).map((x) => ({ kind: "refused", text: t("documents.draft.refused", { clause: x.clause, reason: x.reason }) + ((x.near ?? []).length ? t("documents.draft.near", { near: x.near.join(t("ask.sep")) }) : ""), fromModel: true })),
    ...(r.questions ?? []).map((q) => ({ kind: "question", text: t("documents.draft.question", { clause: q.clause }), fromModel: false })),
    ...(r.failed ?? []).map((f) => ({ kind: "failed", text: t("documents.draft.failed", { clauses: (f.clauses ?? []).join(t("ask.sep")), reason: f.reason }), fromModel: false })),
    ...((r.empty ?? []).length ? [{ kind: "empty", text: t("documents.draft.empty", { clauses: r.empty.join(t("ask.sep")) }), fromModel: false }] : []),
    ...((r.not_returned ?? []).length ? [{ kind: "not_returned", text: t("documents.draft.notReturned", { clauses: r.not_returned.join(t("ask.sep")) }), fromModel: false }] : []),
  ];
  return { head, notes };
}

/** The tabs of a document's page. */
export const DOCUMENT_TABS = ["passages", "rules"];
