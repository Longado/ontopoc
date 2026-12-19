import React, { useState } from "react";
import { chooseModel, getModelState, setModelLimits } from "./api.js";
import { t, useT } from "./i18n/index.js";
import { callsHref, choiceBody, limitsBody, limitsNote, modelView } from "./modelModel.js";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import { StatusChip } from "./ui/StatusChip.jsx";

/** The model the product calls, an admin's page: where each call goes, whether the service is set up (never its key), the limits, and the recent calls with
 * their estimated cost. The service gives metadata only; nothing here quotes a question, a prompt or a reply. */
export function ModelPage() {
  useT();
  const [state, reload] = useLoad(getModelState, []);
  const view = state.data ? modelView(state.data) : null;
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState({ text: "", bad: false });
  const choose = async (place, model) => {
    setBusy(place);
    setNote({ text: "", bad: false });
    try {
      await chooseModel(choiceBody(place, model));
      setNote({ text: t("model.choose.saved"), bad: false });
      reload();
    } catch (e) {
      setNote({ text: e.message, bad: true });
    }
    setBusy("");
  };
  const [form, setForm] = useState(null);
  const [limitsSaying, setLimitsSaying] = useState({ text: "", bad: false });
  const [range, setRange] = useState({ from: "", to: "", format: "csv" });
  const [rangeError, setRangeError] = useState("");
  const shown = form ?? view?.month?.form;
  const put = (change) => setForm({ ...shown, ...change });
  const saveLimits = async () => {
    setBusy("limits");
    try {
      await setModelLimits(limitsBody(shown));
      setForm(null);
      setLimitsSaying(limitsNote(null));
      reload();
    } catch (e) {
      setLimitsSaying(limitsNote(e));
    }
    setBusy("");
  };
  const download = () => {
    try {
      window.location.assign(callsHref(range));
      setRangeError("");
    } catch (e) {
      setRangeError(e.message);
    }
  };
  return (
    <main className="page">
      <PageHeader crumbs={[{ label: t("nav.group.settings") }, { label: t("model.title") }]} title={t("model.title")} sub={t("model.sub")} help={t("model.help")}
        status={view && <StatusChip state={view.configured ? "confirmed" : "failed"} label={view.facts[0][1]} />}
        actions={<button className="secondary" onClick={reload}>{t("common.retry")}</button>} />
      {state.status === "error" && <p className="error">{state.error} <button className="plain" onClick={reload}>{t("common.retry")}</button></p>}
      {state.status === "loading" && !view && <p className="muted">{t("model.loading")}</p>}
      {view && (
        <>
          {view.month.state !== "none" && (
            <section className="card" style={{ marginBottom: 16 }}>
              <h2>{t("model.month")}</h2>
              {view.month.state === "invalid" && <p className="error" role="alert">{view.month.invalidText}</p>}
              <p className="facts">
                <span>{t("model.month.used")} <code style={{ color: "var(--ink)" }}>{view.month.used}</code></span>
                <span>{t("model.month.limit")} <code style={{ color: "var(--ink)" }}>{view.month.limit}</code></span>
                <span>{t("model.month.share")} <code style={{ color: "var(--ink)" }}>{view.month.share}{view.month.shareTokens ? ` (${t("model.month.shareTokens", { tokens: view.month.shareTokens })})` : ""}</code></span>
                <span>{t("model.month.status")} <code style={{ color: "var(--ink)" }}>{view.month.onText}</code></span>
              </p>
              <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
                {view.month.percent != null && <progress max="100" value={view.month.percent} aria-label={`${view.month.percent}%`} style={{ width: 240 }} />}
                <span className="hint">{t("model.month.unit", { month: view.month.monthLabel })}</span>
              </div>
              <h3 style={{ marginTop: 20 }}>{t("model.limits.title")}</h3>
              <div className="row" style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
                <label>{t("model.limits.cap")} <input type="text" inputMode="numeric" value={shown.cap} disabled={shown.noLimit || !!busy} onChange={(e) => put({ cap: e.target.value })} /></label>
                <label className="check"><input type="checkbox" checked={shown.noLimit} disabled={!!busy} onChange={(e) => put({ noLimit: e.target.checked })} />{t("model.limits.noLimit")}</label>
                <label>{t("model.limits.share")} <input type="text" inputMode="numeric" value={shown.share} disabled={!!busy} onChange={(e) => put({ share: e.target.value })} /></label>
                <label className="check"><input type="checkbox" checked={!shown.off} disabled={!!busy} onChange={(e) => put({ off: !e.target.checked })} />{t("model.limits.on")}</label>
                <button className="primary" onClick={saveLimits} disabled={!!busy}>{t("model.limits.save")}</button>
              </div>
              {limitsSaying.text && <p className={limitsSaying.bad ? "error" : "hint"} role={limitsSaying.bad ? "alert" : "status"}>{limitsSaying.text}</p>}
              <h3 style={{ marginTop: 20 }}>{t("model.export.title")}</h3>
              <div className="row" style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
                <label>{t("model.export.from")} <input type="date" value={range.from} onChange={(e) => setRange({ ...range, from: e.target.value })} /></label>
                <label>{t("model.export.to")} <input type="date" value={range.to} onChange={(e) => setRange({ ...range, to: e.target.value })} /></label>
                <label>{t("model.export.format")} <select value={range.format} onChange={(e) => setRange({ ...range, format: e.target.value })}><option value="csv">CSV</option><option value="json">JSON</option></select></label>
                <button className="secondary" onClick={download}>{t("model.export.download")}</button>
              </div>
              {rangeError && <p className="error" role="alert">{rangeError}</p>}
            </section>
          )}
          <section className="card" style={{ marginBottom: 16 }}>
            <h2>{t("model.service")}</h2>
            {!view.configured && <p className="hint">{t("model.notConfigured")}</p>}
            <p className="facts">{view.facts.map(([label, value]) => <span key={label}>{label} <code style={{ color: "var(--ink)" }}>{value}</code></span>)}</p>
          </section>
          {view.models.length > 0 && (
            <section style={{ marginBottom: 16 }}>
              <h2>{t("model.models")}</h2>
              <p className="hint">{t("model.models.note")}</p>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>{t("model.col.model")}</th><th>{t("model.models.group")}</th><th>{t("model.models.tags")}</th><th /></tr></thead>
                  <tbody>{view.models.map((m) => <tr key={m.name}><td><strong>{m.name}</strong></td><td>{m.group}</td><td>{m.tagsText}</td><td>{m.isDefault && <StatusChip state="confirmed" label={t("model.models.default")} />}</td></tr>)}</tbody>
                </table>
              </div>
            </section>
          )}
          <section style={{ marginBottom: 16 }}>
            <h2>{t("model.places")}</h2>
            {note.text && <p className={note.bad ? "error" : "hint"} role={note.bad ? "alert" : "status"}>{note.text}</p>}
            <div className="table-wrap">
              <table>
                <thead><tr><th>{t("model.places.job")}</th><th>{t("model.places.model")}</th><th className="num">{t("model.places.calls")}</th><th>{t("model.places.last")}</th></tr></thead>
                <tbody>{view.places.map((p) => <tr key={p.agent}><td><strong>{p.name}</strong></td><td>{p.options.length ? <select aria-label={`${t("model.choose.aria")} ${p.name}`} value={p.selected} disabled={!!busy} onChange={(e) => choose(p.agent, e.target.value)}>{p.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select> : p.model}</td><td className="num">{p.calls}</td><td>{p.lastText}</td></tr>)}</tbody>
              </table>
            </div>
          </section>
          <section style={{ marginBottom: 16 }}>
            <h2>{t("model.limits")}</h2>
            <div className="table-wrap">
              <table><tbody>{view.limits.map((l) => <tr key={l.key}><td>{l.label}</td><td className="num"><strong>{l.value}</strong></td></tr>)}</tbody></table>
            </div>
          </section>
          <section>
            <h2>{t("model.recent")}</h2>
            {!view.recent.length && <EmptyState icon="cube" title={t("model.recent.none")} />}
            {view.recent.length > 0 && (
              <>
                <p className="hint">{t("model.totals", { calls: view.totals.calls, failed: view.totals.failed, costed: view.totals.costed, cost: view.totals.cost })} {t("model.recent.note")}</p>
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>{t("model.col.when")}</th><th>{t("model.col.job")}</th><th>{t("model.col.prompt")}</th><th>{t("model.col.model")}</th><th className="num">{t("model.col.ms")}</th><th>{t("model.col.outcome")}</th><th className="num">{t("model.col.tokens")}</th><th className="num">{t("model.col.cost")}</th></tr></thead>
                    <tbody>
                      {view.recent.map((c, i) => (
                        <tr key={`${c.key}|${i}`}>
                          <td>{c.when}</td><td>{c.name}</td><td><code className="small">{c.promptVersion}</code></td><td>{c.model}</td><td className="num">{c.ms}</td>
                          <td><StatusChip state={c.ok ? "confirmed" : "failed"} label={c.outcomeText} /></td><td className="num">{c.tokens}</td><td className="num">{c.costText}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>
        </>
      )}
    </main>
  );
}
