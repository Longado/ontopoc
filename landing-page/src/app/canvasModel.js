// The canvas of the pipeline editor, without a browser: a link, a move, a delete change the same definition the step forms change, with the same patches
// (readPatch); the places of the cards are kept beside the definition, in this browser, never in the saved JSON; what each card counts; why a card is out of date.

import { t } from "./i18n/index.js";
import { branchOwners, inReadingOrder, inputsOf, linkSteps, numberText, readPatch, snap, stepTitle, updateStep } from "./pipelineModel.js";

const readsOf = (step, owners) => [...new Set(inputsOf(step).map((i) => owners[i] ?? i))];

/** The reads the engine refuses for their order (check_pipeline: a step reads only steps written before it; a split is read through its branches): [{id, reads}].
 * A read not set yet, or of a step that does not exist, is not an order problem. */
export function laterReads(steps) {
  const owners = branchOwners(steps);
  const ids = new Set(steps.map((s) => s.id));
  const before = new Set();
  const out = [];
  for (const s of steps) {
    for (const ref of inputsOf(s)) if (ids.has(owners[ref] ?? ref) && !before.has(owners[ref] ?? ref)) out.push({ id: s.id, reads: ref });
    before.add(s.id);
  }
  return out;
}

/** A link drawn from `from`'s out-port to `to` (`slot` "left" | "right" for a join, by where it was dropped): {spec, id} with the patch the step's form would make,
 * the steps put back in reading order; or {error} with the reason's key (linkSteps' reasons; "same" also for a join's other side, which the form does not offer). */
export function canvasLink(spec, from, to, slot, nodes = {}) {
  const made = linkSteps(spec.steps, from, to, slot);
  if (made.error) return { error: made.error };
  const dst = spec.steps.find((s) => s.id === to);
  const side = slot === "right" ? "right" : "left";
  if (dst.type === "join") {
    const owners = branchOwners(spec.steps);
    const other = dst[side === "right" ? "left" : "right"];
    if (other != null && (owners[other] ?? other) === from) return { error: "same" };
  }
  const id = dst.type === "join" ? made.patch[side] : dst.type === "union" ? made.patch.inputs.at(-1) : made.patch.from;
  const next = updateStep(spec, to, readPatch(dst, dst.type === "join" ? side : "from", id, nodes));
  const steps = inReadingOrder(next.steps);
  if (laterReads(steps).length) return { error: "loop" };
  return { spec: { ...next, steps }, id: to };
}

/** The step moved `by` places in the list (the order the forms and the engine read): {spec}, or {error: "order", spec, reader} unchanged when a step (`reader`) would then
 * read a later one. */
export function moveStep(spec, id, by) {
  const i = spec.steps.findIndex((s) => s.id === id);
  const to = i + by;
  if (i < 0 || to < 0 || to >= spec.steps.length || by === 0) return { error: "edge", spec };
  const steps = [...spec.steps];
  const [step] = steps.splice(i, 1);
  steps.splice(to, 0, step);
  const later = laterReads(steps);
  return later.length ? { error: "order", spec, reader: later[0].id } : { spec: { ...spec, steps } };
}

// --- where the cards stand: kept in this browser per pipeline, beside the definition. A position in the saved JSON would be a new definition version, and a
// --- confirmed pipeline would need another look for a moved card.

const placesKey = (name) => `ontopoc.pipeline.places.${name}`;

/** A card dropped at (x, y), on the 8px grid. */
export const placeNode = (places, id, x, y) => ({ ...places, [id]: { x: snap(x), y: snap(y) } });

/** The places kept for pipeline `name` ({} when none, or storage is off); with `steps`, only those of steps that still exist. */
export function readPlaces(storage, name, steps = null) {
  if (!name || !storage) return {};
  let kept = {};
  try {
    kept = JSON.parse(storage.getItem(placesKey(name)) ?? "{}") ?? {};
  } catch {
    return {};
  }
  if (!steps) return kept;
  const ids = new Set(steps.map((s) => s.id));
  return Object.fromEntries(Object.entries(kept).filter(([id]) => ids.has(id)));
}

export function keepPlaces(storage, name, places) {
  if (!name || !storage) return;
  try {
    if (Object.keys(places).length) storage.setItem(placesKey(name), JSON.stringify(places));
    else storage.removeItem(placesKey(name));
  } catch { /* storage may be off: the places last for this visit */ }
}

// --- what a card counts ---

/** Rows in and out of a node (a run record's or a dry run's, the same shape), and the step's own counts: [{level: "info" | "warn", text}] — the rows a step added
 * or dropped, a join's fan-out (rows beyond its left input, from a repeated key on the right), a split's rows per branch and the rows in none, a union's repeated rows. */
export function nodeCounts(node) {
  if (!node) return { into: [], out: null, own: [] };
  const own = [];
  const into = node.rows_in ?? [];
  if (node.type === "join") {
    if (node.join?.extra_rows > 0) own.push({ level: "warn", text: t("pipeline.canvas.own.fanout", { count: node.join.extra_rows, n: numberText(node.join.extra_rows) }) });
  } else if (node.type === "split" && node.split) {
    for (const b of node.split.branches ?? []) own.push({ level: "info", text: t("pipeline.canvas.own.branch", { id: b.id, n: numberText(b.rows) }) });
    if (node.split.unassigned) own.push({ level: "warn", text: t("pipeline.canvas.own.nobranch", { count: node.split.unassigned, n: numberText(node.split.unassigned) }) });
  } else if (node.type === "union") {
    if (node.union?.same_rows?.count) own.push({ level: "warn", text: t("pipeline.canvas.own.repeated", { count: node.union.same_rows.count, n: numberText(node.union.same_rows.count) }) });
  } else if (node.type !== "input" && into.length === 1 && typeof node.rows_out === "number" && node.rows_out !== into[0]) {
    const delta = node.rows_out - into[0];
    own.push({ level: "info", text: t("pipeline.canvas.own.delta", { count: Math.abs(delta), sign: delta > 0 ? "+" : "−", n: numberText(Math.abs(delta)) }) });
  }
  return { into, out: node.rows_out ?? null, own };
}

/** Whose counts the cards show: the run's when it succeeded on this definition version and nothing is unsaved, else the dry run of the draft. */
export function countsFrom({ run, dry, version, dirty }) {
  if (run && run.status === "success" && run.definition_version === version && !dirty) return { from: "run", run: run.id, nodes: Object.fromEntries((run.nodes ?? []).map((n) => [n.id, n])) };
  return { from: "dry", run: null, nodes: dry };
}

// --- why a card is out of date ---

export const STALE_CAUSES = ["data", "definition", "parent", "ancestor"];   // the service's four words (object_types.stale_word)
const staleWord = (cause) => t(`pipeline.canvas.stale.${cause}`);
const inputKey = (s) => (s.view ? `view:${s.view}` : s.version != null ? `${s.dataset}@v${s.version}` : s.dataset);

/** {step id: {cause, word, reason}} for the cards out of date against the last successful run. The roots: an input whose dataset version moved since that run
 * (data), a step added or changed since its definition (`changed`, the ids; definition), an output the service says is stale (its cause and words), and,
 * while the service says the pipeline is out of date through what it stands on (its `via`, parent or ancestor), an input the service names in `waiting_on`: a
 * view by its id, a pipeline-written dataset by the producer named (one whose producer this person may not see only when exactly one such input is left to
 * explain a named producer). An input the service does not name is not marked: upstreamNote says the pipeline may be out of date instead. Every other step
 * reading a root is "Upstream" (directly) or "Far upstream". */
export function staleCauses({ steps, detail, datasets = [], run = null, changed = [] }) {
  const out = {};
  const mark = (id, cause, reason) => { out[id] = { cause, word: staleWord(cause), reason }; };
  const via = detail?.state === "needs_look" && (detail.via === "parent" || detail.via === "ancestor") ? detail.via : null;
  const origin = Object.fromEntries(datasets.map((d) => [d.name, d.origin ?? ""]));
  const inputs = steps.filter((x) => x.type === "input");
  const waiting = via ? detail.waiting_on ?? [] : [];
  const views = new Set(waiting.filter((w) => String(w.id).startsWith("objview:") && w.state !== "confirmed").map((w) => String(w.id).slice("objview:".length)));
  const producers = new Set(waiting.filter((w) => String(w.id).startsWith("pipeline:")).map((w) => String(w.id).slice("pipeline:".length)));
  const producerOf = (name) => /^pipeline:(.*)@run\d+$/.exec(origin[name] ?? "")?.[1] ?? null;
  const explained = new Set(inputs.map((x) => producerOf(x.dataset)).filter((p) => p != null && producers.has(p)));
  const hidden = inputs.filter((x) => x.dataset && origin[x.dataset] === "pipeline");   // its producer is not shown to this person
  const named = (x) => (x.view ? views.has(x.view) : producers.has(producerOf(x.dataset)) || ([...producers].some((p) => !explained.has(p)) && hidden.length === 1 && hidden[0] === x));
  for (const s of inputs) {
    const key = inputKey(s);
    const was = run?.input_versions?.[key];
    const now = detail?.inputs_now?.[key];
    if (key && !key.includes("@v") && was != null && now != null && was !== now) mark(s.id, "data", t("pipeline.canvas.stale.dataWhy", { name: key.replace(/^view:/, ""), was, now }));
    else if (via && named(s)) out[s.id] = { cause: via, word: staleWord(via), reason: detail.reason || detail.reason_hidden || "", upstream: true };
  }
  if (run && detail && run.definition_version !== detail.definition_version) {
    for (const id of changed) if (steps.some((s) => s.id === id) && !out[id]) mark(id, "definition", t("pipeline.canvas.stale.definitionWhy", { was: run.definition_version, now: detail.definition_version }));
  }
  for (const s of steps.filter((x) => x.type === "output")) {
    const o = (detail?.outputs ?? []).find((x) => x.dataset === s.name && x.stale);
    if (o && STALE_CAUSES.includes(o.cause)) mark(s.id, o.cause, o.reason ?? "");
  }
  const roots = new Set(Object.keys(out));
  const owners = branchOwners(steps);
  const byId = Object.fromEntries(steps.map((s) => [s.id, s]));
  for (const s of steps) {
    if (out[s.id]) continue;
    const reads = readsOf(s, owners).filter((i) => out[i]);
    const root = reads.find((i) => roots.has(i));
    if (root) mark(s.id, "parent", t("pipeline.canvas.stale.parentWhy", { name: stepTitle(byId[root], steps) }));
    else if (reads.length) mark(s.id, "ancestor", t("pipeline.canvas.stale.ancestorWhy", { name: stepTitle(byId[reads[0]], steps) }));
  }
  return out;
}

/** The pipeline-wide words when the service says it is out of date through what it stands on but names no input a card stands for (a set of code
 * meanings, a producer that cannot be told apart): "May be out of date (upstream)", with the service's reason; "" otherwise. */
export function upstreamNote(detail, stale) {
  const via = detail?.state === "needs_look" && (detail.via === "parent" || detail.via === "ancestor");
  if (!via || Object.values(stale ?? {}).some((x) => x.upstream)) return "";
  const reason = detail.reason || detail.reason_hidden || "";
  return reason ? t("pipeline.canvas.stale.maybeWhy", { reason }) : t("pipeline.canvas.stale.maybe");
}

/** Whether a link drawn from `from` to `to` (on `slot`) would be taken: what the card lights up as while the link is drawn. */
export const canLink = (steps, from, to, slot = "left") => !canvasLink({ steps }, from, to, slot).error;
