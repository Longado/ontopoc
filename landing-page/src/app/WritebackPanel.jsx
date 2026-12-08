import React, { useState } from "react";
import { getWriteback, previewWriteback, resendWriteback, saveWriteback, testWriteback } from "./api.js";
import { timeText } from "./format.js";
import { t } from "./i18n/index.js";
import { useAuth } from "./Auth.jsx";
import { isAdmin } from "./authModel.js";
import { capabilityOf, notSetUpText, ready } from "./readinessModel.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { useReadiness } from "./useReadiness.js";
import { METHODS, WITH_BODY, attemptText, referenceList, sendStateText, writebackForm, writebackPayload, writebackProblem } from "./writebackModel.js";

/** The settings as a form: method, address, headers (plain or a sealed secret), query values, the JSON body template and the limits. */
function WritebackForm({ action, detail, onSaved, onCancel }) {
  const [form, setForm] = useState(() => writebackForm(detail.config));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const problem = writebackProblem(form, detail.references);
  const set = (field) => (value) => setForm({ ...form, [field]: value });
  const row = (field, i, patch) => setForm({ ...form, [field]: form[field].map((x, j) => (j === i ? { ...x, ...patch } : x)) });
  const drop = (field, i) => setForm({ ...form, [field]: form[field].filter((_, j) => j !== i) });
  const save = async (writeback) => {
    setBusy(true);
    setError("");
    try {
      await saveWriteback(action.id, action.version, writeback);
      onSaved();
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  return (
    <div className="trace">
      <div className="inline wide">
        <Select label={t("writeback.method")} value={form.method} onChange={set("method")}>
          {METHODS.map((m) => <option key={m} value={m}>{m}</option>)}
        </Select>
        <input type="text" aria-label={t("writeback.url")} placeholder="https://" value={form.url} maxLength={2000} onChange={(e) => set("url")(e.target.value)} />
      </div>
      <p className="muted small">{t("writeback.urlHint", { env: detail.allow_env })}</p>
      <span className="caption">{t("writeback.headers")}</span>
      {form.headers.map((h, i) => (
        <div className="inline wide" key={`h${i}`}>
          <input type="text" aria-label={t("writeback.header.name")} placeholder={t("writeback.header.name")} value={h.name} maxLength={63} onChange={(e) => row("headers", i, { name: e.target.value })} />
          <label className="check"><input type="checkbox" checked={h.secret} onChange={(e) => row("headers", i, { secret: e.target.checked, value: "" })} /> {t("writeback.header.secret")}</label>
          <input type={h.secret ? "password" : "text"} autoComplete="off" aria-label={t("writeback.header.value")}
            placeholder={h.secret ? (h.set ? t("writeback.header.secretSet") : t("writeback.header.secretNew")) : t("writeback.header.value")}
            value={h.value} onChange={(e) => row("headers", i, { value: e.target.value })} />
          <button className="plain" onClick={() => drop("headers", i)}>{t("writeback.remove.row")}</button>
        </div>
      ))}
      {form.headers.length < 10 && <button className="plain" onClick={() => setForm({ ...form, headers: [...form.headers, { name: "", secret: false, value: "" }] })}>{t("writeback.header.add")}</button>}
      <span className="caption block">{t("writeback.query")}</span>
      {form.query.map((q, i) => (
        <div className="inline wide" key={`q${i}`}>
          <input type="text" aria-label={t("writeback.query.name")} placeholder={t("writeback.query.name")} value={q.name} maxLength={60} onChange={(e) => row("query", i, { name: e.target.value })} />
          <input type="text" aria-label={t("writeback.query.value")} placeholder={t("writeback.query.value")} value={q.value} maxLength={500} onChange={(e) => row("query", i, { value: e.target.value })} />
          <button className="plain" onClick={() => drop("query", i)}>{t("writeback.remove.row")}</button>
        </div>
      ))}
      {form.query.length < 20 && <button className="plain" onClick={() => setForm({ ...form, query: [...form.query, { name: "", value: "" }] })}>{t("writeback.query.add")}</button>}
      <label className="field">
        <span className="caption">{t("writeback.body")}</span>
        {WITH_BODY.includes(form.method)
          ? <textarea rows={6} spellCheck={false} value={form.body} maxLength={8000} onChange={(e) => set("body")(e.target.value)} />
          : <span className="muted small">{t("writeback.noBody", { method: form.method })}</span>}
      </label>
      <p className="muted small">{t("writeback.bodyHint")}</p>
      <label className="check"><input type="checkbox" checked={Boolean(form.send_on_undo)} onChange={(e) => set("send_on_undo")(e.target.checked)} /> {t("writeback.sendOnUndo")}</label>
      <details className="trace">
        <summary>{t("writeback.references")}</summary>
        <code>{referenceList(detail.references).join("  ")}</code>
      </details>
      <span className="caption block">{t("writeback.limits")}</span>
      <div className="inline wide" style={{ flexWrap: "wrap" }}>
        {Object.entries(detail.limits).map(([field, l]) => (
          <label key={field} className="check">
            {t(`writeback.limit.${field}`)}{" "}
            <input type="number" min={l.min} max={l.max} style={{ width: 72 }} value={form[field]} onChange={(e) => set(field)(e.target.value)} />
          </label>
        ))}
      </div>
      {problem && <p className="muted small">{problem}</p>}
      {error && <p className="error">{error}</p>}
      <div className="inline wide">
        <button className="primary" disabled={busy || Boolean(problem)} onClick={() => save(writebackPayload(form))}>{busy ? t("writeback.saving") : t("writeback.save")}</button>
        <button className="secondary" onClick={onCancel}>{t("writeback.cancel")}</button>
        {detail.config && <button className="plain" disabled={busy} onClick={() => save(null)}>{t("writeback.remove")}</button>}
      </div>
    </div>
  );
}

/** A test send: the person names a row by its key, sees what would go, and sends exactly that. */
function TestSend({ action, keyColumns, onSent }) {
  const [key, setKey] = useState({});
  const [shown, setShown] = useState(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const show = async () => {
    setError("");
    setNote("");
    try {
      setShown(await previewWriteback(action.id, key));
    } catch (e) {
      setShown(null);
      setError(e.message);
    }
  };
  const send = async () => {
    setError("");
    try {
      await testWriteback(action.id, key, shown.digest);
      setShown(null);
      setNote(t("writeback.test.sent"));
      onSent();
    } catch (e) {
      setError(e.message);
    }
  };
  return (
    <details className="trace">
      <summary>{t("writeback.test.title")}</summary>
      <p className="muted small">{t("writeback.test.lead")}</p>
      <div className="inline wide">
        {keyColumns.map((c) => (
          <input key={c} type="text" aria-label={t("writeback.test.key", { key: c })} placeholder={t("writeback.test.key", { key: c })} value={key[c] ?? ""}
            onChange={(e) => { setKey({ ...key, [c]: e.target.value }); setShown(null); }} />
        ))}
        <button className="secondary" disabled={keyColumns.some((c) => !String(key[c] ?? "").trim())} onClick={show}>{t("writeback.test.show")}</button>
      </div>
      {shown && (
        <>
          <code>{shown.method} {shown.url}</code>
          {shown.headers.map((h) => <code key={h.name}>{h.name}: {h.secret ? t("writeback.test.headersSecret") : h.value}</code>)}
          {shown.body && <pre className="code-box">{shown.body}</pre>}
          <button className="primary" onClick={send}>{t("writeback.test.send")}</button>
        </>
      )}
      {note && <p className="muted small">{note}</p>}
      {error && <p className="error">{error}</p>}
    </details>
  );
}

/** The sends, newest first: when, what (method and address, and the body sent), the result with its reason, each attempt, and Resend. */
function History({ sends, onResent }) {
  const [error, setError] = useState("");
  const resend = async (id) => {
    setError("");
    try {
      await resendWriteback(id);
      onResent();
    } catch (e) {
      setError(e.message);
    }
  };
  if (!sends.length) return <p className="muted small">{t("writeback.history.none")}</p>;
  return (
    <div className="table-wrap">
      <table className="wraps">
        <thead><tr><th>{t("writeback.col.when")}</th><th>{t("writeback.col.what")}</th><th>{t("writeback.col.state")}</th><th>{t("writeback.col.attempts")}</th><th /></tr></thead>
        <tbody>
          {sends.map((s) => (
            <tr key={s.id}>
              <td className="keep">#{s.id}<span className="muted small block">{timeText(s.created_at)}</span><span className="muted small block">{s.created_by}</span></td>
              <td className="wrap-cell">
                {s.record != null && <span className="muted small block">{t("writeback.record", { id: s.record })}</span>}
                {s.values_hidden ? <span className="muted small block">{t("writeback.valuesHidden")}</span> : <code title={t("writeback.idempotency", { key: s.idempotency_key })}>{s.method} {s.url}</code>}
                {s.body && <details className="trace"><summary>{t("writeback.bodySent")}</summary><pre className="code-box">{s.body}</pre></details>}
              </td>
              <td className="keep">{sendStateText(s)}</td>
              <td className="wrap-cell">
                {s.attempts.map((a) => (
                  <details key={a.attempt} className="trace">
                    <summary>{attemptText(a)}</summary>
                    {a.reason_text && <span className="muted small block">{a.reason_text}</span>}
                    {a.excerpt && <><span className="caption block">{t("writeback.excerpt")}</span><pre className="code-box">{a.excerpt}</pre></>}
                  </details>
                ))}
              </td>
              <td className="keep">{s.can_resend && <button className="plain" title={t("writeback.resendTitle")} onClick={() => resend(s.id)}>{t("writeback.resend")}</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {error && <p className="error">{error}</p>}
    </div>
  );
}

/** The Write-back section of an action's drawer: what is set, the form (builders), a test send and the send history with Resend. */
export function WritebackPanel({ action, type, mayBuild, onChanged }) {
  const [loaded, reload] = useLoad(() => getWriteback(action.id), [action.id, action.version]);
  const [editing, setEditing] = useState(false);
  const readiness = useReadiness();
  const admin = isAdmin(useAuth().user);
  const detail = loaded.data;
  if (!detail) return loaded.status === "error" ? <p className="error">{loaded.error}</p> : null;
  const tries = detail.config?.tries ?? detail.limits.tries.default;
  return (
    <>
      <h3 className="drawer-section">{t("writeback.title")}</h3>
      <p className="muted small">{t("writeback.lead", { env: detail.allow_env, tries })}</p>
      {detail.config ? <code>{t("writeback.set", { method: detail.config.method, url: detail.config.url })}</code> : <p className="muted small">{t("writeback.none")}</p>}
      {mayBuild && !editing && !ready(readiness, "writeback_hosts") && <p className="muted small">{notSetUpText(capabilityOf(readiness, "writeback_hosts"), admin)}</p>}
      {mayBuild && !editing && (detail.config || ready(readiness, "writeback_hosts")) && <button className="plain" onClick={() => setEditing(true)}>{detail.config ? t("writeback.change") : t("writeback.edit")}</button>}
      {mayBuild && editing && <WritebackForm action={action} detail={detail} onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); reload(); onChanged(); }} />}
      {mayBuild && detail.config && type?.key && <TestSend action={action} keyColumns={type.key} onSent={() => setTimeout(reload, 1500)} />}
      <div className="inline wide">
        <span className="caption">{t("writeback.history")}</span>
        <button className="plain" onClick={reload}>{t("writeback.history.refresh")}</button>
      </div>
      <History sends={detail.sends} onResent={() => setTimeout(reload, 1500)} />
      {mayBuild && <p className="muted small">{t("writeback.tokenNote")}</p>}
    </>
  );
}
