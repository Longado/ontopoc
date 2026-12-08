import React, { useState } from "react";
import { chooseReading, confirmRuleItem, draftRuleItems, getRuleItems, getRuleVocabularies, getTypes, proposeRuleItem } from "./api.js";
import { useAuth } from "./Auth.jsx";
import { useT } from "./i18n/index.js";
import {
  CONDITION_FIELDS, CONDITION_FORMS, GROUP, LINK_KINDS, OPS, RESULT_FIELDS, RESULT_FORMS, TIME_UNITS, choosePayload, clauseSentences, confirmPayload, itemCard,
  draftSummary, newCondition, newForm, newGuard, newResult, noFormPayload, panelActions, parseClauses, parseStates, proposalPayload, quoteOf, refusalField,
  ruleItemLine, TYPED_VOCABULARY, vocabularyOptions,
} from "./ruleItemModel.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { StatusChip } from "./ui/StatusChip.jsx";

const TONE = { drafted: "orange", validated_by_use: "blue", confirmed: "green" };
const OP_SIGN = { gt: ">", ge: "≥", lt: "<", le: "≤" };

/** The rule items citing a document (rule_items.py): for a builder the form to propose one from a quoted clause and "Draft with AI" side by side first,
 * then each item with its level, its use check, who put it forward, and confirm or pick a reading where this person may. The service decides; a refusal is
 * its own sentence. */
export function RuleItemsPanel({ doc }) {
  const t = useT();
  const user = useAuth().user;
  const [state, reload] = useLoad(() => getRuleItems(doc.id), [doc.id]);
  const [open, setOpen] = useState(null);   // null, "propose" or "draft"
  const may = panelActions(user, doc);
  if (state.status === "error") return <p className="error">{state.error}</p>;
  if (!state.data) return <p className="muted">{t("documents.rules.loading")}</p>;
  const items = state.data.items;
  return (
    <>
      {!open && (may.propose || may.draft) && (
        <p className="ri-actions">
          {may.propose && <button type="button" className="secondary" onClick={() => setOpen("propose")}>{t("documents.rules.propose")}</button>}
          {may.draft && <button type="button" className="secondary" onClick={() => setOpen("draft")}>{t("documents.draft.button")}</button>}
        </p>
      )}
      {may.propose && open === "propose" && <ProposeForm doc={doc} items={items} onDone={reload} onClose={() => setOpen(null)} />}
      {may.draft && open === "draft" && <DraftForm document={doc.id} onDone={reload} onClose={() => setOpen(null)} />}
      {!items.length && <p className="muted">{t("documents.rules.empty")}</p>}
      {items.length > 0 && (
        <ol className="ri-list">
          {items.map((item) => <ItemCard key={item.id} item={item} user={user} onDone={reload} />)}
        </ol>
      )}
    </>
  );
}

function ItemCard({ item, user, onDone }) {
  const t = useT();
  const line = ruleItemLine(item);
  const card = itemCard(item, user);
  return (
    <li className="ri-item" id={item.id}>
      <div className="ri-head">
        <span className="muted small">{line.clause} · {line.forms}</span>
        <span className={`chip chip-${TONE[card.level.key] ?? "orange"}`} data-level={card.level.key}><span className="chip-dot" aria-hidden="true" />{card.level.word}</span>
        <StatusChip state={item.state} />
      </div>
      <p>{line.says}</p>
      <p className="muted small">“{line.quote}”</p>
      {card.level.note && <p className="muted small">{card.level.note}</p>}
      <p className="small" data-check={card.useCheck.status}>{card.useCheck.word}</p>
      {card.useCheck.lines.length > 0 && (
        <ul className="ri-checks small">
          {card.useCheck.lines.map((l) => <li key={l.key} className={l.ok ? "" : "warn"}>{l.says}{l.why && <span className="block muted">{l.why}</span>}</li>)}
        </ul>
      )}
      <p className="muted small">{[card.proposedBy, card.confirmedBy, card.whoCanConfirm].filter(Boolean).join(" · ")}</p>
      {line.drafted && <p className="muted small">{line.drafted}</p>}
      {line.reason && <p className="warn small">{line.reason}</p>}
      {card.problems.length > 0 && <ul className="ri-checks small warn">{card.problems.map((p) => <li key={p}>{p}</li>)}</ul>}
      {line.questions.length > 0 && !card.confirm.may && <><p className="small">{t("documents.rules.questions")}</p><ul className="ri-checks small">{line.questions.map((q) => <li key={q}>{q}</li>)}</ul></>}
      {card.twins > 0 && <p className="warn small">{t("documents.rules.twins", { count: card.twins })}</p>}
      {card.readings.length > 0 && <Readings item={item} card={card} onDone={onDone} />}
      {item.state !== "confirmed" && <Confirm item={item} card={card} onDone={onDone} />}
    </li>
  );
}

/** The written readings of a sentence: each as the service says it, the one picked marked with who picked it, and a button for a builder. */
function Readings({ item, card, onDone }) {
  const t = useT();
  const [busy, setBusy] = useState(-1);
  const [error, setError] = useState("");
  const pick = async (n) => {
    setBusy(n);
    setError("");
    try {
      await chooseReading(choosePayload(item, n));
      onDone();
    } catch (err) {
      setError(err.message);
    }
    setBusy(-1);
  };
  return (
    <div className="ri-readings">
      {card.picked && <p className="ok small">{card.picked}</p>}
      <ol>
        {card.readings.map((r) => (
          <li key={r.n} className={r.chosen ? "on" : ""}>
            <strong>{r.label}</strong> <span className="muted small">{r.forms}</span>
            <p className="small">{r.says}</p>
            {card.mayPick && !r.chosen && <button type="button" className="plain" disabled={busy >= 0} onClick={() => pick(r.n)}>{busy === r.n ? t("documents.rules.picking") : card.pickLabel}</button>}
          </li>
        ))}
      </ol>
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}

/** Confirm, for whoever the service says may (never the one who put it forward, never with a token), after ticking each open question; else why not. */
function Confirm({ item, card, onDone }) {
  const t = useT();
  const [answered, setAnswered] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!card.confirm.may) return card.confirm.why ? <p className="muted small" data-why="confirm">{card.confirm.why}</p> : null;
  const payload = confirmPayload(item, answered);
  const go = async () => {
    setBusy(true);
    setError("");
    try {
      await confirmRuleItem(payload);
      onDone();
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  };
  return (
    <div className="ri-confirm">
      {card.confirm.questions.map((q) => (
        <label key={q.key} className="check small">
          <input type="checkbox" checked={answered.includes(q.key)} onChange={(e) => setAnswered(e.target.checked ? [...answered, q.key] : answered.filter((k) => k !== q.key))} /> {q.says}
        </label>
      ))}
      {error && <p className="error" role="alert">{error}</p>}
      <button type="button" className="secondary" disabled={!payload || busy} onClick={go}>{busy ? t("documents.rules.confirming") : t("documents.rules.confirm")}</button>
    </div>
  );
}

// --- "Draft with AI" (rule_drafter.py) ---------------------------------------------------------------------------------------------------------------------

/** The clause numbers, and the vocabulary and state map when the document's items do not name them yet. The vocabulary is picked from the confirmed vocabulary
 * types the service lists (or left to the service: the document's items' one, or the only one there is), or typed by name. What is sent to the model is said
 * before anything is sent; the outcome is the service's own count, the model's words shown as the model's. */
function DraftForm({ document, onDone, onClose }) {
  const t = useT();
  const [clauses, setClauses] = useState("");
  const [listed] = useLoad(getRuleVocabularies, []);
  const [picked, setPicked] = useState("");   // "" leaves it to the service; TYPED_VOCABULARY: the name typed below
  const [typed, setTyped] = useState("");
  const vocabulary = picked === TYPED_VOCABULARY ? typed : picked;
  const [states, setStates] = useState("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState({ error: "", result: null });
  const go = async (e) => {
    e.preventDefault();
    setBusy(true);
    setSaid({ error: "", result: null });
    try {
      const result = await draftRuleItems(document, parseClauses(clauses), vocabulary.trim(), parseStates(states));
      setSaid({ error: "", result: draftSummary(result) });
      onDone();
    } catch (err) {
      setSaid({ error: err.message, result: null });
    }
    setBusy(false);
  };
  return (
    <form className="card doc-upload" onSubmit={go}>
      <h2 className="section">{t("documents.draft.title")}</h2>
      <p className="muted small">{t("documents.draft.sent")}</p>
      <label className="field"><span>{t("documents.draft.clauses")}</span>
        <input value={clauses} placeholder={t("documents.draft.clausesHint")} onChange={(e) => setClauses(e.target.value)} /></label>
      <label className="field"><span>{t("documents.draft.vocabulary")}</span>
        <Select label={t("documents.draft.vocabulary")} value={picked} onChange={setPicked}>
          <option value="">{t("documents.draft.vocabularyAuto")}</option>
          {vocabularyOptions(listed.data).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </Select></label>
      {picked === TYPED_VOCABULARY && <label className="field"><span>{t("documents.draft.vocabularyName")}</span><input value={typed} onChange={(e) => setTyped(e.target.value)} /></label>}
      <label className="field"><span>{t("documents.draft.states")}</span><input value={states} onChange={(e) => setStates(e.target.value)} /></label>
      <p className="muted small">{t("documents.draft.basisHint")}</p>
      <div className="ri-actions">
        <button type="submit" className="primary" disabled={busy || !parseClauses(clauses).length}>{busy ? t("documents.draft.busy") : t("documents.draft.button")}</button>
        <button type="button" className="plain" onClick={onClose}>{t("documents.form.cancel")}</button>
      </div>
      {said.error && <p className="error">{said.error}</p>}
      {said.result && (
        <>
          <p className="small">{said.result.head}</p>
          {said.result.used && <p className="muted small">{said.result.used}</p>}
          <ul>{said.result.notes.map((n, i) => <li key={i} className="small">{n.text}{n.fromModel && <span className="muted"> ({t("documents.draft.fromModel")})</span>}</li>)}</ul>
        </>
      )}
    </form>
  );
}

// --- the propose form ------------------------------------------------------------------------------------------------------------------------------------

function Refused({ at, field }) {
  return at.field === field ? <p className="error small" role="alert">{at.message}</p> : null;
}

/** Pick a clause (a paragraph, then a sentence, the quote word for word), then fill the catalogue's fields. The service's refusal shows at the field it is
 * about; a sentence that fits no form is raised as a question instead. */
function ProposeForm({ doc, items, onDone, onClose }) {
  const t = useT();
  const [form, setForm] = useState(() => newForm(doc.id));
  const [types] = useLoad(getTypes, []);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState({ field: "", message: "", done: "" });
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const passage = doc.passages.find((p) => p.id === form.passage);
  const others = items.map((i) => ({ value: i.id, label: `${i.clause ?? i.id} · ${i.says}`.slice(0, 90) }));
  const send = async (payload, done) => {
    setBusy(true);
    setSaid({ field: "", message: "", done: "" });
    try {
      await proposeRuleItem(payload);
      setSaid({ field: "", message: "", done });
      setNote("");
      onDone();
    } catch (err) {
      setSaid({ field: refusalField(err.message, form), message: err.message, done: "" });
    }
    setBusy(false);
  };
  const typeNames = (types.data ?? []).map((ty) => ty.english_name ?? ty.id).filter(Boolean);
  const rowError = (section, n) => (said.field === `${section}.${n}` ? said.message : "");
  return (
    <form className="card ri-form" onSubmit={(e) => { e.preventDefault(); send(proposalPayload(form), t("documents.form.done")); }}>
      <h2 className="section">{t("documents.form.title")}</h2>
      <datalist id="ri-types">{typeNames.map((n) => <option key={n} value={n} />)}</datalist>
      {types.status === "error" && <p className="error small" role="alert">{t("documents.form.typesFailed", { error: types.error })}</p>}
      <Refused at={said} field="form" />
      <div className="ri-grid">
        <label className="field"><span className="caption">{t("documents.form.passage")}</span>
          <select value={form.passage} onChange={(e) => set({ passage: e.target.value, quote: "" })}>
            <option value="">{t("documents.form.pickPassage")}</option>
            {doc.passages.map((p) => <option key={p.id} value={p.id}>{`${p.where}: ${p.text}`.slice(0, 80)}</option>)}
          </select>
        </label>
        {passage && (
          <label className="field"><span className="caption">{t("documents.form.sentence")}</span>
            <select value="" onChange={(e) => e.target.value && set({ quote: quoteOf(e.target.value) })}>
              <option value="">{t("documents.form.pickSentence")}</option>
              {clauseSentences(passage.text).map((s) => <option key={s} value={s}>{s.slice(0, 100)}</option>)}
            </select>
          </label>
        )}
      </div>
      <label className="field"><span className="caption">{t("documents.form.quote")}</span>
        <textarea rows={2} value={form.quote} onChange={(e) => set({ quote: e.target.value })} />
      </label>
      <Refused at={said} field="quote" />
      <div className="ri-grid">
        <label className="field"><span className="caption">{t("documents.form.suffix")}</span><input value={form.suffix} maxLength={8} onChange={(e) => set({ suffix: e.target.value })} title={t("documents.form.suffixHint")} /></label>
        <label className="field"><span className="caption">{t("documents.form.vocabulary")}</span><input list="ri-types" value={form.vocabulary} onChange={(e) => set({ vocabulary: e.target.value })} /></label>
        <label className="field"><span className="caption">{t("documents.form.statesType")}</span><input list="ri-types" value={form.statesType} onChange={(e) => set({ statesType: e.target.value })} /></label>
        <label className="field"><span className="caption">{t("documents.form.statesColumn")}</span><input value={form.statesColumn} onChange={(e) => set({ statesColumn: e.target.value })} /></label>
      </div>
      <Refused at={said} field="suffix" />
      <Refused at={said} field="vocabulary" />
      <Refused at={said} field="states" />
      <div className="ri-grid">
        <label className="field"><span className="caption">{t("documents.form.kind")}</span>
          <select value={form.kind} onChange={(e) => set({ kind: e.target.value })}>
            {["state", "event"].map((k) => <option key={k} value={k}>{t(`documents.form.kind.${k}`)}</option>)}
          </select>
        </label>
        <label className="field"><span className="caption">{t("documents.form.start")}</span><input value={form.start} onChange={(e) => set({ start: e.target.value })} /></label>
      </div>
      <Refused at={said} field="kind" />
      <Refused at={said} field="start" />

      <fieldset className="ri-set">
        <legend>{t("documents.form.conditions")}</legend>
        <HowPicker how={form.how} onChange={(how) => set({ how })} />
        <Refused at={said} field="when" />
        {form.conditions.map((c, n) => (
          <Row key={n} onRemove={() => set({ conditions: form.conditions.filter((_, k) => k !== n) })} error={rowError("when", n)}>
            <ConditionEditor row={c} forms={[...CONDITION_FORMS, GROUP]} items={others} onChange={(row) => set({ conditions: form.conditions.map((x, k) => (k === n ? row : x)) })} />
          </Row>
        ))}
        <button type="button" className="plain" onClick={() => set({ conditions: [...form.conditions, newCondition("value")] })}>{t("documents.form.addCondition")}</button>
      </fieldset>

      <fieldset className="ri-set">
        <legend>{t("documents.form.results")}</legend>
        <label className="check small"><input type="checkbox" checked={form.ordered} onChange={(e) => set({ ordered: e.target.checked })} /> {t("documents.form.ordered")}</label>
        <Refused at={said} field="then" />
        {form.results.map((r, n) => (
          <Row key={n} onRemove={() => set({ results: form.results.filter((_, k) => k !== n) })} error={rowError("then", n)}>
            <ResultEditor row={r} items={others} onChange={(row) => set({ results: form.results.map((x, k) => (k === n ? row : x)) })} />
          </Row>
        ))}
        <button type="button" className="plain" onClick={() => set({ results: [...form.results, newResult("set")] })}>{t("documents.form.addResult")}</button>
      </fieldset>

      <fieldset className="ri-set">
        <legend>{t("documents.form.links")}</legend>
        <Refused at={said} field="links" />
        {form.links.map((l, n) => (
          <Row key={n} onRemove={() => set({ links: form.links.filter((_, k) => k !== n) })} error={rowError("links", n)}>
            <div className="ri-fields">
              <Pick label={t("documents.form.field.kind")} value={l.kind} options={LINK_KINDS.map((k) => ({ value: k, label: k }))} onChange={(kind) => set({ links: form.links.map((x, k) => (k === n ? { ...x, kind } : x)) })} />
              <Pick label={t("documents.form.field.item")} value={l.to} options={others} empty={t("documents.form.pickItem")} onChange={(to) => set({ links: form.links.map((x, k) => (k === n ? { ...x, to } : x)) })} />
              {l.kind === "uses" && <Text label={t("documents.form.field.state")} value={l.state} onChange={(state) => set({ links: form.links.map((x, k) => (k === n ? { ...x, state } : x)) })} />}
            </div>
          </Row>
        ))}
        <button type="button" className="plain" onClick={() => set({ links: [...form.links, { kind: "verifies", to: "", state: "" }] })}>{t("documents.form.addLink")}</button>
      </fieldset>

      {said.done && <p className="ok" role="status">{said.done}</p>}
      <div className="ri-actions">
        <button className="primary" disabled={busy || !form.passage || !form.quote.trim()}>{busy ? t("documents.form.sending") : t("documents.form.send")}</button>
        <button type="button" className="plain" onClick={onClose}>{t("documents.form.cancel")}</button>
      </div>
      <div className="ri-noform">
        <label className="field"><span className="caption">{t("documents.form.noForm.title")} {t("documents.form.noForm.note")}</span>
          <input value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} />
        </label>
        <button type="button" className="secondary" disabled={busy || !form.passage || !noFormPayload(form, note)} onClick={() => send(noFormPayload(form, note), t("documents.form.noForm.done"))}>{t("documents.form.noForm.send")}</button>
      </div>
    </form>
  );
}

function Row({ children, onRemove, error }) {
  const t = useT();
  return (
    <div className={`ri-row${error ? " refused" : ""}`}>
      {children}
      <button type="button" className="plain danger" onClick={onRemove}>{t("documents.form.remove")}</button>
      {error && <p className="error small" role="alert">{error}</p>}
    </div>
  );
}

function HowPicker({ how, onChange }) {
  const t = useT();
  return (
    <select className="ri-how" value={how} onChange={(e) => onChange(e.target.value)} aria-label={t("documents.form.form")}>
      {["all", "any"].map((h) => <option key={h} value={h}>{t(`documents.form.how.${h}`)}</option>)}
    </select>
  );
}

function Pick({ label, value, options, onChange, empty }) {
  return (
    <label className="field"><span className="caption">{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {empty !== undefined && <option value="">{empty}</option>}
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </label>
  );
}

function Text({ label, value, onChange, optional }) {
  const t = useT();
  return (
    <label className="field"><span className="caption">{label}{optional ? ` (${t("documents.form.optional")})` : ""}</span>
      <input value={value ?? ""} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}

function Time({ label, value, onChange, optional }) {
  const t = useT();
  return (
    <div className="ri-time">
      <Text label={label} value={value.value} optional={optional} onChange={(v) => onChange({ ...value, value: v })} />
      <label className="field"><span className="caption">{t("documents.form.field.unit")}</span>
        <select value={value.unit} onChange={(e) => onChange({ ...value, unit: e.target.value })}>{TIME_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}</select>
      </label>
    </div>
  );
}

/** One field of a condition or a result, by its type (ruleItemModel's CONDITION_FIELDS / RESULT_FIELDS). */
function Field({ f, row, onChange, items }) {
  const t = useT();
  const label = t(`documents.form.field.${f.name}`);
  const set = (v) => onChange({ ...row, [f.name]: v });
  if (f.type === "op") return <Pick label={label} value={row.op} options={OPS.map((o) => ({ value: o, label: `${OP_SIGN[o]} (${o})` }))} onChange={set} />;
  if (f.type === "time") return <Time label={label} value={row[f.name]} optional={f.optional} onChange={set} />;
  if (f.type === "item") return <Pick label={label} value={row.item} options={items} empty={t("documents.form.pickItem")} onChange={set} />;
  if (f.type === "condition" || f.type === "edge") {
    return (
      <div className="ri-inner"><span className="caption">{label}</span>
        <ConditionEditor row={row[f.name]} forms={f.type === "edge" ? ["edge"] : CONDITION_FORMS} items={items} onChange={set} />
      </div>
    );
  }
  if (f.type === "bound") {
    return (
      <div className="ri-time">
        <Pick label={t("documents.form.field.bound")} value={row.bound} options={["at_least", "at_most"].map((b) => ({ value: b, label: t(`documents.form.field.${b}`) }))} onChange={(bound) => onChange({ ...row, bound })} />
        <Time label={t("documents.form.field.value")} value={row.time} onChange={(time) => onChange({ ...row, time })} />
      </div>
    );
  }
  if (f.type === "guard") {
    const g = row[f.name];
    return (
      <div className="ri-inner"><span className="caption">{label}{f.optional ? ` (${t("documents.form.optional")})` : ""}</span>
        {g.conditions.length > 1 && <HowPicker how={g.how} onChange={(how) => set({ ...g, how })} />}
        {g.conditions.map((c, n) => (
          <Row key={n} onRemove={() => set({ ...g, conditions: g.conditions.filter((_, k) => k !== n) })}>
            <ConditionEditor row={c} forms={CONDITION_FORMS} items={items} onChange={(x) => set({ ...g, conditions: g.conditions.map((y, k) => (k === n ? x : y)) })} />
          </Row>
        ))}
        <button type="button" className="plain" onClick={() => set(g.conditions.length ? { ...g, conditions: [...g.conditions, newCondition("value")] } : newGuard())}>{t("documents.form.addCondition")}</button>
      </div>
    );
  }
  return <Text label={label} value={row[f.name]} optional={f.optional} onChange={set} />;
}

function ConditionEditor({ row, forms, items, onChange }) {
  const t = useT();
  const pickForm = (form) => onChange(newCondition(form));
  return (
    <div className="ri-fields">
      <Pick label={t("documents.form.form")} value={row.form} options={forms.map((f) => ({ value: f, label: f === GROUP ? t("documents.form.group") : f }))} onChange={pickForm} />
      {row.form === GROUP ? (
        <div className="ri-inner">
          <HowPicker how={row.how} onChange={(how) => onChange({ ...row, how })} />
          {row.conditions.map((c, n) => (
            <Row key={n} onRemove={() => onChange({ ...row, conditions: row.conditions.filter((_, k) => k !== n) })}>
              <ConditionEditor row={c} forms={CONDITION_FORMS} items={items} onChange={(x) => onChange({ ...row, conditions: row.conditions.map((y, k) => (k === n ? x : y)) })} />
            </Row>
          ))}
          <button type="button" className="plain" onClick={() => onChange({ ...row, conditions: [...row.conditions, newCondition("value")] })}>{t("documents.form.addCondition")}</button>
        </div>
      ) : (CONDITION_FIELDS[row.form] ?? []).map((f) => <Field key={f.name} f={f} row={row} items={items} onChange={onChange} />)}
    </div>
  );
}

function ResultEditor({ row, items, onChange }) {
  const t = useT();
  return (
    <div className="ri-fields">
      <Pick label={t("documents.form.form")} value={row.form} options={RESULT_FORMS.map((f) => ({ value: f, label: f }))} onChange={(form) => onChange(newResult(form))} />
      {(RESULT_FIELDS[row.form] ?? []).map((f) => <Field key={f.name} f={f} row={row} items={items} onChange={onChange} />)}
    </div>
  );
}
