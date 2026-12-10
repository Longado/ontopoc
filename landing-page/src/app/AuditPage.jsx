import React, { useEffect, useState } from "react";
import { getAuditLines, getRelationGraph, verifyAudit } from "./api.js";
import { useAuth } from "./Auth.jsx";
import { FILTERS, emptyFilters, exportHref, filterProblem, homesOf, kindsOf, lineView, needsHomes, scopeText, usedFilters, verifyView } from "./auditModel.js";
import { isAdmin } from "./authModel.js";
import { t, useT } from "./i18n/index.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import { StatusChip } from "./ui/StatusChip.jsx";

const DATED = ["from", "to"];

/** The admin's chain check: its answer, or the button's refusal. */
function ChainResult({ result }) {
  const v = verifyView(result);
  return (
    <section className="card audit-verify" aria-live="polite" style={{ marginBottom: 16 }}>
      <StatusChip state={v.ok ? "confirmed" : "failed"} label={v.title} />
      <p className="facts" style={{ margin: "8px 0 0" }}>
        {v.facts.map(([label, value]) => <span key={label}>{label} <code style={{ color: "var(--ink)" }}>{value}</code></span>)}
      </p>
    </section>
  );
}

/** The workspace audit log: the reader's own lines (or, for a builder and an admin, the lines the service gives them), newest first, filtered, a page at a time;
 * the CSV of the same filter; and, for an admin, the chain check. */
export function AuditPage() {
  useT();
  const { user } = useAuth();
  const admin = isAdmin(user);
  const [draft, setDraft] = useState(emptyFilters);
  const [applied, setApplied] = useState(emptyFilters);
  const [lines, setLines] = useState([]);
  const [more, setMore] = useState(null);
  const [status, setStatus] = useState("loading");
  const [error, setError] = useState("");
  const [homes, setHomes] = useState(null);
  const [check, setCheck] = useState({ status: "idle" });
  const problem = filterProblem(draft);
  const filtered = Object.keys(usedFilters(applied)).length > 0;

  useEffect(() => {
    let live = true;
    setStatus("loading");
    setError("");
    getAuditLines(applied).then(
      (body) => {
        if (!live) return;
        setLines(body.lines ?? []);
        setMore(body.more ?? null);
        setStatus("ready");
      },
      (e) => {
        if (!live) return;
        setLines([]);
        setMore(null);
        setError(e.message);
        setStatus("error");
      },
    );
    return () => {
      live = false;
    };
  }, [JSON.stringify(applied)]);

  useEffect(() => {   // a view or an action links to its type's page: the types each is on, looked up once, only when a line names one
    if (homes !== null || !needsHomes(lines)) return;
    getRelationGraph().then((graph) => setHomes(homesOf(graph)), () => setHomes({}));
  }, [lines, homes]);

  const apply = (next) => {
    setDraft(next);
    setApplied(next);
  };
  const submit = (e) => {
    e.preventDefault();
    if (!problem) apply({ ...draft });
  };
  const loadMore = async () => {
    setStatus("more");
    try {
      const body = await getAuditLines(applied, more);
      setLines((had) => [...had, ...(body.lines ?? [])]);
      setMore(body.more ?? null);
      setStatus("ready");
    } catch (e) {
      setError(e.message);
      setStatus("ready");
    }
  };
  const runCheck = async () => {
    setCheck({ status: "running" });
    try {
      setCheck({ status: "ready", result: await verifyAudit() });
    } catch (e) {
      setCheck({ status: "error", error: e.message });
    }
  };

  const rows = lines.map((line, i) => lineView(line, i, homes ?? {}));
  const withIp = rows.some((r) => r.ip);
  const actions = (
    <>
      <a className="button secondary" href={exportHref(applied)} download title={t("audit.export.hint")}>{t("audit.export")}</a>
      {admin && <button className="primary" onClick={runCheck} disabled={check.status === "running"}>{check.status === "running" ? t("audit.verify.running") : t("audit.verify")}</button>}
    </>
  );
  return (
    <main className="page">
      <PageHeader title={t("audit.title")} sub={scopeText(user?.role)} actions={actions} />
      {check.status === "ready" && <ChainResult result={check.result} />}
      {check.status === "error" && <p className="error" role="alert">{check.error}</p>}

      <form className="audit-filters" onSubmit={submit} aria-label={t("audit.title")}
        style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: "8px 12px", alignItems: "end", margin: "0 0 12px" }}>
        {FILTERS.map((k) => (
          <label key={k} className="field" style={{ margin: 0 }}>
            <span className="caption">{t(`audit.filter.${k}`)}</span>
            <input type={DATED.includes(k) ? "date" : "text"} value={draft[k]} autoComplete="off" spellCheck={false} list={k === "kind" ? "audit-kinds" : undefined}
              inputMode={k === "who" || k === "token" ? "numeric" : undefined} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />
          </label>
        ))}
        <span className="inline" style={{ margin: 0 }}>
          <button className="secondary" type="submit" disabled={!!problem}>{t("audit.filter.apply")}</button>
          {(filtered || Object.keys(usedFilters(draft)).length > 0) && (
            <button className="plain" type="button" onClick={() => apply(emptyFilters())}>{t("audit.filter.clear")}</button>
          )}
        </span>
        <datalist id="audit-kinds">{kindsOf(lines).map((k) => <option key={k} value={k} />)}</datalist>
      </form>
      {problem && <p className="warn small">{problem}</p>}
      {error && <p className="error" role="alert">{error}</p>}

      {status === "loading" && <p className="muted">{t("audit.loading")}</p>}
      {status !== "loading" && status !== "error" && rows.length === 0 && (
        filtered
          ? <EmptyState icon="search" title={t("audit.empty.filtered")} action={{ label: t("audit.filter.clear"), onClick: () => apply(emptyFilters()) }} />
          : <EmptyState icon="shield" title={t("audit.empty.title")} text={t("audit.empty.text")} />
      )}
      {status !== "loading" && rows.length > 0 && (
        <>
          <div className="table-wrap tall">
            <table className="log">
              <thead>
                <tr>
                  <th>{t("audit.col.when")}</th><th>{t("audit.col.who")}</th><th>{t("audit.col.token")}</th><th>{t("audit.col.element")}</th>
                  <th>{t("audit.col.kind")}</th><th>{t("audit.col.text")}</th>
                  {withIp && <th title={t("audit.col.ip.hint")}>{t("audit.col.ip")}</th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.key}>
                    <td style={{ whiteSpace: "nowrap" }} title={r.at}>{r.when}</td>
                    <td>
                      {r.userId != null
                        ? <button type="button" className="plain" style={{ padding: 0 }} title={t("audit.who.filter")} onClick={() => apply({ ...emptyFilters(), who: String(r.userId) })}>{r.whoText}</button>
                        : r.whoText}
                    </td>
                    <td>
                      {r.token && (r.tokenId != null
                        ? <button type="button" className="plain" style={{ padding: 0 }} title={t("audit.token.filter")} onClick={() => apply({ ...emptyFilters(), token: String(r.tokenId) })}>{r.token}</button>
                        : r.token)}
                    </td>
                    <td>{r.element && (r.href ? <a href={r.href}><code>{r.element}</code></a> : <code>{r.element}</code>)}</td>
                    <td><code>{r.kind}</code></td>
                    <td>{r.text}</td>
                    {withIp && <td title={t("audit.col.ip.hint")}><code>{r.ip}</code></td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="inline" style={{ maxWidth: "none" }}>
            <span className="muted small">{t("audit.shown", { count: rows.length })}</span>
            {more
              ? <button className="secondary" onClick={loadMore} disabled={status === "more"}>{status === "more" ? t("audit.moreLoading") : t("audit.more")}</button>
              : <span className="muted small">{t("audit.end")}</span>}
          </p>
        </>
      )}
    </main>
  );
}
