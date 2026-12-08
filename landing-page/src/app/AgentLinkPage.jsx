import React, { useMemo, useState } from "react";
import { freshConversation } from "./assistantModel.js";
import { askQuestion, getProfileLinks } from "./api.js";
import { useT } from "./i18n/index.js";
import { expiryText, linkAskPayload, sharedEntry, stateText } from "./linkModel.js";
import { AnswerCard } from "./QaPage.jsx";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import "./profiles.css";

/** A shared agent as a person it names opens it from its link (profile_links.py): which agent, who shared it and until when, and a chat that asks through it
 * as that person, over what they may see. The token stays after the # of the address; the service checks it on every question, and tells anyone it does not
 * name what it tells of a link that is not there. */
export function AgentLinkPage({ token }) {
  const t = useT();
  const [state] = useLoad(getProfileLinks, []);
  const entry = sharedEntry(state.data, token);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [records, setRecords] = useState([]);
  const conversation = useMemo(freshConversation, [token]);   // W5: a follow-up in the link chat is read against its last questions
  const ask = async (e) => {
    e.preventDefault();
    const q = question.trim();
    if (!q || busy) return;
    setBusy(true);
    setError("");
    try {
      const record = await askQuestion(q, linkAskPayload(q, token, conversation));
      setRecords((rs) => [...rs, { q, record }]);
      setQuestion("");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <main className="page profiles">
      <PageHeader title={entry?.profile_name ?? t("profiles.link.title")}
        sub={entry ? `${t("profiles.link.from", { name: entry.published_by })} · ${expiryText(entry)}` : undefined} />
      {state.status === "error" && <p className="error" role="alert">{state.error}</p>}
      {state.status === "loading" && <p className="muted">{t("profiles.link.loading")}</p>}
      {state.data && !entry && <EmptyState icon="bot" title={t("profiles.link.notFound")} />}
      {entry && entry.state !== "active" && <p className="warn">{stateText(entry.state)}</p>}
      {entry && entry.state === "active" && (
        <section className="card ap-test" aria-label={entry.profile_name}>
          <p className="muted small">{t("profiles.link.sub")}</p>
          {records.map(({ q, record }, i) => (
            <div key={i}>
              <p><strong>{q}</strong></p>
              <AnswerCard record={record} />
            </div>
          ))}
          <form onSubmit={ask}>
            <input type="text" value={question} maxLength={300} disabled={busy} placeholder={t("profiles.link.placeholder")} aria-label={t("profiles.link.placeholder")}
              onChange={(e) => setQuestion(e.target.value)} />
            <button className="primary" type="submit" disabled={busy || !question.trim()}>{busy ? t("profiles.test.asking") : t("profiles.test.ask")}</button>
          </form>
          {error && <p className="error" role="alert">{error}</p>}
        </section>
      )}
    </main>
  );
}
