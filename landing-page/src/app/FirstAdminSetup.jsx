import React, { useState } from "react";
import { setUpFirstAdmin } from "./api.js";
import { firstAdminProblem } from "./authModel.js";
import { useT } from "./i18n/index.js";

/** Before any account exists: the one-time setup code from the service's log (or its file first-admin-code), a name and a password make the first admin, who is
 * then signed in. The service checks the code; the terminal command stays, named below the form. */
export function FirstAdminSetup({ onDone }) {
  const t = useT();
  const [form, setForm] = useState({ code: "", username: "", password: "", again: "" });
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const problem = firstAdminProblem(form);
  const said = problem && problem !== "empty" && form.again.length >= form.password.length ? problem : "";   // not while the second password is still being typed
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const submit = async (e) => {
    e.preventDefault();
    if (problem) return;
    setSending(true);
    setError("");
    try {
      await setUpFirstAdmin(form.code.trim(), form.username.trim(), form.password);
      onDone();
    } catch (err) {
      setError(err.message);
      setSending(false);
    }
  };
  return (
    <>
      <h1 tabIndex={-1}>{t("auth.setup.title")}</h1>
      <form onSubmit={submit}>
        <p className="muted">{t("auth.setup.intro")}</p>
        <label className="field">
          <span className="caption">{t("auth.setup.code")}</span>
          <input type="text" value={form.code} autoComplete="off" spellCheck={false} autoFocus onChange={set("code")} />
          <span className="muted small">{t("auth.setup.codeHint")}</span>
        </label>
        <label className="field">
          <span className="caption">{t("auth.setup.username")}</span>
          <input type="text" value={form.username} autoComplete="username" onChange={set("username")} />
        </label>
        <label className="field">
          <span className="caption">{t("auth.setup.password")}</span>
          <input type="password" value={form.password} autoComplete="new-password" onChange={set("password")} />
        </label>
        <label className="field">
          <span className="caption">{t("auth.setup.again")}</span>
          <input type="password" value={form.again} autoComplete="new-password" onChange={set("again")} />
        </label>
        {said && <p className="error" role="alert">{said}</p>}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary block" type="submit" disabled={sending || Boolean(problem)}>{sending ? t("auth.setup.sending") : t("auth.setup.submit")}</button>
        <p className="muted small login-help">{t("auth.setup.terminal")} <code>python -m ontology_poc_generator.accounts create-admin</code></p>
      </form>
    </>
  );
}
