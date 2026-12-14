import React, { useState } from "react";
import { getActions, submitBatch } from "./api.js";
import { MAX_BATCH, batchActions, batchPayload, batchProblem, batchResultText, countText, setCount } from "./actionSetModel.js";
import { groupedParameters } from "./actionSettingsModel.js";
import { t } from "./i18n/index.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { Drawer } from "./ui/Drawer.jsx";

/** The form that runs one edit or delete action over the selected objects: the count, the one set of values, a reason; it submits one batch that another builder approves once. */
function RunOnSet({ typeId, query, selection, total, limited, onDone, onClose }) {
  const [actions] = useLoad(() => getActions(typeId), [typeId]);
  const [pick, setPick] = useState("");
  const [values, setValues] = useState({});
  const [reason, setReason] = useState("");
  const [mode, setMode] = useState("all");
  const [extra, setExtra] = useState([]);   // the extra parameters the action's form asks for, kept with the reason
  const [state, setState] = useState({ busy: false, error: "", done: null });
  const count = setCount(selection, total);
  const list = batchActions(actions.data?.actions ?? []);
  const action = list.find((a) => a.id === pick) ?? null;
  const problem = batchProblem(action, selection, total, values, reason, extra);
  const send = async () => {
    setState({ busy: true, error: "", done: null });
    try {
      const result = await submitBatch(batchPayload(action, query, selection, values, reason, mode, extra));
      setState({ busy: false, error: "", done: result });
      onDone();
    } catch (e) {
      setState({ busy: false, error: e.message, done: null });
    }
  };
  const done = state.done;
  return (
    <Drawer open title={t("actions.set.title")} onClose={onClose} width={520}
      footer={(
        <>
          {problem && !done && <span className="save-reason" role="status">{problem}</span>}
          <button className="secondary" onClick={onClose}>{t("actions.set.close")}</button>
          {!done && <button className="primary" disabled={state.busy || !!problem} onClick={send}>{action?.form?.submit_label ? `${action.form.submit_label} (${count})` : t("actions.set.send", { count })}</button>}
        </>
      )}>
      <p><strong>{countText(count, total, limited)}</strong>{count > MAX_BATCH && <span className="warn small"> {t("actions.set.problem.many")}</span>}</p>
      {done ? (
        <>
          <p role="status">{action?.form?.success_message && <><strong>{action.form.success_message}</strong>{" "}</>}{t("actions.set.doneBefore", { count: done.count ?? count })}<a href="#/confirm">{t("actions.run.doneLink")}</a>{t("actions.set.doneAfter")}</p>
          {batchResultText(done) && <p className="muted small">{batchResultText(done)}</p>}
        </>
      ) : (
        <>
          {actions.status === "ready" && !list.length && <p className="muted">{t("actions.set.noActions")}</p>}
          <Select label={t("actions.set.action")} value={pick} onChange={(v) => { setPick(v); setValues({}); setExtra(((list.find((a) => a.id === v)?.form?.extra) ?? []).map(() => "")); }}>
            <option value="">{t("actions.set.pickAction")}</option>
            {list.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </Select>
          {action?.says && <p className="muted small">{action.says}</p>}
          {action?.kind === "edit" && groupedParameters(action.parameters, action.form).map((g) => {
            const fields = g.params.map((p) => (
              <div className="field" key={p.column}>
                <span className="caption">{t("actions.set.value", { name: p.name })}</span>
                {p.options ? (
                  <Select label={t("actions.set.value", { name: p.name })} value={values[p.column] ?? ""} onChange={(v) => setValues({ ...values, [p.column]: v })}>
                    <option value="">{t("actions.run.pick")}</option>
                    {p.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                  </Select>
                ) : <input type="text" aria-label={t("actions.set.value", { name: p.name })} value={values[p.column] ?? ""} onChange={(e) => setValues({ ...values, [p.column]: e.target.value })} />}
              </div>
            ));
            return g.title ? <details key={`g:${g.title}`} className="trace" open={g.open}><summary>{g.title}</summary>{fields}</details> : <React.Fragment key="\u0000loose">{fields}</React.Fragment>;
          })}
          {(action?.form?.extra ?? []).map((e, i) => (
            <label className="field" key={e.label}>
              <span className="caption">{e.label}{e.required ? "" : ` ${t("actions.run.optional")}`}</span>
              <input type="text" aria-label={e.label} value={extra[i] ?? ""} maxLength={100} onChange={(ev) => setExtra(action.form.extra.map((_, j) => (j === i ? ev.target.value : extra[j] ?? "")))} />
            </label>
          ))}
          {action && (
            <label className="field">
              <span className="caption">{action.kind === "delete" ? t("actions.set.reasonRequired") : t("actions.set.reason")}</span>
              <input type="text" aria-label={t("actions.set.reason")} value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
            </label>
          )}
          {action && (
            <Select label={t("actions.set.mode")} value={mode} onChange={setMode}>
              <option value="all">{t("actions.set.modeAll")}</option>
              <option value="each">{t("actions.set.modeEach")}</option>
            </Select>
          )}
          {state.error && <p className="error">{state.error}</p>}
        </>
      )}
    </Drawer>
  );
}

/** The bar over the explorer's table once something is selected: how many, "select all that match", clear, and the button that opens the run form. */
export function SetBar({ typeId, query, selection, total, limited, onAll, onClear, onSubmitted }) {
  const [running, setRunning] = useState(false);
  const [submitted, setSubmitted] = useState(false);   // the selection is cleared when the form is closed after a submit, not under its message
  const count = setCount(selection, total);
  if (count === 0 && !selection.all) return null;
  return (
    <div className="pivot-note" role="region" aria-label={t("actions.set.title")}>
      <span>{countText(count, total, limited)}</span>{" "}
      {!selection.all && total > count && total <= MAX_BATCH && <button className="plain" onClick={onAll}>{t("actions.set.selectAllCount", { count: total })}</button>}
      {!selection.all && total > MAX_BATCH && <span className="muted small">{t("actions.set.capPicked")}</span>}
      <button className="plain" onClick={onClear}>{t("actions.set.clear")}</button>{" "}
      <button className="primary" onClick={() => setRunning(true)}>{t("actions.set.open")}</button>
      {running && <RunOnSet typeId={typeId} query={query} selection={selection} total={total} limited={limited} onClose={() => { setRunning(false); if (submitted) { setSubmitted(false); onSubmitted?.(); } }} onDone={() => setSubmitted(true)} />}
    </div>
  );
}
