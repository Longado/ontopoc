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
  };
}

/** The tabs of a document's page. */
export const DOCUMENT_TABS = ["passages", "rules"];
