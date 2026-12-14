import React, { useEffect, useState } from "react";
import { createAskSchedule, deleteAskSchedule, getAskSchedule, getAskSchedules, pauseAskSchedule, resumeAskSchedule, subscribeAskSchedule, updateAskSchedule } from "./api.js";
import { timeText } from "./format.js";
import { t, useT } from "./i18n/index.js";
import { useAuth } from "./Auth.jsx";
import { isAdmin } from "./authModel.js";
import { capabilityOf, channelChoices, notSetUpText, ready } from "./readinessModel.js";
import { channelText } from "./noticeModel.js";
import { hrefFor, scheduleDrawerFor } from "./routeModel.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { useReadiness } from "./useReadiness.js";
import { CADENCES, CHANNELS, countsLine, emptyForm, kindText, pushText, runLine, scheduleForm, schedulePayload, scheduleProblem, stateText, toggleAction } from "./scheduleModel.js";
import { Drawer } from "./ui/Drawer.jsx";
import { EmptyState } from "./ui/EmptyState.jsx";
import { MoreMenu } from "./ui/MoreMenu.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import { StatusChip } from "./ui/StatusChip.jsx";

/** The form to schedule a saved question or a board, or to change a schedule: how often, when, in which time zone, and how it is sent. */
function ScheduleForm({ schedule, target, onClose, onSaved }) {
  useT();
  const [f, setF] = useState(() => (schedule ? scheduleForm(schedule) : emptyForm(target)));
  const readiness = useReadiness();
  const admin = isAdmin(useAuth().user);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF({ ...f, [k]: v });
  const problem = scheduleProblem(f);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const body = schedulePayload(f);
      await (schedule ? updateAskSchedule(body) : createAskSchedule(body));
      onSaved();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };
  return (
    <Drawer open title={schedule ? t("asksched.edit") : t("asksched.new", { name: kindText(f.kind) })} onClose={onClose} width={520}
      footer={(
        <>
          {problem && <span className="save-reason" role="status">{problem}</span>}
          <button className="secondary" onClick={onClose}>{t("common.cancel")}</button>
          <button className="primary" onClick={save} disabled={busy || !!problem}>{t("asksched.form.save")}</button>
        </>
      )}>
      <label className="field">
        <span className="caption">{t("asksched.form.name")}</span>
        <input type="text" value={f.name} maxLength={60} placeholder={t("asksched.form.namePlaceholder")} onChange={(e) => set("name")(e.target.value)} />
      </label>
      <div className="field">
        <span className="caption">{t("asksched.form.cadence")}</span>
        <Select label={t("asksched.form.cadence")} value={f.cadence} onChange={set("cadence")}>
          {CADENCES.map((c) => <option key={c} value={c}>{t(`asksched.form.cadence.${c}`)}</option>)}
        </Select>
      </div>
      {f.cadence === "hourly" ? (
        <label className="field">
          <span className="caption">{t("asksched.form.minute")}</span>
          <input type="text" inputMode="numeric" value={f.minute} maxLength={2} onChange={(e) => set("minute")(e.target.value)} />
        </label>
      ) : (
        <div className="inline wide">
          {f.cadence === "weekly" && (
            <div className="field">
              <span className="caption">{t("asksched.form.weekday")}</span>
              <Select label={t("asksched.form.weekday")} value={f.weekday} onChange={set("weekday")}>
                {[0, 1, 2, 3, 4, 5, 6].map((d) => <option key={d} value={String(d)}>{t(`asksched.weekday.${d}`)}</option>)}
              </Select>
            </div>
          )}
          <label className="field">
            <span className="caption">{t("asksched.form.time")}</span>
            <input type="text" value={f.time} maxLength={5} placeholder="08:30" onChange={(e) => set("time")(e.target.value)} />
          </label>
        </div>
      )}
      <label className="field">
        <span className="caption">{t("asksched.form.zone")}</span>
        <input type="text" value={f.tz} maxLength={64} onChange={(e) => set("tz")(e.target.value)} />
      </label>
      <div className="field">
        <span className="caption">{t("asksched.form.channel")}</span>
        <Select label={t("asksched.form.channel")} value={f.channel} onChange={set("channel")}>
          {channelChoices(CHANNELS, readiness, schedule?.channel).map((c) => <option key={c} value={c}>{channelText(c)}</option>)}
        </Select>
        {!ready(readiness, "email") && <span className="muted small">{channelText("email")}: {notSetUpText(capabilityOf(readiness, "email"), admin)}</span>}
      </div>
      <p className="muted small">{t("asksched.form.subscribers")}</p>
      {error && <p className="error" role="alert">{error}</p>}
    </Drawer>
  );
}

/** One schedule's history (#/scheduled/<id>): each run, and each push of it: who, when, the channel and the outcome. Someone who may edit it reads every push; anyone else their own. */
function History({ id }) {
  useT();
  const [state] = useLoad(() => getAskSchedule(id), [id]);
  if (state.status === "error") return <p className={state.missing ? "muted" : "error"}>{state.missing ? t("asksched.notFound") : state.error}</p>;
  if (!state.data) return <p className="muted">{t("asksched.loading")}</p>;
  const s = state.data;
  const runs = s.runs ?? [];
  return (
    <section className="card" aria-labelledby="asksched-history">
      <h2 id="asksched-history">{t("asksched.history.title", { name: s.name })}</h2>
      <p className="muted small">{kindText(s.kind)} · {s.when}{s.can_edit && s.subscribers.length > 0 && ` · ${t("asksched.history.people")}: ${s.subscribers.map((p) => p.name).join(", ")}`}</p>
      {!runs.length ? <p className="muted">{s.can_edit ? t("asksched.history.none") : t("asksched.history.viewer")}</p> : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>{t("asksched.history.at")}</th><th>{t("asksched.history.result")}</th><th>{t("asksched.history.pushes")}</th></tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="keep">{timeText(r.at)}</td>
                  <td>{runLine(r)}</td>
                  <td className="wrap-cell">{r.pushes.map((p, i) => <span key={i} className="block">{pushText(p)} <span className="muted small">{timeText(p.at)}</span></span>)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p><a href={hrefFor({ page: "scheduled" })}>{t("asksched.back")}</a></p>
    </section>
  );
}

/** The scheduled questions and boards (#/scheduled): the counts first, then the person's own schedules, each with pause or resume, subscribe, and its history. */
export function AskSchedulesPage({ route }) {
  useT();
  const [state, reload] = useLoad(getAskSchedules, []);
  const [editing, setEditing] = useState(scheduleDrawerFor(route));   // "new" (for route.make) or the schedule being changed
  const makeKey = route?.make ? `${route.make.kind}:${route.make.id}` : "";
  useEffect(() => { setEditing(scheduleDrawerFor(route)); }, [makeKey, route?.id]);   // the drawer follows the route, not only the first one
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
  const schedules = [...(state.data?.schedules ?? [])].sort((a, b) => Number(b.subscribed) - Number(a.subscribed) || Number(b.mine) - Number(a.mine));   // theirs first
  const openId = route?.id ?? null;
  return (
    <main className="page">
      <PageHeader title={t("asksched.title")} sub={t("asksched.sub")} />
      {state.data && <p className="counts" role="status">{countsLine(state.data.counts)}</p>}
      {(error || state.status === "error") && <p className="error" role="alert">{error || state.error}</p>}
      {note && <p className="ok" role="status">{note}</p>}
      {openId != null && <History key={openId} id={openId} />}
      {state.status === "loading" && !state.data && <p className="muted">{t("asksched.loading")}</p>}
      {state.data && !schedules.length && <EmptyState icon="clock" title={t("asksched.empty.title")} text={t("asksched.empty.text")} />}
      {schedules.length > 0 && (
        <div className="table-wrap menus">
          <table>
            <thead><tr><th>{t("asksched.col.name")}</th><th>{t("asksched.col.what")}</th><th>{t("asksched.col.when")}</th><th>{t("asksched.col.state")}</th><th>{t("asksched.col.next")}</th><th>{t("asksched.col.last")}</th><th>{t("asksched.col.channel")}</th><th>{t("asksched.col.owner")}</th><th></th></tr></thead>
            <tbody>
              {schedules.map((s) => {
                const toggle = toggleAction(s);
                return (
                  <tr key={s.id} className={String(s.id) === String(openId) ? "fresh" : ""}>
                    <td><a href={hrefFor({ page: "scheduled", id: s.id })}>{s.name}</a>{s.subscribed && <span className="muted small block">{t("asksched.subscribed")}</span>}</td>
                    <td>{kindText(s.kind)}</td>
                    <td>{s.when}</td>
                    <td><StatusChip state={s.paused ? "pending" : "confirmed"} label={stateText(s)} /></td>
                    <td>{s.next_at ? timeText(s.next_at) : t("asksched.none")}</td>
                    <td>{s.last ? timeText(s.last.at) : t("asksched.none")}</td>
                    <td>{channelText(s.channel)}</td>
                    <td>{s.mine ? t("asksched.mine") : s.owner}</td>
                    <td className="keep row-actions">
                      <button className="plain" onClick={() => act(() => subscribeAskSchedule(s.id, !s.subscribed))}>{s.subscribed ? t("asksched.unsubscribe") : t("asksched.subscribe")}</button>
                      {toggle && <button className="plain" onClick={() => act(async () => { await (toggle === "pause" ? pauseAskSchedule(s.id) : resumeAskSchedule(s.id)); setNote(toggle === "pause" ? t("asksched.pausedNote") : t("asksched.resumeNote")); })}>{t(`asksched.${toggle}`)}</button>}
                      {s.can_edit && (
                        <MoreMenu items={[
                          { label: t("asksched.edit"), onClick: () => setEditing(s) },
                          { label: t("asksched.delete"), danger: true, confirmText: t("asksched.deleteConfirm", { name: s.name }), onClick: () => act(async () => { await deleteAskSchedule(s.id); setNote(t("asksched.deleted")); }) },
                        ]} />
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {editing && (
        <ScheduleForm key={editing === "new" ? "new" : editing.id} schedule={editing === "new" ? null : editing} target={route?.make}
          onClose={() => { setEditing(null); if (route?.make) window.location.hash = "#/scheduled"; }}
          onSaved={() => { setEditing(null); if (route?.make) window.location.hash = "#/scheduled"; reload(); }} />
      )}
    </main>
  );
}
