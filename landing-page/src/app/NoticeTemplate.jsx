import React, { useState } from "react";
import { previewNotice, resendNotice, setActionNotify, testNotice } from "./api.js";
import { timeText } from "./format.js";
import { t } from "./i18n/index.js";
import { Select } from "./Select.jsx";
import { MAX_BODY, MAX_LABEL, MAX_SUBJECT, deliveryText, linkHref, placeholderChoices, templateForm, templatePayload, templateProblem, tryText, withPlaceholder } from "./noticeTemplateModel.js";

/** A choice of what to insert into a text: the object's properties, the person told, the person who approved. */
function Insert({ choices, where, onPick }) {
  return (
    <Select label={t("notices.tpl.insertAria", { where })} value="" onChange={(token) => token && onPick(token)}>
      <option value="">{t("notices.tpl.insert")}</option>
      {choices.map((c) => <option key={c.token} value={c.token}>{c.label}</option>)}
    </Select>
  );
}

/** What the notice reads for one object, as this person reads it (a property kept from them blank). Nothing is sent. */
function Preview({ name, type, template, saved }) {
  const [key, setKey] = useState({});
  const [shown, setShown] = useState(null);
  const [error, setError] = useState("");
  const run = async () => {
    setError("");
    setShown(null);
    try {
      setShown(await previewNotice(name, key, template));
    } catch (e) {
      setError(e.message);
    }
  };
  const ready = (type.key ?? []).every((c) => (key[c] ?? "") !== "");
  return (
    <div className="trace">
      <span className="caption">{t("notices.tpl.preview")}</span>
      <div className="inline wide" style={{ flexWrap: "wrap" }}>
        {(type.key ?? []).map((c) => (
          <input key={c} type="text" aria-label={t("notices.tpl.previewKey")} placeholder={c} value={key[c] ?? ""} onChange={(e) => { setKey({ ...key, [c]: e.target.value }); setShown(null); }} />
        ))}
        <button className="secondary" disabled={!ready || (!template && !saved)} onClick={run}>{t("notices.tpl.previewRun")}</button>
      </div>
      {error && <p className="error">{error}</p>}
      {shown && (
        <div className="reason">
          <strong>{shown.subject}</strong>
          <p style={{ whiteSpace: "pre-wrap" }}>{shown.body}</p>
          {shown.link && <p className="small"><a href={linkHref(shown.link)}>{shown.link.label}</a></p>}
          {shown.blanked > 0 && <p className="muted small">{t("notices.tpl.blanked", { count: shown.blanked })}</p>}
        </div>
      )}
    </div>
  );
}

/** The notice's own text: a subject and a body with {{placeholders}}, an optional button to the object, a preview for a chosen object and a test send to oneself.
 * Saved on its own: the recipients, channel and conditions as they stand are sent with it. */
export function NoticeTemplate({ name, type, notify, emailReady, onSaved }) {
  const [form, setForm] = useState(() => templateForm(notify.template));
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const choices = placeholderChoices(notify.placeholders);
  const problem = templateProblem(form, notify.placeholders);
  const set = (patch) => { setForm({ ...form, ...patch }); setSaved(""); };
  const hidden = notify.template?.hidden;
  const save = async () => {
    setError("");
    setSaved("");
    try {
      await setActionNotify(name, notify.recipients, notify.channel ?? "in_app", notify.conditions ?? [], templatePayload(form));
      setSaved(t("notices.tpl.saved"));
      onSaved();
    } catch (e) {
      setError(e.message);
    }
  };
  const draft = form.on && !problem ? templatePayload(form) : undefined;
  const [test, setTest] = useState({ key: {}, state: "" });
  const sendTest = async () => {
    setError("");
    setTest({ ...test, state: "" });
    try {
      await testNotice(name, test.key);
      setTest({ ...test, state: t("notices.tpl.testSent") });
      onSaved();
    } catch (e) {
      setError(e.message);
    }
  };
  return (
    <div className="field">
      <span className="caption">{t("notices.tpl.title")}</span>
      {hidden && <p className="muted small">{t("notices.tpl.hidden")}</p>}
      {!hidden && (
        <>
          <Select label={t("notices.tpl.mode")} value={form.on ? "own" : "plain"} onChange={(mode) => set({ on: mode === "own" })}>
            <option value="plain">{t("notices.tpl.plain")}</option>
            <option value="own">{t("notices.tpl.own")}</option>
          </Select>
          {form.on && (
            <>
              <div className="inline wide">
                <input type="text" aria-label={t("notices.tpl.subject")} placeholder={t("notices.tpl.subject")} maxLength={MAX_SUBJECT} value={form.subject} onChange={(e) => set({ subject: e.target.value })} />
                <Insert choices={choices} where={t("notices.tpl.insertSubject")} onPick={(token) => set({ subject: withPlaceholder(form.subject, token) })} />
              </div>
              <textarea aria-label={t("notices.tpl.body")} placeholder={t("notices.tpl.body")} rows={5} maxLength={MAX_BODY} value={form.body} onChange={(e) => set({ body: e.target.value })} />
              <Insert choices={choices} where={t("notices.tpl.insertBody")} onPick={(token) => set({ body: withPlaceholder(form.body, token) })} />
              <label className="check"><input type="checkbox" checked={form.link} onChange={(e) => set({ link: e.target.checked })} /> {t("notices.tpl.link")}</label>
              {form.link && <input type="text" aria-label={t("notices.tpl.label")} placeholder={t("notices.tpl.label")} maxLength={MAX_LABEL} value={form.label} onChange={(e) => set({ label: e.target.value })} />}
              {(notify.conditions ?? []).length > 0 && <p className="muted small">{t("notices.tpl.when")}</p>}
            </>
          )}
          <div className="inline">
            <button className="secondary" disabled={!!problem} onClick={save}>{t("notices.tpl.save")}</button>
            {problem && <span className="muted small">{problem}</span>}
            {saved && <span className="ok small" role="status">{saved}</span>}
          </div>
        </>
      )}
      {(form.on || notify.template) && <Preview name={name} type={type} template={draft} saved={!!notify.template} />}
      {notify.template && !hidden && (
        <div className="inline wide" style={{ flexWrap: "wrap" }}>
          {(type.key ?? []).map((c) => (
            <input key={c} type="text" aria-label={t("notices.tpl.previewKey")} placeholder={c} value={test.key[c] ?? ""} onChange={(e) => setTest({ key: { ...test.key, [c]: e.target.value }, state: "" })} />
          ))}
          <button className="secondary" disabled={!emailReady || !(type.key ?? []).every((c) => (test.key[c] ?? "") !== "")} onClick={sendTest}>{t("notices.tpl.test")}</button>
          {!emailReady && <span className="muted small">{t("notices.tpl.testNeedsMail")}</span>}
          {test.state && <span className="ok small" role="status">{test.state}</span>}
        </div>
      )}
      {error && <p className="error">{error}</p>}
    </div>
  );
}

/** The e-mails of the action's last runs with every try, and Send again where this person may. */
export function NoticeDeliveries({ runs, onChanged }) {
  const [error, setError] = useState("");
  const [done, setDone] = useState(0);
  const withMail = runs.filter((r) => (r.deliveries ?? []).length > 0);
  if (!withMail.length) return null;
  const again = async (id) => {
    setError("");
    try {
      await resendNotice(id);
      setDone(id);
      onChanged();
    } catch (e) {
      setError(e.message);
    }
  };
  return (
    <details className="trace">
      <summary>{t("notices.tpl.emails")}</summary>
      {withMail.map((r) => (
        <div key={r.id}>
          <p className="small">{timeText(r.at)} · {r.test ? t("notices.tpl.testRun") : r.record != null ? `#${r.record}` : ""}</p>
          <ul className="checks">
            {r.deliveries.map((d) => (
              <li key={d.id} className="small">
                {deliveryText(d)}
                {d.tries.length > 0 && <ul>{d.tries.map((a) => <li key={a.attempt} className="muted small">{tryText(a)} · {timeText(a.at)}</li>)}</ul>}
                {d.can_resend && <button className="plain" onClick={() => again(d.id)}>{t("notices.tpl.resend")}</button>}
                {done === d.id && <span className="ok small" role="status"> {t("notices.tpl.resendDone")}</span>}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {error && <p className="error">{error}</p>}
    </details>
  );
}
