import React, { useState } from "react";
import { createAiProperty, drawAiRows, labelAiRows, recomputeAiProperty, reviewAiProperty, updateAiProperty } from "./api.js";
import { AI_OUTPUTS, aiBadge, aiCallsText, aiFormFromLine, aiOriginText, aiPayload, aiProblem, aiRowsHiddenText, aiValuesText, emptyAiForm } from "./aiPropertyModel.js";
import { modelWrittenBadge } from "./datasetModel.js";
import { t } from "./i18n/index.js";
import { SampleReview } from "./LlmEditor.jsx";
import { joinList } from "./typeModel.js";

/** "AI-generated", grey with who can confirm it while it is not confirmed. Shown wherever the property is: its card, the objects table, the explorer. */
export function AiBadge({ item }) {
  const badge = aiBadge(item);
  if (!badge) return null;
  return (
    <>
      <span className={badge.grey ? "badge muted" : "badge badge-ai"}>{badge.text}</span>
      {badge.waiting && <span className="muted small"> {badge.waiting}</span>}
    </>
  );
}

/** "AI-written" beside a column whose cells a model wrote (model_written: a column of a dataset the case drafter or a pipeline's AI step wrote, carried into what is
 * made from it). Nothing for an AI-generated property, whose AiBadge says so. */
export function ModelWrittenBadge({ item }) {
  const text = modelWrittenBadge(item);
  return text ? <> <span className="badge badge-ai">{text}</span></> : null;
}

/** The AI part of a property's card: where it comes from, where its values stand, what keeps it from being confirmed, the sample review and Recompute. */
export function AiCardPart({ line, mayBuild, onChanged }) {
  const ai = line.ai;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(null);
  const recompute = async (retryFailed = false) => {
    setBusy(true);
    setError("");
    try {
      setDone(await recomputeAiProperty(line.type, line.id, retryFailed));
      onChanged();
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  const review = { review: ai.review, kind: ai.output.kind, choices: ai.output.choices ?? [], fields: [], inputs: ai.inputs, labels: ai.labels };
  const actions = {
    draw: async () => (await drawAiRows(line.type, line.id, 20)).rows,
    label: (labels, remove) => labelAiRows(line.type, line.id, labels, remove),
    review: () => reviewAiProperty(line.type, line.id),
  };
  const valuesText = aiValuesText(ai.values);
  return (
    <div className="ai-box">
      <p className="muted small">{aiOriginText(ai)}</p>
      <p className="muted small">{t("types.ai.format", { output: ai.output_words, columns: joinList(ai.inputs.map((c) => `“${c}”`)) })}</p>
      {ai.unsent.length > 0 && <p className="muted small">{t("types.ai.unsentHint", { columns: joinList(ai.unsent.map((c) => `“${c}”`)) })}</p>}
      {valuesText && <p className="warn">{valuesText}</p>}
      {line.ai_unready?.map((u) => <p key={u} className="muted small">{u}</p>)}
      {mayBuild && (
        <>
          <div className="inline wide">
            <button className="secondary" onClick={() => recompute(false)} disabled={busy}>{busy ? t("types.ai.recomputing") : t("types.ai.recompute")}</button>
            {ai.values.to_retry > 0 && <button className="plain" onClick={() => recompute(true)} disabled={busy}>{t("types.ai.retryFailed", { n: ai.values.to_retry })}</button>}
            <span className="muted small">{aiCallsText(ai.values)}</span>
          </div>
          <p className="muted small">{t("types.ai.recomputeHint")}</p>
          {done && <p className="muted small">{t("types.ai.recomputed", { ...done.counts })}</p>}
          {error && <p className="error">{error}</p>}
          <details>
            <summary>{t("types.ai.reviewTitle")}</summary>
            {aiRowsHiddenText(ai.rows_hidden) && <p className="muted small">{aiRowsHiddenText(ai.rows_hidden)}</p>}
            <SampleReview state={review} actions={actions} reload={onChanged} />
          </details>
        </>
      )}
    </div>
  );
}

/** "Add AI property", or (with `editing`) the change of a saved one: every change of what it asks puts it forward again. */
export function AiForm({ type, options, editing, onSaved, onCancel }) {
  const [form, setForm] = useState(editing ? aiFormFromLine(editing) : emptyAiForm());
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const allowed = options.allowed.map((c) => c.name);
  const problem = aiProblem(form, allowed);
  const edit = (next) => {
    setForm(next);
    setError("");
  };
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await (editing ? updateAiProperty(aiPayload(type, form), editing.version) : createAiProperty(aiPayload(type, form)));
      onSaved();
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  if (!options.model) return <p className="muted">{t("types.ai.noModel")}</p>;
  return (
    <section>
      <h2 className="section">{editing ? t("types.derived.editTitle", { name: editing.name }) : t("types.ai.newTitle")}</h2>
      <p className="muted small">{t("types.ai.intro")}</p>
      <label className="field">
        <span className="caption">{t("types.derived.name")}</span>
        <input type="text" value={form.name} maxLength={40} onChange={(e) => edit({ ...form, name: e.target.value })} />
      </label>
      <label className="field">
        <span className="caption">{t("types.derived.english")}</span>
        <input type="text" value={form.english_name} maxLength={40} disabled={!!editing} placeholder={t("types.derived.englishPlaceholder")} onChange={(e) => edit({ ...form, english_name: e.target.value })} />
      </label>
      <label className="field">
        <span className="caption">{t("types.ai.prompt")}</span>
        <textarea rows={3} value={form.prompt} onChange={(e) => edit({ ...form, prompt: e.target.value })} />
        <span className="muted small">{t("types.ai.promptHint", { columns: joinList(allowed.map((c) => `$${c}`)) })}</span>
        {options.unsent.length > 0 && <span className="muted small">{t("types.ai.unsentHint", { columns: joinList(options.unsent.map((c) => `“${c}”`)) })}</span>}
      </label>
      <div className="field">
        <span className="caption">{t("types.ai.output")}</span>
        <div className="inline">
          {AI_OUTPUTS.map((k) => (
            <label key={k} className="check"><input type="radio" name="ai-output" checked={form.outputKind === k} onChange={() => edit({ ...form, outputKind: k })} />{t(`types.ai.output.${k}`)}</label>
          ))}
        </div>
        {form.outputKind === "choice" && (
          <label className="field"><span className="caption">{t("types.ai.choices")}</span>
            <textarea rows={4} value={form.choices} onChange={(e) => edit({ ...form, choices: e.target.value })} />
          </label>
        )}
        {form.outputKind === "number" && (
          <div className="inline wide">
            <label className="field"><span className="caption">{t("types.ai.min")}</span><input type="text" inputMode="decimal" value={form.min} onChange={(e) => edit({ ...form, min: e.target.value })} /></label>
            <label className="field"><span className="caption">{t("types.ai.max")}</span><input type="text" inputMode="decimal" value={form.max} onChange={(e) => edit({ ...form, max: e.target.value })} /></label>
          </div>
        )}
        {form.outputKind === "text" && (
          <label className="field"><span className="caption">{t("types.ai.maxChars")}</span>
            <input type="text" inputMode="numeric" value={form.maxChars} onChange={(e) => edit({ ...form, maxChars: e.target.value })} />
          </label>
        )}
      </div>
      <label className="field">
        <span className="caption">{t("types.ai.minMatch", { rows: options.min_labelled })}</span>
        <input type="text" inputMode="numeric" value={form.minMatch} onChange={(e) => edit({ ...form, minMatch: e.target.value })} />
      </label>
      <label className="field">
        <span className="caption">{t("types.derived.description")}</span>
        <input type="text" value={form.description} maxLength={200} onChange={(e) => edit({ ...form, description: e.target.value })} />
      </label>
      <p className="muted small">{t("types.ai.model", { model: options.model })}</p>
      <div className="inline wide">
        <button className="primary" onClick={save} disabled={busy || !!problem}>{editing ? t("types.derived.saveVersion") : t("common.save")}</button>
        {onCancel && <button className="plain" onClick={onCancel}>{t("common.cancel")}</button>}
        {problem && <span className="muted small">{problem}</span>}
      </div>
      {error && <p className="error">{error}</p>}
    </section>
  );
}
