import React, { useState } from "react";
import { getAsk, getHealth, getSettings, setPythonSteps, setSmtp } from "./api.js";
import { pythonLimitLines } from "./pipelineModel.js";
import { t } from "./i18n/index.js";
import { Select } from "./Select.jsx";
import { setupRows } from "./readinessModel.js";
import { BACKUP_FILES, SMTP_TLS, smtpForm, smtpPayload, smtpProblem, smtpStatus, workspaceRows } from "./settingsModel.js";
import { useLoad } from "./useLoad.js";
import { forgetReadiness, useReadiness } from "./useReadiness.js";
import { PageHeader } from "./ui/PageHeader.jsx";
import { StatusChip } from "./ui/StatusChip.jsx";

const CHIP = { ok: "confirmed", warn: "look", unknown: "draft" };   // the chip state each row state is drawn with

const BACKUP_COMMAND = 'sqlite3 workspace.sqlite ".backup /path/backup.sqlite"';

/** Reads what the workspace is set up with; a part this service will not tell comes back as null instead of failing the page. */
async function loadSettings() {
  const ok = (p) => p.then((v) => v, () => null);
  const [ask, settings, health] = await Promise.all([ok(getAsk()), ok(getSettings()), ok(getHealth())]);
  return { modelReady: typeof ask?.model_ready === "boolean" ? ask.model_ready : null, twoPerson: settings?.two_person ?? null, health, smtp: settings?.smtp ?? null, smtpKnown: Boolean(settings), python: settings?.python_steps ?? null };
}

/** The mail server notices by e-mail go out through (admin). The password is write-only: blank keeps the stored one, "remove" deletes it, and it never comes back. */
function SmtpSection({ smtp, onSaved }) {
  const [f, setF] = useState(() => smtpForm(smtp));
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => setF({ ...f, [k]: v });
  const status = smtpStatus(smtp);
  const problem = smtpProblem(f);
  const send = async (body, done) => {
    setBusy(true);
    setError("");
    setNote("");
    try {
      const next = await setSmtp(body);
      setF(smtpForm(next));
      setNote(done);
      onSaved();
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  return (
    <section className="card" aria-labelledby="smtp-title">
      <h2 id="smtp-title">{t("settings.smtp.title")}</h2>
      <p className="muted">{t("settings.smtp.intro")} <a href="#/users">{t("settings.smtp.usersLink")}</a></p>
      <div className="setting-name"><StatusChip state={CHIP[status.state]} label={t(`settings.chip.${status.state}`)} /> <span className="muted">{status.text}</span></div>
      <label className="field"><span className="caption">{t("settings.smtp.host")}</span><input type="text" value={f.host} maxLength={200} onChange={(e) => set("host")(e.target.value)} /></label>
      <label className="field"><span className="caption">{t("settings.smtp.port")}</span><input type="text" inputMode="numeric" value={f.port} maxLength={5} onChange={(e) => set("port")(e.target.value)} /></label>
      <label className="field"><span className="caption">{t("settings.smtp.from")}</span><input type="email" value={f.from_address} maxLength={200} onChange={(e) => set("from_address")(e.target.value)} /></label>
      <div className="field">
        <span className="caption">{t("settings.smtp.tlsLabel")}</span>
        <Select label={t("settings.smtp.tlsLabel")} value={f.tls} onChange={set("tls")}>
          {SMTP_TLS.map((x) => <option key={x} value={x}>{t(`settings.smtp.tls.${x}`)}</option>)}
        </Select>
        {f.tls === "none" && <span className="muted small">{t("settings.smtp.tlsNoneHint")}</span>}
      </div>
      <label className="field"><span className="caption">{t("settings.smtp.username")}</span><input type="text" autoComplete="off" value={f.username} maxLength={200} onChange={(e) => set("username")(e.target.value)} /></label>
      <label className="field">
        <span className="caption">{t("settings.smtp.password")}</span>
        <input type="password" autoComplete="new-password" value={f.password} disabled={f.clear_password} placeholder={smtp?.has_password ? t("settings.smtp.passwordKeep") : t("settings.smtp.passwordNone")}
          onChange={(e) => set("password")(e.target.value)} />
        {smtp?.has_password && <span className="muted small">{t("settings.smtp.hasPassword")}</span>}
      </label>
      {smtp?.has_password && (
        <label className="check"><input type="checkbox" checked={f.clear_password} onChange={(e) => setF({ ...f, clear_password: e.target.checked, password: "" })} /> {t("settings.smtp.clearPassword")}</label>
      )}
      <div className="inline">
        <button className="primary" disabled={busy || !!problem} onClick={() => send(smtpPayload(f), t("settings.smtp.saved"))}>{t("settings.smtp.save")}</button>
        {smtp?.configured && <button className="secondary" disabled={busy} onClick={() => send(null, t("settings.smtp.switchedOff"))}>{t("settings.smtp.switchOff")}</button>}
        {problem && <span className="muted small">{problem}</span>}
      </div>
      {note && <p className="ok" role="status">{note}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

/** Python steps in pipelines (admin): off unless turned on here. Shown with whether this server can run them at all and, when not, the service's reason; the switch
 * can be on while the server cannot run them, and the steps then stay unavailable. */
function PythonSection({ python, onSaved }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const flip = async (on) => {
    setBusy(true);
    setError("");
    try {
      await setPythonSteps(on);
      onSaved();
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  const state = python.enabled ? "ok" : python.switched_on || python.available ? "warn" : "unknown";
  return (
    <section className="card" aria-labelledby="py-title">
      <h2 id="py-title">{t("settings.python.title")}</h2>
      <p className="muted">{t("settings.python.intro")}</p>
      <div className="setting-name"><StatusChip state={CHIP[state]} label={t(`settings.chip.${state}`)} />
        <span className="muted">{python.enabled ? t("settings.python.on") : python.reason ? t("settings.python.off", { reason: python.reason }) : t("settings.python.offPlain")}</span></div>
      {pythonLimitLines(python.limits).map((l) => <p key={l} className="muted small">{l}</p>)}
      <div className="inline">
        {python.switched_on
          ? <button className="secondary" disabled={busy} onClick={() => flip(false)}>{t("settings.python.switchOff")}</button>
          : <button className="primary" disabled={busy} onClick={() => flip(true)}>{t("settings.python.switchOn")}</button>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

/** Server setup (admin): each optional capability of this server, ready or what to change, as the service's readiness answer says (readiness.py). The answer
 * model is left out: the Status card above already says it, once. */
function ServerSetup() {
  const rows = setupRows(useReadiness()).filter((r) => r.key !== "model");
  if (!rows.length) return null;
  return (
    <section className="card" aria-labelledby="setup-title">
      <h2 id="setup-title">{t("settings.setup.title")}</h2>
      <ul className="setting-rows">
        {rows.map((r) => (
          <li key={r.key} className="setting-row">
            <div className="setting-name"><strong>{r.label}</strong><StatusChip state={CHIP[r.available ? "ok" : "warn"]} label={r.available ? t("settings.chip.ok") : t("settings.chip.warn")} /></div>
            {!r.available && <p className="muted small">{r.text}</p>}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Settings · Workspace (admin): whether questions can be answered, the two-person rule, the running build, the mail server for notices by e-mail, and what to
 * back up. The mail server is set here; each other setting changes where it lives. */
export function SettingsPage() {
  const [state, load] = useLoad(loadSettings, []);
  const reload = () => {   // the mail server and the Python switch are part of what the server is set up for
    forgetReadiness();
    load();
  };
  const rows = state.data ? workspaceRows(state.data) : [];
  return (
    <main className="page settings">
      <PageHeader crumbs={[{ label: t("settings.crumb") }, { label: t("settings.crumb.workspace") }]} title={t("settings.title")} sub={t("settings.sub")} />
      <section className="card" aria-labelledby="ws-title">
        <h2 id="ws-title">{t("settings.status.title")}</h2>
        {!state.data ? <p className="muted">{t("settings.loading")}</p> : (
          <ul className="setting-rows">
            {rows.map((r) => (
              <li key={r.key} className="setting-row">
                <div className="setting-name"><strong>{r.title}</strong><StatusChip state={CHIP[r.state]} label={t(`settings.chip.${r.state}`)} /></div>
                <p className="muted">{r.text}{r.link && <> <a href={r.link.href}>{r.link.label}</a></>}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
      <ServerSetup />
      {state.data?.smtpKnown && <SmtpSection smtp={state.data.smtp} onSaved={reload} />}
      {state.data?.python && <PythonSection python={state.data.python} onSaved={reload} />}
      <section className="card" aria-labelledby="backup-title">
        <h2 id="backup-title">{t("settings.backup.title")}</h2>
        <p className="muted">{t("settings.backup.intro")}</p>
        <div className="table-wrap">
          <table>
            <thead><tr><th>{t("settings.backup.file")}</th><th>{t("settings.backup.what")}</th></tr></thead>
            <tbody>{BACKUP_FILES.map((f) => <tr key={f.file}><td><code>{f.file}</code></td><td>{f.what}</td></tr>)}</tbody>
          </table>
        </div>
        <p className="muted">{t("settings.backup.howto", { command: BACKUP_COMMAND })}</p>
      </section>
    </main>
  );
}
