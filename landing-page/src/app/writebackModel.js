// Write-back on an action: the form, what the service is sent, and the words of a send, as plain functions of what the service sends (tested without a browser).
import { t } from "./i18n/index.js";

export const METHODS = ["POST", "PUT", "PATCH", "DELETE", "GET"];
export const WITH_BODY = ["POST", "PUT", "PATCH"];
const LIMIT_FIELDS = ["timeout_seconds", "deadline_seconds", "tries", "backoff_seconds"];

/** A fresh form: POST, no address, no header or query value, no body, the service's default limits. */
export const emptyWriteback = () => ({ method: "POST", url: "", headers: [], query: [], body: "", send_on_undo: false, timeout_seconds: 10, deadline_seconds: 60, tries: 3, backoff_seconds: 2 });

/** The form from saved settings. A secret header comes with an empty value: left empty, the sealed one is kept; it is never sent to the page. */
export const writebackForm = (config) =>
  config
    ? {
        ...emptyWriteback(),
        ...Object.fromEntries(["method", "url", "body", "send_on_undo", ...LIMIT_FIELDS].map((k) => [k, config[k] ?? emptyWriteback()[k]])),
        headers: (config.headers ?? []).map((h) => (h.secret ? { name: h.name, secret: true, value: "", set: Boolean(h.set) } : { name: h.name, secret: false, value: h.value ?? "" })),
        query: (config.query ?? []).map((q) => ({ name: q.name, value: q.value })),
      }
    : emptyWriteback();

/** What the service is sent. A secret header with a value typed carries it; one left empty keeps the sealed value (secret: true). Empty rows are dropped. */
export const writebackPayload = (form) => ({
  method: form.method,
  url: form.url.trim(),
  headers: form.headers.filter((h) => h.name.trim()).map((h) => (h.secret ? { name: h.name.trim(), secret: h.value ? h.value : true } : { name: h.name.trim(), value: h.value })),
  query: form.query.filter((q) => q.name.trim()).map((q) => ({ name: q.name.trim(), value: q.value })),
  body: WITH_BODY.includes(form.method) ? form.body.trim() : "",
  send_on_undo: Boolean(form.send_on_undo),
  ...Object.fromEntries(LIMIT_FIELDS.map((k) => [k, Number(form[k])])),
});

/** Every reference the template may use, as written: ${row.<column>}, ${action.<field>}, ${run.id}, ${person.<field>}. */
export const referenceList = (refs) =>
  refs ? [...refs.row.map((c) => `row.${c}`), ...refs.action.map((f) => `action.${f}`), ...refs.run.map((f) => `run.${f}`), ...refs.person.map((f) => `person.${f}`)].map((r) => `\${${r}}`) : [];

/** The references in a text that are not on the list (the service checks again when it is saved). */
export const unknownReferences = (text, refs) => {
  const known = new Set(referenceList(refs));
  return [...String(text ?? "").matchAll(/\$\{[^{}]*\}/g)].map((m) => m[0]).filter((r) => !known.has(r));
};

/** The first thing to fix before the form can be saved; "" when it can. */
export function writebackProblem(form, refs) {
  if (!/^https?:\/\/\S+$/.test(form.url.trim())) return t("writeback.problem.url");
  if (form.headers.some((h) => h.name.trim() && h.secret && !h.value && !h.set)) return t("writeback.problem.secret");
  if (WITH_BODY.includes(form.method) && form.body.trim()) {
    try {
      JSON.parse(form.body);
    } catch {
      return t("writeback.problem.json");
    }
  }
  const unknown = [form.body, ...form.query.map((q) => q.value)].flatMap((text) => unknownReferences(text, refs));
  if (unknown.length) return t("writeback.problem.reference", { ref: unknown[0] });
  return "";
}

/** A send's state in words: sent, failed or skipped with its reason, waiting; marked when it was a test or a resend. */
export const sendStateText = (s) =>
  t(`writeback.state.${s.state}`) + ((s.state === "failed" || s.state === "skipped") && s.reason_text ? t("writeback.because", { why: s.reason_text }) : "")
  + (s.test ? t("writeback.test") : "") + (s.resend_of ? t("writeback.resendOf", { id: s.resend_of }) : "");

/** One attempt in a line: #2 · HTTP 503 · 41 ms · http_status. */
export const attemptText = (a) =>
  [`#${a.attempt}`, a.status == null ? t("writeback.noStatus") : `HTTP ${a.status}`, `${a.duration_ms} ms`, a.reason].join(" · ");
