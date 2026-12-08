import React, { useState } from "react";
import { createWatch, deleteWatch, getExploreMeta, getTypes, getWatch, getWatches, runWatch, subscribeWatch, updateWatch } from "./api.js";
import { timeText } from "./format.js";
import { t, useT } from "./i18n/index.js";
import { CHANNELS, channelText } from "./noticeModel.js";
import { useAuth } from "./Auth.jsx";
import { isAdmin } from "./authModel.js";
import { capabilityOf, channelChoices, notSetUpText, ready } from "./readinessModel.js";
import { hrefFor } from "./routeModel.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { useReadiness } from "./useReadiness.js";
import { Drawer } from "./ui/Drawer.jsx";
import { EmptyState } from "./ui/EmptyState.jsx";
import { MoreMenu } from "./ui/MoreMenu.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import { StatusChip } from "./ui/StatusChip.jsx";
import {
  WATCH_FNS, WATCH_WHEN, emptyWatchForm, fnText, lastValueText, measureChoices, recipientsText, triggerText, viewChoices, watchForm, watchPayload, watchProblem,
  watchRunText, watchStateText, watchWhatText, whenText,
} from "./watchModel.js";

/** The form for a new watch or one being changed, in a drawer: what it works out over which type (and view), when it notifies, how, and whom. */
function WatchForm({ watch, people, onClose, onSaved }) {
  useT();
  const [f, setF] = useState(() => (watch ? watchForm(watch) : emptyWatchForm()));
  const readiness = useReadiness();   // no mail server: e-mail is not offered as a channel, a line says so (a saved e-mail choice stays readable)
  const admin = isAdmin(useAuth().user);
  const [types] = useLoad(getTypes, []);
  const [meta] = useLoad(() => (f.type ? getExploreMeta(f.type) : Promise.resolve(null)), [f.type]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF({ ...f, [k]: v });
  const measures = measureChoices(meta.data);
  const views = viewChoices(meta.data);
  const problem = watchProblem(f);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const body = watchPayload(f);
      await (watch ? updateWatch(body) : createWatch(body));
      onSaved();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };
  return (
    <Drawer open title={watch ? t("watches.edit") : t("watches.new")} onClose={onClose} width={560}
      footer={(
        <>
          {problem && <span className="save-reason" role="status">{problem}</span>}
          <button className="secondary" onClick={onClose}>{t("common.cancel")}</button>
          <button className="primary" onClick={save} disabled={busy || !!problem}>{t("watches.form.save")}</button>
        </>
      )}>
      <p className="muted small">{t("watches.form.readOnly")}</p>
      <label className="field">
        <span className="caption">{t("watches.form.name")}</span>
        <input type="text" value={f.name} maxLength={40} placeholder={t("watches.form.namePlaceholder")} onChange={(e) => set("name")(e.target.value)} />
      </label>
      <div className="field">
        <span className="caption">{t("watches.form.type")}</span>
        <Select label={t("watches.form.type")} value={f.type} onChange={(type) => setF({ ...f, type, view: "", measure: "" })}>
          <option value="">{t("watches.form.pickType")}</option>
          {(types.data ?? []).map((ty) => <option key={ty.id} value={ty.id}>{ty.name}</option>)}
        </Select>
      </div>
      {f.type && (
        <div className="field">
          <span className="caption">{t("watches.form.view")}</span>
          <Select label={t("watches.form.view")} value={f.view} onChange={set("view")}>
            <option value="">{t("watches.form.allObjects")}</option>
            {views.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
          </Select>
        </div>
      )}
      <div className="field">
        <span className="caption">{t("watches.form.fn")}</span>
        <div className="inline wide" style={{ flexWrap: "wrap" }}>
          <Select label={t("watches.form.fn")} value={f.fn} onChange={(fn) => setF({ ...f, fn, measure: fn === "count" ? "" : f.measure })}>
            {WATCH_FNS.map((fn) => <option key={fn} value={fn}>{fnText(fn)}</option>)}
          </Select>
          {f.fn !== "count" && (
            <Select label={t("watches.form.measure")} value={f.measure} onChange={set("measure")}>
              <option value="">{t("watches.form.pickMeasure")}</option>
              {measures.map((m) => <option key={m.key} value={m.key}>{m.name}</option>)}
            </Select>
          )}
        </div>
        {f.type && meta.data && !measures.length && <span className="muted small">{t("watches.form.noMeasure")}</span>}
      </div>
      <div className="field">
        <span className="caption">{t("watches.form.when")}</span>
        <div className="inline wide">
          <Select label={t("watches.form.when")} value={f.when} onChange={set("when")}>
            {WATCH_WHEN.map((op) => <option key={op} value={op}>{whenText(op)}</option>)}
          </Select>
          <input type="text" inputMode="decimal" aria-label={t("watches.form.value")} value={f.value} maxLength={30} onChange={(e) => set("value")(e.target.value)} />
        </div>
      </div>
      <div className="field">
        <span className="caption">{t("watches.form.channel")}</span>
        <Select label={t("watches.form.channel")} value={f.channel} onChange={set("channel")}>
          {channelChoices(CHANNELS, readiness, watch?.channel).map((c) => <option key={c} value={c}>{channelText(c)}</option>)}
        </Select>
        {f.channel !== "in_app" && <span className="muted small">{t("watches.form.emailWho")}</span>}
        {!ready(readiness, "email") && <span className="muted small">{channelText("email")}: {notSetUpText(capabilityOf(readiness, "email"), admin)}</span>}
      </div>
      <div className="field">
        <span className="caption">{t("watches.form.recipients")}</span>
        {people.length ? (
          <div className="inline wide" style={{ flexWrap: "wrap" }}>
            {people.map((p) => (
              <label key={p.id} className="check">
                <input type="checkbox" aria-label={t("watches.form.recipientAria", { name: p.name })} checked={f.recipients.includes(p.id)}
                  onChange={(e) => set("recipients")(e.target.checked ? [...f.recipients, p.id] : f.recipients.filter((x) => x !== p.id))} />
                {p.name}
              </label>
            ))}
          </div>
        ) : <span className="muted small">{t("watches.form.noPeople")}</span>}
        <span className="muted small">{t("watches.form.subscribers")}</span>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </Drawer>
  );
}

/** One watch with its runs (#/watches/<id>). The service sends a viewer no runs. */
function WatchRuns({ id, builder }) {
  useT();
  const [state] = useLoad(() => getWatch(id), [id]);
  if (state.status === "error") return <p className={state.missing ? "muted" : "error"}>{state.missing ? t("watches.notFound") : state.error}</p>;
  if (!state.data) return <p className="muted">{t("watches.loading")}</p>;
  const w = state.data;
  const runs = w.runs ?? [];
  return (
    <section className="card" aria-labelledby="watch-runs">
      <h2 id="watch-runs">{t("watches.runs.title", { name: w.name })}</h2>
      <p className="muted small">{watchWhatText(w)} · {w.when_text}</p>
      {!runs.length ? <p className="muted">{builder ? t("watches.runs.none") : t("watches.runs.viewer")}</p> : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>{t("watches.runs.at")}</th><th>{t("watches.runs.trigger")}</th><th>{t("watches.runs.result")}</th></tr></thead>
            <tbody>{runs.map((r) => <tr key={r.id}><td className="keep">{timeText(r.at)}</td><td>{triggerText(r.trigger)}</td><td>{watchRunText(r)}</td></tr>)}</tbody>
          </table>
        </div>
      )}
      <p><a href={hrefFor({ page: "watches" })}>{t("watches.back")}</a></p>
    </section>
  );
}

/** The watches (#/watches): builders make, change, check and delete theirs; everyone signed in lists them and subscribes. A watch never changes data. */
export function WatchesPage({ route }) {
  useT();
  const [state, reload] = useLoad(getWatches, []);
  const [editing, setEditing] = useState(null);   // "new" or the watch being changed
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const act = async (call) => {
    setError("");
    setNote("");
    try {
      await call();
    } catch (e) {
      setError(e.message);
    }
    reload();
  };
  const watches = state.data?.watches ?? [];
  const canCreate = Boolean(state.data?.can_create);
  const openId = route?.page === "watch" ? route.id : null;
  return (
    <main className="page">
      <PageHeader title={t("watches.title")} sub={t("watches.sub")}
        actions={canCreate && <button className="primary" onClick={() => setEditing("new")}>{t("watches.new")}</button>} />
      {(error || state.status === "error") && <p className="error" role="alert">{error || state.error}</p>}
      {note && <p className="ok" role="status">{note}</p>}
      {openId != null && <WatchRuns key={openId} id={openId} builder={canCreate} />}
      {state.status === "loading" && !state.data && <p className="muted">{t("watches.loading")}</p>}
      {state.data && !watches.length && (
        <EmptyState icon="eye" title={t("watches.empty.title")} text={canCreate ? t("watches.empty.text") : t("watches.empty.viewer")}
          action={canCreate ? { label: t("watches.new"), onClick: () => setEditing("new") } : undefined} />
      )}
      {watches.length > 0 && (
        <div className="table-wrap menus">
          <table>
            <thead><tr><th>{t("watches.col.name")}</th><th>{t("watches.col.what")}</th><th>{t("watches.col.when")}</th><th>{t("watches.col.state")}</th><th>{t("watches.col.last")}</th><th>{t("watches.col.channel")}</th>{canCreate && <th>{t("watches.col.recipients")}</th>}<th>{t("watches.col.owner")}</th><th></th></tr></thead>
            <tbody>
              {watches.map((w) => (
                <tr key={w.id} className={String(w.id) === String(openId) ? "fresh" : ""}>
                  <td><a href={hrefFor({ page: "watch", id: w.id })}>{w.name}</a>{w.subscribed && <span className="muted small block">{t("watches.subscribed")}</span>}</td>
                  <td className="wrap-cell">{watchWhatText(w)}</td>
                  <td>{w.when_text}</td>
                  <td><StatusChip state={w.state === "waiting" ? "pending" : "confirmed"} label={w.state === "waiting" ? t("watches.state.waiting") : watchStateText(w)} />{w.state === "waiting" && w.waiting_text && <span className="muted small block">{w.waiting_text}</span>}</td>
                  <td>{lastValueText(w)}{w.last?.at && <span className="muted small block">{timeText(w.last.at)}</span>}</td>
                  <td>{channelText(w.channel)}</td>
                  {canCreate && <td className="wrap-cell">{recipientsText(w) || <span className="faint">—</span>}</td>}
                  <td>{w.mine ? t("watches.me") : w.owner}</td>
                  <td className="keep row-actions">
                    <button className="plain" onClick={() => act(() => subscribeWatch(w.id, !w.subscribed))}>{w.subscribed ? t("watches.unsubscribe") : t("watches.subscribe")}</button>
                    {w.mine && (
                      <MoreMenu items={[
                        { label: t("watches.runNow"), onClick: () => act(async () => setNote(t("watches.ran", { name: w.name, result: watchRunText(await runWatch(w.id)) }))) },
                        { label: t("watches.edit"), onClick: () => setEditing(w) },
                        { label: t("watches.delete"), danger: true, confirmText: t("watches.deleteConfirm", { name: w.name }), onClick: () => act(async () => { await deleteWatch(w.id); setNote(t("watches.deleted")); }) },
                      ]} />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && (
        <WatchForm key={editing === "new" ? "new" : editing.id} watch={editing === "new" ? null : editing} people={state.data?.people ?? []}
          onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); }} />
      )}
    </main>
  );
}
