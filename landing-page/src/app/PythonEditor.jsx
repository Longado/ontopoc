import React from "react";
import { t } from "./i18n/index.js";
import {
  PYTHON_MAX_INPUTS, PYTHON_TYPES, addTableInput, isTableStep, pythonAvailability, pythonLimitLines, pythonModePatch, pythonRunText, readPatch, readableSteps, updateStep,
} from "./pipelineModel.js";
import { Select } from "./Select.jsx";

/** What a Python step wrote on its error output, as plain text: React escapes it, so markup in it is shown, never run. Kept by the service in the run record only. */
export function PythonTail({ record }) {
  if (!record) return null;
  return (
    <div className="py-tail">
      <p className="small">{pythonRunText(record)}</p>
      {record.stderr_tail ? (
        <>
          <p className="caption">{t("steps.edit.py.stderr")}</p>
          <pre className="py-stderr">{record.stderr_tail}</pre>
        </>
      ) : null}
    </div>
  );
}

/** The editor of a Python step: its mode (row by row, or whole tables); in map, which step it reads and the columns the code gets; in table, up to three input
 * tables, picked from the steps before it or from the datasets; the code, the new (or output) columns with their types; the limits it runs under and, when Python
 * steps cannot run here, the service's reason. Nothing here runs the code: the preview below does, on the service, in its sandbox. */
export function PythonEditor({ step, draft, setDraft, nodes, options, datasets = [] }) {
  const set = (patch) => setDraft(updateStep(draft, step.id, patch));
  const before = draft.steps.slice(0, draft.steps.findIndex((s) => s.id === step.id));
  const table = isTableStep(step);
  const columns = (nodes[step.from]?.column_types ?? []).map((c) => c.name);
  const reads = step.reads ?? [];
  const toggle = (name, on) => set({ reads: on ? [...reads, name] : reads.filter((n) => n !== name) });
  const added = step.columns ?? [];
  const setColumn = (i, patch) => set({ columns: added.map((c, k) => (k === i ? { ...c, ...patch } : c)) });
  const here = pythonAvailability(options?.python);
  const mode = (
    <div className="ways" role="radiogroup" aria-label={t("steps.edit.py.mode")}>
      <span className="caption">{t("steps.edit.py.mode")}</span>
      <label><input type="radio" name={`py-mode-${step.id}`} checked={!table} onChange={() => set(pythonModePatch(step, "map"))} />{t("steps.edit.py.modeMap")}</label>
      <label><input type="radio" name={`py-mode-${step.id}`} checked={table} onChange={() => set(pythonModePatch(step, "table"))} />{t("steps.edit.py.modeTable")}</label>
    </div>
  );
  const record = nodes[step.id]?.python;   // its line says rows in against rows out, and in table mode the rows of each input (pythonRunText)
  if (table) {
    const inputs = step.inputs ?? [];
    const readable = readableSteps(before);
    const full = inputs.length >= PYTHON_MAX_INPUTS;
    const toggle = (id, on) => set(on ? readPatch(step, "inputs", id) : { inputs: inputs.filter((i) => i !== id) });
    return (
      <div className="op-form">
        <p className={here.ok ? "muted small" : "warn small"} role={here.ok ? undefined : "status"}>{here.text}</p>
        {mode}
        <fieldset className="keys">
          <legend>{t("steps.edit.py.inputs", { most: PYTHON_MAX_INPUTS })}</legend>
          {readable.map((r) => (
            <label key={r.id}><input type="checkbox" checked={inputs.includes(r.id)} disabled={full && !inputs.includes(r.id)} onChange={(e) => toggle(r.id, e.target.checked)} />{r.label} <code>{r.id}</code></label>
          ))}
          {full ? <p className="muted small">{t("steps.edit.py.full", { most: PYTHON_MAX_INPUTS })}</p> : datasets.length > 0 && (
            <Select label={t("steps.edit.py.addDataset")} value="" onChange={(dataset) => dataset && setDraft(addTableInput(draft, step.id, { dataset }))}>
              <option value="">{t("steps.edit.py.addDataset")}</option>
              {datasets.map((d) => <option key={d.name} value={d.name}>{d.name}</option>)}
            </Select>
          )}
        </fieldset>
        <label className="field"><span className="caption">{t("steps.edit.py.code")}</span>
          <textarea className="py-code" spellCheck={false} rows={12} value={step.code ?? ""} onChange={(e) => set({ code: e.target.value })} aria-label={t("steps.edit.py.code")} />
        </label>
        <p className="hint">{t("steps.edit.py.tableHint")}</p>
        <ColumnList added={added} setColumn={setColumn} set={set} legend={t("steps.edit.py.tableColumns")} />
        {pythonLimitLines(options?.python?.limits).map((l) => <p key={l} className="muted small">{l}</p>)}
        <p className="muted small">{t("steps.edit.py.sandbox")}</p>
        {record && <PythonTail record={record} />}
      </div>
    );
  }
  return (
    <div className="op-form">
      <p className={here.ok ? "muted small" : "warn small"} role={here.ok ? undefined : "status"}>{here.text}</p>
      {mode}
      <div className="field"><span className="caption">{t("steps.edit.tf.reads")}</span>
        <Select label={t("steps.edit.tf.reads")} value={step.from ?? ""} onChange={(from) => set({ ...readPatch(step, "from", from), reads: [] })}>
          {readableSteps(before).map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
        </Select>
      </div>
      <fieldset className="keys">
        <legend>{t("steps.edit.py.reads")}</legend>
        {columns.length === 0 && <p className="muted small">{t("steps.edit.py.noColumns")}</p>}
        {columns.map((n) => <label key={n}><input type="checkbox" checked={reads.includes(n)} onChange={(e) => toggle(n, e.target.checked)} />{n}</label>)}
      </fieldset>
      <label className="field"><span className="caption">{t("steps.edit.py.code")}</span>
        <textarea className="py-code" spellCheck={false} rows={12} value={step.code ?? ""} onChange={(e) => set({ code: e.target.value })} aria-label={t("steps.edit.py.code")} />
      </label>
      <p className="hint">{t("steps.edit.py.codeHint")}</p>
      <ColumnList added={added} setColumn={setColumn} set={set} legend={t("steps.edit.py.columns")} />
      {pythonLimitLines(options?.python?.limits).map((l) => <p key={l} className="muted small">{l}</p>)}
      <p className="muted small">{t("steps.edit.py.sandbox")}</p>
      {record && <PythonTail record={record} />}
    </div>
  );
}

/** The declared columns, each with its type: a map step's new columns, a table step's output columns. */
function ColumnList({ added, setColumn, set, legend }) {
  return (
    <fieldset className="keys">
      <legend>{legend}</legend>
      {added.map((c, i) => (
        <div className="inline wide op-row" key={i}>
          <input type="text" value={c.name} placeholder={t("steps.edit.py.columnName")} aria-label={t("steps.edit.py.columnName")} onChange={(e) => setColumn(i, { name: e.target.value })} />
          <Select label={t("steps.edit.py.columnType")} value={c.type} onChange={(type) => setColumn(i, { type })}>
            {PYTHON_TYPES.map((k) => <option key={k} value={k}>{t(`pipeline.m.pytype.${k}`)}</option>)}
          </Select>
          <button className="plain" disabled={added.length === 1} onClick={() => set({ columns: added.filter((_, k) => k !== i) })}>{t("steps.edit.delete")}</button>
        </div>
      ))}
      <button className="plain" onClick={() => set({ columns: [...added, { name: "", type: "text" }] })}>{t("steps.edit.py.addColumn")}</button>
    </fieldset>
  );
}
