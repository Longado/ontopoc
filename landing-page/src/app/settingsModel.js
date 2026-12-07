import { t } from "./i18n/index.js";

// The 设置 · 工作区 page's rows, as plain functions of what the service sends, so they can be tested without a browser.
// A row is {key, title, state: "ok" | "warn" | "unknown", text, link: {label, href} | null}.

/** The two files an operator keeps a copy of (docs/DEPLOY.md, section 4, Data and backups). */
export const BACKUP_FILES = [
  { file: "workspace.sqlite", get what() { return t("settings.file.workspace"); } },
  { file: "sources.key", get what() { return t("settings.file.key"); } },
];

/** `modelReady` (true/false, null when unknown), `twoPerson` ({enabled, active, builders} or null), `health` ({running, stale} or null). */
export function workspaceRows({ modelReady = null, twoPerson = null, health = null }) {
  const model = modelReady === null
    ? { state: "unknown", text: t("settings.model.unknown") }
    : modelReady
      ? { state: "ok", text: t("settings.model.ok") }
      : { state: "warn", text: t("settings.model.warn") };
  let two;
  if (!twoPerson) two = { state: "unknown", text: t("settings.two.unknown") };
  else if (!twoPerson.enabled) two = { state: "warn", text: t("settings.two.off") };
  else if (!twoPerson.active) two = { state: "warn", text: t("settings.two.inactive", { count: twoPerson.builders }) };
  else two = { state: "ok", text: t("settings.two.active", { count: twoPerson.builders }) };
  let build;
  if (!health || !health.running) build = { state: "unknown", text: t("settings.build.unknown") };
  else if (health.stale) build = { state: "warn", text: t("settings.build.stale", { version: health.running }) };
  else build = { state: "ok", text: t("settings.build.ok", { version: health.running }) };
  return [
    { key: "model", title: t("settings.model.title"), ...model, link: null },
    { key: "two", title: t("settings.two.title"), ...two, link: { label: t("settings.two.link"), href: "#/users" } },
    { key: "build", title: t("settings.build.title"), ...build, link: null },
  ];
}

/** The ways the mail server can be reached: STARTTLS on a plain port, SSL from the start, or neither (only for a server on this machine, the service decides). */
export const SMTP_TLS = ["starttls", "ssl", "none"];

/** The e-mail form as it starts from the stored settings (`smtp` as the service sends it, or null). The password field always starts blank: blank keeps the stored one. */
export const smtpForm = (smtp) => ({
  host: smtp?.host ?? "", port: smtp?.port == null ? "587" : String(smtp.port), from_address: smtp?.from_address ?? "", tls: smtp?.tls ?? "starttls",
  username: smtp?.username ?? "", password: "", clear_password: false,
});

/** The first thing missing before the e-mail settings can be saved; "" when they can. The service checks them again. */
export function smtpProblem(f) {
  if (!f.host.trim()) return t("settings.smtp.problem.host");
  const port = f.port.trim();
  if (!/^\d+$/.test(port) || Number(port) < 1 || Number(port) > 65535) return t("settings.smtp.problem.port");
  if (!/^[^\s@]+@[^\s@]+$/.test(f.from_address.trim())) return t("settings.smtp.problem.from");
  return "";
}

/** What "save" sends as `smtp`: a blank password is left out (the stored one stays); "remove the password" sends clear_password and no password. */
export function smtpPayload(f) {
  const out = { host: f.host.trim(), port: Number(f.port.trim()), from_address: f.from_address.trim(), tls: f.tls, username: f.username.trim() };
  if (f.clear_password) return { ...out, clear_password: true };
  return f.password ? { ...out, password: f.password } : out;
}

/** The e-mail state in one line: off, or where mail goes out from and whether a password is stored. */
export function smtpStatus(smtp) {
  if (!smtp?.configured) return { state: "warn", text: t("settings.smtp.off") };
  const where = t("settings.smtp.on", { host: smtp.host, port: smtp.port, from: smtp.from_address, tls: t(`settings.smtp.tls.${smtp.tls}`) });
  return { state: "ok", text: `${where} ${smtp.has_password ? t("settings.smtp.hasPassword") : t("settings.smtp.noPassword")}` };
}
