import React, { useState } from "react";
import { getCaseCheck, getChangeReach, getDatasets, getDocuments, runCaseCheck } from "./api.js";
import { useT } from "./i18n/index.js";
import { headLines, levelWord, mappingLines, noteLines, reasonLines, runPayload, sourceWord, verdictWord } from "./caseCheckModel.js";
import { cannotTellLines, reachLines, reachWhy, reachWord } from "./questionModel.js";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import "./needed.css";

/** Case check (case_check.py): pick a requirement document, a case set and the executed records (both uploaded as datasets), run the check, and read the
 * verdict of each case with its reasons. Builders and admins whom no rule limits; the service refuses anyone else and says why. */
export function CaseCheckPage() {
  const t = useT();
  const [state, reload] = useLoad(() => getCaseCheck(), []);
  const run = state.data?.run;
  return (
    <main className="page needed">
      <PageHeader title={t("cases.title")} sub={t("cases.sub")} />
      {state.status === "error" && <p className="error" role="alert">{state.error}</p>}
      {state.status === "loading" && !state.data && <p className="muted">{t("cases.loading")}</p>}
      {state.data && (
        <>
          <RunBox onDone={reload} />
          {!run && <EmptyState icon="check-circle" title={t("cases.empty.title")} text={t("cases.empty.text")} />}
          {run && <Reach run={run} />}
          {run && <Run run={run} />}
        </>
      )}
    </main>
  );
}

/** Which document, which case set and which records; the button. */
function RunBox({ onDone }) {
  const t = useT();
  const [docs] = useLoad(getDocuments, []);
  const [sets] = useLoad(getDatasets, []);
  const [form, setForm] = useState({ document: "", cases: "", records: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const payload = runPayload(form);
  const start = async () => {
    setBusy(true);
    setError("");
    try {
      await runCaseCheck(payload);
      onDone();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const pick = (field, label, options) => (
    <label className="nq-repeats">
      <span className="caption">{label}</span>
      <select value={form[field]} onChange={(e) => setForm({ ...form, [field]: e.target.value })} disabled={busy}>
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
        <button className="primary" type="button" onClick={start} disabled={busy || !payload}>{t("cases.run.button")}</button>
      </div>
      {busy && <p className="muted small" role="status">{t("cases.run.running")}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

/** The last run: the head lines (defaults first), then every case with its verdict, the level it rests on, its errors, its notes apart from them, and where each expected cell comes from. */
function Run({ run }) {
  const t = useT();
  return (
    <>
      <section className="card nq-run" aria-labelledby="cc-head">
        <h2 id="cc-head">{t("cases.head.title", { name: run.document_name ?? run.document, cases: run.cases_dataset, records: run.records_dataset })}</h2>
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
              <span className={`nq-chip nq-${v.verdict === "fails" ? "differs" : v.verdict}`}>{verdictWord(v.verdict)}</span>
              <p className={v.drafted ? "nq-line nq-warn" : "nq-line"}>{t("cases.restsOn", { level: levelWord(v.level), ids: v.rests_on.map((r) => r.clause).join(", ") || "—" })}</p>
              {reasonLines(v).map((line, i) => <p key={i} className="nq-line">{line}</p>)}
              {noteLines(v).map((line, i) => <p key={`n${i}`} className="nq-line muted small">{line}</p>)}
              {v.cells.map((c, i) => <p key={`c${i}`} className={c.source === "default" ? "nq-line nq-warn" : "nq-line"}>{c.cell} · {sourceWord(c.source)}{c.by.length ? ` (${c.by.join(", ")})` : ""}</p>)}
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
