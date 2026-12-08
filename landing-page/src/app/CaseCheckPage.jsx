import React, { useState } from "react";
import {
  confirmCaseTemplate, draftCaseSet, getCaseCheck, getCaseChoices, getCaseSet, getCaseSetById, getCaseSetHistory, getCaseTemplates, getChangeReach, getDatasets, getDocuments,
  runCaseCheck, updateCaseTemplate, uploadCaseTemplate,
} from "./api.js";
import { useT } from "./i18n/index.js";
import { cellLine, coverageLines, draftPayload, headLines, levelWord, mappingLines, noRunLines, noteLines, reasonLines, runPayload, runTitle, setHeadLines, sourceWord, verdictWord } from "./caseCheckModel.js";
import { casesSheet, clauseOptions, exportHref, exportNote, fieldOptions, fieldValue, historyLine, mappingPayload, picked, stateKey, templateLines, uploadPayload } from "./caseTemplateModel.js";
import { toBase64 } from "./profileModel.js";
import { cannotTellLines, reachLines, reachWhy, reachWord } from "./questionModel.js";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import "./needed.css";

/** Case check (case_check.py): pick a requirement document, a case set and the executed records (both uploaded as datasets), run the check, and read the
 * verdict of each case with its reasons. Builders and admins whom no rule limits; the service refuses anyone else and says why. */
export function CaseCheckPage() {
  const t = useT();
  const [state, reloadRun] = useLoad(() => getCaseCheck(), []);
  const [openId, setOpenId] = useState(null);   // a past set reopened; null: the last one
  const [drafted, reloadSet] = useLoad(() => (openId ? getCaseSetById(openId) : getCaseSet()), [openId]);
  const [past, reloadPast] = useLoad(getCaseSetHistory, []);
  const reload = () => {
    setOpenId(null);
    reloadRun();
    reloadSet();
    reloadPast();
  };
  const run = state.data?.run;
  const set = drafted.data?.set;
  return (
    <main className="page needed">
      <PageHeader title={t("cases.title")} sub={t("cases.sub")} />
      {state.status === "error" && <p className="error" role="alert">{state.error}</p>}
      {state.status === "loading" && !state.data && <p className="muted">{t("cases.loading")}</p>}
      {state.data && (
        <>
          <RunBox onDone={reload} />
          <History past={past.data ?? []} shown={set?.id} onOpen={setOpenId} />
          <Templates set={set} />
          {set && <DraftedSet set={set} />}
          {!run && <EmptyState icon="check-circle" title={t("cases.empty.title")} text={t("cases.empty.text")} />}
          {run && <Reach run={run} />}
          {run && <Run run={run} />}
        </>
      )}
    </main>
  );
}

/** Which document, which case set and which records; the button that runs the check, and the one that lets AI draft the set (the document; the records
 * when picked), with the clauses, the vocabulary and the state map picked from the service's lists (the ones the document's rule items use, until a
 * person picks others). A refusal that names what is missing links to the page where it is made (the service's `next`). */
function RunBox({ onDone }) {
  const t = useT();
  const [docs] = useLoad(getDocuments, []);
  const [sets] = useLoad(getDatasets, []);
  const [form, setForm] = useState({ document: "", cases: "", records: "" });
  const [choices] = useLoad(() => (form.document ? getCaseChoices(form.document) : Promise.resolve(null)), [form.document]);
  const [chosen, setChosen] = useState(null);   // null: as the service suggests
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const shown = chosen ?? (choices.data ? picked(choices.data) : null);
  const payload = runPayload(form);
  const toDraft = draftPayload({ ...form, ...(shown ?? {}) });
  const start = async (drafting) => {
    setBusy(drafting ? "draft" : "run");
    setError(null);
    try {
      await (drafting ? draftCaseSet(toDraft) : runCaseCheck(payload));
      onDone();
    } catch (e) {
      setError({ message: e.message, next: e.next });
    } finally {
      setBusy(false);
    }
  };
  const pick = (field, label, options) => (
    <label className="nq-repeats">
      <span className="caption">{label}</span>
      <select value={form[field]} onChange={(e) => { setForm({ ...form, [field]: e.target.value }); if (field === "document") setChosen(null); }} disabled={busy}>
        <option value="">{t("cases.run.choose")}</option>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </label>
  );
  const datasets = (sets.data ?? []).map((d) => ({ value: d.name, label: d.name }));
  return (
    <section className="card nq-run" aria-labelledby="cc-run-title">
      <h2 id="cc-run-title">{t("cases.run.title")}</h2>
      <p className="nq-plan">{t("cases.run.plan")}</p>
      <div className="nq-run-row">
        {pick("document", t("cases.run.document"), (docs.data?.documents ?? []).map((d) => ({ value: d.id, label: d.name })))}
        {pick("cases", t("cases.run.cases"), datasets)}
        {pick("records", t("cases.run.records"), datasets)}
        <button className="primary" type="button" onClick={() => start(false)} disabled={Boolean(busy) || !payload}>{t("cases.run.button")}</button>
      </div>
      <p className="nq-plan">{t("cases.draft.plan")}</p>
      {choices.status === "error" && <p className="muted small">{choices.error}</p>}
      {shown && choices.data && <Picks choices={choices.data} shown={shown} onPick={setChosen} busy={Boolean(busy)} />}
      <button type="button" onClick={() => start(true)} disabled={Boolean(busy) || !toDraft}>{t("cases.draft.button")}</button>
      {busy && <p className="muted small" role="status">{t(busy === "draft" ? "cases.draft.running" : "cases.run.running")}</p>}
      {error && <p className="error" role="alert">{error.message}{error.next && <> <a href={error.next}>{t("cases.draft.next")}</a></>}</p>}
    </section>
  );
}

/** The clauses (several), the vocabulary and the state map a draft uses, picked from what the service lists for the document. */
function Picks({ choices, shown, onPick, busy }) {
  const t = useT();
  return (
    <div className="nq-run-row">
      <label className="nq-repeats">
        <span className="caption">{t("cases.draft.clauses")} · {t("cases.draft.picked", { count: shown.clauses.length, of: choices.clauses.length })}</span>
        <select multiple size={6} value={shown.clauses} disabled={busy}
          onChange={(e) => onPick({ ...shown, clauses: [...e.target.selectedOptions].map((o) => o.value) })}>
          {clauseOptions(choices).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      </label>
      <label className="nq-repeats">
        <span className="caption">{t("cases.draft.vocabulary")}</span>
        <select value={shown.vocabulary} onChange={(e) => onPick({ ...shown, vocabulary: e.target.value })} disabled={busy}>
          <option value="">{t("cases.run.choose")}</option>
          {choices.vocabularies.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
        </select>
      </label>
      <label className="nq-repeats">
        <span className="caption">{t("cases.draft.states")}</span>
        <select value={shown.states} onChange={(e) => onPick({ ...shown, states: e.target.value })} disabled={busy}>
          <option value="">{t("cases.draft.noStates")}</option>
          {choices.states.map((m) => <option key={stateKey(m)} value={stateKey(m)}>{m.name}</option>)}
        </select>
      </label>
    </div>
  );
}

/** The sets drafted before, newest first: one line each, and Open to read one again. */
function History({ past, shown, onOpen }) {
  const t = useT();
  if (!past.length) return null;
  return (
    <section className="card nq-run" aria-labelledby="cc-history">
      <h2 id="cc-history">{t("cases.history.title")}</h2>
      <ul className="nq-list">
        {past.map((p) => (
          <li key={p.id} className="nq-line small">
            {historyLine(p)} · {p.id === shown ? <span className="muted">{t("cases.history.shown")}</span>
              : <button type="button" onClick={() => onOpen(p.id)}>{t("cases.history.open")}</button>}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The lab's Excel templates: upload a demo file, read the mapping the service proposed, change it, confirm it (another person), and export the set shown. */
function Templates({ set }) {
  const t = useT();
  const [state, reload] = useLoad(getCaseTemplates, []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [file, setFile] = useState(null);
  const run = async (act) => {
    setBusy(true);
    setError("");
    try {
      await act();
      reload();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const upload = () => run(async () => uploadCaseTemplate(uploadPayload(name.trim(), name.trim(), file.name, toBase64(await file.arrayBuffer()))));
  if (state.status === "error") return null;   // the case check's own refusal already says why
  return (
    <section className="card nq-run" aria-labelledby="cc-templates">
      <h2 id="cc-templates">{t("cases.template.title")}</h2>
      <div className="nq-run-row">
        <label className="nq-repeats">
          <span className="caption">{t("cases.template.name")}</span>
          <input value={name} onChange={(e) => setName(e.target.value)} disabled={busy} />
        </label>
        <label className="nq-repeats">
          <span className="caption">{t("cases.template.file")}</span>
          <input type="file" accept=".xlsx" onChange={(e) => setFile(e.target.files?.[0] ?? null)} disabled={busy} />
        </label>
        <button type="button" onClick={upload} disabled={busy || !file || !name.trim()}>{t("cases.template.upload")}</button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {(state.data?.templates ?? []).map((tpl) => <Template key={`${tpl.id}:${tpl.version}`} template={tpl} fields={state.data.fields} set={set} run={run} busy={busy} />)}
    </section>
  );
}

/** One template: who stands behind its mapping and what blocks it, the sheet that takes the cases, each of its columns with an example and its field. */
function Template({ template, fields, set, run, busy }) {
  const t = useT();
  const sheet = casesSheet(template);
  const [changes, setChanges] = useState({});
  const options = fieldOptions(fields);
  const changed = Object.keys(changes).length > 0;
  return (
    <div className="nq-item">
      <p className="nq-question">{template.name} · {template.file.filename}</p>
      {templateLines(template).map((line) => <p key={line.key} className={line.warn ? "small nq-warn" : "muted small"}>{line.text}</p>)}
      <label className="nq-repeats">
        <span className="caption">{t("cases.template.sheet")}</span>
        <select value={sheet?.name ?? ""} onChange={(e) => run(() => updateCaseTemplate(mappingPayload(template, {}, e.target.value)))} disabled={busy}>
          {!sheet && <option value="">—</option>}
          {template.sheets.filter((s) => s.header_row).map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
        </select>
      </label>
      {sheet && (
        <>
          <p className="muted small">{t("cases.template.rows", { row: sheet.header_row, examples: sheet.examples })}</p>
          <div className="table-wrap">
            <table>
              <thead><tr><th>{t("cases.template.column")}</th><th>{t("cases.template.example")}</th><th>{t("cases.template.field")}</th></tr></thead>
              <tbody>
                {sheet.columns.map((c, i) => (
                  <tr key={c.letter}>
                    <td>{c.letter} · {c.header}</td>
                    <td className="muted small">{sheet.example_rows?.[0]?.[i] ?? ""}</td>
                    <td>
                      <select value={changes[c.header] ?? fieldValue(c)} onChange={(e) => setChanges({ ...changes, [c.header]: e.target.value })} disabled={busy}>
                        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <div className="nq-run-row">
        <button type="button" onClick={() => run(() => updateCaseTemplate(mappingPayload(template, changes)))} disabled={busy || !changed}>{t("cases.template.save")}</button>
        {template.may_confirm && (
          <button className="primary" type="button" onClick={() => run(() => confirmCaseTemplate(template.id, template.version))} disabled={busy || changed}>{t("cases.template.confirm")}</button>
        )}
        {template.may_export && set && <a className="button primary" href={exportHref(set.id, template.id)} download>{t("cases.template.export", { id: set.id })}</a>}
        {template.may_export && set && exportNote(set) && <span className="warn small">{exportNote(set)}</span>}
      </div>
    </div>
  );
}

/** The chip's style for a verdict: a fail as a difference, a verdict that needs runs as one that needs another look. */
const chipOf = (verdict) => (verdict === "fails" ? "differs" : verdict === "needs_runs" ? "needs_look" : verdict);

/** The last run: the head lines (defaults first), then every case with its verdict, the level it rests on, its errors, its notes apart from them, and where each expected cell comes from. */
function Run({ run }) {
  const t = useT();
  return (
    <>
      <section className="card nq-run" aria-labelledby="cc-head">
        <h2 id="cc-head">{runTitle(run)}</h2>
        {headLines(run).map((line) => <p key={line.key} className={line.warn ? "small nq-warn" : line.muted ? "muted small" : "small"}>{line.text}</p>)}
        {run.moved && <p className="small nq-warn">{t("cases.moved")}</p>}
        {mappingLines(run).map((line) => <p key={line.key} className={line.warn ? "small nq-warn" : "muted small"}>{line.text}</p>)}
        <p className="muted small">{t("cases.ran", { who: run.run_by ?? "", at: run.run_at })}</p>
      </section>
      <ul className="nq-list">
        {run.verdicts.map((v) => (
          <li key={v.id} className="card nq-item">
            <p className="nq-question">{v.id} · {v.purpose}</p>
            <p className="nq-expect muted small">{t("cases.cites", { ids: v.requirements.join(", "), version: v.version ?? "—" })}</p>
            <div className="nq-result">
              <span className={`nq-chip nq-${chipOf(v.verdict)}`}>{verdictWord(v.verdict)}</span>
              <p className={v.drafted ? "nq-line nq-warn" : "nq-line"}>{t("cases.restsOn", { level: levelWord(v.level), ids: v.rests_on.map((r) => r.clause).join(", ") || "—" })}</p>
              {reasonLines(v).map((line, i) => <p key={i} className="nq-line">{line}</p>)}
              {v.verdict === "needs_runs" && noRunLines(v).map((line, i) => <p key={`r${i}`} className="nq-line nq-warn">{line}</p>)}
              {noteLines(v).map((line, i) => <p key={`n${i}`} className="nq-line muted small">{line}</p>)}
              {v.cells.map((c, i) => <p key={`c${i}`} className={c.source === "default" ? "nq-line nq-warn" : "nq-line"}>{c.cell} · {sourceWord(c.source)}{c.by.length ? ` (${c.by.join(", ")})` : ""}</p>)}
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}

/** The last set the AI drafted (case_drafter.py): its head lines (defaults first), the coverage report with code's count beside the AI's claim, the cases it
 * refused, and every case with its method, the sources it cites, the errors code found in it and where each expected cell comes from. Level drafted
 * throughout: a person rules on each case. */
function DraftedSet({ set }) {
  const t = useT();
  return (
    <>
      <section className="card nq-run" aria-labelledby="cc-set">
        <h2 id="cc-set">{t("cases.set.title", { name: set.dataset ?? set.document_name ?? "" })}</h2>
        {setHeadLines(set).map((line) => <p key={line.key} className={line.warn ? "small nq-warn" : "small"}>{line.text}</p>)}
        {coverageLines(set).map((line) => <p key={line.key} className={line.warn ? "small nq-warn" : "muted small"}>{line.text}</p>)}
        {!set.current && <p className="small nq-warn">{t("cases.set.stale")}</p>}
        {set.refused.length > 0 && (
          <details>
            <summary className="small">{t("cases.set.refused", { count: set.refused.length })}</summary>
            {set.refused.map((r, i) => <p key={i} className="nq-line small">{r.reason}</p>)}
          </details>
        )}
        <p className="muted small">{t("cases.ran", { who: set.by ?? "", at: set.at })}</p>
      </section>
      <ul className="nq-list">
        {set.cases.map((c) => (
          <li key={c.id} className="card nq-item">
            <p className="nq-question">{c.id} · {c.purpose}</p>
            <p className="nq-expect muted small">{t("cases.set.method", { method: c.method })} · {t("cases.set.sources", { ids: c.sources.join(", ") || "—" })}</p>
            <div className="nq-result">
              {c.verdict && <span className={`nq-chip nq-${chipOf(c.verdict)}`}>{verdictWord(c.verdict)}</span>}
              <p className="nq-line nq-warn">{t("cases.restsOn", { level: levelWord(c.level), ids: c.clauses.join(", ") })}</p>
              {c.steps.map((step, i) => <p key={`s${i}`} className="nq-line muted small">{step}</p>)}
              {c.errors.map((e, i) => <p key={`e${i}`} className="nq-line nq-warn">{e.says}</p>)}
              {(c.notes ?? []).map((n, i) => <p key={`n${i}`} className="nq-line muted small">{n.says}</p>)}
              {c.expected.map((cell, i) => <p key={`c${i}`} className={cell.label === "default" || !cell.label ? "nq-line nq-warn" : "nq-line"}>{cellLine(cell)}</p>)}
              {c.to_be_confirmed.length > 0 && <p className="nq-line small">{t("cases.set.toConfirm", { said: c.to_be_confirmed.join("; ") })}</p>}
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}

/** Change reach (case_reach.py): which cases of the last run's set the document's current version affects, and why. Asked for, not run on its own. */
function Reach({ run }) {
  const t = useT();
  const [reach, setReach] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ask = async () => {
    setBusy(true);
    setError("");
    try {
      setReach(await getChangeReach(run.document, run.cases_dataset));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="card nq-run" aria-labelledby="cc-reach">
      <h2 id="cc-reach">{t("questions.reach.title")}</h2>
      <p className="nq-plan">{t("questions.reach.plan")}</p>
      <button type="button" onClick={ask} disabled={busy}>{t("questions.reach.button")}</button>
      {error && <p className="error" role="alert">{error}</p>}
      {reach && reachLines(reach).map((line, i) => <p key={i} className="small">{line}</p>)}
      {reach && (
        <ul className="nq-list">
          {reach.affected.map((a) => (
            <li key={a.id} className="nq-line">{a.id} · {reachWord(a.label)}: {reachWhy(a).join("; ")}</li>
          ))}
          {cannotTellLines(reach).map((line) => <li key={line} className="nq-line nq-warn">{line}</li>)}
        </ul>
      )}
    </section>
  );
}
