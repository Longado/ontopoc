import React, { useState } from "react";
import { createReportTemplate, deleteReportTemplate, getReportTemplate, getReportTemplates, runReportTemplate, updateReportTemplate } from "./api.js";
import { useAuth } from "./Auth.jsx";
import { canBuild } from "./authModel.js";
import { timeText } from "./format.js";
import { t, useT } from "./i18n/index.js";
import { emptyForm, emptySection, KINDS, MAX_SECTIONS, readLine, SCOPES, statusText, templateForm, templatePayload, templateProblem } from "./reportModel.js";
import { hrefFor } from "./routeModel.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { Drawer } from "./ui/Drawer.jsx";
import { EmptyState } from "./ui/EmptyState.jsx";
import { MoreMenu } from "./ui/MoreMenu.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";

/** The form to make or change a template: a name, who may open it, and its sections (a heading and a question or a query each). */
function TemplateForm({ template, onClose, onSaved }) {
  useT();
  const [f, setF] = useState(() => (template ? templateForm(template) : emptyForm()));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const problem = templateProblem(f);
  const setSection = (i, patch) => setF({ ...f, sections: f.sections.map((s, j) => (j === i ? { ...s, ...patch } : s)) });
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const body = templatePayload(f);
      await (template ? updateReportTemplate(body) : createReportTemplate(body));
      onSaved();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };
  return (
    <Drawer open title={template ? t("reports.edit") : t("reports.new")} onClose={onClose} width={620}
      footer={(
        <>
          {problem && <span className="save-reason" role="status">{problem}</span>}
          <button className="secondary" onClick={onClose}>{t("common.cancel")}</button>
          <button className="primary" onClick={save} disabled={busy || !!problem}>{t("reports.save")}</button>
        </>
      )}>
      <label className="field">
        <span className="caption">{t("reports.form.name")}</span>
        <input type="text" value={f.name} maxLength={60} onChange={(e) => setF({ ...f, name: e.target.value })} />
      </label>
      <div className="field">
        <span className="caption">{t("reports.form.scope")}</span>
        <Select label={t("reports.form.scope")} value={f.scope} onChange={(v) => setF({ ...f, scope: v })}>
          {(f.scope === "named" ? [...SCOPES, "named"] : SCOPES).map((s) => <option key={s} value={s}>{t(`reports.scope.${s}`)}</option>)}
        </Select>
      </div>
      {f.sections.map((s, i) => (
        <fieldset key={i} className="card">
          <label className="field">
            <span className="caption">{t("reports.form.heading")}</span>
            <input type="text" value={s.heading} maxLength={60} onChange={(e) => setSection(i, { heading: e.target.value })} />
          </label>
          <div className="field">
            <span className="caption">{t("reports.form.kind")}</span>
            <Select label={t("reports.form.kind")} value={s.kind} onChange={(v) => setSection(i, { kind: v })}>
              {KINDS.map((k) => <option key={k} value={k}>{t(`reports.form.kind.${k}`)}</option>)}
            </Select>
          </div>
          <label className="field">
            <span className="caption">{t(`reports.form.text.${s.kind}`)}</span>
            <textarea rows={s.kind === "query" ? 4 : 2} value={s.text} onChange={(e) => setSection(i, { text: e.target.value })} />
          </label>
          {s.kind === "query" ? <p className="muted small">{t("reports.form.queryNote")}</p> : (
            <>
              <label className="field">
                <span className="caption">{t("reports.form.groupBy")}</span>
                <input type="text" value={s.groupBy} maxLength={60} onChange={(e) => setSection(i, { groupBy: e.target.value })} />
              </label>
              <div className="field">
                <span className="caption">{t("reports.form.period")}</span>
                <div className="inline">
                  <input type="text" value={s.periodField} maxLength={60} onChange={(e) => setSection(i, { periodField: e.target.value })} />
                  <input type="text" value={s.periodFrom} placeholder="2026-01-01" maxLength={10} onChange={(e) => setSection(i, { periodFrom: e.target.value })} />
                  <input type="text" value={s.periodTo} placeholder="2026-03-31" maxLength={10} onChange={(e) => setSection(i, { periodTo: e.target.value })} />
                </div>
              </div>
              {s.filters.map((x, k) => (
                <div className="field" key={k}>
                  <span className="caption">{t("reports.form.filter")}</span>
                  <div className="inline">
                    <input type="text" value={x.field} maxLength={60} onChange={(e) => setSection(i, { filters: s.filters.map((y, j) => (j === k ? { ...y, field: e.target.value } : y)) })} />
                    <input type="text" value={x.value} maxLength={100} onChange={(e) => setSection(i, { filters: s.filters.map((y, j) => (j === k ? { ...y, value: e.target.value } : y)) })} />
                  </div>
                </div>
              ))}
              {s.filters.length < 4 && <button className="plain" onClick={() => setSection(i, { filters: [...s.filters, { field: "", value: "" }] })}>{t("reports.form.addFilter")}</button>}
            </>
          )}
          {f.sections.length > 1 && <button className="plain" onClick={() => setF({ ...f, sections: f.sections.filter((_, j) => j !== i) })}>{t("reports.form.removeSection")}</button>}
        </fieldset>
      ))}
      {f.sections.length < MAX_SECTIONS && <button className="secondary" onClick={() => setF({ ...f, sections: [...f.sections, emptySection()] })}>{t("reports.form.addSection")}</button>}
      {error && <p className="error" role="alert">{error}</p>}
    </Drawer>
  );
}

/** One template filled in (#/reports/<id>): each section, its answer on this person's own data, and what it read. */
function Report({ id }) {
  useT();
  const [state] = useLoad(() => runReportTemplate(id), [id]);
  if (state.status === "error") return <p className={state.missing ? "muted" : "error"}>{state.missing ? t("reports.notFound") : state.error}</p>;
  if (!state.data) return <p className="muted">{t("reports.report.running")}</p>;
  const r = state.data;
  return (
    <section className="card" aria-labelledby="report-title">
      <h2 id="report-title">{t("reports.report.title", { name: r.template.name })}</h2>
      <p className="muted small">{t("reports.report.readAt", { at: timeText(r.read_at) })}</p>
      {r.sections.map((s) => (
        <article key={s.id} className="report-section">
          <h3>{s.heading}</h3>
          <p className="muted small">{statusText(s.status)}</p>
          {s.facts.map((fact, i) => <p key={i}>{fact.line}</p>)}
          {s.prose && <p className="muted"><span className="small block">{t("reports.report.prose")}</span>{s.prose.text}</p>}
          <p className="muted small">{readLine(s.sources) || t("reports.report.noSources")}</p>
          {s.sources.query_text && <pre className="small">{s.sources.query_text}</pre>}
        </article>
      ))}
      <p><a href={hrefFor({ page: "reports" })}>{t("reports.back")}</a></p>
    </section>
  );
}

/** The report templates (#/reports): the list, make or change one (builders), and run one into a report. */
export function ReportsPage({ route }) {
  useT();
  const builder = canBuild(useAuth().user);
  const [state, reload] = useLoad(getReportTemplates, []);
  const [editing, setEditing] = useState(null);   // "new", or the whole template being changed
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const act = async (call) => {
    setError("");
    try {
      await call();
    } catch (e) {
      setError(e.message);
    }
    reload();
  };
  const change = (tpl) => act(async () => setEditing(await getReportTemplate(tpl.id)));
  const templates = state.data?.templates ?? [];
  return (
    <main className="page">
      <PageHeader title={t("reports.title")} sub={t("reports.sub")} actions={builder ? <button className="primary" onClick={() => setEditing("new")}>{t("reports.new")}</button> : null} />
      {(error || state.status === "error") && <p className="error" role="alert">{error || state.error}</p>}
      {note && <p className="ok" role="status">{note}</p>}
      {route?.id != null && <Report key={route.id} id={route.id} />}
      {state.status === "loading" && !state.data && <p className="muted">{t("reports.loading")}</p>}
      {state.data && !templates.length && <EmptyState icon="tasks" title={t("reports.empty.title")} text={t("reports.empty.text")} />}
      {templates.length > 0 && (
        <div className="table-wrap menus">
          <table>
            <thead><tr><th>{t("reports.col.name")}</th><th>{t("reports.col.sections")}</th><th>{t("reports.col.scope")}</th><th>{t("reports.col.owner")}</th><th></th></tr></thead>
            <tbody>
              {templates.map((x) => (
                <tr key={x.id}>
                  <td><a href={hrefFor({ page: "reports", id: x.id })}>{x.name}</a></td>
                  <td>{x.sections}</td>
                  <td>{t(`reports.scope.${x.scope}`)}</td>
                  <td>{x.mine ? t("reports.mine") : x.owner}</td>
                  <td className="keep row-actions">
                    <a className="plain" href={hrefFor({ page: "reports", id: x.id })}>{t("reports.run")}</a>
                    {x.may_change && (
                      <MoreMenu items={[
                        { label: t("reports.edit"), onClick: () => change(x) },
                        { label: t("reports.delete"), danger: true, confirmText: t("reports.deleteConfirm", { name: x.name }), onClick: () => act(async () => { await deleteReportTemplate(x.id); setNote(t("reports.deleted")); }) },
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
        <TemplateForm key={editing === "new" ? "new" : editing.id} template={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); }} />
      )}
    </main>
  );
}
