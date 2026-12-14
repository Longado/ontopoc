import React from "react";
import { getRelations, getType } from "./api.js";
import { STEP_OPS, addStep, canAddStep, moveStep, otherEnd, removeStep, stepRelations, stepSaid } from "./chainModel.js";
import { moveMap, removeMap } from "./actionSettingsModel.js";
import { t } from "./i18n/index.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";

/** One step: its kind, the relation it follows, the properties it writes at the other end, and the properties of this object it copies. */
function Step({ n, step, last, relations, typeId, rootProps, setProps, onChange, onUp, onDown, onRemove }) {
  const relation = relations.find((r) => r.id === step.relation);
  const otherId = step.op === "set" ? typeId : relation ? otherEnd(relation, typeId) : null;
  const [other] = useLoad(() => (otherId ? getType(otherId) : Promise.resolve(null)), [otherId]);
  const props = (other.data?.properties ?? []).filter((p) => step.op === "create" || !p.key);
  const toggle = (column, on) => onChange({ properties: on ? [...step.properties, column] : step.properties.filter((c) => c !== column) });
  const setCopy = (i, next) => onChange({ copy: step.copy.map((c, j) => (j === i ? { ...c, ...next } : c)) });
  return (
    <li className="chain-step">
      <div className="inline wide">
        <strong>{t("actions.chain.step", { n })}</strong>
        <span className="muted small">{t(`actions.chain.add.${step.op}`)}</span>
        <button className="plain" aria-label={t("actions.chain.up", { n })} disabled={n === 1} onClick={onUp}>{"\u2191"}</button>
        <button className="plain" aria-label={t("actions.chain.down", { n })} disabled={last} onClick={onDown}>{"\u2193"}</button>
        <button className="plain" aria-label={t("actions.chain.remove", { n })} onClick={onRemove}>{t("actions.new.removeCondition")}</button>
      </div>
      {step.op !== "set" && (
        <Select label={t("actions.chain.relation", { n })} value={step.relation} onChange={(v) => onChange({ relation: v, properties: [], copy: [] })}>
          <option value="">{t("actions.chain.pickRelation")}</option>
          {relations.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </Select>
      )}
      {(step.op === "set" || relation) && (
        <div className="field">
          <span className="caption">{t("actions.chain.props", { n })}</span>
          {step.op !== "set" && other.status === "loading" && <span className="muted small">{t("actions.chain.loading")}</span>}
          <div className="inline wide" style={{ flexWrap: "wrap" }}>
            {(step.op === "set" ? setProps : props).map((p) => (
              <label key={p.column} className="check">
                <input type="checkbox" checked={step.properties.includes(p.column)} aria-label={t("actions.chain.propAria", { n, name: p.name })} onChange={(e) => toggle(p.column, e.target.checked)} />
                {p.name}
              </label>
            ))}
          </div>
        </div>
      )}
      {step.op !== "set" && relation && (
        <div className="field">
          {step.copy.map((c, i) => (
            <div className="inline wide" key={i}>
              <Select label={t("actions.chain.copyTo", { n })} value={c.to} onChange={(to) => setCopy(i, { to })}>
                <option value="">{t("actions.chain.pickProp")}</option>
                {props.map((p) => <option key={p.column} value={p.column}>{p.name}</option>)}
              </Select>
              <Select label={t("actions.chain.copyFrom", { n })} value={c.from} onChange={(from) => setCopy(i, { from })}>
                <option value="">{t("actions.chain.pickProp")}</option>
                {rootProps.map((p) => <option key={p.column} value={p.column}>{p.name}</option>)}
              </Select>
              <button className="plain" onClick={() => onChange({ copy: step.copy.filter((_, j) => j !== i) })}>{t("actions.chain.removeCopy")}</button>
            </div>
          ))}
          <div><button className="plain" onClick={() => onChange({ copy: [...step.copy, { to: "", from: "" }] })}>{t("actions.chain.addCopy")}</button></div>
        </div>
      )}
      <p className="muted small">{stepSaid(step, relations, Object.fromEntries([...rootProps, ...(other.data?.properties ?? [])].map((p) => [p.column, p.name])))}</p>
    </li>
  );
}

/** The chain editor: ordered steps, each added by kind, moved up or down, or removed; at most five. `steps` is the form's list. */
export function ChainEditor({ typeId, rootProps, setProps, steps, onChange }) {
  const [all] = useLoad(getRelations, []);
  const relations = stepRelations(all.data ?? [], typeId);
  const patch = (i, next) => onChange(steps.map((s, j) => (j === i ? { ...s, ...next } : s)));
  return (
    <div className="field">
      <span className="caption">{t("actions.chain.title")}</span>
      {!steps.length && <span className="muted small">{t("actions.chain.none")}</span>}
      <ol className="chain-steps">
        {steps.map((s, i) => (
          <Step key={i} n={i + 1} step={s} last={i === steps.length - 1} relations={relations} typeId={typeId} rootProps={rootProps} setProps={setProps}
            onChange={(next) => patch(i, next)} onUp={() => onChange(moveStep(steps, i, -1), moveMap(steps.length, i, -1))} onDown={() => onChange(moveStep(steps, i, 1), moveMap(steps.length, i, 1))} onRemove={() => onChange(removeStep(steps, i), removeMap(steps.length, i))} />
        ))}
      </ol>
      {all.status === "ready" && !relations.length && <span className="muted small">{t("actions.chain.noRelations")}</span>}
      {canAddStep(steps) ? (
        <div className="inline wide" style={{ flexWrap: "wrap" }}>
          {STEP_OPS.map((op) => <button key={op} className="plain" disabled={op !== "set" && !relations.length} onClick={() => onChange(addStep(steps, op))}>{t(`actions.chain.add.${op}`)}</button>)}
        </div>
      ) : <span className="muted small">{t("actions.chain.problem.many")}</span>}
      <span className="muted small">{t("actions.chain.after")}</span>
    </div>
  );
}
