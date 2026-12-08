// The words of a document's rule items, as plain functions of what the service sends (rule_items.py, rule_levels.py). The service writes what an item says,
// its questions, its level, its use check and who may confirm it, in the asker's language; this only lays them out and builds the requests the forms send.
// The service checks every request again and stays the authority: a refusal comes back as its own sentence, shown at the field it is about.
import { canBuild } from "./authModel.js";
import { getLocale, t } from "./i18n/index.js";

/** One rule item in a document's list: its clause, what it says, its forms, its state, its open questions and, when it needs another look, why. */
export function ruleItemLine(item) {
  const open = item.state === "confirmed" ? [] : (item.questions ?? []).map((q) => q.says);
  return {
    id: item.id, state: item.state, says: item.says ?? "", quote: item.quote ?? "",
    clause: item.clause ? t("documents.rules.clause", { clause: item.clause }) : t("documents.rules.noClause"),
    forms: (item.forms ?? []).length ? t("documents.rules.forms", { forms: item.forms.join(", ") }) : t("documents.rules.noForms"),
    questions: open, reason: item.state === "needs_look" && item.reason ? item.reason : "",
    held: (item.problems ?? []).join(t("ask.sep")),
    drafted: item.drafted ? t("documents.rules.drafted", { model: item.drafted.model ?? "", version: item.drafted.prompt_version ?? "", by: item.drafted.by ?? "" }) : "",
  };
}

/** Clause numbers as a person types them: separated by commas or spaces, each once. */
export function parseClauses(text) {
  return [...new Set(String(text ?? "").split(/[\s,\uFF0C\u3001]+/).map((c) => c.trim()).filter(Boolean))];
}

/** A state map typed as "type.column" ({type, column}); null when left empty. */
export function parseStates(text) {
  const given = String(text ?? "").trim();
  if (!given) return null;
  const at = given.indexOf(".");
  return at > 0 ? { type: given.slice(0, at), column: given.slice(at + 1) } : { type: given, column: "" };
}

/** What one draft action came to, as the service counted it: a head line and one note per clause outcome. The model's own words (a quote dropped, a
 * refusal that quotes it) are marked fromModel, so the page shows them as the model's. */
export function draftSummary(result) {
  const r = result ?? {};
  const head = t("documents.draft.head", { drafted: (r.drafted ?? []).length, calls: r.calls ?? 0, max: r.max_calls ?? 3, model: r.model ?? "", version: r.prompt_version ?? "" });
  const notes = [
    ...(r.covered ?? []).map((c) => ({ kind: "covered", text: t("documents.draft.covered", { clause: c.clause, by: c.by }), fromModel: false })),
    ...(r.dropped ?? []).map((d) => ({ kind: "dropped", text: t("documents.draft.dropped", { clause: d.clause, reason: d.reason, said: d.said ?? "" }), fromModel: true })),
    ...(r.refused ?? []).map((x) => ({ kind: "refused", text: t("documents.draft.refused", { clause: x.clause, reason: x.reason }) + ((x.near ?? []).length ? t("documents.draft.near", { near: x.near.join(t("ask.sep")) }) : ""), fromModel: true })),
    ...(r.questions ?? []).map((q) => ({ kind: "question", text: t("documents.draft.question", { clause: q.clause }), fromModel: false })),
    ...(r.failed ?? []).map((f) => ({ kind: "failed", text: t("documents.draft.failed", { clauses: (f.clauses ?? []).join(t("ask.sep")), reason: f.reason }), fromModel: false })),
    ...((r.empty ?? []).length ? [{ kind: "empty", text: t("documents.draft.empty", { clauses: r.empty.join(t("ask.sep")) }), fromModel: false }] : []),
    ...((r.not_returned ?? []).length ? [{ kind: "not_returned", text: t("documents.draft.notReturned", { clauses: r.not_returned.join(t("ask.sep")) }), fromModel: false }] : []),
  ];
  return { head, notes, used: r.vocabulary ? t("documents.draft.vocabularyUsed", { name: r.vocabulary }) : "" };
}

/** The pick's value that means "type the name instead": no English name of a type can be this (they are names a person wrote, never with a leading space). */
export const TYPED_VOCABULARY = " typed";

/** The draft form's vocabulary choices: each confirmed vocabulary type the service lists ([{vocabulary, labels: {en, zh}}]), labelled in the page's language with
 * the other language's name beside it when it differs, then "another type: type its name". */
export function vocabularyOptions(list) {
  const zh = getLocale() === "zh";
  const options = (list ?? []).map(({ vocabulary, labels = {} }) => {
    const mine = (zh ? labels.zh : labels.en) || vocabulary;
    const other = (zh ? labels.en : labels.zh) || vocabulary;
    return { value: vocabulary, label: mine === other ? mine : zh ? `${mine}（${other}）` : `${mine} (${other})` };
  });
  return [...options, { value: TYPED_VOCABULARY, label: t("documents.draft.vocabularyTyped") }];
}

/** What a document's Rule items panel offers this person, side by side above the list: propose an item from a clause, and "Draft with AI" (rule_drafter.py).
 * Both only to a builder, and only on a confirmed document; the service checks again. */
export function panelActions(user, doc) {
  const may = canBuild(user) && doc?.state === "confirmed";
  return { propose: may, draft: may };
}

/** The tabs of a document's page. */
export const DOCUMENT_TABS = ["passages", "rules", "changes"];

export const LEVELS = ["drafted", "validated_by_use", "confirmed"];   // rule_levels.LEVELS, lowest first
const isToken = (user) => user?.token_id !== undefined && user?.token_id !== null;
const openQuestions = (item) => (item.state === "confirmed" ? [] : item.questions ?? []);

/** Whether this person may confirm the item, and if not why, mirroring the service (rule_items.confirm, access.PERSON_ONLY_POSTS): never a viewer, never a
 * request made with a token, never while the service says no (the one who put it forward or changed it since, or what holds it back). */
function confirmState(item, user) {
  if (item.state === "confirmed" || !canBuild(user)) return { may: false, why: "" };
  if (isToken(user)) return { may: false, why: t("documents.rules.why.token") };
  if (item.may_confirm === true) return { may: true, why: "" };
  if (item.proposed_by && item.proposed_by === user?.display_name) return { may: false, why: t("documents.rules.why.own") };
  if (item.held) return { may: false, why: item.held };
  if ((item.problems ?? []).length) return { may: false, why: t("documents.rules.why.held") };
  return { may: false, why: t("documents.rules.why.other") };
}

/** An item as its card shows it: its level (and its own level when what it reads holds it lower), its use check, who put it forward or confirmed it, who may
 * confirm it, whether this person may, the questions to answer first, and its written readings with which was picked and by whom. */
export function itemCard(item, user) {
  const level = item.level ?? { level: "drafted", own: "drafted", held_by: [] };
  const check = item.use_check ?? { status: "not_run", conditions: [] };
  const confirmation = item.confirmation;
  const readings = (item.readings ?? []).map((r, n) => ({ n, label: t("documents.rules.reading", { n: n + 1 }), says: r.says, forms: (r.forms ?? []).join(", "), chosen: item.chosen === n }));
  return {
    id: item.id,
    level: {
      key: level.level, word: t(`documents.rules.level.${level.level}`),
      note: level.own && level.own !== level.level ? t("documents.rules.level.own", { own: t(`documents.rules.levelOf.${level.own}`), count: (level.held_by ?? []).length }) : "",
    },
    useCheck: {
      status: check.status, word: t(`documents.rules.check.${check.status}`),
      lines: (check.conditions ?? []).map((c) => ({ key: c.key, says: c.says ?? c.key, why: c.why ?? "", ok: !c.problem })),
    },
    proposedBy: item.proposed_by ? t("documents.rules.proposedBy", { by: item.proposed_by }) : "",
    confirmedBy: item.state === "confirmed" && item.confirmed_by
      ? t("documents.rules.confirmedBy", { by: item.confirmed_by }) + (confirmation?.how === "self" ? t("documents.rules.selfConfirmed") : "") : "",
    whoCanConfirm: item.state !== "confirmed" && Array.isArray(item.who_can_confirm)
      ? (item.who_can_confirm.length ? t("documents.rules.whoCanConfirm", { names: item.who_can_confirm.join(t("ask.sep")) }) : t("documents.rules.nobodyCanConfirm")) : "",
    problems: item.problems ?? [],
    twins: (item.look_here_first ?? []).length,
    confirm: { ...confirmState(item, user), questions: openQuestions(item).map((q) => ({ key: q.key, says: q.says })) },
    readings,
    picked: item.chosen !== null && item.chosen !== undefined && readings.length && item.proposed_by ? t("documents.rules.picked", { n: item.chosen + 1, by: item.proposed_by }) : "",
    mayPick: canBuild(user) && readings.length > 0,
    pickLabel: t(item.state === "confirmed" ? "documents.rules.pickConfirmed" : "documents.rules.pick"),   // picking another reading is a change: a confirmed item goes back
  };
}

/** {id, version, answered}: what confirming sends, with every open question answered; null while one is not. */
export function confirmPayload(item, answered = []) {
  const keys = openQuestions(item).map((q) => q.key);
  if (keys.some((k) => !answered.includes(k))) return null;
  return { id: item.id, version: item.version, answered: keys };
}

/** {id, version, reading}: what picking one of the item's written readings sends (0-based). */
export const choosePayload = (item, reading) => ({ id: item.id, version: item.version, reading });

// --- the propose form ------------------------------------------------------------------------------------------------------------------------------------

const F = (name, type, optional = false) => ({ name, type, optional });
/** The fields of each condition form of the catalogue, as the form shows them (rule_items.FIELDS); the service checks every one. Types: text, list (comma
 * separated), op, number, time ({value, unit}), condition (one inner condition), edge (an inner edge), bound (at_least or at_most, with a time), item (another
 * rule item), guard (one condition or a group, inside a result). */
export const CONDITION_FIELDS = {
  value: [F("term", "text"), F("equals", "text")],
  value_set: [F("term", "text"), F("one_of", "list")],
  edge: [F("term", "text"), F("from", "text", true), F("to", "text")],
  duration: [F("of", "condition"), F("bound", "bound")],
  scope: [F("term", "text"), F("one_of", "list")],
  threshold: [F("term", "text"), F("op", "op"), F("value", "number"), F("unit", "text", true)],
  relation: [F("left", "text"), F("op", "op"), F("right", "text"), F("offset", "number", true)],
  derived: [F("after", "edge"), F("at_least", "time")],
  not: [F("of", "condition")],
  refers_to: [F("item", "item"), F("said", "text", true)],
  timer: [F("after", "edge"), F("at_least", "time")],
  released: [F("item", "item"), F("said", "text", true)],
};
export const RESULT_FIELDS = {
  set: [F("term", "text"), F("to", "text"), F("within", "time", true)],
  reach: [F("state", "text"), F("within", "time", true)],
  set_when: [F("term", "text"), F("to", "text"), F("when", "guard"), F("within", "time", true)],
  first_cause: [F("term", "text"), F("of", "list"), F("until", "guard", true)],
  forbidden: [F("from", "text"), F("to", "text")],
  hold_until: [F("term", "text"), F("to", "text"), F("until", "guard")],
};
export const CONDITION_FORMS = Object.keys(CONDITION_FIELDS);
export const RESULT_FORMS = Object.keys(RESULT_FIELDS);
export const OPS = ["gt", "ge", "lt", "le"];
export const TIME_UNITS = ["ms", "s", "min"];
export const LINK_KINDS = ["verifies", "uses"];
export const GROUP = "group";   // a row that is itself an all/any group (one level down, as the service allows)

const newTime = () => ({ value: "", unit: "s" });
export const newGuard = () => ({ how: "all", conditions: [newCondition("edge")] });

function blankField(f) {
  if (f.type === "time") return newTime();
  if (f.type === "condition") return newCondition("value");
  if (f.type === "edge") return newCondition("edge");
  if (f.type === "guard") return f.optional ? { how: "all", conditions: [] } : newGuard();
  if (f.type === "op") return "gt";
  return "";
}

/** An empty condition row of this form (or an all/any group of one). */
export function newCondition(form) {
  if (form === GROUP) return { form: GROUP, how: "any", conditions: [newCondition("value"), newCondition("value")] };
  const row = { form };
  for (const f of CONDITION_FIELDS[form] ?? []) {
    if (f.type === "bound") Object.assign(row, { bound: "at_least", time: newTime() });
    else row[f.name] = blankField(f);
  }
  return row;
}

/** An empty result row of this form. */
export function newResult(form) {
  const row = { form };
  for (const f of RESULT_FIELDS[form] ?? []) row[f.name] = blankField(f);
  return row;
}

/** The form as it opens on a document: the clause still to pick. */
export function newForm(document, { vocabulary = "", statesType = "", statesColumn = "" } = {}) {
  return { document, passage: "", quote: "", suffix: "a", vocabulary, statesType, statesColumn, kind: "state", start: "", how: "all",
    conditions: [newCondition("value")], ordered: false, results: [newResult("set")], links: [] };
}

const clean = (v) => String(v ?? "").trim();
const listOf = (v) => clean(v).split(/[,，、|]/).map((s) => s.trim()).filter(Boolean);
const numberOf = (v) => {
  const s = clean(v);
  const n = Number(s);
  return s !== "" && Number.isFinite(n) ? n : s;   // what is not a number goes as written: the service says why it is refused
};
const timeOf = (v) => ({ value: numberOf(v?.value), unit: v?.unit ?? "s" });
const guardOf = (g) => (g.conditions.length === 1 ? conditionOf(g.conditions[0]) : { [g.how]: g.conditions.map(conditionOf) });

function put(out, f, row) {
  const v = row[f.name];
  if (f.type === "bound") {
    out[row.bound] = timeOf(row.time);
    return;
  }
  const empty = f.type === "time" ? clean(v?.value) === "" : f.type === "guard" ? !v?.conditions?.length : typeof v === "string" && clean(v) === "";
  if (empty && f.optional) return;
  if (f.type === "list") out[f.name] = listOf(v);
  else if (f.type === "number") out[f.name] = numberOf(v);
  else if (f.type === "time") out[f.name] = timeOf(v);
  else if (f.type === "condition" || f.type === "edge") out[f.name] = conditionOf(v);
  else if (f.type === "guard") out[f.name] = guardOf(v);
  else out[f.name] = clean(v);
}

function conditionOf(row) {
  if (row.form === GROUP) return { [row.how]: row.conditions.map(conditionOf) };
  const out = { form: row.form };
  for (const f of CONDITION_FIELDS[row.form] ?? []) put(out, f, row);
  return out;
}

function resultOf(row) {
  const out = { form: row.form };
  for (const f of RESULT_FIELDS[row.form] ?? []) put(out, f, row);
  return out;
}

function citation(form) {
  const out = { document: form.document, passage: form.passage, quote: clean(form.quote), suffix: clean(form.suffix) || "a", vocabulary: clean(form.vocabulary) };
  if (clean(form.statesType) && clean(form.statesColumn)) out.states = { type: clean(form.statesType), column: clean(form.statesColumn) };
  return out;
}

/** What POST /api/workspace/rule-items gets from the form: the cited clause, the vocabulary and state map, and the rule in the catalogue's fields. */
export function proposalPayload(form) {
  const out = { ...citation(form), kind: form.kind };
  if (clean(form.start)) out.start = clean(form.start);
  if (form.conditions.length) out.when = { [form.how]: form.conditions.map(conditionOf) };
  const results = form.results.map(resultOf);
  out.then = form.ordered ? { ordered: true, results } : results;
  const links = form.links.map((l) => ({ kind: l.kind, to: l.to, ...(l.kind === "uses" ? { state: clean(l.state) } : {}) }));
  if (links.length) out.links = links;
  return out;
}

/** A sentence that fits no form, raised as a question with why (no_form): null without a reason. */
export function noFormPayload(form, note) {
  return clean(note) ? { ...citation(form), no_form: clean(note) } : null;
}

// Where a refusal is said: the service starts a sentence about one part of the rule with that part (rule_items._Check, `where`), in either language.
const SECTIONS = [["start", ["The start state", "起始状态"]], ["when", ["The condition", "条件"]], ["then", ["A result", "结果"]], ["links", ["A link", "链接"]]];
const KEYWORDS = [
  ["quote", [/quote/i, /引用/, /passage/i, /段落/]],
  ["suffix", [/suffix/]],
  ["kind", [/\bkind\b/, /event rule/i, /state rule/i, /事件规则/, /状态规则/]],
  ["states", [/\bstates\b/, /state map/i, /状态表/]],
  ["vocabulary", [/vocabulary/i, /词表/]],
  ["then", [/\bthen\b/, /\bresults?\b/i]],
  ["links", [/\blinks?\b/i]],
];

function leaves(node, out = []) {
  if (typeof node === "string") out.push(node.trim());
  else if (Array.isArray(node)) node.forEach((v) => leaves(v, out));
  else if (node && typeof node === "object") Object.entries(node).forEach(([k, v]) => { if (k !== "form" && k !== "how" && k !== "bound") leaves(v, out); });
  return out;
}

/** The field a refusal of the service is about, to show it there: quote, suffix, vocabulary, states, kind, start, when, then, links, or one row ("when.0",
 * "then.1", "links.0"); "form" (the top of the form) when it names none. Read from the service's own sentence: which part it starts with, which of the
 * form's words it quotes, or what it is about. */
export function refusalField(message, form) {
  const text = String(message ?? "");
  const rows = { when: form.conditions ?? [], then: form.results ?? [], links: form.links ?? [] };
  const quoted = [...text.matchAll(/"([^"]+)"|“([^”]+)”/g)].map((m) => (m[1] ?? m[2]).trim());
  const named = (/\(([a-z_]+)\)|（([a-z_]+)）/.exec(text) ?? []).slice(1).find(Boolean);
  const rowIn = (section) => {
    const list = rows[section] ?? [];
    let at = list.findIndex((r) => leaves(r).some((v) => quoted.includes(v)));
    if (at < 0 && named) at = list.findIndex((r) => r.form === named || leaves(r).includes(named));
    if (at < 0 && list.length === 1) at = 0;
    return at < 0 ? section : `${section}.${at}`;
  };
  const section = SECTIONS.find(([, marks]) => marks.some((m) => text.startsWith(m)));
  if (section) return section[0] === "start" ? "start" : rowIn(section[0]);
  for (const key of ["when", "then", "links"]) {
    const at = rows[key].findIndex((r) => leaves(r).some((v) => v && quoted.includes(v)));
    if (at >= 0) return `${key}.${at}`;
  }
  const hit = KEYWORDS.find(([, patterns]) => patterns.some((p) => p.test(text)));
  return hit ? hit[0] : "form";
}

const SENTENCE_END = /[。！？!?]|\.(?=\s|$)/g;   // rule_items._CLAUSE_END: a full stop inside a number ("4.1", "2.5 s") ends nothing
const CLAUSE_LABEL = /^((?:[A-Z]{1,3}\d+(?:\.\d+)*|\d+(?:\.\d+)+)[a-z]?)\s+/;   // rule_items._CLAUSE_LABEL

/** A passage's sentences, where the service ends a clause: the ones a person picks to quote. */
export function clauseSentences(text) {
  const s = String(text ?? "");
  const out = [];
  let start = 0;
  for (const m of s.matchAll(SENTENCE_END)) {
    const piece = s.slice(start, m.index + m[0].length).trim();
    if (piece) out.push(piece);
    start = m.index + m[0].length;
  }
  const rest = s.slice(start).trim();
  if (rest) out.push(rest);
  return out;
}

/** The quote a picked sentence starts as: without the clause's own number and its closing full stop (the person may still edit it; it must stay word for word). */
export const quoteOf = (sentence) => String(sentence ?? "").trim().replace(CLAUSE_LABEL, "").replace(/[.。]$/, "");
