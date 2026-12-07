import React, { useState } from "react";
import { getQuestions, ruleQuestion } from "./api.js";
import { useT } from "./i18n/index.js";
import { byOwner, optionsOf, reopenedOf, rerunLines, rulePayload, rulingLine, sourceWord, statementOf, statusWord } from "./questionModel.js";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import "./needed.css";

/** Questions to rule on (question_queue.py): open first, grouped by owner; an open one takes an option and a one-line reason. The service decides what each
 * person sees and refuses a ruling that is not a builder's. */
export function QuestionsPage() {
  const t = useT();
  const [state, reload] = useLoad(getQuestions, []);
  const data = state.data;
  return (
    <main className="page needed">
      <PageHeader title={t("questions.title")} sub={t("questions.sub")} />
      <p className="muted small">{t("questions.limit")}</p>
      {state.status === "error" && <p className="error" role="alert">{state.error}</p>}
      {state.status === "loading" && !data && <p className="muted">{t("questions.loading")}</p>}
      {data && rerunLines(data).map((line, i) => <p key={i} className="nq-line nq-warn">{line}</p>)}
      {data && !data.questions.length && <EmptyState icon="check-circle" title={t("questions.empty.title")} text={t("questions.empty.text")} />}
      {data && data.questions.length > 0 && (
        <>
          <p className="muted small">{t("questions.counts", data.counts)}</p>
          {byOwner(data.questions).map((g) => (
            <section key={`${g.status}/${g.owner}`} aria-label={t("questions.group", { status: statusWord(g.status), owner: g.owner ?? t("questions.noOwner") })}>
              <h2>{t("questions.group", { status: statusWord(g.status), owner: g.owner ?? t("questions.noOwner") })}</h2>
              <ul className="nq-list">{g.questions.map((q) => <Question key={q.id} q={q} onDone={reload} />)}</ul>
            </section>
          ))}
        </>
      )}
    </main>
  );
}

function Question({ q, onDone }) {
  const t = useT();
  const [option, setOption] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const payload = rulePayload(q, option, reason);
  const ruling = rulingLine(q);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await ruleQuestion(payload);
      onDone();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="card nq-item">
      <p className="nq-question">{statementOf(q)}</p>
      <p className="nq-expect muted small">{sourceWord(q.source)} · {q.document.name} · {t("questions.clauses", { clauses: q.clauses.join(", ") })}{q.cases.length ? ` · ${t("questions.cases", { cases: q.cases.join(", ") })}` : ""}</p>
      {q.reopened && <p className="nq-line nq-warn">{t("questions.reopened", { why: reopenedOf(q) })}</p>}
      {ruling && <p className="nq-line">{ruling}</p>}
      {q.status === "open" && (
        <div className="nq-result">
          {optionsOf(q).map((o) => (
            <label key={o.key} className="nq-line">
              <input type="radio" name={q.id} value={o.key} checked={option === o.key} onChange={() => setOption(o.key)} disabled={busy} /> {o.label}
            </label>
          ))}
          <label className="nq-repeats">
            <span className="caption">{t("questions.rule.reason")}</span>
            <input type="text" value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} disabled={busy} />
          </label>
          {q.source === "reading" && <p className="muted small">{t("questions.rule.reading")}</p>}
          <button className="primary" type="button" onClick={save} disabled={busy || !payload}>{busy ? t("questions.rule.busy") : t("questions.rule.button")}</button>
          {error && <p className="error" role="alert">{error}</p>}
        </div>
      )}
    </li>
  );
}
