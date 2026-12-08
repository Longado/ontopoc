// Outside MCP servers (outside_mcp.py): the servers an admin names, the tools an agent profile may call on them, and the outside text an answer read.
// Everything a server sends (its tool descriptions, a call's text) is the outside server's words, never checked or confirmed by the team: these functions
// only shape it for the page and label it. The service checks every field, the allow list and who may do what.
import { t } from "./i18n/index.js";

export const TRANSPORTS = ["streamable", "sse"].map((key) => ({ key, get label() { return t(`outside.transport.${key}`); } }));
export const AUTHS = ["none", "bearer", "header"].map((key) => ({ key, get label() { return t(`outside.auth.${key}`); } }));
/** The limits of one server: [lowest, highest, default] (the service's own ranges). */
export const LIMITS = { timeout_seconds: [1, 60, 15], deadline_seconds: [1, 120, 30], max_bytes: [1024, 1048576, 262144] };
export const CALLS_PER_QUESTION = 3;
export const ALLOW_ENV = "ONTOPOC_MCP_HOSTS";
const ADMIN_FIELDS = ["url", "auth", "header_name", "has_secret", "timeout_seconds", "deadline_seconds", "max_bytes", "read_only", "created_by", "created_at"];

/** A reason code in words; the code itself when the page has no words for it yet (the service may add codes). "" for none. */
export function codeText(code) {
  if (!code) return "";
  const words = t(`outside.code.${code}`);
  return words === `outside.code.${code}` ? code : words;
}

/** A server's state in words, with the reason code of a failed test. */
export const serverStatusText = (server) => {
  const word = t(`outside.status.${["ok", "failed"].includes(server?.status) ? server.status : "untested"}`);
  return server?.status === "failed" && server.status_code ? `${word}: ${codeText(server.status_code)}` : word;
};

/** How many tool calls one question may make: the listing's number, else 3. */
export const callsPerQuestion = (listing) => (Number.isInteger(listing?.calls_per_question) && listing.calls_per_question > 0 ? listing.calls_per_question : CALLS_PER_QUESTION);

/** The servers listing as the page shows it: {servers, allowEnv, callsPerQuestion, admin}. A builder who is not an admin never holds a connection detail, even
 * when the service sent one: each server keeps only its name, transport, state and tools. Every tool's description is labelled outside text. */
export function serversView(listing, admin) {
  const servers = (listing?.servers ?? []).map((s) => {
    const kept = admin ? { ...s } : Object.fromEntries(Object.entries(s).filter(([k]) => !ADMIN_FIELDS.includes(k)));
    return {
      ...kept,
      statusText: serverStatusText(s),
      tools: (s.tools ?? []).map((tool) => ({ ...tool, ref: tool.ref ?? `${s.name}:${tool.name}`, outside_text: true, label: t("outside.text.label") })),
    };
  });
  return { servers, allowEnv: listing?.allow_env || ALLOW_ENV, callsPerQuestion: callsPerQuestion(listing), admin: Boolean(admin) };
}

/** The form of a server, empty or filled from the saved one (the secret is never sent back, so it starts blank). While the admin has marked no tool as reading
 * only, the tools whose server says so of them (read_only_hint) start ticked: a pre-fill for the admin to keep or untick, which counts only once saved. */
export function serverForm(saved) {
  return {
    name: saved?.name ?? "", url: saved?.url ?? "", transport: saved?.transport ?? "streamable", auth: saved?.auth ?? "none", header_name: saved?.header_name ?? "X-Api-Key", secret: "",
    timeout_seconds: String(saved?.timeout_seconds ?? LIMITS.timeout_seconds[2]), deadline_seconds: String(saved?.deadline_seconds ?? LIMITS.deadline_seconds[2]),
    max_bytes: String(saved?.max_bytes ?? LIMITS.max_bytes[2]),
    read_only: (saved?.read_only ?? []).length ? [...saved.read_only] : (saved?.tools ?? []).filter((x) => x.read_only_hint).map((x) => x.name),
  };
}

const originOf = (url) => {
  try {
    const u = new URL(String(url).trim());
    return `${u.protocol}//${u.hostname}:${u.port || (u.protocol === "https:" ? "443" : "80")}`;
  } catch {
    return null;
  }
};
const whole = (v, [low, high]) => /^\d+$/.test(String(v).trim()) && Number(v) >= low && Number(v) <= high;

/** What is plainly wrong with a server form before it is sent; "" when nothing. The service checks the allow list and everything else. The secret must be
 * typed again when the address's scheme, host or port or the way it is sent changes, as the service requires. */
export function serverProblem(form, editing, saved) {
  if (!editing && !/^[a-z][a-z0-9_]{0,39}$/.test(form.name.trim())) return t("outside.problem.name");
  const url = String(form.url ?? "").trim();
  if (!/^https?:\/\/[^\s/]+/i.test(url) || !originOf(url)) return t("outside.problem.url");
  if (form.auth === "header" && !/^[A-Za-z0-9][A-Za-z0-9-]{0,62}$/.test(form.header_name.trim())) return t("outside.problem.header");
  const moved = editing && saved && (originOf(saved.url) !== originOf(url) || saved.auth !== form.auth || (form.auth === "header" && saved.header_name !== form.header_name.trim()));
  if (form.auth !== "none" && !form.secret && (!editing || moved || !saved?.has_secret)) return editing ? t("outside.problem.secretMoved") : t("outside.problem.secret");
  for (const [field, [low, high]] of Object.entries(LIMITS)) if (!whole(form[field], [low, high])) return t(`outside.problem.${field}`, { low, high });
  return "";
}

/** The request for saving a server: numbers as numbers, the header name only for the header way, the secret only when one was typed. */
export function serverBody(form) {
  return {
    name: form.name.trim(), url: form.url.trim(), transport: form.transport, auth: form.auth, ...(form.auth === "header" ? { header_name: form.header_name.trim() } : {}),
    ...(form.auth !== "none" && form.secret ? { secret: form.secret } : {}),
    ...Object.fromEntries(Object.keys(LIMITS).map((k) => [k, Number(form[k])])), read_only: [...form.read_only],
  };
}

/** Whether `tools` were picked for a profile without the skill they need ("ask in steps"). */
export const toolsNeedSteps = (form) => (form.tools ?? []).length > 0 && !(form.skills ?? []).includes("ask_steps");

/** The tools a profile form has chosen, each with its state: "available" (offered now), "changed" (its description or inputs differ from what the profile was
 * written with: not offered until the profile is edited and confirmed again) or "unavailable" (its server is not ok or no longer lists it). `profile` is the saved
 * profile (its view carries each tool's available/changed), `choices` the builder's choices.tools (what may be picked now). */
export function toolStates(refs, profile, choices) {
  const saved = new Map((profile?.tools ?? []).map((x) => [x.ref, x]));
  const offered = new Map((choices ?? []).map((x) => [x.ref, x]));
  return (refs ?? []).map((ref) => {
    const was = saved.get(ref);
    const now = offered.get(ref);
    const [server, ...rest] = String(ref).split(":");
    const state = was ? (was.changed ? "changed" : was.available ? "available" : was.read_only === false && was.description != null ? "notReadOnly" : "unavailable")
      : now ? "available" : "unavailable";
    return { ref, server: was?.server ?? now?.server ?? server, name: was?.name ?? now?.name ?? rest.join(":"), description: (now ?? was)?.description ?? "",
      read_only: Boolean((now ?? was)?.read_only), state, stateText: t(`outside.tool.${state}`), outside_text: true, label: t("outside.text.label") };
  });
}

/** The picker's rows: the chosen tools first (each with its state, so a changed or unavailable one can be seen and taken out), then the tools on offer that
 * are not chosen. `most`: no more may be ticked once this many are chosen. */
export function pickerRows(refs, profile, choices, most = 10) {
  const chosen = toolStates(refs, profile, choices).map((x) => ({ ...x, chosen: true, disabled: false }));
  const full = chosen.length >= most;
  const rest = (choices ?? []).filter((c) => c.read_only && !(refs ?? []).includes(c.ref)).map((c) => ({   // only tools an admin marked read-only
    ref: c.ref, server: c.server, name: c.name, description: c.description ?? "", read_only: Boolean(c.read_only), state: null, stateText: "",
    outside_text: true, label: t("outside.text.label"), chosen: false, disabled: full,
  }));
  return [...chosen, ...rest];
}

/** An answer's outside text as the card shows it, or null when no tool was asked for: {label, basis, calls: [...], values: [...]}. Each call says its server,
 * tool, outcome and reason code; only a call that returned text carries it, labelled "Outside text, not confirmed by the team". */
export function outsideView(record) {
  const o = record?.outside;
  if (!o) return null;
  const calls = (o.calls ?? []).map((c, i) => ({
    key: c.call ?? `call-${i}`, server: c.server ?? "", tool: c.tool ?? "", outcome: c.outcome ?? "failed",
    lineText: c.server && c.tool ? t("outside.call.line", { server: c.server, tool: c.tool }) : t("outside.call.unknown"),   // a name not the agent's is never echoed
    outcomeText: t(`outside.outcome.${["ok", "refused", "failed"].includes(c.outcome) ? c.outcome : "failed"}`),
    code: c.code ?? null, codeText: codeText(c.code), reason: c.reason ?? "",
    text: c.outcome === "ok" && c.text != null ? String(c.text) : null, textLabel: t("outside.text.notConfirmed"),
    meta: [c.bytes != null && t("outside.call.bytes", { n: c.bytes }), c.ms != null && t("outside.call.ms", { ms: c.ms })].filter(Boolean).join(" · "),
  }));
  const values = (o.values ?? []).map((v, i) => ({ key: `${v.step}-${v.field}-${i}`, step: v.step, field: v.field, value: String(v.value ?? ""), label: t("outside.values.label", { step: v.step, field: v.field }) }));
  return { label: o.label || t("outside.block.label"), title: t("outside.block.title"), basis: o.basis ?? "data", basisText: t(`outside.basis.${["outside_only", "data_and_outside", "data"].includes(o.basis) ? o.basis : "data"}`), calls, values };
}

/** An answer resting only on outside text: never an answer, never a checked number. */
export const isFromOutside = (record) => record?.status === "from_outside";

/** The mark a history entry carries when its answer read outside text; "" otherwise. */
export const outsideMark = (entry) => (entry?.outside_text === true ? t("outside.history.mark") : "");
