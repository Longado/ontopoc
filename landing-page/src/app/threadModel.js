// Team threads (ask_threads.py): the words and shapes of the thread list and of each turn, as plain functions of what the service sends.
import { t } from "./i18n/index.js";

/** One line of the thread list: its first question, then who started it, how many turns and when it last moved. */
export function threadLine(thread, when) {
  return {
    id: thread.id,
    question: thread.question ?? "",
    meta: [thread.started_by, t("ask.threads.turns", { count: thread.turns ?? 0 }), when(thread.last_at)].filter(Boolean).join(" · "),
    mayDelete: !!thread.may_delete,
  };
}

/** How a turn is shown to this reader, in a few words: as it was kept (their own: nothing to say), as another person saw it (an admin), worked out again for
 * them, or not visible to them. */
export function turnTag(turn) {
  if (turn.shown === "hidden") return t("ask.threads.hidden");
  if (turn.shown === "again") return t("ask.threads.again");
  if (turn.kept_for) return t("ask.threads.keptFor", { name: turn.kept_for });
  return "";
}

/** Everything that moved since a turn was answered, each with its cause: a definition gone back ("Stale: Order changed (definition changed)"), one confirmed
 * again at a new version, one gone, and a dataset with newer data or gone. */
export function staleCauses(turn) {
  const defs = (turn.changed ?? []).map((c) => {
    if (!c.state) return t("ask.threads.staleGone", { name: c.name });
    if (c.state === "confirmed") return t("ask.threads.changedSince", { name: c.name });
    const why = c.stale_word || c.cause_word;
    return why ? t("ask.threads.staleCause", { name: c.name, why }) : t("ask.threads.stale", { name: c.name });
  });
  const data = (turn.stale ?? []).map((d) => (d.now == null ? t("ask.threads.dataGone", { dataset: d.dataset, read: d.read }) : t("ask.threads.dataNewer", { dataset: d.dataset, read: d.read, now: d.now })));
  return [...defs, ...data];
}

/** A turn as the chat shows it: the question as the asker's message, the answer as a card. A hidden turn is a card that says only why it is withheld. */
export function chatTurn(turn) {
  const record = turn.shown === "hidden"
    ? { withheld: { types: [] }, reason: turn.reason, question: turn.question, asked_at: turn.asked_at, status: turn.status ?? null }
    : { ...turn, id: turn.question_id };
  return { id: `thread-${turn.question_id}`, kind: "ask", text: turn.question, status: "done", record, meta: [turn.asked_by, turnTag(turn)].filter(Boolean).join(" · "), causes: staleCauses(turn) };
}

/** The body of an ask in a team thread: a new one, or the next turn of `thread`. Asked in steps (the service asks threads so). */
export function threadPayload(question, thread, profile, review = false) {
  return { question, thread: thread ?? "new", ...(profile ? { profile } : {}), ...(review ? { review: "steps" } : {}) };
}
