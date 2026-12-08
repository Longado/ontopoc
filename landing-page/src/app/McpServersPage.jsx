import React, { useState } from "react";
import { createMcpServer, deleteMcpServer, getMcpServers, testMcpServer, updateMcpServer } from "./api.js";
import { useAuth } from "./Auth.jsx";
import { isAdmin } from "./authModel.js";
import { timeText } from "./format.js";
import { t, useT } from "./i18n/index.js";
import { ALLOW_ENV, AUTHS, TRANSPORTS, serverBody, serverForm, serverProblem, serversView } from "./outsideModel.js";
import { toggled } from "./profileModel.js";
import { capabilityOf, notSetUpText, ready } from "./readinessModel.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { useReadiness } from "./useReadiness.js";
import { Drawer } from "./ui/Drawer.jsx";
import { EmptyState } from "./ui/EmptyState.jsx";
import { MoreMenu } from "./ui/MoreMenu.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import { StatusChip } from "./ui/StatusChip.jsx";

const CHIP = { ok: "confirmed", failed: "failed", untested: "draft" };

/** A piece of outside text: the label first, then the outside server's own words, never mixed with the page's. */
export function OutsideText({ label, children }) {
  return (
    <div className="outside-text">
      <span className="outside-tag">{label ?? t("outside.text.label")}</span>
      <p className="outside-words">{children}</p>
    </div>
  );
}

function Field({ label, hint, children }) {
  return <label className="field"><span className="caption">{label}</span>{children}{hint && <span className="hint tight">{hint}</span>}</label>;
}

/** Add a server, or (with `server`) change it. The secret is never filled in: blank keeps the saved one while the address's origin and the way it is sent stay. */
function ServerDialog({ server, onClose, onDone }) {
  useT();
  const editing = !!server;
  const [f, setF] = useState(() => serverForm(server));
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const problem = serverProblem(f, editing, server);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const text = (k, label, hint, extra = {}) => <Field label={label} hint={hint}><input type="text" value={f[k]} autoComplete="off" spellCheck={false} onChange={set(k)} {...extra} /></Field>;
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const body = serverBody(f);
      await (editing ? updateMcpServer({ ...body, name: server.name }) : createMcpServer(body));
      onDone();
      onClose();
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  const tools = server?.tools ?? [];
  const footer = (
    <>
      <span className="foot-note">{problem && (f.name || editing) ? problem : ""}</span>
      <button className="plain" onClick={onClose}>{t("outside.form.cancel")}</button>
      <button className="primary" disabled={busy || !!problem} onClick={save}>{busy ? t("outside.form.saving") : t("outside.form.save")}</button>
    </>
  );
  return (
    <Drawer open title={editing ? t("outside.form.editTitle", { name: server.name }) : t("outside.form.newTitle")} onClose={onClose} width={620} footer={footer}>
      {!editing && text("name", t("outside.form.name"), t("outside.form.nameHint"), { maxLength: 40, placeholder: "weather_desk" })}
      {text("url", t("outside.form.url"), t("outside.form.urlHint"), { placeholder: "https://mcp.example.com/mcp" })}
      <div className="field">
        <span className="caption">{t("outside.form.transport")}</span>
        <Select label={t("outside.form.transport")} value={f.transport} onChange={(transport) => setF({ ...f, transport })}>
          {TRANSPORTS.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
        </Select>
        <span className="hint tight">{t("outside.form.transportHint")}</span>
      </div>
      <div className="field">
        <span className="caption">{t("outside.form.auth")}</span>
        <Select label={t("outside.form.auth")} value={f.auth} onChange={(auth) => setF({ ...f, auth })}>
          {AUTHS.map((a) => <option key={a.key} value={a.key}>{a.label}</option>)}
        </Select>
      </div>
      {f.auth === "header" && text("header_name", t("outside.form.headerName"), null, { placeholder: "X-Api-Key" })}
      {f.auth !== "none" && (
        <label className="field">
          <span className="caption">{editing && server.has_secret ? t("outside.form.secretEdit") : t("outside.form.secret")}</span>
          <span className="secret">
            <input type={show ? "text" : "password"} value={f.secret} autoComplete="new-password" onChange={set("secret")} />
            <button type="button" className="plain" onClick={() => setShow(!show)} aria-pressed={show}>{show ? t("users.hide") : t("users.show")}</button>
          </span>
        </label>
      )}
      <div className="field-row">
        {text("timeout_seconds", t("outside.form.timeout"), null, { inputMode: "numeric" })}
        {text("deadline_seconds", t("outside.form.deadline"), null, { inputMode: "numeric" })}
        {text("max_bytes", t("outside.form.maxBytes"), null, { inputMode: "numeric" })}
      </div>
      <fieldset className="outside-readonly">
        <legend className="caption">{t("outside.form.readOnly")}</legend>
        {tools.length === 0 ? <p className="muted small">{t("outside.form.readOnlyNone")}</p> : tools.map((tool) => (
          <label key={tool.name} className="check"><input type="checkbox" checked={f.read_only.includes(tool.name)} onChange={() => setF({ ...f, read_only: toggled(f.read_only, tool.name) })} /> {tool.name}{tool.read_only_hint && <span className="muted small"> · {t("outside.tools.serverSays")}</span>}</label>
        ))}
        <p className="hint tight">{t("outside.form.readOnlyHint")}</p>
      </fieldset>
      <p className="hint">{t("outside.allowNote", { env: ALLOW_ENV })}</p>
      <p className="hint">{t("outside.form.secretNote")}</p>
      {editing && <p className="hint">{t("outside.form.untestedNote")}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </Drawer>
  );
}

/** One server's tools: each name, whether an admin marked it reading only, and its description, labelled as the outside server's words. */
function ServerTools({ server }) {
  return (
    <details className="card outside-tools">
      <summary>{t("outside.tools.title", { name: server.name })} <span className="muted small">({server.tools.length})</span></summary>
      {server.tools.length === 0 ? <p className="muted small">{t("outside.tools.none")}</p> : (
        <ul>
          {server.tools.map((tool) => (
            <li key={tool.ref}>
              <code>{tool.name}</code>{tool.read_only && <span className="output-chip small" title={t("outside.tools.readOnlyHint")}> {t("outside.tools.readOnly")}</span>}
              {tool.description && <OutsideText label={tool.label}>{tool.description}</OutsideText>}
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

/** The outside MCP servers: builders read them and their tools (no connection details); an admin adds, changes, tests and deletes them. */
export function McpServersPage() {
  useT();
  const admin = isAdmin(useAuth().user);
  const [state, reload] = useLoad(getMcpServers, []);
  const [editing, setEditing] = useState(null);   // "new" | a server | null
  const readiness = useReadiness();   // no host on ONTOPOC_MCP_HOSTS: registering one would be refused, so the button is a line saying so
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const view = serversView(state.data, admin);
  const act = async (name, fn) => {
    setBusy(name);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e.message);
    }
    setBusy("");
    reload();
  };
  return (
    <main className="page">
      <PageHeader crumbs={[{ label: t("nav.group.apps") }, { label: t("outside.title") }]} title={t("outside.title")} sub={t("outside.sub")} help={t("outside.help")}
        actions={admin && (ready(readiness, "mcp_hosts") ? <button className="primary" onClick={() => setEditing("new")}>{t("outside.add")}</button>
          : <span className="muted small">{t("outside.add")}: {notSetUpText(capabilityOf(readiness, "mcp_hosts"), true)}</span>)} />
      {state.status === "error" && <p className="error">{state.error} <button className="plain" onClick={reload}>{t("common.retry")}</button></p>}
      {state.status === "loading" && !state.data && <p className="muted">{t("outside.loading")}</p>}
      {state.data && (
        <>
          {!admin && <p className="muted small">{t("outside.builderNote")}</p>}
          <p className="hint">{t("outside.allowNote", { env: view.allowEnv })} {t("outside.callsNote", { n: view.callsPerQuestion })}</p>
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {state.data && !view.servers.length && <EmptyState icon="plug" title={t("outside.empty.title")} text={admin ? t("outside.empty.text") : t("outside.empty.builder")} />}
      {view.servers.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>{t("outside.col.name")}</th><th>{t("outside.col.transport")}</th>{admin && <th>{t("outside.col.address")}</th>}<th>{t("outside.col.status")}</th><th className="num">{t("outside.col.tools")}</th>{admin && <th />}</tr></thead>
            <tbody>
              {view.servers.map((s) => (
                <tr key={s.name}>
                  <td><strong>{s.name}</strong></td>
                  <td>{t(`outside.transport.${s.transport === "sse" ? "sse" : "streamable"}`)}</td>
                  {admin && <td><code className="small">{s.url}</code>{s.auth !== "none" && <span className="faint small"> · {t(`outside.auth.${s.auth}`)}{s.has_secret ? ` · ${t("outside.form.secretSet")}` : ""}</span>}</td>}
                  <td>
                    <StatusChip state={CHIP[s.status] ?? "draft"} label={s.statusText} />
                    <span className="faint small"> {s.tested_at ? t("outside.tested", { when: timeText(s.tested_at) }) : t("outside.neverTested")}</span>
                  </td>
                  <td className="num">{s.tools.length}</td>
                  {admin && (
                    <td className="row-actions">
                      <button className="secondary" disabled={!!busy} onClick={() => act(`test:${s.name}`, () => testMcpServer(s.name))}>{busy === `test:${s.name}` ? t("outside.action.testing") : t("outside.action.test")}</button>
                      <MoreMenu items={[
                        { label: t("outside.action.edit"), onClick: () => setEditing(s) },
                        { label: t("outside.action.delete"), danger: true, confirmText: t("outside.delete.confirm", { name: s.name }), onClick: () => act(`delete:${s.name}`, () => deleteMcpServer(s.name)) },
                      ]} />
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {view.servers.map((s) => <ServerTools key={s.name} server={s} />)}
      {admin && editing && <ServerDialog key={editing === "new" ? "new" : editing.name} server={editing === "new" ? null : editing} onClose={() => setEditing(null)} onDone={reload} />}
    </main>
  );
}
