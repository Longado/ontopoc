import React, { useState } from "react";
import { callFunction, debugFunction, getFunction, getFunctions, proposeFunction, publishFunction, updateFunction } from "./api.js";
import {
  INPUT_KINDS, PYTHON_TYPES, durationText, editPayload, emptyForm, emptyInput, formOf, formProblem, functionPayload, historyLines, inputLine, modelCallRows, publishAdvice, stateOf,
  stateText, stepRows, summaryRows, tableView, toolRows,
} from "./functionModel.js";
import { formatDateTime, useT } from "./i18n/index.js";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import { StatusChip } from "./ui/StatusChip.jsx";
import { EditOrBlocked } from "./WhoCanEdit.jsx";
import "./profiles.css";
import "./functions.css";

/** The team's functions (published_functions.py): the list, one function with its versions, the editor, a test run with its debugger, and Publish for a second
 * person. Builders; the service checks every field, who may edit or publish and what each run may read. */
export function FunctionsPage({ route }) {
  const t = useT();
  const [state, reload] = useLoad(getFunctions, []);
  const [chosen, setChosen] = useState(route?.id ?? null);
  const [editing, setEditing] = useState(null);   // "new" | the function being edited | null
  const listing = state.data;
  const functions = listing?.functions ?? [];
  const current = functions.find((f) => f.id === chosen) ?? null;
  const done = (id) => { setEditing(null); if (id) setChosen(id); reload(); };
  return (
    <main className="page profiles functions">
      <PageHeader title={t("functions.title")} sub={t("functions.sub")}
        actions={listing && !editing && <button className="primary" type="button" onClick={() => setEditing("new")}>{t("functions.new")}</button>} />
      {state.status === "error" && <p className="error" role="alert">{state.error}</p>}
      {state.status === "loading" && !listing && <p className="muted">{t("functions.loading")}</p>}
      {listing && editing && (
        <FunctionForm key={editing === "new" ? "new" : `${editing.id}@${editing.version}`} fn={editing === "new" ? null : editing} limits={listing.limits}
          onDone={done} onCancel={() => { setEditing(null); reload(); }} />
      )}
      {listing && !editing && functions.length === 0 && <EmptyState icon="play" title={t("functions.empty.title")} text={t("functions.empty.text")} />}
      {listing && !editing && functions.length > 0 && (
        <div className="ap-layout">
          <ul className="ap-list" aria-label={t("functions.list.aria")}>
            {functions.map((f) => (
              <li key={f.id}>
                <button type="button" aria-current={f.id === current?.id} onClick={() => setChosen(f.id)}>
                  <strong>{(f.draft ?? f.published)?.name || f.id}</strong>
                  <span className="small">{f.id} · {stateText(f)}</span>
                </button>
              </li>
            ))}
          </ul>
          {current ? <FunctionDetail key={current.id} summary={current} limits={listing.limits} onEdit={setEditing} onChange={reload} />
            : <p className="muted">{t("functions.pick")}</p>}
        </div>
      )}
    </main>
  );
}

/** One function: what it reads and gives back, its code and model block, Edit, Publish (with why not), a test run of the draft or a run of the published version
 * with its debugger under it, and every version's history. */
function FunctionDetail({ summary, limits, onEdit, onChange }) {
  const t = useT();
  const [read, reloadOne] = useLoad(() => getFunction(summary.id), [summary.id, summary.version, summary.published?.version]);
  const fn = read.data ?? summary;
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [run, setRun] = useState(null);   // { mode: "test" | "run", record, table } of the last run
  const side = fn.draft ?? fn.published;
  const advice = publishAdvice(fn);
  const act = async (name, work) => {
    setBusy(name);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };
  const trial = (mode) => act(mode, async () => {
    const got = mode === "test" ? await debugFunction(fn.id) : await callFunction(fn.id);
    setRun({ mode, ...got });
    reloadOne();
  });
  const publish = () => act("publish", async () => { await publishFunction(fn); setRun(null); onChange(); reloadOne(); });
  return (
    <section className="card ap-detail" aria-labelledby="fn-detail-title">
      <div className="ap-actions">
        <h2 id="fn-detail-title">{side?.name || fn.id}</h2>
        <StatusChip state={stateOf(fn) === "published" ? "confirmed" : "pending"} label={stateText(fn)} />
        <span className="muted small">{fn.id}</span>
      </div>
      {side?.description && <p>{side.description}</p>}
      <p className="muted small">
        {[fn.draft?.proposed_by && t("functions.detail.written", { name: fn.draft.proposed_by }),
          fn.published && t("functions.detail.publishedBy", { n: fn.published.version, name: fn.published.confirmed_by ?? "", when: formatDateTime(fn.published.confirmed_at) })].filter(Boolean).join(" · ")}
      </p>
      <div>
        <h3 className="caption">{t("functions.detail.inputs")}</h3>
        <ul className="fn-lines">{(side?.inputs ?? []).map((i) => <li key={i.name}>{inputLine(i)}</li>)}</ul>
      </div>
      <div>
        <h3 className="caption">{t("functions.detail.columns")}</h3>
        <p>{(side?.columns ?? []).map((c) => `${c.name} (${c.type})`).join(", ")}</p>
      </div>
      {fn.draft?.code && (
        <div>
          <h3 className="caption">{t("functions.detail.code")}</h3>
          <pre className="ap-instructions fn-code">{fn.draft.code}</pre>
        </div>
      )}
      {side?.model && (
        <div>
          <h3 className="caption">{t("functions.detail.model")}</h3>
          <p>{t("functions.detail.modelLine", { column: side.model.column })}</p>
          {side.model.prompt && <pre className="ap-instructions">{side.model.prompt}</pre>}
        </div>
      )}
      {fn.unpublished_change && fn.published && <p className="muted small">{t("functions.detail.edited", { n: fn.published.version })}</p>}
      <div className="ap-actions">
        {fn.draft && <EditOrBlocked blocked={fn.edit_blocked}><button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => onEdit(fn)}>{t("functions.action.edit")}</button></EditOrBlocked>}
        {fn.draft && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => trial("test")}>{busy === "test" ? t("functions.action.running") : t("functions.action.test")}</button>}
        {fn.published && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => trial("run")}>{busy === "run" ? t("functions.action.running") : t("functions.action.run")}</button>}
        {fn.draft && <button type="button" className="primary" disabled={Boolean(busy) || !advice.can} onClick={publish}>{busy === "publish" ? t("functions.action.publishing") : t("functions.action.publish")}</button>}
      </div>
      {fn.draft && advice.text && <p className="muted small" role="note">{advice.text}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {read.status === "error" && <p className="error" role="alert">{read.error}</p>}
      {run && <RunPanel run={run} />}
      <History history={fn.history} limits={limits} />
    </section>
  );
}

/** Each version, newest first: who wrote and published it, when, and which fields changed. */
function History({ history }) {
  const t = useT();
  const lines = historyLines(history);
  return (
    <div>
      <h3 className="caption">{t("functions.history.title")}</h3>
      {lines.length === 0 ? <p className="muted small">{t("functions.history.empty")}</p> : (
        <ol className="fn-history">
          {lines.map((h) => (
            <li key={h.id}>
              <strong>{h.title}</strong> <span className="muted small">{h.at}</span>
              <span className="small">{h.who}</span>
              <span className="muted small">{h.changed}</span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

/** A small table of strings. */
function Grid({ view, label }) {
  const t = useT();
  if (!view.head.length) return <p className="muted small">{t("functions.debug.noRows")}</p>;
  return (
    <div className="table-wrap">
      <table aria-label={label}>
        <thead><tr>{view.head.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
        <tbody>{view.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

/** The debugger under a run: its time, the model's calls with their tokens, the tool calls, a trace of each step with what went in and came out, and the result.
 * What the model wrote carries the AI-written mark in every table, and the page says no one confirmed it. */
function RunPanel({ run }) {
  const t = useT();
  const { record, table, mode } = run;
  const models = modelCallRows(record.trace);
  const tools = toolRows(record.trace);
  const steps = stepRows(record.trace);
  return (
    <section className="fn-run" aria-label={t(mode === "test" ? "functions.debug.title" : "functions.debug.titleRun")}>
      <h3 className="caption">{t(mode === "test" ? "functions.debug.title" : "functions.debug.titleRun")}</h3>
      {record.status === "failed" && <p className="error" role="alert">{t("functions.debug.failed", { error: record.error ?? "" })}</p>}
      <dl className="fn-summary">
        {summaryRows(record).map((r) => <div key={r.key}><dt className="caption">{r.label}</dt><dd>{r.value}</dd></div>)}
      </dl>
      {models.length > 0 && (
        <div className="table-wrap">
          <h4 className="caption">{t("functions.debug.modelCallsTitle")}</h4>
          <table aria-label={t("functions.debug.modelCallsTitle")}>
            <thead><tr><th>{t("functions.debug.col.n")}</th><th>{t("functions.debug.col.model")}</th><th>{t("functions.debug.col.outcome")}</th><th>{t("functions.debug.col.time")}</th><th>{t("functions.debug.col.tokens")}</th></tr></thead>
            <tbody>{models.map((m) => <tr key={m.n} className={m.ok ? "" : "note"}><td>{m.n}</td><td>{m.model}</td><td>{m.outcome}</td><td>{m.ms}</td><td>{m.tokens}</td></tr>)}</tbody>
          </table>
        </div>
      )}
      {tools.length > 0 && (
        <div className="table-wrap">
          <h4 className="caption">{t("functions.debug.toolsTitle")}</h4>
          <table aria-label={t("functions.debug.toolsTitle")}>
            <thead><tr><th>{t("functions.debug.col.tool")}</th><th>{t("functions.debug.col.input")}</th><th>{t("functions.debug.col.rows")}</th><th>{t("functions.debug.col.time")}</th></tr></thead>
            <tbody>{tools.map((c, i) => <tr key={i}><td>{c.tool}</td><td>{c.input}</td><td>{c.rows}</td><td>{c.ms}</td></tr>)}</tbody>
          </table>
        </div>
      )}
      {steps.length > 0 && (
        <div>
          <h4 className="caption">{t("functions.debug.stepsTitle")}</h4>
          {steps.map((s) => (
            <details key={s.id} className="fn-step" open>
              <summary><strong>{s.label}</strong> <span className="muted small">{s.ms}{s.detail && ` · ${s.detail}`}</span></summary>
              {s.prompt && <pre className="ap-instructions">{s.prompt}</pre>}
              {s.inputs.map((i) => (
                <div key={i.name}>
                  <p className="small"><span className="caption">{t("functions.debug.in")}</span> {i.name} · {t("functions.debug.rows", { count: i.rows })}</p>
                  {i.sampled ? <Grid view={i.table} label={`${s.label} ${i.name}`} /> : <p className="muted small">{t("functions.debug.notSampled")}</p>}
                </div>
              ))}
              <p className="small"><span className="caption">{t("functions.debug.out")}</span> {s.output.rows === null ? "-" : t("functions.debug.rows", { count: s.output.rows })}</p>
              {s.output.sampled && <Grid view={s.output.table} label={`${s.label} ${t("functions.debug.out")}`} />}
            </details>
          ))}
        </div>
      )}
      {table && (
        <div>
          <h4 className="caption">{t("functions.debug.resultTitle")}</h4>
          <Grid view={tableView(table)} label={t("functions.debug.resultTitle")} />
          {table.columns.some((c) => c.model_written) && <p className="warn small" role="note">{t("functions.debug.modelNote")}</p>}
        </div>
      )}
    </section>
  );
}

/** The form of a function: new, or an edit of the draft against the version read. Inputs, code, output columns and the optional model block. */
function FunctionForm({ fn, limits, onDone, onCancel }) {
  const t = useT();
  const [form, setForm] = useState(() => (fn ? formOf(fn) : emptyForm()));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const setInput = (i, patch) => set({ inputs: form.inputs.map((x, k) => (k === i ? { ...x, ...patch } : x)) });
  const setColumn = (i, patch) => set({ columns: form.columns.map((x, k) => (k === i ? { ...x, ...patch } : x)) });
  const most = limits?.inputs ?? 3;
  const problem = formProblem(form, limits);
  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const saved = fn ? await updateFunction(editPayload(fn, form)) : await proposeFunction(functionPayload(form));
      onDone(saved?.id ?? form.english_name.trim());
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="card ap-form" onSubmit={save} aria-labelledby="fn-form-title">
      <h2 id="fn-form-title">{t(fn ? "functions.form.title.edit" : "functions.form.title.new")}</h2>
      {fn ? <p className="muted small">{fn.id}</p> : (
        <label className="field">
          <span className="caption">{t("functions.form.englishName")}</span>
          <input type="text" value={form.english_name} maxLength={40} pattern="[A-Za-z][A-Za-z0-9_]*" required onChange={(e) => set({ english_name: e.target.value })} />
          <span className="muted small">{t("functions.form.englishNameHint")}</span>
        </label>
      )}
      <label className="field">
        <span className="caption">{t("functions.form.name")}</span>
        <input type="text" value={form.name} maxLength={60} onChange={(e) => set({ name: e.target.value })} />
      </label>
      <label className="field">
        <span className="caption">{t("functions.form.description")}</span>
        <input type="text" value={form.description} maxLength={300} onChange={(e) => set({ description: e.target.value })} />
      </label>
      <fieldset className="fn-inputs">
        <legend>{t("functions.form.inputs", { most })}</legend>
        {form.inputs.map((i, k) => (
          <div className="fn-input" key={k}>
            <input type="text" value={i.name} maxLength={40} aria-label={t("functions.form.inputName")} placeholder={t("functions.form.inputName")} onChange={(e) => setInput(k, { name: e.target.value })} />
            <select value={i.kind} aria-label={t("functions.form.inputKind")} onChange={(e) => setInput(k, { kind: e.target.value, value: "", column: "" })}>
              {INPUT_KINDS.map((kind) => <option key={kind} value={kind}>{t(`functions.form.kind.${kind}`)}</option>)}
            </select>
            <input type="text" value={i.value} aria-label={t(`functions.form.value.${i.kind}`)} placeholder={t(`functions.form.value.${i.kind}`)} onChange={(e) => setInput(k, { value: e.target.value })} />
            {i.kind === "meanings" && <input type="text" value={i.column} aria-label={t("functions.form.meaningsColumn")} placeholder={t("functions.form.meaningsColumn")} onChange={(e) => setInput(k, { column: e.target.value })} />}
            <button type="button" className="plain" disabled={form.inputs.length === 1} onClick={() => set({ inputs: form.inputs.filter((_, n) => n !== k) })}>{t("functions.form.removeInput")}</button>
          </div>
        ))}
        {form.inputs.length < most && <button type="button" className="plain" onClick={() => set({ inputs: [...form.inputs, emptyInput()] })}>{t("functions.form.addInput")}</button>}
      </fieldset>
      <label className="field">
        <span className="caption">{t("functions.form.code")}</span>
        <textarea className="py-code" spellCheck={false} rows={12} value={form.code} onChange={(e) => set({ code: e.target.value })} />
      </label>
      <fieldset className="fn-inputs">
        <legend>{t("functions.form.columns")}</legend>
        {form.columns.map((c, k) => (
          <div className="fn-input" key={k}>
            <input type="text" value={c.name} aria-label={t("functions.form.columnName")} placeholder={t("functions.form.columnName")} onChange={(e) => setColumn(k, { name: e.target.value })} />
            <select value={c.type} aria-label={t("functions.form.columnType")} onChange={(e) => setColumn(k, { type: e.target.value })}>
              {(limits?.types ?? PYTHON_TYPES).map((x) => <option key={x} value={x}>{x}</option>)}
            </select>
            <button type="button" className="plain" disabled={form.columns.length === 1} onClick={() => set({ columns: form.columns.filter((_, n) => n !== k) })}>{t("functions.form.removeInput")}</button>
          </div>
        ))}
        <button type="button" className="plain" onClick={() => set({ columns: [...form.columns, { name: "", type: "text" }] })}>{t("functions.form.addColumn")}</button>
      </fieldset>
      <fieldset className="fn-inputs">
        <legend>{t("functions.form.model")}</legend>
        <label className="ap-check">
          <input type="checkbox" checked={Boolean(form.model)} onChange={(e) => set({ model: e.target.checked ? { prompt: "", column: "" } : null })} /> {t("functions.form.modelOn")}
        </label>
        {form.model && (
          <>
            <label className="field">
              <span className="caption">{t("functions.form.modelPrompt")}</span>
              <textarea rows={4} maxLength={limits?.model?.prompt_chars ?? 2000} value={form.model.prompt} onChange={(e) => set({ model: { ...form.model, prompt: e.target.value } })} />
            </label>
            <label className="field">
              <span className="caption">{t("functions.form.modelColumn")}</span>
              <input type="text" value={form.model.column} maxLength={40} onChange={(e) => set({ model: { ...form.model, column: e.target.value } })} />
            </label>
            <p className="muted small">{t("functions.form.modelLimit", { rows: limits?.model?.rows ?? 20 })}</p>
          </>
        )}
      </fieldset>
      {problem && <p className="muted small" role="note">{problem}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="ap-actions">
        <button type="submit" className="primary" disabled={busy || Boolean(problem)}>{busy ? t("functions.form.saving") : t("functions.form.save")}</button>
        <button type="button" className="secondary" onClick={onCancel} disabled={busy}>{t("functions.form.cancel")}</button>
      </div>
    </form>
  );
}
