// What a notice on the Messages page leads to (NoticesPage), and the words every notice run shares: the channel it goes by and what one run did (action notices, watches).
import { t } from "./i18n/index.js";
import { itemHref } from "./relationModel.js";
import { hrefFor } from "./routeModel.js";
import { linkHref } from "./noticeTemplateModel.js";

/** The link a notice carries: to the watch it came from; to the definition that went back to needs another look, worded "confirm" when this person may confirm it
 * now (the service says) and "open" otherwise; the button of a notice from an action with its own text (to the object); null for a notice from an action without, which quotes its row and links nowhere. */
export function noticeLink(notice) {
  const w = notice?.watch;
  if (w) return { href: hrefFor({ page: "watch", id: w.id }), label: t("notices.openWatch", { name: w.name }) };
  if (notice?.ask?.question_id) return { href: hrefFor({ page: "qa", id: notice.ask.question_id }), label: t("notices.openAnswer") };   // a question run in the background has ended: its answer
  if (notice?.link) return { href: linkHref(notice.link), label: notice.link.label };   // the button of a notice with its own text: the object it is about
  const d = notice?.definition;
  if (!d) return null;
  return { href: itemHref(d), label: d.can_confirm ? t("notices.confirm") : t("notices.open") };
}

/** The ways a notice can go, in the order a form offers them. */
export const CHANNELS = ["in_app", "email", "both"];
/** A channel in words ("" for none). */
export const channelText = (channel) => (CHANNELS.includes(channel) ? t(`notices.channel.${channel}`) : channel ?? "");

const COUNT_KEYS = ["in_app_sent", "email_sent", "email_queued", "email_failed", "skipped_no_access", "skipped_no_address", "skipped_approver"];
/** What one run did to whom, in one line ("2 notified in the app, 1 skipped: no access"); only the counts above zero, "" when there are none. */
export const countsText = (counts) =>
  COUNT_KEYS.filter((k) => Number(counts?.[k]) > 0).map((k) => t(`notices.count.${k}`, { count: Number(counts[k]) })).join(t("notices.countSep"));
