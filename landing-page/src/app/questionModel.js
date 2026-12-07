// The question queue (question_queue.py): the judgement calls to rule on. The service finds every question, its owner and its status; this only orders and says them.
import { getLocale, t } from "./i18n/index.js";

export const STATUSES = ["open", "ruled", "superseded"];
export const REACH_LABELS = ["silent_flip", "expectation_may_change", "obsolete", "renumber_only"];   // the order the service lists affected cases in

/** Groups of questions, open first, then ruled, then superseded; within each status by owner, in the order the service gave (no owner last). */
export function byOwner(questions) {
  const groups = [];
  for (const status of STATUSES) {
    const mine = questions.filter((q) => q.status === status);
    const owners = [...new Set(mine.map((q) => q.owner ?? null))].sort((a, b) => (a === null) - (b === null));
    for (const owner of owners) groups.push({ status, owner, questions: mine.filter((q) => (q.owner ?? null) === owner) });
  }
  return groups;
}

const said = (both) => (both ? both[getLocale()] ?? both.en : "");

/** The question's sentence in the page's language (the service writes both). */
export const statementOf = (q) => said(q.statement);

/** The options as {key, label}. */
export const optionsOf = (q) => q.options.map((o) => ({ key: o.key, label: said(o.says) }));

/** Why a ruled question is open again (the service says), or "". */
export const reopenedOf = (q) => said(q.reopened);

/** One line for a ruling: who, when, the option and why; one picked through choose itself says so. None while there is none. */
export function rulingLine(q) {
  const r = q.ruling;
  if (!r) return null;
  const option = optionsOf(q).find((o) => o.key === r.option)?.label ?? r.option;
  if (r.via === "choose") return t("questions.ruling.choose", { by: r.by ?? "", option });
  return t("questions.ruling.queue", { by: r.by ?? "", at: r.at ?? "", option, reason: r.reason ?? "" });
}

/** The ruling's request: an option and a reason of one line, with the basis the person read; null until both are given. */
export function rulePayload(q, option, reason) {
  const text = (reason ?? "").trim();
  if (!option || !text || text.includes("\n")) return null;
  return { id: q.id, basis: q.basis, option, reason: text };
}

export const statusWord = (status) => t(`questions.status.${status}`);
export const sourceWord = (source) => t(`questions.source.${source}`);
export const reachWord = (label) => t(`questions.reach.${label}`);

/** Each case check that ran on an older version of its document, said in the page's language: it raises no question until it is run again. */
export const rerunLines = (data) => (data.reruns ?? []).map((r) => said(r.says));

/** The head of a change reach: the versions and counts, the counts by label (silent flips first), and each changed clause no rule item reads yet. */
export function reachLines(reach) {
  const c = reach.counts;
  return [
    t("questions.reach.head", { from: reach.from.n, to: reach.to.n, affected: c.affected, of: c.of, cannot: c.cannot_tell ?? 0, unaffected: c.unaffected }),
    REACH_LABELS.map((label) => `${reachWord(label)} ${c[label]}`).join(" · "),
    ...reach.unread.map((u) => t(u.held_in.length ? "questions.reach.unreadHeld" : "questions.reach.unread", { clause: u.clause, cases: u.held_in.join(", ") })),
  ];
}

/** Each case the reach cannot tell about (a clause changed in a way that cannot be read), with what to check by hand: listed before the unaffected ones. */
export const cannotTellLines = (reach) => (reach.cannot_tell ?? []).map((c) => `${c.id} · ${said(c.says)}`);

/** Why one affected case is listed, in words: each reason the service found. */
export function reachWhy(affected) {
  return affected.why.filter((w) => w.kind !== "unknown").map((w) => t(`questions.why.${w.kind}`, { clause: w.clause, to: w.to ?? "", via: (w.via ?? []).join(" → ") }));
}
