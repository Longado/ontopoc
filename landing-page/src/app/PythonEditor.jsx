import React from "react";
import { t } from "./i18n/index.js";
import { PYTHON_TYPES, pythonAvailability, pythonLimitLines, pythonRunText, readPatch, readableSteps, updateStep } from "./pipelineModel.js";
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

/** The editor of a Python step: which step it reads, the columns the code gets, the code, the new columns with their types; the limits it runs under and,
 * when Python steps cannot run here, the service's reason. Nothing here runs the code: the preview below does, on the service, in its sandbox. */
export function PythonEditor({ step, draft, setDraft, nodes, options }) {
  const set = (patch) => setDraft(updateStep(draft, step.id, patch));
  const before = draft.steps.slice(0, draft.steps.findIndex((s) => s.id === step.id));
  const columns = (nodes[step.from]?.column_types ?? []).map((c) => c.name);
  const reads = step.reads ?? [];
  const toggle = (name, on) => set({ reads: on ? [...reads, name] : reads.filter((n) => n !== name) });
  const added = step.columns ?? [];
  const setColumn = (i, patch) => set({ columns: added.map((c, k) => (k === i ? { ...c, ...patch } : c)) });
  const here = pythonAvailability(options?.python);
  return (
    <div className="op-form">
      <p className={here.ok ? "muted small" : "warn small"} role={here.ok ? undefined : "status"}>{here.text}</p>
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
      <fieldset className="keys">
        <legend>{t("steps.edit.py.columns")}</legend>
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
      {pythonLimitLines(options?.python?.limits).map((l) => <p key={l} className="muted small">{l}</p>)}
      <p className="muted small">{t("steps.edit.py.sandbox")}</p>
      {nodes[step.id]?.python && <PythonTail record={nodes[step.id].python} />}
    </div>
  );
}
