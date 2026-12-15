import React, { useState } from "react";
import { decideMemory, editMemory, getMemory, getMemoryItem, getThreads, proposeMemory, setMemorySwitch } from "./api.js";
import { useAuth } from "./Auth.jsx";
import { canBuild } from "./authModel.js";
import { timeText } from "./format.js";
import { t, useT } from "./i18n/index.js";
import { actionsFor, againstForm, countsText, decisionPayload, ELEMENT_KINDS, groups, logLine, rivalOf, stateText } from "./memoryModel.js";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";

/** The words of an item with the label the model's words carry. */
const Words = ({ words }) => (
  <>
    {words.text} {words.from_model && <span className="chip small">{t("memory.fromModel")}</span>}
  </>
);

/** One item: its words, its state, what is offered to this person, the document form a confirmation needs and the change log. */
function Item({ item, builder, onChange }) {
  useT();
  const [open, setOpen] = useState(null);   // "confirm" | "replace" | "edit" | "history"
  const [form, setForm] = useState(() => againstForm(item));
  const [text, setText] = useState(item.text);
  const [log, setLog] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (call) => {
    setBusy(true);
    setError("");
    try {
      await call();
      setOpen(null);
      onChange();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const decide = (decision) => {
    const body = decisionPayload(item, decision, form);
    if (!body) { setError(t("memory.needDocument")); return; }
    run(() => decideMemory(body));
  };
  const history = async () => {
    setOpen(open === "history" ? null : "history");
    if (!log) setLog((await getMemoryItem(item.id)).log);
  };
  const actions = actionsFor(item, builder);
  const rival = rivalOf(item);
  const needsDocument = open === "confirm" || open === "replace";
  return (
    <li className="card" aria-label={item.about}>
      <p><strong>{t(`memory.kind.${item.kind}`)}</strong> · {item.about}</p>
      <p><Words words={item} /> {item.scoped && <span className="chip small">{t("memory.scoped")}</span>} {item.needs_rewording && <span className="chip small">{t("memory.needsRewording")}</span>}</p>
      <p className="muted small">{stateText(item)} · {t("memory.proposedBy", { who: item.proposed_by })} · {timeText(item.confirmed_at ?? item.proposed_at)}</p>
      {rival && <p className="muted small">{t("memory.conflictWith")} <Words words={rival} /></p>}
      <div className="ap-actions">
        {actions.includes("confirm") && <button className="primary" type="button" disabled={busy} onClick={() => setOpen("confirm")}>{t("memory.action.confirm")}</button>}
        {actions.includes("replace") && <button className="primary" type="button" disabled={busy} onClick={() => setOpen("replace")}>{t("memory.action.replace")}</button>}
        {actions.includes("keep") && <button className="secondary" type="button" disabled={busy} onClick={() => decide("keep")}>{t("memory.action.keep")}</button>}
        {actions.includes("reject") && <button className="secondary" type="button" disabled={busy} onClick={() => decide("reject")}>{t("memory.action.reject")}</button>}
        {actions.includes("edit") && <button className="secondary" type="button" disabled={busy} onClick={() => setOpen("edit")}>{t("memory.action.edit")}</button>}
        <button className="plain" type="button" onClick={history}>{t("memory.action.history")}</button>
      </div>
      {needsDocument && (
        <div className="form-row">
          <label>{t("memory.against.kind")}
            <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              {ELEMENT_KINDS.map((k) => <option key={k} value={k}>{t(`memory.against.kind.${k}`)}</option>)}
            </select>
          </label>
          <label>{t("memory.against.name")}<input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
          <label>{t("memory.against.version")}<input value={form.version} inputMode="numeric" onChange={(e) => setForm({ ...form, version: e.target.value })} /></label>
          <button className="primary" type="button" disabled={busy} onClick={() => decide(open)}>{t("memory.action.confirm")}</button>
        </div>
      )}
      {open === "edit" && (
        <div className="form-row">
          <textarea value={text} rows={3} onChange={(e) => setText(e.target.value)} aria-label={t("memory.action.edit")} />
          <p className="muted small">{t("memory.editNote")}</p>
          <button className="primary" type="button" disabled={busy || !text.trim() || text === item.text} onClick={() => run(() => editMemory(item, { text }))}>{t("memory.action.save")}</button>
          <button className="secondary" type="button" onClick={() => setOpen(null)}>{t("memory.action.cancel")}</button>
        </div>
      )}
      {open === "history" && log && (
        <ul className="plain small">
          {log.map((e, i) => (
            <li key={i}>
              {logLine(e)} · {timeText(e.at)}
              {e.action === "edited" && e.before && e.after && <div><div>{t("memory.log.before")}: <Words words={e.before} /></div><div>{t("memory.log.after")}: <Words words={e.after} /></div></div>}
            </li>
          ))}
        </ul>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </li>
  );
}

/** Proposing: one of this person's own conversations, and the model's candidates from it. */
function Propose({ onDone }) {
  useT();
  const [threads] = useLoad(() => getThreads().then((list) => list.filter((x) => x.mine), () => []), []);
  const [thread, setThread] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const go = async () => {
    setBusy(true);
    setError("");
    try {
      const made = await proposeMemory(Number(thread));
      setNote(made.items.length ? t("memory.propose.done", { n: made.items.length }) : t("memory.propose.none"));
      onDone();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const mine = threads.data ?? [];
  if (!mine.length) return null;
  return (
    <section className="card" aria-label={t("memory.propose.label")}>
      <h2 className="caption">{t("memory.propose.label")}</h2>
      <div className="form-row">
        <select value={thread} onChange={(e) => setThread(e.target.value)} aria-label={t("memory.propose.pick")}>
          <option value="">{t("memory.propose.pick")}</option>
          {mine.map((x) => <option key={x.id} value={x.id}>{x.question}</option>)}
        </select>
        <button className="primary" type="button" disabled={busy || !thread} onClick={go}>{t("memory.propose.button")}</button>
      </div>
      {note && <p className="ok" role="status">{note}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

/** The memory page (#/memory): this person's switch, the counts, the notes to check, the held ones, the confirmed ones, and proposing from a conversation. */
export function MemoryPage() {
  useT();
  const builder = canBuild(useAuth().user);
  const [state, reload] = useLoad(getMemory, []);
  const [error, setError] = useState("");
  const listing = state.data;
  const by = groups(listing?.items ?? []);
  const toggle = async () => {
    setError("");
    try {
      await setMemorySwitch(!listing.enabled);
    } catch (e) {
      setError(e.message);
    }
    reload();
  };
  const section = (key, items) => items.length > 0 && (
    <section key={key} aria-label={t(`memory.section.${key}`)}>
      <h2 className="caption">{t(`memory.section.${key}`)}</h2>
      <ul className="ap-list">{items.map((i) => <Item key={`${i.id}@${i.version}`} item={i} builder={builder} onChange={reload} />)}</ul>
    </section>
  );
  return (
    <main className="page">
      <PageHeader title={t("memory.title")} sub={t("memory.sub")} />
      {(error || state.status === "error") && <p className="error" role="alert">{error || state.error}</p>}
      {state.status === "loading" && !listing && <p className="muted">{t("memory.loading")}</p>}
      {listing && (
        <>
          <p role="status">{listing.enabled ? t("memory.switch.on") : t("memory.switch.off")} <button className="secondary" type="button" onClick={toggle}>{listing.enabled ? t("memory.switch.turnOff") : t("memory.switch.turnOn")}</button></p>
          <p className="muted small">{countsText(listing.counts)}</p>
          {listing.enabled && <Propose onDone={reload} />}
          {listing.items.length === 0 && <EmptyState icon="tasks" title={t("memory.empty.title")} text={t("memory.empty.text")} />}
          {section("candidate", by.candidate)}
          {section("conflict", by.conflict)}
          {section("confirmed", by.confirmed)}
          {section("closed", by.closed)}
        </>
      )}
    </main>
  );
}
