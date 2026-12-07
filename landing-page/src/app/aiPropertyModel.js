// The words and the payload of an AI-generated derived property (the "Add AI property" form, its badge, where its values stand), as plain functions of what
// the service sends, so they can be tested without a browser. The service checks everything again; these only keep a person from sending what it would refuse.
import { t } from "./i18n/index.js";
import { joinList } from "./typeModel.js";

const ENGLISH = /^[A-Za-z][A-Za-z0-9_]{0,39}$/;
export const AI_OUTPUTS = ["choice", "number", "text"];
const DEFAULT_MIN_MATCH = 16;   // 80% of the 20 rows a review labels: the service's own bar (pipeline_llm_review.PASS_SHARE) holds whatever is written here

/** A fresh form. */
export const emptyAiForm = () => ({
  name: "", english_name: "", description: "", prompt: "", outputKind: "choice", choices: "", min: "", max: "", maxChars: "60", minMatch: String(DEFAULT_MIN_MATCH),
});

/** The form of a property that is already saved, from the definition the service sent with it. */
export function aiFormFromLine(line) {
  const d = line.definition;
  const o = d.output;
  return {
    name: d.name, english_name: d.english_name, description: d.description ?? "", prompt: d.prompt, outputKind: o.kind,
    choices: o.kind === "choice" ? o.choices.join("\n") : "", min: o.kind === "number" ? String(o.min) : "", max: o.kind === "number" ? String(o.max) : "",
    maxChars: o.kind === "text" ? String(o.max_chars) : "60", minMatch: String(d.min_match),
  };
}

const lines = (text) => text.split(/\n|；|;/).map((s) => s.trim()).filter(Boolean);
const number = (text) => (String(text).trim() === "" || Number.isNaN(Number(text)) ? null : Number(text));

/** The columns a prompt names with $: the longest column name that fits, as the service reads it. */
export function promptColumns(prompt, columns) {
  const byLength = [...columns].sort((a, b) => b.length - a.length);
  const out = [];
  for (let i = 0; i < prompt.length; i += 1) {
    if (prompt[i] !== "$") continue;
    if (prompt[i + 1] === "$") { i += 1; continue; }
    if (prompt[i + 1] === "{") {
      const end = prompt.indexOf("}", i);
      if (end > 0) out.push(prompt.slice(i + 2, end));
      continue;
    }
    const hit = byLength.find((c) => prompt.startsWith(c, i + 1));
    out.push(hit ?? prompt.slice(i + 1, i + 9).split(/\s/)[0]);
  }
  return [...new Set(out)];
}

/** The output type as the service reads it. */
export function aiOutput(form) {
  if (form.outputKind === "number") return { kind: "number", min: number(form.min), max: number(form.max) };
  if (form.outputKind === "text") return { kind: "text", max_chars: number(form.maxChars) };
  return { kind: "choice", choices: lines(form.choices) };
}

/** The payload that makes (or changes) a property. The model is not sent: the service records the one it uses. */
export function aiPayload(type, form) {
  return {
    type, english_name: form.english_name.trim(), name: form.name.trim(), description: form.description.trim(), prompt: form.prompt.trim(),
    output: aiOutput(form), min_match: number(form.minMatch),
  };
}

/** The first thing missing before the form can be saved; "" when nothing is. `allowed`: the columns the prompt may use (none marked "don't send"). */
export function aiProblem(form, allowed) {
  if (!form.name.trim()) return t("types.derived.needName");
  if (!ENGLISH.test(form.english_name.trim())) return t("types.derived.badEnglish");
  if (!form.prompt.trim()) return t("types.ai.needPrompt");
  const used = promptColumns(form.prompt, allowed);
  const outside = used.filter((c) => !allowed.includes(c));
  if (outside.length) return t("types.ai.notAllowed", { columns: joinList(outside.map((c) => `“${c}”`)) });
  if (!used.length) return t("types.ai.needColumn");
  const output = aiOutput(form);
  if (output.kind === "choice" && output.choices.length < 2) return t("types.ai.needChoices");
  if (output.kind === "number" && (output.min === null || output.max === null || !(output.min < output.max))) return t("types.ai.needRange");
  if (output.kind === "text" && !(Number.isInteger(output.max_chars) && output.max_chars >= 1 && output.max_chars <= 200)) return t("types.ai.needLength");
  const pass = number(form.minMatch);
  if (!Number.isInteger(pass) || pass < 1) return t("types.ai.needMinMatch");
  return "";
}

/** The badge an AI-generated property carries wherever it is shown: "AI-generated", and while it is not confirmed grey, with who can confirm it. null for another kind. */
export function aiBadge(item) {
  if (!item?.ai_generated) return null;
  if (item.state === "confirmed" || item.confirmed === true) return { text: t("types.ai.badge"), grey: false, waiting: "" };
  const who = item.confirmers?.length ? joinList(item.confirmers) : "";
  return { text: t("types.ai.badge"), grey: true, waiting: who ? t("types.ai.waitingWho", { who }) : t("types.ai.waiting") };
}

/** Where the values stand, in a sentence; "" when they are worked out on the data as it is now. */
export function aiValuesText(values) {
  if (!values) return "";
  if (values.stale) {
    const [name, was] = Object.entries(values.computed_on ?? {})[0] ?? ["", "?"];
    const now = values.now?.[name] ?? "?";
    return t("types.ai.stale", { was, now });
  }
  if (!values.computed_on) return t("types.ai.notComputed");
  return "";
}

/** The model calls a recompute would make now, said before the press ("" when the service could not work it out). */
export function aiCallsText(values) {
  if (values?.to_ask == null) return "";
  const ask = values.to_ask ? t("types.ai.willAsk", { n: values.to_ask }) : t("types.ai.willAskNone");
  return values.to_retry ? `${ask} ${t("types.ai.canRetry", { n: values.to_retry })}` : ask;
}

/** The labelled rows of the sample review a row rule keeps from this person: a number only. */
export const aiRowsHiddenText = (n) => (n ? t("types.ai.rowsHidden", { n }) : "");

/** "Agent 管道逐行判断员 · prompt pipeline_row_judge.v2 · model x": where the values come from. */
export const aiOriginText = (ai) => t("types.ai.origin", { agent: ai.agent, version: ai.prompt_version, model: ai.model });
