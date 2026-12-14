import React from "react";
import { MAX_EXTRA, MAX_GROUPS, MAX_MESSAGE, MAX_TEXT, groupedParameters } from "./actionSettingsModel.js";
import { t } from "./i18n/index.js";

/** The form settings of an action: groups of parameters, extra parameters, the text of the submit button and the message after it. Folded: most actions need none. */
export function ActionSettings({ settings, parameters, onChange }) {
  const set = (next) => onChange({ ...settings, ...next });
  const putGroup = (i, next) => set({ groups: settings.groups.map((g, j) => (j === i ? { ...g, ...next } : g)) });
  const putExtra = (i, next) => set({ extra: settings.extra.map((e, j) => (j === i ? { ...e, ...next } : e)) });
  return (
    <details className="field trace">
      <summary>{t("actions.settings.title")}</summary>
      <div className="field">
        <span className="caption">{t("actions.settings.groups")}</span>
        {settings.groups.map((g, i) => (
          <div key={i} className="field">
            <div className="inline wide">
              <input type="text" aria-label={t("actions.settings.groupTitle", { n: i + 1 })} value={g.title} maxLength={MAX_TEXT} onChange={(e) => putGroup(i, { title: e.target.value })} />
              <label className="check"><input type="checkbox" checked={g.open} aria-label={t("actions.settings.groupOpen", { n: i + 1 })} onChange={(e) => putGroup(i, { open: e.target.checked })} />{t("actions.settings.groupOpen", { n: i + 1 })}</label>
              <button className="plain" aria-label={t("actions.settings.removeGroup", { n: i + 1 })} onClick={() => set({ groups: settings.groups.filter((_, j) => j !== i) })}>{t("actions.new.removeCondition")}</button>
            </div>
            <div className="inline wide" style={{ flexWrap: "wrap" }}>
              {parameters.map((p) => (
                <label key={p.column} className="check">
                  <input type="checkbox" checked={g.columns.includes(p.column)} aria-label={t("actions.settings.groupHas", { n: i + 1, name: p.name })}
                    onChange={(e) => set({ groups: groupedParameters.assign(settings.groups, i, p.column, e.target.checked) })} />
                  {p.name}
                </label>
              ))}
            </div>
          </div>
        ))}
        {settings.groups.length < MAX_GROUPS && <div><button className="plain" onClick={() => set({ groups: [...settings.groups, { title: "", columns: [], open: false }] })}>{t("actions.settings.addGroup")}</button></div>}
      </div>
      <div className="field">
        <span className="caption">{t("actions.settings.extra")}</span>
        {settings.extra.map((e, i) => (
          <div key={i} className="inline wide">
            <input type="text" aria-label={t("actions.settings.extraLabel", { n: i + 1 })} value={e.label} maxLength={MAX_TEXT} onChange={(ev) => putExtra(i, { label: ev.target.value })} />
            <label className="check"><input type="checkbox" checked={e.required} aria-label={t("actions.settings.extraRequired", { n: i + 1 })} onChange={(ev) => putExtra(i, { required: ev.target.checked })} />{t("actions.settings.extraRequired", { n: i + 1 })}</label>
            <button className="plain" aria-label={t("actions.settings.removeExtra", { n: i + 1 })} onClick={() => set({ extra: settings.extra.filter((_, j) => j !== i) })}>{t("actions.new.removeCondition")}</button>
          </div>
        ))}
        {settings.extra.length < MAX_EXTRA && <div><button className="plain" onClick={() => set({ extra: [...settings.extra, { label: "", required: false }] })}>{t("actions.settings.addExtra")}</button></div>}
      </div>
      <label className="field">
        <span className="caption">{t("actions.settings.submitLabel")}</span>
        <input type="text" value={settings.submit_label} maxLength={MAX_TEXT} placeholder={t("actions.settings.submitPlaceholder")} onChange={(e) => set({ submit_label: e.target.value })} />
      </label>
      <label className="field">
        <span className="caption">{t("actions.settings.success")}</span>
        <input type="text" value={settings.success_message} maxLength={MAX_MESSAGE} onChange={(e) => set({ success_message: e.target.value })} />
      </label>
    </details>
  );
}
