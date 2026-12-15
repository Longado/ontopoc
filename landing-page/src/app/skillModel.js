// The skill library as plain functions of what the service sends (skill_library.py): the form of a skill and its body, what is wrong before it is sent, the words for
// its state, policy and runs.
import { t } from "./i18n/index.js";

export const SCOPES = ["space", "personal"];
export const POLICIES = ["off", "ask", "allowed"];
export const INPUT_KINDS = ["type", "view", "rule_items", "meanings"];
export const PYTHON_TYPES = ["text", "integer", "decimal", "boolean", "date", "datetime"];
const NAME = /^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$/;
const INPUT_NAME = /^[A-Za-z][A-Za-z0-9_]{0,39}$/;
const DEFAULT_CODE = "def process(tables):\n    return [dict(row) for row in tables['input']]\n";

export const emptyInput = () => ({ name: "", kind: "type", value: "", column: "" });

/** A new skill's form: a space skill with text only, no script, the script never run. */
export const emptyForm = (scope = "space") => ({
  scope, name: "", description: "", body: "", extra: [], script: false, code: DEFAULT_CODE, inputs: [{ ...emptyInput(), name: "input" }],
  columns: [{ name: "", type: "text" }], policy: "off", profiles: [],
});

/** SKILL.md as the form writes it: the front matter the service reads the name and description from, then the body. */
export const skillMd = (form) => `---\nname: ${form.name.trim()}\ndescription: ${form.description.trim().replace(/\s+/g, " ")}\n---\n\n${form.body.replace(/\r\n/g, "\n").trim()}\n`;

const bodyOf = (text) => (text.startsWith("---\n") && text.indexOf("\n---", 3) !== -1 ? text.slice(text.indexOf("\n---", 3) + 4).replace(/^\n+/, "").trimEnd() : text.trimEnd());
const kindOf = (spec) => INPUT_KINDS.find((k) => k in spec) ?? "type";
const inputForm = (spec) => {
  const kind = kindOf(spec);
  return { name: spec.name, kind, value: kind === "meanings" ? spec.meanings.type : spec[kind], column: kind === "meanings" ? spec.meanings.column : "" };
};
const inputBody = (i) => ({ name: i.name.trim(), [i.kind]: i.kind === "meanings" ? { type: i.value.trim(), column: i.column.trim() } : i.value.trim() });

/** The form of a skill as this person reads it. Files other than SKILL.md are kept as they are (`extra`). */
export const formOf = (skill) => {
  const main = (skill.files ?? []).find((f) => f.path === "SKILL.md");
  const script = skill.script;
  return {
    scope: skill.scope, name: skill.name, description: skill.description ?? "", body: bodyOf(main?.text ?? ""), extra: (skill.files ?? []).filter((f) => f.path !== "SKILL.md").map((f) => ({ path: f.path, text: f.text })),
    script: Boolean(script), code: script?.code ?? DEFAULT_CODE, inputs: script ? script.inputs.map(inputForm) : [{ ...emptyInput(), name: "input" }],
    columns: script ? script.columns.map((c) => ({ name: c.name, type: c.type })) : [{ name: "", type: "text" }], policy: skill.policy ?? "off", profiles: [...(skill.profiles ?? [])],
  };
};

const scriptBody = (form) => (form.script ? { code: form.code, inputs: form.inputs.map(inputBody), columns: form.columns.map((c) => ({ name: c.name.trim(), type: c.type })) } : null);
const filesBody = (form) => [{ path: "SKILL.md", text: skillMd(form) }, ...form.extra];

/** The body of a new skill. A personal skill says the profiles it is attached to (for its owner's own questions). */
export const skillPayload = (form) => ({
  scope: form.scope, files: filesBody(form), ...(form.script ? { script: scriptBody(form), policy: form.policy } : {}), ...(form.scope === "personal" && form.profiles.length ? { profiles: form.profiles } : {}),
});

/** The body of an edit: what the form says now against the version that was read; a script taken away is said as null, with the policy off. */
export const editPayload = (skill, form) => ({
  id: skill.id, version: skill.version, files: filesBody(form), script: scriptBody(form), policy: form.script ? form.policy : "off", ...(skill.scope === "personal" ? { profiles: form.profiles } : {}),
});

/** What is wrong with the form before it is sent, in words; "" when nothing is. The service checks all of it again. */
export function formProblem(form, limits) {
  if (!NAME.test(form.name.trim())) return t("skills.problem.name");
  if (!form.body.trim()) return t("skills.problem.body");
  if (!form.script) return "";
  const most = limits?.inputs ?? 3;
  if (!form.code.trim()) return t("skills.problem.code");
  if (!form.inputs.length || form.inputs.length > most) return t("skills.problem.inputCount", { most });
  if (form.inputs.some((i) => !INPUT_NAME.test(i.name.trim()) || !i.value.trim() || (i.kind === "meanings" && !i.column.trim()))) return t("skills.problem.input");
  if (new Set(form.inputs.map((i) => i.name.trim())).size !== form.inputs.length) return t("skills.problem.inputTwice");
  if (!form.columns.length || form.columns.some((c) => !c.name.trim())) return t("skills.problem.column");
  return "";
}

/** The skills in the two groups the page shows. */
export const groups = (skills) => ({ space: skills.filter((s) => s.scope === "space"), personal: skills.filter((s) => s.scope === "personal") });

/** A skill's state in words: a personal one is in use at once; a space one waits for another person, is confirmed, or is confirmed and edited since. */
export function stateText(skill) {
  if (skill.scope === "personal") return t("skills.state.personal");
  if (!skill.published) return t("skills.state.waiting");
  return t(skill.state === "confirmed" ? "skills.state.confirmed" : "skills.state.edited", { n: skill.published.version });
}

/** What a policy means for the script, in one line. */
export const policyText = (policy) => t(`skills.policy.${policy}.text`);

/** A run record in one line: what it is and where it stands. */
export const runLine = (rec) => t(rec.state === "waiting" ? "skills.run.waiting.line" : `skills.run.${rec.state}`, { skill: rec.skill, who: rec.requester, by: rec.decided_by ?? "", rows: rec.rows_out ?? 0 });

/** The records waiting for this person to run once approved, and the ones they asked that wait. */
export const approvedMine = (runs) => runs.filter((r) => r.mine && r.state === "approved");

/** The rows of an output as a table the page shows labelled as outside text. */
export const outputTable = (output) => (output ? { label: output.label, columns: output.columns, rows: output.rows } : null);

/** Whether Run should be offered: a skill with a script whose policy is not off, that this person may use. */
export const canRun = (skill) => Boolean(skill.has_script && skill.policy !== "off" && skill.may_use !== false && (skill.scope === "personal" || skill.published));

/** Library skills a profile may hold: confirmed space skills; `held` names are kept even when gone. */
export const attachable = (skills, held) => {
  const space = skills.filter((s) => s.scope === "space" && s.published && s.may_use !== false).map((s) => ({ name: s.name, description: s.description }));
  const names = new Set(space.map((s) => s.name));
  return [...space, ...held.filter((n) => !names.has(n)).map((n) => ({ name: n, description: "" }))];
};

/** The list of held names with one name ticked or unticked. */
export const toggled = (held, name, on) => (on ? [...new Set([...held, name])] : held.filter((n) => n !== name));
