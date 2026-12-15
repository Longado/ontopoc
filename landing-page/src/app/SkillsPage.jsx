import React, { useState } from "react";
import { confirmSkill, getProfiles, getSkillRuns, getSkills, proposeSkill, runSkill, updateSkill } from "./api.js";
import { INPUT_KINDS, PYTHON_TYPES, POLICIES, approvedMine, canRun, editPayload, emptyForm, emptyInput, formOf, formProblem, groups, outputTable, policyText, runLine, skillPayload, stateText, toggled } from "./skillModel.js";
import { useT } from "./i18n/index.js";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import "./profiles.css";
import "./functions.css";

/** The skill library (skill_library.py): space skills and the person's own personal ones, each with its script and the policy of that script, who may use and edit
 * it, and the runs. Builders; the service checks every field, every right and what a script may read. */
export function SkillsPage({ route }) {
  const t = useT();
  const [state, reload] = useLoad(getSkills, []);
  const [runs, reloadRuns] = useLoad(() => getSkillRuns().then((d) => d.runs ?? [], () => []), []);
  const [chosen, setChosen] = useState(route?.id ?? null);
  const [editing, setEditing] = useState(null);   // { scope } for a new one | the skill being edited | null
  const listing = state.data;
  const skills = listing?.skills ?? [];
  const { space, personal } = groups(skills);
  const current = skills.find((s) => s.id === chosen) ?? null;
  const done = (id) => { setEditing(null); if (id) setChosen(id); reload(); };
  const row = (s) => (
    <li key={s.id}>
      <button type="button" aria-current={s.id === current?.id} onClick={() => setChosen(s.id)}>
        <strong>{s.name}</strong>
        <span className="small">{stateText(s)}</span>
      </button>
    </li>
  );
  return (
    <main className="page profiles functions">
      <PageHeader title={t("skills.title")} sub={t("skills.sub")}
        actions={listing && !editing && (
          <>
            <button className="primary" type="button" onClick={() => setEditing({ scope: "space" })}>{t("skills.new")}</button>
            <button className="secondary" type="button" onClick={() => setEditing({ scope: "personal" })}>{t("skills.newPersonal")}</button>
          </>
        )} />
      {state.status === "error" && <p className="error" role="alert">{state.error}</p>}
      {state.status === "loading" && !listing && <p className="muted">{t("skills.loading")}</p>}
      {listing && editing && (
        <SkillForm key={editing.id ? `${editing.id}@${editing.version}` : editing.scope} skill={editing.id ? editing : null} scope={editing.scope} limits={listing.limits}
          onDone={done} onCancel={() => { setEditing(null); reload(); }} />
      )}
      {listing && !editing && skills.length === 0 && listing.profile_local.length === 0 && <EmptyState icon="cube" title={t("skills.empty.title")} text={t("skills.empty.text")} />}
      {listing && !editing && (skills.length > 0 || listing.profile_local.length > 0) && (
        <div className="ap-layout">
          <div>
            {space.length > 0 && <><h2 className="caption">{t("skills.list.space")}</h2><ul className="ap-list" aria-label={t("skills.list.aria")}>{space.map(row)}</ul></>}
            {personal.length > 0 && <><h2 className="caption">{t("skills.list.personal")}</h2><ul className="ap-list">{personal.map(row)}</ul></>}
            {listing.profile_local.length > 0 && (
              <>
                <h2 className="caption">{t("skills.list.local")}</h2>
                <ul className="ap-list">{listing.profile_local.map((p) => <li key={`${p.profile}/${p.name}`}><span className="small">{t("skills.list.localLine", p)}</span></li>)}</ul>
                <p className="muted small">{t("skills.list.localHint")}</p>
              </>
            )}
          </div>
          {current ? <SkillDetail key={current.id} skill={current} runs={runs.data ?? []} onEdit={setEditing} onChange={() => { reload(); reloadRuns(); }} />
            : <p className="muted">{t("skills.pick")}</p>}
        </div>
      )}
    </main>
  );
}

/** One skill: its text (outside text, labelled), its script and policy, who may use and edit it, the agents that hold it, Edit, Confirm and Run. */
function SkillDetail({ skill, runs, onEdit, onChange }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);   // what the last Run answered: { record, output? }
  const act = async (call) => {
    setBusy(true);
    setError("");
    try { return await call(); } catch (e) { setError(e.message); return null; } finally { setBusy(false); }
  };
  const confirm = async () => { if (await act(() => confirmSkill(skill))) onChange(); };
  const run = async (request) => {
    const got = await act(() => runSkill(skill.id, request));
    if (got) { setResult(got); onChange(); }
  };
  const mine = runs.filter((r) => r.skill === skill.id);
  const approved = approvedMine(mine)[0];
  const table = outputTable(result?.output);
  const names = (list) => (list ? t("skills.detail.people", { names: [...list.people.map((p) => p.name), ...list.roles].join(", ") || "-" }) : null);
  return (
    <section className="card" aria-label={skill.name}>
      <h2>{skill.name} <span className="muted small">{stateText(skill)}</span></h2>
      <p>{skill.description}</p>
      <p className="muted small">{t("skills.outside")}</p>
      <h3 className="caption">{t("skills.detail.text")}</h3>
      {skill.files.map((f) => <details key={f.path} open={f.path === "SKILL.md"}><summary>{f.path}</summary><pre className="py-code">{f.text}</pre></details>)}
      <h3 className="caption">{t("skills.detail.script")}</h3>
      {!skill.has_script && <p className="muted">{t("skills.detail.noScript")}</p>}
      {skill.script && <pre className="py-code">{skill.script.code}</pre>}
      {skill.has_script && <p><span className="muted">{t("skills.detail.policy")}: </span><strong>{t(`skills.policy.${skill.policy}`)}</strong> · {policyText(skill.policy)}</p>}
      {skill.scope === "space" && skill.use !== undefined && (
        <>
          <p><span className="muted">{t("skills.detail.use")}: </span>{names(skill.use) ?? t("skills.detail.everyone")}</p>
          <p><span className="muted">{t("skills.detail.edit")}: </span>{names(skill.editors) ?? t("skills.detail.everyBuilder")}</p>
          <p><span className="muted">{t("skills.detail.usedBy")}: </span>{(skill.used_by ?? []).length ? skill.used_by.join(", ") : t("skills.detail.noneUsing")}</p>
        </>
      )}
      {skill.scope === "personal" && <p><span className="muted">{t("skills.detail.attached")}: </span>{skill.profiles.join(", ") || "-"}</p>}
      <div className="ap-actions">
        {skill.may_edit && <button className="secondary" type="button" onClick={() => onEdit(skill)}>{t("skills.edit")}</button>}
        {skill.scope === "space" && skill.state !== "confirmed" && (
          <button className="primary" type="button" disabled={busy || !skill.may_confirm} onClick={confirm}>{busy ? t("skills.confirming") : t("skills.confirm")}</button>
        )}
        {canRun(skill) && <button className="secondary" type="button" disabled={busy} onClick={() => run()}>{busy ? t("skills.running") : t("skills.run")}</button>}
        {approved && <button className="primary" type="button" disabled={busy} onClick={() => run(approved.id)}>{t("skills.run.runApproved")}</button>}
      </div>
      {skill.scope === "space" && skill.state !== "confirmed" && !skill.may_confirm && skill.held && <p className="muted small">{t("skills.blocked", { why: skill.held })}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {result?.waiting && <p className="muted">{t("skills.run.waiting")}</p>}
      {table && (
        <div>
          <h3 className="caption">{t("skills.run.output")}</h3>
          <p className="muted small">{table.label}. {t("skills.run.outputNote")}</p>
          <div className="table-wrap">
            <table>
              <thead><tr>{table.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>{table.rows.map((r, i) => <tr key={i}>{r.map((v, k) => <td key={k}>{String(v ?? "")}</td>)}</tr>)}</tbody>
            </table>
          </div>
          <p className="muted small">{t("skills.run.rows", { n: table.rows.length })}</p>
        </div>
      )}
      {mine.length > 0 && (
        <>
          <h3 className="caption">{t("skills.run.history")}</h3>
          <ul className="small">{mine.slice(0, 10).map((r) => <li key={r.id}>{runLine(r)}</li>)}</ul>
        </>
      )}
    </section>
  );
}

/** The form of a skill: its text, its scope (a new one only), its script with the inputs and columns, and its policy; a personal one says which agents carry it. */
function SkillForm({ skill, scope, limits, onDone, onCancel }) {
  const t = useT();
  const [form, setForm] = useState(() => (skill ? formOf(skill) : emptyForm(scope)));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [profiles] = useLoad(() => getProfiles().then((d) => (d.profiles ?? []).map((p) => p.id), () => []), []);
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
      const saved = skill ? await updateSkill(editPayload(skill, form)) : await proposeSkill(skillPayload(form));
      onDone(saved?.id);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="card ap-form" onSubmit={save} aria-labelledby="skill-form-title">
      <h2 id="skill-form-title">{t(skill ? "skills.form.title.edit" : "skills.form.title.new")} <span className="muted small">{t(`skills.form.scope.${form.scope}`)}</span></h2>
      {skill ? <p className="muted small">{skill.id}</p> : (
        <label className="field">
          <span className="caption">{t("skills.form.name")}</span>
          <input type="text" value={form.name} maxLength={64} required onChange={(e) => set({ name: e.target.value })} />
          <span className="muted small">{t("skills.form.nameHint")}</span>
        </label>
      )}
      <label className="field">
        <span className="caption">{t("skills.form.description")}</span>
        <input type="text" value={form.description} maxLength={300} onChange={(e) => set({ description: e.target.value })} />
      </label>
      <label className="field">
        <span className="caption">{t("skills.form.body")}</span>
        <textarea rows={8} value={form.body} onChange={(e) => set({ body: e.target.value })} />
      </label>
      {form.scope === "personal" && (profiles.data ?? []).length > 0 && (
        <fieldset>
          <legend>{t("skills.form.profiles")}</legend>
          {profiles.data.map((p) => <label className="ap-check" key={p}><input type="checkbox" checked={form.profiles.includes(p)} onChange={(e) => set({ profiles: toggled(form.profiles, p, e.target.checked) })} /> {p}</label>)}
        </fieldset>
      )}
      <label className="ap-check"><input type="checkbox" checked={form.script} onChange={(e) => set({ script: e.target.checked })} /> {t("skills.form.script")}</label>
      {form.script && (
        <>
          <label className="field">
            <span className="caption">{t("skills.form.policy")}</span>
            <select value={form.policy} onChange={(e) => set({ policy: e.target.value })}>{POLICIES.map((p) => <option key={p} value={p}>{t(`skills.policy.${p}`)}</option>)}</select>
            <span className="muted small">{policyText(form.policy)}</span>
          </label>
          <fieldset className="fn-inputs">
            <legend>{t("skills.form.inputs", { most })}</legend>
            {form.inputs.map((i, k) => (
              <div className="fn-input" key={k}>
                <input type="text" value={i.name} maxLength={40} aria-label={t("skills.form.inputName")} placeholder={t("skills.form.inputName")} onChange={(e) => setInput(k, { name: e.target.value })} />
                <select value={i.kind} aria-label={t("skills.form.inputKind")} onChange={(e) => setInput(k, { kind: e.target.value, value: "", column: "" })}>
                  {INPUT_KINDS.map((kind) => <option key={kind} value={kind}>{t(`skills.form.kind.${kind}`)}</option>)}
                </select>
                <input type="text" value={i.value} aria-label={t(`skills.form.value.${i.kind}`)} placeholder={t(`skills.form.value.${i.kind}`)} onChange={(e) => setInput(k, { value: e.target.value })} />
                {i.kind === "meanings" && <input type="text" value={i.column} aria-label={t("skills.form.meaningsColumn")} placeholder={t("skills.form.meaningsColumn")} onChange={(e) => setInput(k, { column: e.target.value })} />}
                <button type="button" className="plain" disabled={form.inputs.length === 1} onClick={() => set({ inputs: form.inputs.filter((_, n) => n !== k) })}>{t("skills.form.removeInput")}</button>
              </div>
            ))}
            {form.inputs.length < most && <button type="button" className="plain" onClick={() => set({ inputs: [...form.inputs, emptyInput()] })}>{t("skills.form.addInput")}</button>}
          </fieldset>
          <label className="field">
            <span className="caption">{t("skills.form.code")}</span>
            <textarea className="py-code" spellCheck={false} rows={10} value={form.code} onChange={(e) => set({ code: e.target.value })} />
          </label>
          <fieldset className="fn-inputs">
            <legend>{t("skills.form.columns")}</legend>
            {form.columns.map((c, k) => (
              <div className="fn-input" key={k}>
                <input type="text" value={c.name} aria-label={t("skills.form.columnName")} placeholder={t("skills.form.columnName")} onChange={(e) => setColumn(k, { name: e.target.value })} />
                <select value={c.type} aria-label={t("skills.form.columnType")} onChange={(e) => setColumn(k, { type: e.target.value })}>{PYTHON_TYPES.map((x) => <option key={x} value={x}>{x}</option>)}</select>
                <button type="button" className="plain" disabled={form.columns.length === 1} onClick={() => set({ columns: form.columns.filter((_, n) => n !== k) })}>{t("skills.form.removeInput")}</button>
              </div>
            ))}
            <button type="button" className="plain" onClick={() => set({ columns: [...form.columns, { name: "", type: "text" }] })}>{t("skills.form.addColumn")}</button>
          </fieldset>
        </>
      )}
      {skill && form.scope === "space" && <p className="muted small">{t("skills.form.editNote")}</p>}
      {problem && <p className="muted small">{problem}</p>}
      <div className="ap-actions">
        <button className="primary" type="submit" disabled={busy || Boolean(problem)}>{busy ? t("skills.form.saving") : t("skills.form.save")}</button>
        <button className="secondary" type="button" onClick={onCancel} disabled={busy}>{t("skills.form.cancel")}</button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  );
}
