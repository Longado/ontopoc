import React, { useState } from "react";
import { getBoards, getEditors, setEditors } from "./api.js";
import { roleLabel } from "./authModel.js";
import { FormDialog } from "./FormDialog.jsx";
import { t, useT } from "./i18n/index.js";
import { blockedLine, editorsPayload, editorsSummary, entryLabel, staleEntries } from "./rightsModel.js";
import { useLoad } from "./useLoad.js";

/** The Edit button, or, when a custom role or an edit list keeps this person out (the detail's edit_blocked), the line that says why and whom to ask. */
export function EditOrBlocked({ blocked, children }) {
  useT();
  return blocked ? <span className="muted small" role="note">{blockedLine(blocked)}</span> : children;
}

/** Who may edit an asset (rights.py): its owner, its list or the default; its owner and admins change the list. Nothing is shown to a person who may not read it. */
export function WhoCanEdit({ kind, id, name, version, onSaved }) {
  useT();
  const [view, reload] = useLoad(() => getEditors(kind, id), [kind, id, version]);
  const [open, setOpen] = useState(false);
  const [warnings, setWarnings] = useState([]);
  if (!view.data) return null;
  const said = editorsSummary(view.data);
  return (
    <section className="who-can-edit" aria-label={t("rights.panel.title")}>
      <p className="muted small">
        <span className="caption">{t("rights.panel.title")}: </span>
        {[said.owner, said.line].filter(Boolean).join(" · ")}{" "}
        {view.data.may_change && <button type="button" className="plain" onClick={() => setOpen(true)}>{t("rights.panel.change")}</button>}
      </p>
      {warnings.map((w) => <p key={w} className="warn small">{w}</p>)}
      {open && <EditorsDialog view={view.data} name={name} onClose={() => setOpen(false)}
        onDone={(body) => { setWarnings(body.warnings ?? []); reload(); onSaved?.(); }} />}
    </section>
  );
}

function EditorsDialog({ view, name, onClose, onDone }) {
  const [choices] = useLoad(() => getBoards().then((b) => b.people ?? []), []);   // the people and custom roles a builder may name
  const [people, setPeople] = useState(() => view.people.map((p) => p.id));
  const [roles, setRoles] = useState(() => view.roles.map((r) => r.id));
  const [useDefault, setUseDefault] = useState(!view.listed);
  const all = choices.data ?? [];
  const toggle = (list, set, value) => set(list.includes(value) ? list.filter((v) => v !== value) : [...list, value]);
  const peopleChoices = all.filter((c) => !c.role && c.id !== view.owner?.id);
  const roleChoices = [{ id: "builder", name: roleLabel("builder") }, ...all.filter((c) => c.role)];
  const stalePeople = choices.data ? staleEntries(view.people, peopleChoices) : [];   // a disabled or deleted person still on it: shown, to be taken off
  const staleRoles = choices.data ? staleEntries(view.roles, roleChoices) : [];
  return (
    <FormDialog title={t("rights.panel.dialog", { name })} submitLabel={t("rights.panel.save")} valid onClose={onClose}
      onSubmit={async () => onDone(await setEditors(editorsPayload(view.kind, view.id, { people, roles, useDefault }, view.version)))}>
      <label className="check"><input type="checkbox" checked={useDefault} onChange={(e) => setUseDefault(e.target.checked)} /> {t("rights.panel.useDefault")} ({view.default})</label>
      {!useDefault && (
        <>
          <fieldset className="field">
            <legend className="caption">{t("rights.panel.people")}</legend>
            {[...peopleChoices, ...stalePeople].map((p) => (
              <label key={p.id} className="check"><input type="checkbox" checked={people.includes(p.id)} onChange={() => toggle(people, setPeople, p.id)} /> {entryLabel(p)}</label>
            ))}
          </fieldset>
          <fieldset className="field">
            <legend className="caption">{t("rights.panel.roles")}</legend>
            {[...roleChoices, ...staleRoles].map((r) => (
              <label key={r.id} className="check"><input type="checkbox" checked={roles.includes(r.id)} onChange={() => toggle(roles, setRoles, r.id)} /> {entryLabel(r)}</label>
            ))}
          </fieldset>
        </>
      )}
    </FormDialog>
  );
}
