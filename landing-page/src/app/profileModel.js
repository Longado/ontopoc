// Agent profiles (agent_profiles.py): a team's configured agent, as the Agents page edits it and the assistant picks it. The service checks every field, the
// scope against what the person may see, and who may confirm or try one; this only shapes the form and says what the service said.
import { t } from "./i18n/index.js";

export const SCOPE_KEYS = ["types", "relations", "views", "measures"];
export const SKILLS = ["ask_steps", "documents"];

/** A new profile's form: one skill (ask in steps), the asker's language, normal length. */
export const emptyForm = () => ({
  english_name: "", name: "", instructions: "",
  scope: { types: [], relations: [], views: [], measures: [] },
  style: { language: "", brevity: "normal", units: "" },
  skills: ["ask_steps"],
  tools: [],   // refs '<server>:<tool>' of outside MCP tools (outsideModel); they need the skill ask_steps
  access: null,   // who may use it once confirmed: null for everyone eligible, else { people: [user ids], roles: [...] } (only an admin or its owner sets it)
  presets: [],   // preset questions for the chat: [{ question, hint }]
  follow_ups: false,   // the writer suggests what to ask next
  row_cap: DEFAULT_ROW_CAP,   // rows one query of its chat returns
  functions: [],   // published functions it grants: "name" (the version published last) or "name@N"
  library_skills: [],   // names of confirmed library skills it holds by reference (skill_library)
});

/** The rows one query returns when a profile says nothing (agent_profiles.DEFAULT_ROW_CAP), and the preset questions it may carry. */
export const DEFAULT_ROW_CAP = 100;
export const MOST_PRESETS = 10;

/** The form of a profile as the service showed it (its scope as this person may see it). */
export const formOf = (profile) => ({
  english_name: profile.id, name: profile.name, instructions: profile.instructions,
  scope: Object.fromEntries(SCOPE_KEYS.map((k) => [k, (profile.scope?.[k] ?? []).map((i) => i.id)])),
  style: { language: profile.style?.language ?? "", brevity: profile.style?.brevity ?? "normal", units: profile.style?.units ?? "" },
  skills: [...(profile.skills ?? [])],
  tools: (profile.tools ?? []).map((x) => x.ref),
  access: profile.access ? { people: (profile.access.people ?? []).map((p) => p.id), roles: [...(profile.access.roles ?? [])] } : null,
  presets: (profile.presets ?? []).map((p) => ({ question: p.question, hint: p.hint ?? "" })),
  follow_ups: Boolean(profile.follow_ups),
  row_cap: profile.row_cap ?? DEFAULT_ROW_CAP,
  functions: [...(profile.functions ?? [])],
  library_skills: (profile.library_skills ?? []).map((s) => s.name),
});

/** The presets as they are sent: trimmed, one with no question dropped. */
export const cleanPresets = (list) => (list ?? []).map((p) => ({ question: p.question.trim(), hint: (p.hint ?? "").trim() })).filter((p) => p.question);

/** The cap as a whole number, or NaN when the field holds anything else (the button stays off). */
export const capValue = (text) => (/^\d+$/.test(String(text).trim()) ? Number(text) : Number.NaN);

/** Whether the cap is one the service takes: a whole number from 1 to the most it says. */
export const capOk = (value, most = 200) => Number.isInteger(value) && value >= 1 && value <= most;

/** A grant as the form holds it ("name" or "name@N"): its function and the pinned version, or null for the version published last. */
export const grantParts = (grant) => { const [name, version] = String(grant).split("@"); return { name, version: version ? Number(version) : null }; };

/** `grants` with `name` set to `version` (null: the one published last), or taken out when `version` is undefined. */
export function grantSet(grants, name, version) {
  const rest = grants.filter((g) => grantParts(g).name !== name);
  return version === undefined ? rest : [...rest, version === null ? name : `${name}@${version}`];
}

/** The roles an access list may name. */
export const ACCESS_ROLES = ["viewer", "builder", "admin"];

/** A list with `id` added, or taken out when it is there. */
export const toggled = (list, id) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);

/** What the scope can offer now: relations whose two ends are ticked, views of a ticked type, measures whose types and relations are all ticked. */
export function offered(choices, scope) {
  const types = new Set(scope.types);
  const relations = (choices?.relations ?? []).filter((r) => types.has(r.from) && types.has(r.to));
  const walked = new Set(scope.relations.filter((r) => relations.some((x) => x.id === r)));
  return {
    types: choices?.types ?? [],
    relations,
    views: (choices?.views ?? []).filter((v) => types.has(v.type)),
    measures: (choices?.measures ?? []).filter((m) => (m.types ?? [m.type]).every((x) => types.has(x)) && (m.path ?? []).every((r) => walked.has(r))),
  };
}

/** The scope with what can no longer be offered taken out (a relation whose end was unticked, the views and measures that stood on it). */
export function pruned(choices, scope) {
  let now = scope;
  for (let i = 0; i < 2; i += 1) {   // a relation taken out can take a measure with it
    const can = offered(choices, now);
    now = { ...now, ...Object.fromEntries(["relations", "views", "measures"].map((k) => [k, now[k].filter((id) => can[k].some((x) => x.id === id))])) };
  }
  return now;
}

/** The most outside tools one profile may call (the service refuses more). */
export const MOST_TOOLS = 10;

/** The body of a new profile. Its outside tools go as `tools` (refs) only when some are chosen. */
export const profilePayload = (form) => ({
  english_name: form.english_name.trim(), name: form.name.trim(), instructions: form.instructions,
  scope: form.scope, style: { ...form.style, units: form.style.units.trim() }, skills: SKILLS.filter((s) => form.skills.includes(s)),
  ...((form.tools ?? []).length ? { tools: [...new Set(form.tools)] } : {}),
  ...(cleanPresets(form.presets).length ? { presets: cleanPresets(form.presets) } : {}),
  ...(form.follow_ups ? { follow_ups: true } : {}),
  ...(form.row_cap !== DEFAULT_ROW_CAP ? { row_cap: form.row_cap } : {}),
  ...((form.functions ?? []).length ? { functions: [...new Set(form.functions)] } : {}),
  ...((form.library_skills ?? []).length ? { library_skills: [...new Set(form.library_skills)] } : {}),
  ...(form.access ? { access: { people: [...new Set(form.access.people ?? [])], roles: ACCESS_ROLES.filter((r) => (form.access.roles ?? []).includes(r)) } } : {}),
});

/** The body of an edit: what the form says now, against the version that was read. The English name does not change. */
export const editPayload = (profile, form) => {
  const { english_name: _, ...rest } = profilePayload(form);
  const cleared = !(form.tools ?? []).length && (profile.tools ?? []).length > 0;   // every tool taken out: say so, or the service keeps them
  const opened = !form.access && profile.access != null;   // the list taken away: say so (null), or the service keeps it
  const unfunctioned = !(form.functions ?? []).length && (profile.functions ?? []).length > 0;   // every grant taken out: say so, or the service keeps them
  return { id: profile.id, version: profile.version, ...rest, presets: cleanPresets(form.presets), follow_ups: Boolean(form.follow_ups), row_cap: form.row_cap,   // an edit says all three: a setting taken back to its default is said too
    ...(!(form.library_skills ?? []).length && (profile.library_skills ?? []).length > 0 ? { library_skills: [] } : {}),   // every library skill taken out: say so, or the service keeps them
    ...(unfunctioned ? { functions: [] } : {}), ...(cleared ? { tools: [] } : {}), ...(opened ? { access: null } : {}) };
};

/** Characters left of the instructions (the service refuses more). */
export const charsLeft = (text, most) => most - String(text ?? "").replace(/\r\n/g, "\n").trim().length;

/** A profile's state, in words. */
export const stateText = (profile) => t(`profiles.state.${profile.state === "confirmed" ? "confirmed" : "waiting"}`);

/** Who put it forward, and who confirmed it when it is confirmed. */
export const byLine = (profile) => [profile.proposed_by && t("profiles.proposedBy", { name: profile.proposed_by }), profile.confirmed_by && t("profiles.confirmedBy", { name: profile.confirmed_by })]
  .filter(Boolean).join(" · ");

/** The profiles the assistant's picker offers: the confirmed ones. */
export const pickable = (listing) => (listing?.profiles ?? []).filter((p) => p.state === "confirmed");

/** The body of a question in a profile's test chat, with the chat's conversation (W5: a follow-up is read against its last questions). */
export const testPayload = (question, profile, conversation) => ({ question, profile: profile.id, test: true, ...(conversation ? { conversation } : {}) });

/** The line an answer through a profile carries in its trace: which agent, which version, and whether it was a test of one not confirmed. "" without one. */
export function profileLine(said) {
  if (!said?.id) return "";
  const line = t("profiles.answer.line", { name: said.name || said.id, version: said.version });
  return said.test ? `${line} · ${t("profiles.answer.test")}` : line;
}

/** A skill, in words. */
export const skillText = (skill) => t(`profiles.skill.${skill}`);

/** What imports a skill folder onto `profile` (skill_import.py), against the version read: a zip ({zip}: its base64) or a folder's files ({files}: [{path, base64}]).
 * `replace` lets it take the place of an imported skill of the same name. */
export const skillImportPayload = (profile, { zip, files }, replace) => ({
  profile: profile.id, version: profile.version,
  ...(zip !== undefined ? { zip_base64: zip } : { files: files.map((f) => ({ path: f.path, content_base64: f.base64 })) }),
  ...(replace ? { replace: true } : {}),
});

/** What takes the imported skill `name` off `profile`. */
export const skillDeletePayload = (profile, name) => ({ profile: profile.id, version: profile.version, name });

/** An ArrayBuffer as base64, a chunk at a time (one call per byte would overflow the stack on a large file). */
export function toBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

/** The skills imported onto a profile, each with the label that says it is outside text; none when it has none. */
export const importedSkills = (profile) => (profile.imported_skills ?? []).map((s) => ({ ...s, files: s.files ?? [], label: t("profiles.imported.label") }));

/** Who may use a profile, in words: everyone without a list; else the people and roles it names (its owner and admins always). */
export function accessText(profile) {
  const a = profile?.access;
  if (!a) return t("profiles.detail.accessEveryone");
  const named = [...(a.people ?? []).map((p) => p.name), ...(a.roles ?? []).map((r) => t(`profiles.access.role.${r}`))];
  return named.length ? named.join(", ") : t("profiles.detail.accessOwner");
}

/** The preset questions the chat offers for the profile picked: [{ question, hint }], none for no profile. */
export const presetsOf = (profiles, id) => (profiles ?? []).find((p) => p.id === id)?.presets ?? [];

/** What goes in the box under a picked preset: its input hint, or "" once the text is no longer that question. */
export const hintFor = (presets, text) => presets.find((p) => p.question === text)?.hint ?? "";

/** The follow-up questions an answer offers, each {text, model}: the profile's switch is on and the writer gave some; each is the model's, checked by code. */
export const followUpsOf = (record) => (record?.follow_ups ?? []).filter((f) => f.text).map((f) => ({ text: f.text, model: Boolean(f.from_model) }));

/** The mark a model-written text carries on the page (the one the other model-written columns and cells show). */
export const modelMark = (model) => (model ? t("data.modelWritten.badge") : "");

/** The line under an answer a function gave: which function and version, whether it was pinned, and how many rows of the total are shown. "" for any other answer. */
export function functionLine(record) {
  const f = record?.answer?.function;
  if (!f) return "";
  const line = t(f.pinned ? "profiles.function.linePinned" : "profiles.function.line", { name: f.name || f.id, version: f.version });
  return f.cut_at ? `${line} · ${t("profiles.function.cut", { shown: f.shown, rows: f.rows, cap: f.cut_at })}` : line;
}

/** The functions a profile grants, each in words: "name (latest)" or "name (version N)". */
export const grantsText = (profile) => (profile?.functions ?? []).map((g) => { const { name, version } = grantParts(g); return t(version ? "profiles.function.pinned" : "profiles.function.latest", { name, version }); });

/** The library skills a profile holds, in words; and the reader's own personal skills attached to it. */
export const libraryText = (profile) => (profile?.library_skills ?? []).map((s) => (s.confirmed ? s.name : `${s.name} (${t("skills.state.waiting")})`));
export const mySkillsText = (profile) => (profile?.my_skills ?? []).map((s) => s.name);
