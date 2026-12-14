// The text of an action's notice (a template: a subject and a body that insert the object's properties, the recipient and the operator, and an optional link
// button), its preview, test send, and the e-mails of its runs with every try (NoticeTemplate.jsx). The service checks everything again.
import { t } from "./i18n/index.js";
import { hrefFor } from "./routeModel.js";

export const MAX_SUBJECT = 200;
export const MAX_BODY = 4000;
export const MAX_LABEL = 40;
const PLACEHOLDER = /\{\{([^{}]*)\}\}/g;

/** The template as the form starts it: the saved one, or an empty one. `on` says whether the notice has text of its own. */
export const templateForm = (template) =>
  template && !template.hidden
    ? { on: true, subject: template.subject ?? "", body: template.body ?? "", link: !!template.link, label: template.link?.label ?? "" }
    : { on: false, subject: "", body: "", link: false, label: "" };

/** What "save" sends: the template, or null to take the text away (the notice goes back to its plain sentence). */
export const templatePayload = (form) =>
  form.on ? { subject: form.subject.trim(), body: form.body, link: form.link ? { label: form.label.trim() } : null } : null;

/** The names a placeholder may take: the object's properties (as this person may read them) and the two fixed ones, each with the token to insert. */
export function placeholderChoices(placeholders) {
  const fixed = (placeholders?.fixed ?? []).map((name) => ({ token: `{{${name}}}`, name, label: t(`notices.tpl.fixed.${name}`) }));
  return [...(placeholders?.properties ?? []).map((p) => ({ token: `{{${p.column}}}`, name: p.column, label: p.name })), ...fixed];
}

/** The text with a placeholder added at its end (after a space when it does not end in one or a line break). */
export const withPlaceholder = (text, token) => (text && !/\s$/.test(text) ? `${text} ${token}` : `${text}${token}`);

/** The placeholders a text names that the object has no property of (and that are not recipient or operator). */
export function unknownPlaceholders(text, placeholders) {
  const known = new Set([...(placeholders?.properties ?? []).flatMap((p) => [p.column, p.name]), ...(placeholders?.fixed ?? [])]);
  return [...String(text).matchAll(PLACEHOLDER)].map((m) => m[1].trim()).filter((name) => !known.has(name));
}

/** The first thing missing before the text can be saved; "" when it can. */
export function templateProblem(form, placeholders) {
  if (!form.on) return "";
  if (!form.subject.trim()) return t("notices.tpl.problem.subject");
  if (form.subject.length > MAX_SUBJECT || form.body.length > MAX_BODY) return t("notices.tpl.problem.long", { subject: MAX_SUBJECT, body: MAX_BODY });
  const unknown = [...unknownPlaceholders(form.subject, placeholders), ...unknownPlaceholders(form.body, placeholders)];
  if (unknown.length) return t("notices.tpl.problem.unknown", { names: [...new Set(unknown)].map((n) => `{{${n}}}`).join(t("types.semi")) });
  for (const text of [form.subject, form.body]) {   // each on its own: an open one in the subject is not closed by the body
    const rest = text.replace(PLACEHOLDER, "");
    if (rest.includes("{{") || rest.includes("}}")) return t("notices.tpl.problem.open");
  }
  if (form.link && (!form.label.trim() || form.label.length > MAX_LABEL)) return t("notices.tpl.problem.label", { max: MAX_LABEL });
  return "";
}

/** Where a link button goes: the object, found by its key on its type's objects tab. */
export const linkHref = (link) => (link ? hrefFor({ page: "type", id: link.type, tab: "objects", q: link.q }) : "");

const REASONS = ["connect_failed", "tls_failed", "auth_failed", "rejected_recipient", "rejected_message", "send_failed", "timeout", "password_unreadable", "no_mail_server", "interrupted", "error"];
/** A reason code in words (the code itself when it is not one we know). */
export const reasonText = (code) => (!code ? "" : REASONS.includes(code) ? t(`notices.tpl.reason.${code}`) : code);

/** One try in a line: "Try 2 · failed · rejected the recipient (451)". */
export const tryText = (a) =>
  [t("notices.tpl.try", { n: a.attempt }), t(`notices.tpl.tryOutcome.${a.outcome === "sent" ? "sent" : "failed"}`), [reasonText(a.reason), a.status ? `(${a.status})` : ""].filter(Boolean).join(" ")].filter(Boolean).join(" · ");

/** One e-mail of a run in a line: to whom, how it stands, and how many tries it took. */
export function deliveryText(d) {
  const state = t(`notices.tpl.state.${["sent", "failed", "queued", "sending"].includes(d.outcome) ? d.outcome : "queued"}`);
  const tries = d.tries?.length ? t("notices.tpl.tries", { count: d.tries.length }) : "";
  return [d.user, state, tries, d.resend_of ? t("notices.tpl.resent") : ""].filter(Boolean).join(" · ");
}

/** The e-mails of a run that can be sent again. */
export const resendable = (run) => (run?.deliveries ?? []).filter((d) => d.can_resend);
