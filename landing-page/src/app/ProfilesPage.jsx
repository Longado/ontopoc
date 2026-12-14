import React, { useMemo, useState } from "react";
import { freshConversation } from "./assistantModel.js";
import { askQuestion, confirmProfile, deleteProfileSkill, getMcpServers, getProfileLinks, getProfiles, getPublishedFunctions, getSkills, importProfileSkill, proposeProfile, publishProfileLink, revokeProfileLink, updateProfile } from "./api.js";
import { useT } from "./i18n/index.js";
import { attachable, toggled as toggledSkill } from "./skillModel.js";
import { ACCESS_ROLES, libraryText, mySkillsText, DEFAULT_ROW_CAP, MOST_PRESETS, MOST_TOOLS, accessText, byLine, capOk, capValue, charsLeft, editPayload, emptyForm, formOf, grantParts, grantSet, grantsText, importedSkills, offered, profilePayload, pruned, SCOPE_KEYS, skillDeletePayload, skillImportPayload, skillText, stateText, testPayload, toBase64, toggled } from "./profileModel.js";
import { boundaryNote, expiryText, extendPayload, linksOf, linkUrl, publishPayload, revokePayload, stateText as linkStateText } from "./linkModel.js";
import { AnswerCard } from "./QaPage.jsx";
import { OutsideText } from "./McpServersPage.jsx";
import { callsPerQuestion, pickerRows, toolStates, toolsNeedSteps } from "./outsideModel.js";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import { StatusChip } from "./ui/StatusChip.jsx";
import { EditOrBlocked, WhoCanEdit } from "./WhoCanEdit.jsx";
import "./profiles.css";

/** The team's agents (agent_profiles.py): the list, one agent with propose / edit / confirm, and its test chat while it waits for a second person. Builders;
 * the service checks every field, the scope against what the person may see, and who may confirm or try one. */
export function ProfilesPage() {
  const t = useT();
  const [state, reload] = useLoad(getProfiles, []);
  const [chosen, setChosen] = useState(null);
  const [editing, setEditing] = useState(null);   // "new" | the profile being edited | null
  const listing = state.data;
  const profiles = listing?.profiles ?? [];
  const current = profiles.find((p) => p.id === chosen) ?? null;
  const done = (id) => { setEditing(null); if (id) setChosen(id); reload(); };
  return (
    <main className="page profiles">
      <PageHeader title={t("profiles.title")} sub={t("profiles.sub")} help={t("profiles.help")}
        actions={listing && profiles.length < 200 && <button className="primary" type="button" onClick={() => setEditing("new")}>{t("profiles.new")}</button>} />
      {state.status === "error" && <p className="error" role="alert">{state.error}</p>}
      {state.status === "loading" && !listing && <p className="muted">{t("profiles.loading")}</p>}
      {listing && editing && (
        <ProfileForm key={editing === "new" ? "new" : `${editing.id}@${editing.version}`} profile={editing === "new" ? null : editing} listing={listing}
          onDone={done} onCancel={() => setEditing(null)} />
      )}
      {listing && !editing && profiles.length === 0 && <EmptyState icon="bot" title={t("profiles.empty.title")} text={t("profiles.empty.text")} />}
      {listing && !editing && profiles.length > 0 && (
        <div className="ap-layout">
          <ul className="ap-list" aria-label={t("profiles.list.aria")}>
            {profiles.map((p) => (
              <li key={p.id}>
                <button type="button" aria-current={p.id === current?.id} onClick={() => setChosen(p.id)}>
                  <strong>{p.name}</strong>
                  <span className="small">{p.id} · {stateText(p)}</span>
                </button>
              </li>
            ))}
          </ul>
          {current ? <ProfileDetail key={`${current.id}@${current.version}`} profile={current} limits={listing.limits?.imported} onEdit={() => setEditing(current)} onChange={reload} />
            : <p className="muted">{t("profiles.sub")}</p>}
        </div>
      )}
    </main>
  );
}

/** One agent: what it says, what it uses, how it answers, who put it forward and who confirmed it; Confirm for someone else, and the test chat. */
function ProfileDetail({ profile, limits, onEdit, onChange }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const confirm = async () => {
    setBusy(true);
    setError("");
    try {
      await confirmProfile(profile);
      onChange();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const style = profile.style ?? {};
  const waiting = profile.state !== "confirmed";
  return (
    <section className="card ap-detail" aria-labelledby="ap-detail-title">
      <div className="ap-actions">
        <h2 id="ap-detail-title">{profile.name}</h2>
        <StatusChip state={waiting ? "pending" : "confirmed"} label={stateText(profile)} />
        <span className="muted small">{profile.id} · {t("profiles.version", { n: profile.version })}</span>
      </div>
      {byLine(profile) && <p className="muted small">{byLine(profile)}</p>}
      <div>
        <h3 className="caption">{t("profiles.detail.instructions")}</h3>
        <pre className="ap-instructions">{profile.instructions}</pre>
      </div>
      <div>
        <h3 className="caption">{t("profiles.detail.scope")}</h3>
        {SCOPE_KEYS.filter((k) => profile.scope?.[k]?.length).map((k) => (
          <p key={k}><span className="muted">{t(`profiles.form.${k}`)}: </span>{profile.scope[k].map((i) => i.name).join(", ")}</p>
        ))}
      </div>
      <p>
        <span className="muted">{t("profiles.detail.style")}: </span>
        {t("profiles.detail.styleLine", { language: t(`profiles.form.language.${style.language || "asker"}`), brevity: t(`profiles.form.brevity.${style.brevity || "normal"}`), units: style.units || t("profiles.detail.noUnits") })}
      </p>
      <p><span className="muted">{t("profiles.detail.skills")}: </span>{(profile.skills ?? []).map(skillText).join(", ")}</p>
      <p><span className="muted">{t("profiles.detail.access")}: </span>{accessText(profile)}</p>
      <SettingsReading profile={profile} />
      {(profile.tools ?? []).length > 0 && <ToolList rows={toolStates(profile.tools.map((x) => x.ref), profile, [])} />}
      {waiting && profile.problems?.length > 0 && <p className="warn">{t("profiles.detail.problems", { items: profile.problems.join(", ") })}</p>}
      {waiting && profile.held && <p className="muted small">{profile.held}</p>}
      {waiting && !profile.held && (profile.who_can_confirm?.length ? <p className="muted small">{t("profiles.detail.whoCan", { names: profile.who_can_confirm.join(", ") })}</p>
        : profile.who_can_confirm && <p className="muted small">{t("profiles.detail.nobody")}</p>)}
      <div className="ap-actions">
        <EditOrBlocked blocked={profile.edit_blocked}><button type="button" className="secondary" onClick={onEdit} disabled={busy}>{t("profiles.detail.edit")}</button></EditOrBlocked>
        {waiting && profile.may_confirm && <button type="button" className="primary" onClick={confirm} disabled={busy}>{busy ? t("profiles.detail.confirming") : t("profiles.detail.confirm")}</button>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <WhoCanEdit kind="profile" id={profile.id} name={profile.name} version={profile.version} onSaved={onChange} />
      <ImportedSkills profile={profile} limits={limits} onChange={onChange} />
      <ShareSection profile={profile} />
      {waiting && <TestChat profile={profile} />}
    </section>
  );
}

/** What the agent's chat does besides its instructions: the preset questions (each with its input hint), whether it suggests follow-ups, how many rows one
 * query returns, and the published functions it grants. */
function SettingsReading({ profile }) {
  const t = useT();
  const presets = profile.presets ?? [];
  const grants = grantsText(profile);
  return (
    <div className="ap-settings">
      <div>
        <h3 className="caption">{t("profiles.detail.presets")}</h3>
        {presets.length === 0 ? <p className="muted small">{t("profiles.detail.noPresets")}</p> : (
          <ul className="ap-presets">{presets.map((p) => <li key={p.question}>{p.question}{p.hint && <span className="muted small"> · {p.hint}</span>}</li>)}</ul>
        )}
      </div>
      <p><span className="muted">{t("profiles.detail.followUps")}: </span>{t(profile.follow_ups ? "profiles.detail.on" : "profiles.detail.off")}</p>
      <p><span className="muted">{t("profiles.detail.rowCap")}: </span>{t("profiles.detail.rowCapLine", { n: profile.row_cap ?? DEFAULT_ROW_CAP })}</p>
      <p><span className="muted">{t("profiles.detail.functions")}: </span>{grants.length ? grants.join(", ") : t("profiles.detail.noFunctions")}</p>
      <p><span className="muted">{t("profiles.detail.library")}: </span>{libraryText(profile).join(", ") || t("profiles.detail.noLibrary")}</p>
      {mySkillsText(profile).length > 0 && <p><span className="muted">{t("profiles.detail.mySkills")}: </span>{mySkillsText(profile).join(", ")}</p>}
    </div>
  );
}

/** The skills imported onto this agent (skill_import.py): each labelled as outside text, every file's text shown to read before confirming, and deleted
 * here; a zip or a folder imported, or one of the same name replaced. The service checks the folder (file kinds, sizes, paths, marker words); any change puts
 * the agent forward again, for someone else to confirm. */
function ImportedSkills({ profile, limits, onChange }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [replace, setReplace] = useState(false);
  const skills = importedSkills(profile);
  const run = async (work) => {
    setBusy(true);
    setError("");
    try {
      await work();
      onChange();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const fromZip = (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) run(async () => importProfileSkill(skillImportPayload(profile, { zip: toBase64(await file.arrayBuffer()) }, replace)));
  };
  const fromFolder = (event) => {
    const chosen = [...(event.target.files ?? [])];
    event.target.value = "";
    if (chosen.length) run(async () => importProfileSkill(skillImportPayload(profile, {
      files: await Promise.all(chosen.map(async (f) => ({ path: f.webkitRelativePath || f.name, base64: toBase64(await f.arrayBuffer()) }))),
    }, replace)));
  };
  return (
    <div className="ap-imported">
      <h3 className="caption">{t("profiles.imported.title")}</h3>
      {skills.length === 0 && <p className="muted small">{t("profiles.imported.none")}</p>}
      {skills.map((s) => (
        <details key={s.name} className="ap-skill">
          <summary>
            <strong>{s.name}</strong> <span className="warn small">{s.label}</span>
            {s.description && <span className="muted small"> · {s.description}</span>}
          </summary>
          {s.files.map((f) => (
            <div key={f.path}>
              <p className="muted small">{t("profiles.imported.file", { path: f.path, chars: f.chars, hash: f.sha256.slice(0, 12) })}</p>
              <pre className="ap-instructions">{f.text}</pre>
            </div>
          ))}
          <button type="button" className="secondary" disabled={busy} aria-label={t("profiles.imported.deleteTitle", { name: s.name })}
            onClick={() => run(() => deleteProfileSkill(skillDeletePayload(profile, s.name)))}>{t("profiles.imported.delete")}</button>
        </details>
      ))}
      {limits && <p className="muted small">{t("profiles.imported.rules", { files: limits.files, chars: limits.chars, skills: limits.skills })}</p>}
      <div className="ap-actions">
        <label className="button secondary">{busy ? t("profiles.imported.importing") : t("profiles.imported.zip")}
          <input type="file" accept=".zip,application/zip" hidden disabled={busy} onChange={fromZip} /></label>
        <label className="button secondary">{t("profiles.imported.folder")}
          <input type="file" webkitdirectory="" multiple hidden disabled={busy} onChange={fromFolder} /></label>
        <label className="small"><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> {t("profiles.imported.replace")}</label>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}

/** Publishing this agent to named people until a day, and its links, extended or revoked. The service decides who may do each (a builder publishes a
 * confirmed agent and revokes any link; its publisher or an admin extends one) and checks every field. A new link's address is shown once: only its hash is kept. */
function ShareSection({ profile }) {
  const t = useT();
  const [state, reload] = useLoad(getProfileLinks, []);
  const [readers, setReaders] = useState([]);
  const [days, setDays] = useState(14);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [made, setMade] = useState(null);   // the address of the link just published, shown this once
  const [copied, setCopied] = useState(false);
  const listing = state.data;
  const limits = listing?.limits ?? { days: 90, readers: 50 };
  const links = linksOf(listing, profile.id);
  const act = async (fn) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      reload();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const publish = (e) => {
    e.preventDefault();
    act(async () => {
      const body = await publishProfileLink(publishPayload(profile, readers, days));
      setMade(linkUrl(body.token));
      setCopied(false);
      setReaders([]);
    });
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(made);
      setCopied(true);
    } catch {
      setCopied(false);   // the field stays selectable to copy by hand
    }
  };
  return (
    <section className="ap-share" aria-labelledby="ap-share-title">
      <h2 id="ap-share-title">{t("profiles.share.title")}</h2>
      <p className="muted small">{t("profiles.share.sub")}</p>
      <p className="small">{boundaryNote()}</p>
      {state.status === "error" && <p className="error" role="alert">{state.error}</p>}
      {profile.state !== "confirmed" ? <p className="muted small">{t("profiles.share.waiting")}</p> : listing && (
        <form className="ap-share-form" onSubmit={publish}>
          <fieldset>
            <legend>{t("profiles.share.people")}</legend>
            {(listing.people ?? []).map((p) => (
              <label key={p.id} className="ap-check"><input type="checkbox" checked={readers.includes(p.id)} onChange={() => setReaders(toggled(readers, p.id))} /> {p.name}</label>
            ))}
          </fieldset>
          <div className="ap-actions">
            <label className="field ap-days">
              <span className="caption">{t("profiles.share.days")}</span>
              <input type="number" min={1} max={limits.days} value={days} onChange={(e) => setDays(e.target.value)} />
            </label>
            <button className="primary" type="submit" disabled={busy || !readers.length || readers.length > limits.readers}>{busy ? t("profiles.share.publishing") : t("profiles.share.publish")}</button>
          </div>
        </form>
      )}
      {made && (
        <div className="ap-made">
          <p className="small">{t("profiles.share.copyOnce")}</p>
          <div className="ap-actions">
            <input type="text" readOnly value={made} onFocus={(e) => e.target.select()} aria-label={t("profiles.share.copy")} />
            <button type="button" className="secondary" onClick={copy}>{copied ? t("profiles.share.copied") : t("profiles.share.copy")}</button>
          </div>
        </div>
      )}
      <h3 className="caption">{t("profiles.share.links")}</h3>
      {listing && links.length === 0 && <p className="muted small">{t("profiles.share.none")}</p>}
      {links.length > 0 && (
        <ul className="ap-links">
          {links.map((l) => (
            <li key={l.id}>
              <div className="ap-actions">
                <strong>#{l.id}</strong>
                <StatusChip state={l.state === "active" ? "confirmed" : "pending"} label={linkStateText(l.state)} />
                <span className="muted small">{expiryText(l)} · {t("profiles.share.by", { name: l.published_by })} · {t("profiles.share.uses", { count: l.uses })}</span>
              </div>
              <p className="small">{t("profiles.share.readers", { names: l.readers.map((r) => r.name).join(", ") })}{l.revoked_by && <span className="muted"> · {t("profiles.share.revokedBy", { name: l.revoked_by })}</span>}</p>
              {l.state !== "revoked" && l.state !== "deleted" && (
                <div className="ap-actions">
                  <button type="button" className="secondary" disabled={busy} onClick={() => act(() => publishProfileLink(extendPayload(l, days)))}>{t("profiles.share.extend")} ({days})</button>
                  <button type="button" className="secondary" disabled={busy} onClick={() => act(() => revokeProfileLink(revokePayload(l)))}>{t("profiles.share.revoke")}</button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

/** Asking through an agent before it is confirmed: only its proposer, whoever changed it and those who may confirm it; every answer is marked a test. */
function TestChat({ profile }) {
  const t = useT();
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [records, setRecords] = useState([]);
  const conversation = useMemo(freshConversation, [profile.id]);   // W5: a follow-up in the test chat is read against its last questions
  const ask = async (e) => {
    e.preventDefault();
    const q = question.trim();
    if (!q || busy) return;
    setBusy(true);
    setError("");
    try {
      const record = await askQuestion(q, testPayload(q, profile, conversation));
      setRecords((rs) => [...rs, { q, record }]);
      setQuestion("");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="ap-test" aria-labelledby="ap-test-title">
      <h2 id="ap-test-title">{t("profiles.test.title")} <span className="ap-test-label">{t("profiles.test.label")}</span></h2>
      <p className="muted small">{t("profiles.test.sub")}</p>
      {!profile.may_test ? <p className="muted">{t("profiles.test.notAllowed")}</p> : (
        <>
          {records.map(({ q, record }, i) => (
            <div key={i}>
              <p><strong>{q}</strong></p>
              <AnswerCard record={record} mayBuild />
            </div>
          ))}
          <form onSubmit={ask}>
            <input type="text" value={question} maxLength={300} disabled={busy} placeholder={t("profiles.test.placeholder")} aria-label={t("profiles.test.placeholder")}
              onChange={(e) => setQuestion(e.target.value)} />
            <button className="primary" type="submit" disabled={busy || !question.trim()}>{busy ? t("profiles.test.asking") : t("profiles.test.ask")}</button>
          </form>
          {error && <p className="error" role="alert">{error}</p>}
        </>
      )}
    </section>
  );
}

const TOOL_CHIP = { available: "confirmed", changed: "look", unavailable: "failed", notReadOnly: "failed" };

/** An agent's outside tools: each with its state (available, changed since written, unavailable) and its description, labelled as the outside server's words. */
function ToolList({ rows }) {
  const t = useT();
  return (
    <div>
      <h3 className="caption">{t("outside.detail.tools")}</h3>
      <ul className="outside-picks">
        {rows.map((r) => (
          <li key={r.ref}>
            <code>{r.server} · {r.name}</code> <StatusChip state={TOOL_CHIP[r.state]} label={r.stateText} />
            {r.read_only && <span className="muted small"> · {t("outside.tools.readOnly")}</span>}
            {r.description && <OutsideText label={r.label}>{r.description}</OutsideText>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The form's outside tools: what may be picked now (choices.tools), and the chosen ones with their state. Tool text is outside text; tools need "ask in steps";
 * a question may make at most calls_per_question calls (the servers listing says how many, else 3). */
function ToolPicker({ form, profile, choices, onChange }) {
  const t = useT();
  const [servers] = useLoad(getMcpServers, []);
  const rows = pickerRows(form.tools, profile, choices, MOST_TOOLS);
  return (
    <fieldset className="ap-tools">
      <legend>{t("outside.picker.title")}</legend>
      <p className="muted small">{t("outside.picker.hint")} {t("outside.picker.cap", { n: callsPerQuestion(servers.data) })} {t("outside.picker.most", { n: MOST_TOOLS })}</p>
      {toolsNeedSteps(form) && <p className="warn small" role="alert">{t("outside.picker.needsSteps")}</p>}
      {rows.length === 0 ? <span className="muted small">{t("outside.picker.none")}</span> : (
        <ul className="outside-picks">
          {rows.map((r) => (
            <li key={r.ref}>
              <label className="ap-check">
                <input type="checkbox" checked={r.chosen} disabled={r.disabled} onChange={() => onChange(toggled(form.tools, r.ref))} /> <code>{r.server} · {r.name}</code>
              </label>
              {r.chosen && <> <StatusChip state={TOOL_CHIP[r.state]} label={r.stateText} /></>}
              {r.read_only && <span className="muted small"> · {t("outside.tools.readOnly")}</span>}
              {r.description && <OutsideText label={r.label}>{r.description}</OutsideText>}
            </li>
          ))}
        </ul>
      )}
      {rows.some((r) => r.state === "changed") && <p className="muted small">{t("outside.picker.changedNote")}</p>}
    </fieldset>
  );
}

/** Proposing a new agent, or editing one (which puts it forward again). The scope offers only what this builder may see. */
/** Who may use the agent once confirmed: everyone who may ask, or only the people and roles ticked (its owner and admins always). Shown to an admin and to
 * whoever first put it forward; the service refuses the change to anyone else. */
function AccessPicker({ access, onChange }) {
  const t = useT();
  const [state] = useLoad(getProfileLinks, []);
  const people = state.data?.people ?? [];
  const list = access ?? { people: [], roles: [] };
  return (
    <fieldset>
      <legend>{t("profiles.form.access")}</legend>
      <label className="ap-check"><input type="radio" checked={!access} onChange={() => onChange(null)} /> {t("profiles.form.accessEveryone")}</label>
      <label className="ap-check"><input type="radio" checked={!!access} onChange={() => onChange(list)} /> {t("profiles.form.accessListed")}</label>
      {access && (
        <>
          <p className="caption">{t("profiles.form.accessRoles")}</p>
          {ACCESS_ROLES.map((r) => (
            <label key={r} className="ap-check"><input type="checkbox" checked={list.roles.includes(r)} onChange={() => onChange({ ...list, roles: toggled(list.roles, r) })} /> {t(`profiles.access.role.${r}`)}</label>
          ))}
          <p className="caption">{t("profiles.form.accessPeople")}</p>
          {people.map((p) => (
            <label key={p.id} className="ap-check"><input type="checkbox" checked={list.people.includes(p.id)} onChange={() => onChange({ ...list, people: toggled(list.people, p.id) })} /> {p.name}</label>
          ))}
        </>
      )}
    </fieldset>
  );
}

/** The preset questions of the chat: each a question and an input hint (what to change in it before sending), up to the most the service takes. */
function PresetEditor({ presets, limits, onChange }) {
  const t = useT();
  const most = limits?.most ?? MOST_PRESETS;
  const edit = (i, patch) => onChange(presets.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  return (
    <fieldset className="ap-preset-editor">
      <legend>{t("profiles.form.presets")}</legend>
      <p className="muted small">{t("profiles.form.presetsHint")}</p>
      {presets.map((p, i) => (
        <div className="ap-preset-row" key={i}>
          <input type="text" value={p.question} maxLength={limits?.question ?? 300} placeholder={t("profiles.form.presetQuestion")} aria-label={t("profiles.form.presetQuestion")} onChange={(e) => edit(i, { question: e.target.value })} />
          <input type="text" value={p.hint} maxLength={limits?.hint ?? 120} placeholder={t("profiles.form.presetHint")} aria-label={t("profiles.form.presetHint")} onChange={(e) => edit(i, { hint: e.target.value })} />
          <button type="button" className="secondary" onClick={() => onChange(presets.filter((_, j) => j !== i))}>{t("profiles.form.presetRemove")}</button>
        </div>
      ))}
      <button type="button" className="secondary" disabled={presets.length >= most} onClick={() => onChange([...presets, { question: "", hint: "" }])}>{t("profiles.form.presetAdd")}</button>
    </fieldset>
  );
}

/** The library skills this agent holds by reference (skill_library): the confirmed ones this person may use. Editing a skill changes every agent that holds it. */
function LibrarySkills({ held, onChange }) {
  const t = useT();
  const [state] = useLoad(() => getSkills().then((d) => d.skills ?? [], () => []), []);
  const listed = attachable(state.data ?? [], held);
  if (listed.length === 0) return null;
  return (
    <fieldset className="ap-functions">
      <legend>{t("profiles.form.library")}</legend>
      <p className="muted small">{t("profiles.form.libraryHint")}</p>
      {listed.map((s) => (
        <label className="ap-check" key={s.name}><input type="checkbox" checked={held.includes(s.name)} onChange={(e) => onChange(toggledSkill(held, s.name, e.target.checked))} /> {s.name} <span className="muted small">{s.description}</span></label>
      ))}
    </fieldset>
  );
}

/** The published functions this agent's chat may call: each ticked one runs the version published last, or the version pinned here. The call runs as the asker. */
function FunctionGrants({ grants, onChange }) {
  const t = useT();
  const [state] = useLoad(() => getPublishedFunctions().then((d) => (d.functions ?? []).filter((f) => f.published), () => []), []);
  const listed = state.data ?? [];
  const gone = grants.map((g) => grantParts(g).name).filter((n) => !listed.some((f) => f.id === n));   // granted but not published now: shown, so it can be taken out
  if (listed.length === 0 && gone.length === 0) return null;
  return (
    <fieldset className="ap-functions">
      <legend>{t("profiles.form.functions")}</legend>
      <p className="muted small">{t("profiles.form.functionsHint")}</p>
      {[...listed.map((f) => ({ id: f.id, name: f.name, latest: f.published.version })), ...gone.map((id) => ({ id, name: id, latest: null }))].map((f) => {
        const held = grants.find((g) => grantParts(g).name === f.id);
        const version = held ? grantParts(held).version : null;
        return (
          <div className="ap-function" key={f.id}>
            <label className="ap-check"><input type="checkbox" checked={Boolean(held)} onChange={(e) => onChange(grantSet(grants, f.id, e.target.checked ? null : undefined))} /> {f.name} <span className="muted small">{f.id}</span></label>
            {held && f.latest != null && (
              <select aria-label={t("profiles.form.functionVersion")} value={version ?? ""} onChange={(e) => onChange(grantSet(grants, f.id, e.target.value === "" ? null : Number(e.target.value)))}>
                <option value="">{t("profiles.form.functionLatest")}</option>
                {Array.from({ length: f.latest }, (_, i) => i + 1).map((n) => <option key={n} value={n}>{t("profiles.form.functionAt", { n })}</option>)}
              </select>
            )}
          </div>
        );
      })}
    </fieldset>
  );
}

function ProfileForm({ profile, listing, onDone, onCancel }) {
  const t = useT();
  const [form, setForm] = useState(() => (profile ? formOf(profile) : emptyForm()));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const limits = listing.limits ?? {};
  const can = offered(listing.choices, form.scope);
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const tick = (key, id) => setForm((f) => ({ ...f, scope: pruned(listing.choices, { ...f.scope, [key]: toggled(f.scope[key], id) }) }));
  const left = charsLeft(form.instructions, limits.instructions ?? 20000);
  const capMost = limits.row_cap?.most ?? 200;
  const cap = capValue(form.row_cap);
  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const saved = profile ? await updateProfile(editPayload(profile, form)) : await proposeProfile(profilePayload(form));
      onDone(saved?.id ?? form.english_name.trim());
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="card ap-form" onSubmit={save} aria-labelledby="ap-form-title">
      <h2 id="ap-form-title">{t(profile ? "profiles.form.title.edit" : "profiles.form.title.new")}</h2>
      {profile ? <p className="muted small">{profile.id}</p> : (
        <label className="field">
          <span className="caption">{t("profiles.form.englishName")}</span>
          <input type="text" value={form.english_name} maxLength={40} pattern="[A-Za-z][A-Za-z0-9_]*" required onChange={(e) => set({ english_name: e.target.value })} />
          <span className="muted small">{t("profiles.form.englishNameHint")}</span>
        </label>
      )}
      <label className="field">
        <span className="caption">{t("profiles.form.name")}</span>
        <input type="text" value={form.name} maxLength={limits.name ?? 60} required onChange={(e) => set({ name: e.target.value })} />
      </label>
      <label className="field">
        <span className="caption">{t("profiles.form.instructions")}</span>
        <textarea rows={6} value={form.instructions} onChange={(e) => set({ instructions: e.target.value })} />
        <span className={left < 0 ? "warn small" : "muted small"}>{t("profiles.form.instructionsHint")} {t("profiles.form.left", { n: left })}</span>
      </label>
      <div>
        <h3 className="caption">{t("profiles.form.scope")}</h3>
        <p className="muted small">{t("profiles.form.scopeHint")}</p>
        {SCOPE_KEYS.map((k) => (
          <fieldset key={k}>
            <legend>{t(`profiles.form.${k}`)}</legend>
            {can[k].length === 0 ? <span className="muted small">{t("profiles.form.noneOffered")}</span> : can[k].map((i) => (
              <label key={i.id} className="ap-check"><input type="checkbox" checked={form.scope[k].includes(i.id)} onChange={() => tick(k, i.id)} /> {i.name}</label>
            ))}
          </fieldset>
        ))}
      </div>
      <div className="ap-row">
        <label className="field">
          <span className="caption">{t("profiles.form.language")}</span>
          <select value={form.style.language} onChange={(e) => set({ style: { ...form.style, language: e.target.value } })}>
            {(limits.languages ?? ["", "zh", "en"]).map((l) => <option key={l} value={l}>{t(`profiles.form.language.${l || "asker"}`)}</option>)}
          </select>
        </label>
        <label className="field">
          <span className="caption">{t("profiles.form.brevity")}</span>
          <select value={form.style.brevity} onChange={(e) => set({ style: { ...form.style, brevity: e.target.value } })}>
            {(limits.brevity ?? ["normal", "short"]).map((b) => <option key={b} value={b}>{t(`profiles.form.brevity.${b}`)}</option>)}
          </select>
        </label>
        <label className="field">
          <span className="caption">{t("profiles.form.units")}</span>
          <input type="text" value={form.style.units} maxLength={limits.units ?? 60} placeholder={t("profiles.form.unitsPlaceholder")} onChange={(e) => set({ style: { ...form.style, units: e.target.value } })} />
        </label>
      </div>
      <fieldset>
        <legend>{t("profiles.form.skills")}</legend>
        {(limits.skills ?? ["ask_steps", "documents"]).map((s) => (
          <label key={s} className="ap-check"><input type="checkbox" checked={form.skills.includes(s)} onChange={() => set({ skills: toggled(form.skills, s) })} /> {skillText(s)}</label>
        ))}
      </fieldset>
      <ToolPicker form={form} profile={profile} choices={listing.choices?.tools ?? []} onChange={(tools) => set({ tools })} />
      {(!profile || profile.may_set_access) && <AccessPicker access={form.access} onChange={(access) => set({ access })} />}
      <PresetEditor presets={form.presets} limits={limits.presets} onChange={(presets) => set({ presets })} />
      <fieldset>
        <legend>{t("profiles.form.chat")}</legend>
        <label className="ap-check"><input type="checkbox" checked={form.follow_ups} onChange={(e) => set({ follow_ups: e.target.checked })} /> {t("profiles.form.followUps")}</label>
        <label className="ap-check">{t("profiles.form.rowCap")} <input type="number" min={1} max={capMost} step={1} value={Number.isNaN(cap) ? "" : form.row_cap} aria-invalid={!capOk(form.row_cap, capMost)}
          onChange={(e) => set({ row_cap: e.target.value === "" ? Number.NaN : Number(e.target.value) })} /></label>
        <span className="muted small">{t("profiles.form.rowCapHint", { default: limits.row_cap?.default ?? DEFAULT_ROW_CAP, most: capMost })}</span>
      </fieldset>
      <LibrarySkills held={form.library_skills ?? []} onChange={(library_skills) => set({ library_skills })} />
      <FunctionGrants grants={form.functions} onChange={(functions) => set({ functions })} />
      {profile && <p className="muted small">{t("profiles.form.editNote")}</p>}
      <div className="ap-actions">
        <button className="primary" type="submit" disabled={busy || left < 0 || !form.skills.length || toolsNeedSteps(form) || !capOk(form.row_cap, capMost)}>{busy ? t("profiles.form.saving") : t(profile ? "profiles.form.save" : "profiles.form.propose")}</button>
        <button className="secondary" type="button" onClick={onCancel} disabled={busy}>{t("profiles.form.cancel")}</button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  );
}
