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

/** The definitions a turn stood on that went back since, each with what caused it: "Stale: Order changed (definition changed)". */
export function staleCauses(turn) {
  return (turn.changed ?? []).filter((c) => c.state && c.state !== "confirmed").map((c) => {
    const why = c.stale_word || c.cause_word;
    return why ? t("ask.threads.staleCause", { name: c.name, why }) : t("ask.threads.stale", { name: c.name });
  });
}

/** A turn as the chat shows it: the question as the asker's message, the answer as a card. A hidden turn is a card that says only why it is withheld. */
export function chatTurn(turn) {
  const record = turn.shown === "hidden"
    ? { withheld: { types: [] }, reason: turn.reason, question: turn.question, asked_at: turn.asked_at, status: turn.status ?? null }
    : { ...turn, id: turn.question_id };
  return { id: `thread-${turn.question_id}`, kind: "ask", text: turn.question, status: "done", record, meta: [turn.asked_by, turnTag(turn)].filter(Boolean).join(" · "), causes: staleCauses(turn) };
}

/** The body of an ask in a team thread: a new one, or the next turn of `thread`. Asked in steps (the service asks threads so). */
export function threadPayload(question, thread, profile) {
  return { question, thread: thread ?? "new", ...(profile ? { profile } : {}) };
}
