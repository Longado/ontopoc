// The Scheduled questions page as plain functions of what the service sends: the form, what it sends, the counts, and the words of a schedule and each push of its
// run history, so they can be tested without a browser. A schedule works a saved question or a board out again on a clock, for each subscriber under their own access.
import { t } from "./i18n/index.js";
import { channelText } from "./noticeModel.js";

export const CADENCES = ["hourly", "daily", "weekly"];
export const KINDS = ["question", "board"];
export const CHANNELS = ["in_app", "email", "both"];

/** The time zone the browser is in, which a new schedule starts with (the service checks the name). */
export const browserZone = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
};

/** A fresh form for what is being scheduled ({kind, id}): daily at 08:00, in the app. */
export const emptyForm = (target, zone = browserZone()) => ({ kind: target.kind, target: target.id, name: "", cadence: "daily", minute: "0", time: "08:00", weekday: "0", tz: zone, channel: "in_app" });

/** A schedule as the edit form starts it (its id and version ride along). */
export const scheduleForm = (s) => ({
  id: s.id, version: s.version, kind: s.kind, target: s.target_id, name: s.name, cadence: s.cadence, minute: String(s.minute ?? 0),
  time: s.hour == null ? "08:00" : `${String(s.hour).padStart(2, "0")}:${String(s.minute).padStart(2, "0")}`, weekday: String(s.weekday ?? 0), tz: s.tz, channel: s.channel,
});

/** The first thing missing before the form can be sent; "" when it can. The service checks everything again. */
export function scheduleProblem(f) {
  if (f.cadence === "hourly" && !(/^\d{1,2}$/.test(f.minute) && Number(f.minute) <= 59)) return t("asksched.problem.minute");
  if (f.cadence !== "hourly" && !/^([01]\d|2[0-3]):[0-5]\d$/.test(f.time)) return t("asksched.problem.time");
  if (!f.tz.trim()) return t("asksched.problem.zone");
  return "";
}

/** What "save" sends: an hourly clock has a minute, the others a time (and a weekday for weekly). An edit adds its id and version; a new one its target. */
export function schedulePayload(f) {
  const clock = f.cadence === "hourly" ? { minute: Number(f.minute) } : { time: f.time, ...(f.cadence === "weekly" ? { weekday: Number(f.weekday) } : {}) };
  return { ...(f.id != null ? { id: f.id, version: f.version } : { kind: f.kind, target: f.target }), ...(f.name.trim() ? { name: f.name.trim() } : {}), cadence: f.cadence, ...clock, tz: f.tz.trim(), channel: f.channel };
}

/** The three counts the page leads with, as one line: "3 schedules · 2 running · 1 paused". */
export const countsLine = (c) => t("asksched.counts", { all: c?.all ?? 0, running: c?.running ?? 0, paused: c?.paused ?? 0 });

/** What a schedule repeats, in words. */
export const kindText = (kind) => (KINDS.includes(kind) ? t(`asksched.kind.${kind}`) : kind ?? "");
export const stateText = (s) => (s.paused ? t("asksched.state.paused") : t("asksched.state.running"));

/** The next button on a row: pause a running schedule, resume a paused one; nothing for someone who may not change it. */
export const toggleAction = (s) => (!s.can_edit ? null : s.paused ? "resume" : "pause");

/** One push of a run, in words: who, by which channel, and what became of it. A skip says a reason code in words and nothing that was kept from the person. */
export function pushText(p) {
  const reason = p.reason ? t(`asksched.reason.${p.reason}`) : "";
  const outcome = p.outcome === "skipped" ? t("asksched.outcome.skipped", { reason }) : t(`asksched.outcome.${p.outcome}`);
  return t("asksched.push", { name: p.name, channel: p.channel ? channelText(p.channel) : "—", outcome });
}

/** What one run came to, in one line: how many were reached and how many skipped. */
export function runLine(run) {
  const reached = run.pushes.filter((p) => p.outcome !== "skipped" && p.outcome !== "failed").length;
  const skipped = run.pushes.filter((p) => p.outcome === "skipped").length;
  const failed = run.pushes.filter((p) => p.outcome === "failed").length;
  return t("asksched.run", { reached, skipped, failed });
}

/** The address that opens the form to schedule one saved question or board. */
export const scheduleThisHref = (kind, id) => `#/scheduled/new/${kind}/${id}`;
