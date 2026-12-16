import React, { useEffect, useRef, useState } from "react";
import { getDatasets, getPipelineOptions, getPipelineRun, getPipelineVersions, markAssistantTurn, pipelineSummary, previewNode, runPipeline, savePipeline } from "./api.js";
import { AiDraftPanel, RunDialog } from "./AiDraftPanel.jsx";
import { useAuth } from "./Auth.jsx";
import { isAdmin } from "./authModel.js";
import { takeHandover } from "./assistantModel.js";
import { canvasLink, countsFrom, moveStep, staleCauses, upstreamNote } from "./canvasModel.js";
import { t } from "./i18n/index.js";
import { PipelineBar } from "./PipelineBar.jsx";
import { PipelineGraph } from "./PipelineGraph.jsx";
import { KindChip, PIcon } from "./PipelineIcons.jsx";
import { PipelinePanel } from "./PipelinePanel.jsx";
import { KIND_LABEL, addStep, allIssues, dataInput, findSteps, unlinkSteps, updateStep, applyDraft, cardFlags, durationText, friendlyError, kindLine, newStep, orphans, removeStep, rowsText, runBlockReason, runResults, runStart, sameSpec, stepTitle, withBranchNodes } from "./pipelineModel.js";
import { CHANGED_BY_OTHER } from "./pipelineServerText.js";
import { hrefFor } from "./routeModel.js";
import { addStepGroups, ready } from "./readinessModel.js";
import { StepEditor } from "./StepEditors.jsx";
import { useReadiness } from "./useReadiness.js";
import { useSettled } from "./useSettled.js";
import { usePopover } from "./ui/MoreMenu.jsx";

const ADDABLE_GROUPS = [["input", ["input"]], ["transform", ["join", "transform", "union", "split"]], ["ai", ["llm"]], ["code", ["python"]], ["output", ["output"]]];
const TOAST_MS = 5000;

/** While there are unsaved changes: closing or reloading the tab asks, and so does following a link to another page of the app. (The browser's back button cannot be stopped from here.) */
function useLeaveGuard(dirty) {
  useEffect(() => {
    if (!dirty) return undefined;
    const onUnload = (e) => {
      e.preventDefault();
      e.returnValue = "";
    };
    const onClick = (e) => {
      const link = e.target instanceof Element ? e.target.closest("a[href]") : null;
      const to = link?.getAttribute("href");
      if (to?.startsWith("#") && to !== window.location.hash && !window.confirm(t("pipeline.editor.leaveAsk"))) {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    window.addEventListener("beforeunload", onUnload);
    document.addEventListener("click", onClick, true);
    return () => {
      window.removeEventListener("beforeunload", onUnload);
      document.removeEventListener("click", onClick, true);
    };
  }, [dirty]);
}

/** While the editor is open the app's navigation folds to its icons (CSS: body.pl-editing), so that the canvas gets the width. */
function useFullBleed() {
  useEffect(() => {
    document.body.classList.add("pl-editing");
    return () => document.body.classList.remove("pl-editing");
  }, []);
}

/** "Add step": the kinds of step, grouped, in a menu over the canvas. Python is left out where this server cannot run it; an admin sees it greyed, with what to do. */
function AddStep({ onAdd, readiness }) {
  const [open, setOpen, ref] = usePopover();
  const admin = isAdmin(useAuth().user);
  return (
    <span className="menu-wrap" ref={ref}>
      <button type="button" className="pl-tool primary-soft" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}><PIcon name="plus" /> {t("pipeline.editor.addStep")}</button>
      {open && (
        <div className="menu pl-add-menu" role="menu">
          {addStepGroups(ADDABLE_GROUPS, readiness, admin).map(([group, kinds]) => (
            <div key={group} className="pl-add-group">
              <p className="menu-label">{t(`pipeline.editor.group.${group}`)}</p>
              {kinds.map(({ kind: k, off }) => (
                <button key={k} type="button" role="menuitem" className="menu-item" disabled={Boolean(off)} title={off || undefined} onClick={() => { setOpen(false); onAdd(k); }}>
                  <KindChip step={{ type: k }} /> {KIND_LABEL[k]}{off && <span className="faint small"> · {off}</span>}
                </button>
              ))}
            </div>
          ))}
        </div>
      )}
    </span>
  );
}

/** "Add data": the workspace's datasets, each put on the canvas as an input step that already reads it; a filter once the list is long;
 * at the bottom, an empty input to choose later. */
function AddData({ datasets, onPick }) {
  const [open, setOpen, ref] = usePopover();
  const [q, setQ] = useState("");
  const names = datasets.map((d) => d.name).filter((n) => n.toLowerCase().includes(q.trim().toLowerCase()));
  return (
    <span className="menu-wrap" ref={ref}>
      <button type="button" className="pl-tool" aria-haspopup="menu" aria-expanded={open} onClick={() => { setOpen(!open); setQ(""); }}><PIcon name="input" /> {t("pipeline.editor.addData")} <PIcon name="chevronDown" size={12} /></button>
      {open && (
        <div className="menu pl-add-menu pl-data-menu" role="menu">
          {datasets.length > 6 && <input className="pl-data-filter" autoFocus type="search" value={q} placeholder={t("pipeline.editor.addDataFind")} onChange={(e) => setQ(e.target.value)} />}
          {!datasets.length && <p className="menu-label">{t("pipeline.editor.addDataNone")}</p>}
          <div className="pl-data-list">
            {names.map((n) => <button key={n} type="button" role="menuitem" className="menu-item" onClick={() => { setOpen(false); onPick(n); }}><KindChip step={{ type: "input" }} /> {n}</button>)}
          </div>
          <button type="button" role="menuitem" className="menu-item muted" onClick={() => { setOpen(false); onPick(""); }}>{t("pipeline.editor.addDataEmpty")}</button>
        </div>
      )}
    </span>
  );
}

/** The canvas search: type part of a step's name, kind or dataset; the matches drop down and a click (or Enter) selects the step, which the graph brings into view. */
function StepSearch({ steps, onPick }) {
  const [q, setQ] = useState("");
  const hits = findSteps(steps, q).slice(0, 8);
  const pick = (id) => { onPick(id); setQ(""); };
  return (
    <span className="menu-wrap pl-search">
      <PIcon name="search" size={14} />
      <input type="search" value={q} placeholder={t("pipeline.editor.search")} aria-label={t("pipeline.editor.search")} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && hits[0]) pick(hits[0].id); if (e.key === "Escape") setQ(""); }} />
      {q.trim() && (
        <div className="menu pl-search-menu" role="listbox">
          {hits.length ? hits.map((s) => <button key={s.id} type="button" role="option" aria-selected="false" className="menu-item" onClick={() => pick(s.id)}><KindChip step={s} /> {stepTitle(s, steps)}</button>)
            : <p className="menu-label">{t("pipeline.editor.searchNone")}</p>}
        </div>
      )}
    </span>
  );
}

/** The result of a run, as a toast at the bottom of the page: one sentence, a link to the record, a close button. A success goes away by itself; a failure stays until closed. */
function RunToast({ name, run, onClose, onReplaceOnce }) {
  const failed = run.status === "failed";
  useEffect(() => {
    if (failed) return undefined;
    const timer = setTimeout(onClose, TOAST_MS);
    return () => clearTimeout(timer);
  }, [run.id, failed]);
  return (
    <div className={`pl-toast${failed ? " failed" : ""}`} role={failed ? "alert" : "status"}>
      <PIcon name={failed ? "alert" : "success"} size={18} />
      <div className="pl-toast-body">
        <strong>{t(failed ? "pipeline.editor.toast.failed" : "pipeline.editor.toast.ok", { id: run.id })}</strong>
        <span>{t("pipeline.editor.toast.took", { time: durationText(run.duration_ms) })}</span>
        {run.outputs.map((o) => <span key={o.dataset}>{t("pipeline.editor.toast.wrote", { rows: rowsText(o.rows), version: o.version })} <a href={hrefFor({ page: "dataset", name: o.dataset, tab: "fields" })}>{o.dataset}</a></span>)}
        {(run.hold ?? []).map((h) => <span key={h.dataset}>{t(`pipeline.editor.hold.${h.reason}`, { dataset: h.dataset })} {t("pipeline.editor.hold.warn", { dataset: h.dataset })}</span>)}
        {onReplaceOnce && (run.hold ?? []).length > 0 && <button type="button" className="pl-btn" onClick={onReplaceOnce}>{t("pipeline.editor.hold.action")}</button>}
      </div>
      <a className="pl-toast-link" href={hrefFor({ page: "pipeline", name, view: "run", run: run.id })}>{t("pipeline.editor.toast.view")}</a>
      <button type="button" className="icon-btn" onClick={onClose} aria-label={t("pipeline.editor.toast.close")}><PIcon name="close" /></button>
    </div>
  );
}

/** The editing page: the graph fills the page, the steps can open as a list on the left, the selected step's editor sits on the right, and rows / columns / statistics / log in a drawer below.
 * Nothing is saved until Save. */
export function PipelineEditor({ detail, reload }) {
  useFullBleed();
  const name = detail.name;
  const handed = useRef(undefined);
  const fromAssistant = useRef(null);   // the service's receipt for the assistant's draft, sent with the save
  const assistantTurn = useRef(null);   // the kept assistant turn the draft came from: marked "saved" once the save succeeds
  const [draft, setDraft] = useState(detail.spec);
  const [selected, setSelected] = useState(detail.spec.steps[detail.spec.steps.length - 1]?.id ?? null);
  const [tab, setTab] = useState("rows");
  const [upto, setUpto] = useState(null);
  const [datasets, setDatasets] = useState([]);
  const [options, setOptions] = useState(null);
  const readiness = useReadiness();   // what this server can run: Python is not offered where it cannot
  const [asking, setAsking] = useState(false);
  const [confirmRun, setConfirmRun] = useState(false);
  const [saving, setSaving] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [stepsOpen, setStepsOpen] = useState(false);   // the list repeats the graph, so the graph gets the width until the person asks for the list
  const [size, setSize] = useState("normal");
  const [attempted, setAttempted] = useState(false);   // a step that is not set up is grey "Unconfigured" until the person saves or runs
  const [ran, setRan] = useState(null);   // the run that just finished, as its record: the numbers on the cards
  const [toast, setToast] = useState(null);   // the same run, as the message at the bottom
  useEffect(() => {
    setDraft(detail.spec);
  }, [detail.version]);
  useEffect(() => {
    // steps the assistant handed over wait in this tab until the editor opens: they are applied the way the AI panel's Apply does, as an unsaved draft
    if (handed.current === undefined) handed.current = takeHandover(window.sessionStorage, name);   // taken once, even if the effects run twice (development)
    const steps = handed.current?.steps;
    if (!steps) return;
    setDraft(applyDraft(detail.spec, steps));
    fromAssistant.current = handed.current.receipt;   // saving this draft with the receipt lets the service mark the pipeline "drafted by the assistant"
    assistantTurn.current = handed.current.turn;
    setSelected(steps[0].id);
    setUpto(null);
  }, []);
  useEffect(() => {
    getDatasets().then(setDatasets, () => {});
    getPipelineOptions().then(setOptions, () => {});
  }, []);
  const dirty = !sameSpec(draft, detail.spec);
  useLeaveGuard(dirty);
  // the last successful run (its counts on the cards, the input versions it read) and the steps added or changed since its definition: what the cards call out of date
  const lastRunId = (detail.outputs ?? []).find((o) => o.run != null)?.run ?? null;
  const [lastRun, setLastRun] = useState(null);
  const [changed, setChanged] = useState([]);
  useEffect(() => {
    let live = true;
    setLastRun(null);
    setChanged([]);
    if (lastRunId == null) return undefined;
    getPipelineRun(name, lastRunId).then((run) => {
      if (!live) return;
      setLastRun(run);
      if (run.definition_version !== detail.definition_version) {
        getPipelineVersions(name, run.definition_version, detail.definition_version).then((b) => live && setChanged((b.changes ?? []).filter((c) => c.change !== "DEL").map((c) => c.id)), () => {});
      }
    }, () => {});
    return () => { live = false; };
  }, [name, lastRunId, detail.definition_version]);
  useEffect(() => {
    if (dirty) setRan(null);   // the numbers on the cards belong to the definition that ran
  }, [dirty]);
  const issues = allIssues(draft.steps);
  const todoCount = Object.values(issues).reduce((n, list) => n + list.length, 0);
  const step = draft.steps.find((s) => s.id === selected) ?? null;
  const summary = useSettled(() => pipelineSummary(name, draft), JSON.stringify(draft));
  const nodes = withBranchNodes(Object.fromEntries((summary.data?.nodes ?? []).map((n) => [n.id, n])), draft.steps);   // a step that reads a branch sees its columns
  const preview = useSettled(() => (step && tab !== "log" ? previewNode(name, draft, step.id, upto) : Promise.resolve(null)), JSON.stringify([draft, selected, upto, tab === "log"]));
  const hasOutput = draft.steps.some((s) => s.type === "output");
  const hasAi = draft.steps.some((s) => s.type === "llm");

  const save = async () => {
    setAttempted(true);
    setSaving(true);
    setError("");
    try {
      await savePipeline(name, detail.version, draft, fromAssistant.current);
      fromAssistant.current = null;
      if (assistantTurn.current != null) markAssistantTurn(assistantTurn.current, { state: "saved", name }).catch(() => {});   // the history is a convenience
      assistantTurn.current = null;
      reload();
    } catch (e) {
      setError(e.message);
    }
    setSaving(false);
  };
  const startRun = (replaceOnce) => {   // the model's cost is shown first, for Replace once as for Run
    const start = runStart({ hasAi, replaceOnce });
    if (start.dialog) setConfirmRun(start);
    else run(start.replaceOnce);
  };
  const run = async (replaceOnce = false) => {
    setAttempted(true);
    setRunning(true);
    setError("");
    try {
      const made = await runPipeline(name, replaceOnce === true);
      const record = await getPipelineRun(name, made.id);   // stay on the graph: the run's rows are drawn on its cards
      setRan(record);
      setToast(record);
      reload();
    } catch (e) {
      setError(e.message);
    }
    setRunning(false);
  };
  const exportSpec = () => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(draft, null, 2)], { type: "application/json" }));
    link.download = `${name}.json`;
    link.click();
    URL.revokeObjectURL(link.href);
  };
  const add = (kind) => {
    const made = newStep(draft.steps, kind, selected, datasets.map((d) => d.name), options?.model ?? "");
    setDraft(addStep(draft, made));
    setSelected(made.id);
    setUpto(null);
  };
  const addData = (dataset) => {
    if (!dataset) return add("input");
    const made = dataInput(draft.steps, dataset);
    setDraft(addStep(draft, made));
    setSelected(made.id);
    setUpto(null);
  };
  const [relayout, setRelayout] = useState(0);
  const select = (id) => {
    setSelected(id);
    setUpto(null);
  };
  const link = (from, to, slot) => {
    const made = canvasLink(draft, from, to, slot, nodes);   // the same patch the step's form makes
    if (made.error) return made.error;
    setDraft(made.spec);
    setSelected(made.id);
    setUpto(null);
    return null;
  };
  /** Delete on a card or in the list: refused, with the words, while another step reads it. */
  const remove = (id) => {
    const made = removeStep(draft, id);
    if (made.blocked.length) return t("steps.edit.readers.blocked", { names: made.blocked.map(titleOfStep).join(", ") });
    setDraft(made.spec);
    if (selected === id) setSelected(null);
    return null;
  };
  /** A step moved up or down the list (the order the engine reads): refused when a step would then read one below it. */
  const move = (id, by) => {
    const made = moveStep(draft, id, by);
    if (made.error === "order") return t("pipeline.canvas.move.order", { name: titleOfStep(made.reader) });
    if (!made.error) setDraft(made.spec);
    return null;
  };
  const [listNote, setListNote] = useState("");
  useEffect(() => {
    if (!listNote) return undefined;
    const timer = setTimeout(() => setListNote(""), 4000);
    return () => clearTimeout(timer);
  }, [listNote]);
  const unlink = (from, to) => {
    const made = unlinkSteps(draft.steps, from, to);
    if (!made) return;
    setDraft(updateStep(draft, made.id, made.patch));
    setSelected(made.id);
    setUpto(null);
  };
  const lost = new Set(orphans(draft.steps));
  const reason = runBlockReason({ dirty, hasOutput, todo: todoCount, running });
  const results = runResults(ran);
  const counts = countsFrom({ run: lastRun, dry: nodes, version: detail.definition_version, dirty });
  const stale = dirty ? {} : staleCauses({ steps: draft.steps, detail, datasets, run: lastRun, changed });   // out of date against the saved definition
  const maybeStale = dirty ? "" : upstreamNote(detail, stale);   // out of date through something no card stands for
  const titleOfStep = (id) => { const x = draft.steps.find((s) => s.id === id); return x ? stepTitle(x, draft.steps) : id; };
  const firstTodo = Object.entries(issues).flatMap(([id, list]) => list.map((l) => (/[:\uff1a]/.test(l) || /^[(\uff08]/.test(titleOfStep(id)) ? l : t("pipeline.editor.todoLine", { title: titleOfStep(id), issue: l }))))[0];
  const problem = summary.status === "ready" && summary.data.error ? summary.data.error : summary.status === "error" ? summary.error : "";
  const quiet = Boolean(problem) && todoCount > 0 && !attempted;   // the engine objects to something the person has not set up yet: grey, not red
  const flags = step ? cardFlags(nodes[step.id]).filter((f) => f.level !== "note") : [];
  const readers = step ? removeStep(draft, step.id).blocked : [];
  return (
    <div className="pl pl-edit">
      <PipelineBar detail={detail} view="edit"
        meta={<span className={`pl-saved${dirty ? " unsaved" : ""}`}><i aria-hidden="true" />{dirty ? t("pipeline.editor.unsaved") : t("pipeline.editor.saved", { version: detail.definition_version })}</span>}
        actions={(
          <>
            <button type="button" className="secondary pl-btn" onClick={() => setAsking(true)} disabled={!options?.model_ready} title={options && !options.model_ready ? t("pipeline.editor.aiNoModel") : t("pipeline.editor.aiHint")}><PIcon name="sparkle" /> {t("pipeline.editor.ai")}</button>
            <button type="button" className="secondary pl-btn" onClick={save} disabled={!dirty || saving}>{saving ? t("pipeline.editor.saving") : t("pipeline.editor.save")}</button>
            <span className="run-wrap" title={reason || t("pipeline.editor.runHint")}>
              <button type="button" className="primary pl-btn" onClick={() => startRun(false)} disabled={Boolean(reason)}><PIcon name="play" size={14} /> {running ? t("pipeline.editor.running") : t("pipeline.editor.run")}</button>
            </span>
          </>
        )}
        more={[{ label: t("pipeline.editor.export"), onClick: exportSpec }, ...(dirty ? [{ label: t("pipeline.editor.discard"), danger: true, confirmText: t("pipeline.editor.discardAsk"), onClick: () => { setDraft(detail.spec); setAttempted(false); } }] : [])]} />
      <div className={`pl-work${stepsOpen ? " with-steps" : ""}${step ? " with-config" : ""} size-${size}`}>
        <aside className="pl-steps" aria-label={t("pipeline.editor.stepsAria")}>
          <div className="pl-side-head"><h2>{t("pipeline.editor.steps")}</h2><span className="pl-count">{draft.steps.length}</span></div>
          <ol>
            {draft.steps.map((s, i) => (
              <li key={s.id} className="pl-step-row">
                <button type="button" className={`step-item${selected === s.id ? " on" : ""}`} onClick={() => select(s.id)} aria-current={selected === s.id ? "true" : undefined}>
                  <KindChip step={s} />
                  <span className="step-text">
                    <span className="step-title">{stepTitle(s, draft.steps)}</span>
                    <span className="step-kind">{kindLine(s)}{lost.has(s.id) && ` · ${t("pipeline.graph.wontRun")}`}</span>
                  </span>
                  {issues[s.id] && <span className="pl-badge neutral">{t("pipeline.graph.unconfigured")}</span>}
                </button>
                <span className="pl-step-move">
                  <button type="button" className="icon-btn" disabled={i === 0} aria-label={t("pipeline.canvas.move.up")} title={t("pipeline.canvas.move.up")} onClick={() => setListNote(move(s.id, -1) ?? "")}><PIcon name="chevronDown" size={12} /></button>
                  <button type="button" className="icon-btn" disabled={i === draft.steps.length - 1} aria-label={t("pipeline.canvas.move.down")} title={t("pipeline.canvas.move.down")} onClick={() => setListNote(move(s.id, 1) ?? "")}><PIcon name="chevronDown" size={12} /></button>
                </span>
              </li>
            ))}
          </ol>
          {listNote && <p className="pl-note neutral" role="status"><PIcon name="info" size={14} /><span>{listNote}</span></p>}
        </aside>
        <div className="pl-center">
          <section className="pl-graph" aria-label={t("pipeline.editor.graphAria")}>
            <div className="pl-tools">
              <button type="button" className="pl-tool" aria-pressed={stepsOpen} onClick={() => setStepsOpen(!stepsOpen)}><PIcon name="steps" /> {t("pipeline.editor.steps")}</button>
              <span className="pl-tool-sep" aria-hidden="true" />
              <AddData datasets={datasets} onPick={addData} />
              <span className="pl-quick" role="group" aria-label={t("pipeline.editor.addStep")}>
                {["transform", "join", "union", "split", "llm", "python", "output"].filter((k) => k !== "python" || ready(readiness, "python_step")).map((k) => (
                  <button key={k} type="button" className="pl-tool icon" title={t("pipeline.editor.addKind", { kind: KIND_LABEL[k] })} aria-label={t("pipeline.editor.addKind", { kind: KIND_LABEL[k] })} onClick={() => add(k)}><KindChip step={{ type: k }} /></button>
                ))}
              </span>
              <AddStep onAdd={add} readiness={readiness} />
              <span className="pl-tool-sep" aria-hidden="true" />
              <button type="button" className="pl-tool icon" disabled={!step || readers.length > 0} title={!step ? t("pipeline.editor.deletePick") : readers.length ? t("steps.edit.readers.blocked", { names: readers.join(", ") }) : t("pipeline.editor.delete")} aria-label={t("pipeline.editor.delete")} onClick={() => remove(step.id)}><PIcon name="trash" /></button>
              <button type="button" className="pl-tool icon" title={t("pipeline.editor.autoLayout")} aria-label={t("pipeline.editor.autoLayout")} onClick={() => setRelayout((n) => n + 1)}><PIcon name="layout" /></button>
              {todoCount > 0 && <span className="pl-tool-note">{t("pipeline.editor.todoCount", { count: todoCount })}</span>}
              {draft.steps.length > 0 && Object.keys(counts.nodes ?? {}).length > 0 && <span className="pl-tool-note" title={counts.from === "run" ? t("pipeline.canvas.counts.runWhy", { id: counts.run }) : t("pipeline.canvas.counts.dryWhy")}>{counts.from === "run" ? t("pipeline.canvas.counts.run", { id: counts.run }) : t("pipeline.canvas.counts.dry")}</span>}
              {!step && draft.steps.length > 0 && <span className="pl-tool-note">{t("pipeline.panel.pick")}</span>}
              <StepSearch steps={draft.steps} onPick={select} />
            </div>
            <div className="pl-notices">
              {(detail.outputs ?? []).filter((o) => o.write_text).map((o) => <p key={o.dataset} className="pl-note neutral"><PIcon name="info" size={14} /><span>{t("pipeline.editor.writeNote", { dataset: o.dataset, text: o.write_text })}</span></p>)}
              {maybeStale && <p className="pl-note neutral"><PIcon name="clock" size={14} /><span>{maybeStale}</span></p>}
              {error && <p className="pl-note bad" role="alert"><PIcon name="alert" size={14} /><span>{friendlyError(error, draft.steps)} {error.includes(CHANGED_BY_OTHER) && <button type="button" className="plain" onClick={reload}>{t("pipeline.editor.reload")}</button>}</span></p>}
              {problem && (quiet
                ? <p className="pl-note neutral"><PIcon name="info" size={14} /><span><strong>{t("pipeline.graph.unconfigured")}.</strong> {t("pipeline.editor.quiet", { first: firstTodo })}</span></p>
                : <p className="pl-note bad" role="alert"><PIcon name="alert" size={14} /><span>{friendlyError(problem, draft.steps)}{summary.status === "ready" ? ` ${t("pipeline.editor.laterBlocked")}` : ""}</span></p>)}
            </div>
            <PipelineGraph steps={draft.steps} nodes={nodes} selected={selected} onSelect={select} issues={issues} results={results} place={name} relayout={relayout} onLink={link} onUnlink={unlink} counts={counts} stale={stale} onDelete={remove} onMove={move} />
          </section>
          {step && (
            <section className="pl-bottom" aria-label={t("pipeline.editor.bottomAria")}>
              <PipelinePanel tab={tab} setTab={setTab} preview={preview} upto={upto} onClearUpto={() => setUpto(null)} name={name} step={step} steps={draft.steps} node={nodes[step.id]} todo={issues[step.id] ?? []} size={size} setSize={setSize} />
            </section>
          )}
        </div>
        {step && (
          <aside className="pl-config" aria-label={t("pipeline.editor.configAria")}>
            <header className="pl-config-head">
              <KindChip step={step} size={28} />
              <div className="pl-config-title">
                <h2 title={stepTitle(step, draft.steps)}>{stepTitle(step, draft.steps)}</h2>
                <p>{step.type === "join" ? kindLine(step) : KIND_LABEL[step.type]}</p>
              </div>
              <button type="button" className="icon-btn" onClick={() => setSelected(null)} aria-label={t("pipeline.editor.closePanel")} title={t("pipeline.editor.closePanel")}><PIcon name="close" /></button>
            </header>
            <div className="pl-config-body">
              {issues[step.id] && <p className="pl-note neutral"><PIcon name="info" size={14} /><span><strong>{t("pipeline.graph.unconfigured")}.</strong> {issues[step.id].join("; ")}</span></p>}
              {flags.map((f) => <p key={f.text} className={`pl-note ${f.level === "bad" ? "bad" : "warn"}`}><PIcon name="alert" size={14} /><span>{f.text}</span></p>)}
              <StepEditor step={step} draft={draft} setDraft={setDraft} nodes={nodes} datasets={datasets} name={name} catalog={options?.operators ?? []} options={options} dirty={dirty} onPreviewTo={(i) => { setUpto(i); setTab("rows"); }} />
            </div>
            <footer className="pl-config-foot">
              <span className={`pl-foot-note${dirty ? " unsaved" : ""}`}><i aria-hidden="true" />{dirty ? t("pipeline.editor.footUnsaved") : t("pipeline.editor.footSaved")}</span>
              <button type="button" className="secondary danger-text" disabled={readers.length > 0} title={readers.length ? t("steps.edit.readers.blocked", { names: readers.join(", ") }) : ""} onClick={() => remove(step.id)}><PIcon name="trash" /> {t("steps.edit.removeStep")}</button>
            </footer>
          </aside>
        )}
      </div>
      {toast && <RunToast name={name} run={toast} onClose={() => setToast(null)} onReplaceOnce={reason ? null : () => { setToast(null); startRun(true); }} />}
      {asking && (
        <AiDraftPanel name={name} spec={draft} selected={selected} onClose={() => setAsking(false)}
          onApply={(steps) => { setDraft(applyDraft(draft, steps)); setSelected(steps[0].id); setUpto(null); }} />
      )}
      {confirmRun && <RunDialog name={name} spec={draft} onClose={() => setConfirmRun(false)} onGo={() => run(confirmRun.replaceOnce)} />}
    </div>
  );
}
