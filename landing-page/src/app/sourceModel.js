import { KEY_SEPARATORS } from "./serverWords.js";
import { formatNumber, t } from "./i18n/index.js";

// What the sources and schedules pages say and check, as plain data so it can be tested without a browser. The service decides; these choose the words.
export const KINDS = [
  { key: "postgresql", label: "PostgreSQL", port: 5432 },
  { key: "mysql", label: "MySQL", port: 3306 },
  { key: "sqlserver", label: "SQL Server", port: 1433 },
];
export const kindPort = (kind) => KINDS.find((k) => k.key === kind)?.port ?? 5432;

/** The types to offer, each with whether this server has its driver and the line under it: the usual port, or, without the driver, the service's sentence on
 * what to install. `serverKinds` is the list the service gives an admin ({kind, available, note}); a type it does not mention, or no list at all, is offered. */
export const kindChoices = (serverKinds) => KINDS.map((k) => {
  const found = (serverKinds ?? []).find((s) => s.kind === k.key);
  const available = found?.available !== false;
  return { ...k, available, hint: available ? t(`sources.wiz.kindHint.${k.key}`) : t("sources.wiz.kindMissing", { note: found.note ?? "" }) };
});

/** Encryption choices in the current language (getters: read at use time). */
export const TLS_MODES = [
  { key: "required", get label() { return t("sources.tls.required"); } },
  { key: "none", get label() { return t("sources.tls.none"); } },
];
export const tlsWarning = () => t("sources.tls.warning");
const LOCAL_HOSTS = ["localhost", "127.0.0.1", "::1", "[::1]"];
/** Encryption to start from: off for a database on this machine, on for any other. */
export const tlsDefault = (host) => (LOCAL_HOSTS.includes(String(host ?? "").trim().toLowerCase()) ? "none" : "required");

/** Weekday names, Monday first, in the current language. */
export const weekdayNames = () => ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map((d) => t(`sources.weekday.${d}`));
export const CADENCES = ["hourly", "daily", "weekly", "upstream"].map((key) => ({ key, get label() { return t(`sources.cadence.${key}`); } }));

const word = (area, map, key) => (key in map ? t(`${area}.${key}`) : key);
const STATUS = { untested: 1, ok: 1, failed: 1 };
export const statusText = (source) => word("sources.status", STATUS, source.status);

const RUN_STATUS = { running: 1, success: 1, failed: 1, skipped: 1 };
const REASON = { manual: 1, schedule: 1, upstream: 1 };
export const runStatusText = (run) => word("sources.run", RUN_STATUS, run.status);
export const reasonText = (run) => word("sources.reason", REASON, run.reason);

/** The row count of a table the database estimated: said to be an estimate, since it comes from the database's statistics and may be old. */
export const estimateText = (rows) => (rows == null ? t("sources.estimate.none") : t("sources.estimate", { n: formatNumber(rows) }));

/** One run in a line: what it read or wrote, or why it did not. */
export function runSummary(run) {
  if (run.status === "failed" || run.status === "skipped") return run.error ?? "";
  if (run.status === "running") return "";
  if (run.hidden) return t("sources.run.hidden");
  const parts = [];
  if (run.rows != null) parts.push(t("data.n.rows", { count: run.rows }));
  if (run.version != null) parts.push(t("sources.run.version", { n: run.version }));
  if (run.changed === false) parts.push(t("sources.run.same"));
  const flagged = run.detail?.flagged_count ?? run.detail?.flagged?.length ?? 0;
  if (flagged) parts.push(t("sources.run.flagged", { count: flagged }));
  if (run.detail?.left_out?.length) parts.push(t("sources.run.leftOut", { cols: run.detail.left_out.join(t("data.listSep")) }));
  const fetch = run.detail?.fetch;
  if (fetch) {
    parts.push(t("sources.run.pages", { count: fetch.pages }));
    if (fetch.page_cap_reached) parts.push(t("sources.run.capReached", { n: fetch.max_pages }));
    if (fetch.size_cap_reached) parts.push(t("sources.run.sizeCapReached", { n: formatNumber(fetch.max_total_bytes) }));
    const arrays = Object.entries(fetch.arrays ?? {});
    if (arrays.length) parts.push(t("sources.run.arrays", { fields: arrays.map(([f, n]) => `${f} (${formatNumber(n)})`).join(t("data.listSep")) }));
    if (fetch.redacted) parts.push(t("sources.run.redacted", { count: fetch.redacted }));
  }
  return parts.join(t("data.sep"));
}

// --- a REST API source -----------------------------------------------------------------------------------------------------------------------------
export const REST_AUTH = ["none", "bearer", "header", "query"].map((key) => ({ key, get label() { return t(`sources.rest.auth.${key}`); } }));
export const REST_PAGING = ["none", "page", "offset", "next"].map((key) => ({ key, get label() { return t(`sources.rest.paging.${key}`); } }));
export const REST_CAP = ["error", "report"].map((key) => ({ key, get label() { return t(`sources.rest.cap.${key}`); } }));
export const REST_LIMITS = { timeout_seconds: [1, 60], deadline_seconds: [1, 600], max_bytes: [1024, 50 * 1024 * 1024], max_pages: [1, 1000], max_total_bytes: [1024, 200 * 1024 * 1024] };
const KEY_WORDS = new Set(["password", "passwd", "pwd", "sig", "signature", "auth", "credential", "credentials", "session", "sessionid", "session_id", "jwt", "sid"]);
const KEY_PARTS = ["key", "token", "secret", "passw", "jwt", "session", "signature", "credential"];
/** A query parameter whose name looks like a key: the service refuses an address that carries one (it would be kept in plain text). */
export const keyLike = (name) => { const low = String(name).toLowerCase(); return KEY_WORDS.has(low) || KEY_PARTS.some((p) => low.includes(p)) || low.split(/[^a-z0-9]+/).some((p) => KEY_WORDS.has(p)); };

/** The form of a REST source, empty or filled from the saved one (the admin's view of it; the token is never sent back, so it starts blank). */
export function newRestForm(saved) {
  const p = saved?.paging ?? {};
  return {
    name: saved?.name ?? "", url: saved?.url ?? "", auth: saved?.auth ?? "bearer", header_name: saved?.header_name ?? "X-Api-Key", query_param: saved?.query_param ?? "api_key", secret: "",
    records_path: saved?.records_path ?? "", mode: p.mode ?? "page", page_param: p.page_param ?? "page", start: String(p.start ?? 1),
    size_param: p.size_param ?? "per_page", size: p.size == null ? "100" : String(p.size), offset_param: p.offset_param ?? "offset", limit_param: p.limit_param ?? "limit",
    limit: String(p.limit ?? 100), next_field: p.next_field ?? "links.next", max_pages: String(saved?.max_pages ?? 100), on_cap: saved?.on_cap ?? "error",
    timeout_seconds: String(saved?.timeout_seconds ?? 20), deadline_seconds: String(saved?.deadline_seconds ?? 120), max_bytes: String(saved?.max_bytes ?? 10 * 1024 * 1024),
    max_total_bytes: String(saved?.max_total_bytes ?? 50 * 1024 * 1024),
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

/** What is missing from a REST source form before it is sent; "" when nothing. The service checks the allow list; this only catches what is plainly not filled in.
 * A blank token keeps the saved one while the URL's scheme, host and port and the way it is sent stay the same, as a database password does. */
export function restProblem(form, editing, saved) {
  if (!editing && !form.name.trim()) return t("sources.problem.name");
  const url = String(form.url ?? "").trim();
  if (!/^https?:\/\/[^\s/]+/i.test(url) || !originOf(url)) return t("sources.rest.problem.url");
  const inQuery = [...new URL(url).searchParams.keys()].find(keyLike);
  if (inQuery) return t("sources.rest.problem.keyInUrl", { name: inQuery });
  if (form.auth === "query" && !/^[A-Za-z0-9_.\-[\]]{1,60}$/.test(form.query_param.trim())) return t("sources.rest.problem.queryParam");
  if (form.auth === "header" && !/^[A-Za-z0-9][A-Za-z0-9-]{0,62}$/.test(form.header_name.trim())) return t("sources.rest.problem.header");
  const moved = editing && saved && (originOf(saved.url) !== originOf(url) || saved.auth !== form.auth || (form.auth === "header" && saved.header_name !== form.header_name.trim())
    || (form.auth === "query" && saved.query_param !== form.query_param.trim()));
  if (form.auth !== "none" && !form.secret && (!editing || moved || saved?.auth === "none")) return editing ? t("sources.rest.problem.secretMoved") : t("sources.rest.problem.secret");
  if (form.auth !== "none" && form.secret && form.secret.length < 8) return t("sources.rest.problem.secretShort");
  if (form.mode === "next" && !form.next_field.trim()) return t("sources.rest.problem.next");
  if (form.mode === "page" && (!whole(form.start, [0, 1000000]) || (String(form.size).trim() && !whole(form.size, [1, 10000])))) return t("sources.rest.problem.page");
  if (form.mode === "offset" && !whole(form.limit, [1, 10000])) return t("sources.rest.problem.page");
  for (const [field, range] of Object.entries(REST_LIMITS)) if (!whole(form[field], range)) return t(`sources.rest.problem.${field}`, { low: range[0], high: range[1] });
  return "";
}

/** The request for saving a REST source: numbers as numbers, the paging fields of the chosen way only, and the token only when one was typed. */
export function restBody(form) {
  const paging = form.mode === "page" ? { mode: "page", page_param: form.page_param.trim(), start: Number(form.start), ...(String(form.size).trim() ? { size_param: form.size_param.trim(), size: Number(form.size) } : {}) }
    : form.mode === "offset" ? { mode: "offset", offset_param: form.offset_param.trim(), limit_param: form.limit_param.trim(), limit: Number(form.limit) }
      : form.mode === "next" ? { mode: "next", next_field: form.next_field.trim() } : { mode: "none" };
  return {
    name: form.name.trim(), kind: "rest", url: form.url.trim(), auth: form.auth, ...(form.auth === "header" ? { header_name: form.header_name.trim() } : {}),
    ...(form.auth === "query" ? { query_param: form.query_param.trim() } : {}),
    ...(form.auth !== "none" && form.secret ? { secret: form.secret } : {}), records_path: form.records_path.trim(), paging, on_cap: form.on_cap,
    ...Object.fromEntries(Object.keys(REST_LIMITS).map((k) => [k, Number(form[k])])),
  };
}

/** "source:订单库/orders" -> {source, table}; anything else (an upload, a pipeline run) -> null. */
export function sourceOrigin(origin) {
  const found = /^source:([^/]+)\/(.+)$/.exec(origin ?? "");
  return found ? { source: found[1], table: found[2] } : null;
}

/** The key columns a person typed ("订单号, 行号" or "订单号、行号"), as a list. */
export const keyColumnsFrom = (text) => String(text ?? "").split(KEY_SEPARATORS).filter(Boolean);

const MOVES = ["host", "port", "database", "username"];

/** What is missing from a source form before it is sent; "" when nothing. A blank password is fine when editing (the one saved is kept) as long as the host, port,
 * database and account are still the saved ones: a saved password is not sent to a new place without being typed again. `saved` is the source being edited. */
export function sourceProblem(form, editing, saved) {
  if (!editing && !form.name.trim()) return t("sources.problem.name");
  if (!form.host.trim()) return t("sources.problem.host");
  if (/[\s/@?#]/.test(form.host.trim()) || form.host.includes("://")) return t("sources.problem.hostShape");
  if (form.host.includes(":") && !/^\[?[0-9a-fA-F:.]+\]?$/.test(form.host.trim())) return t("sources.problem.hostPort");
  const port = Number(form.port);
  if (!Number.isInteger(port) || port < 1 || port > 65535) return t("sources.problem.port");
  if (!form.database.trim()) return t("sources.problem.database");
  if (!form.username.trim()) return t("sources.problem.username");
  if (!editing && !form.password) return t("sources.problem.password");
  const moved = editing && saved ? MOVES.filter((k) => String(form[k]).trim() !== String(saved[k])).map((k) => t(`sources.moved.${k}`)) : [];
  if (moved.length && !form.password) return t("sources.problem.moved", { what: moved.join(t("data.listSep")) });
  const ca = String(form.ca ?? "").trim();
  if (ca && !ca.includes("-----BEGIN CERTIFICATE-----")) return t("sources.problem.caPem");
  if (ca && (form.tls ?? tlsDefault(form.host)) === "none") return t("sources.problem.caUnused");
  return "";
}

/** The request for saving a source: the port as a number, no password when it is blank (the saved one stays), and ca_pem only when a CA was pasted
 * ("" when it is taken away; nothing with encryption off). */
export function sourceBody(form, tls) {
  const { ca, dropCa, password, ...rest } = form;
  const pasted = String(ca ?? "").trim();
  return { ...rest, tls, port: Number(form.port), ...(password ? { password } : {}),
    ...(tls === "required" && pasted ? { ca_pem: pasted } : tls === "required" && dropCa ? { ca_pem: "" } : {}) };
}

/** What is missing from a schedule form before it is sent; "" when nothing. */
export function scheduleProblem(form, sources, pipelines) {
  if (!form.name.trim()) return t("sources.problem.name");
  if (!form.target) return form.kind === "source" ? t("sources.problem.pickSource") : t("sources.problem.pickPipeline");
  if (form.kind === "source" && !sources.find((s) => s.name === form.target)?.tables.length) return t("sources.problem.noTables");
  if (form.kind === "pipeline" && !pipelines.some((p) => p.name === form.target)) return t("sources.problem.noPipeline");
  if (form.cadence === "hourly" && !(Number.isInteger(Number(form.minute)) && form.minute !== "" && form.minute >= 0 && form.minute <= 59)) return t("sources.problem.minute");
  if ((form.cadence === "daily" || form.cadence === "weekly") && !/^([01]\d|2[0-3]):[0-5]\d$/.test(form.time)) return t("sources.problem.time");
  if (!form.tz.trim()) return t("sources.problem.tz");
  return "";
}

/** The request body of a schedule form. */
export function scheduleBody(form) {
  const body = { name: form.name.trim(), kind: form.kind, target: form.target, cadence: form.cadence, tz: form.tz.trim() };
  if (form.cadence === "hourly") body.minute = Number(form.minute);
  if (form.cadence === "daily" || form.cadence === "weekly") body.time = form.time;
  if (form.cadence === "weekly") body.weekday = Number(form.weekday);
  if (form.kind === "source" && form.scope?.length) body.scope = form.scope;
  return body;
}

/** The pipelines a schedule may name: the ones that can be run on a clock (confirmed, or waiting on new data only). */
export const runnablePipeline = (p) => p.state === "confirmed" || (p.state === "needs_look" && p.cause === "data" && p.via === "self");
