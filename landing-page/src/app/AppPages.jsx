import React, { useState } from "react";
import { BoardCard } from "./BoardsPage.jsx";
import { createAppPage, deleteAppPage, getAppPage, getAppPages, getExploreMeta, getPageParts, getTypes, pressPageButton, updateAppPage } from "./api.js";
import { useAuth } from "./Auth.jsx";
import { canBuild } from "./authModel.js";
import { expiryText, scopeLabel, scopeOptions, scopeText } from "./boardModel.js";
import { timeText } from "./format.js";
import { useT } from "./i18n/index.js";
import { FILTER_OPS, KINDS, MAX_COLUMNS, MAX_PARTS, draftOf, draftProblem, emptyDraft, moved, newPart, payloadOf, pressProblem, pressValues, skippedLines, spanOf } from "./pageModel.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { EmptyState } from "./ui/EmptyState.jsx";
import { Icon } from "./ui/Icon.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import "./boards-home.css";
import "./pages.css";

/** The pages this person may open: name, parts, owner, audience. */
export function AppPagesList() {
  const t = useT();
  const { user } = useAuth();
  const [state, reload] = useLoad(() => getAppPages(), []);
  const pages = state.data?.pages ?? [];
  return (
    <main className="page">
      <PageHeader crumbs={[{ label: t("pages.title") }]} title={t("pages.title")}
        actions={canBuild(user) && <a className="button primary" href="#/pages/new">{t("pages.new")}</a>} />
      {state.status === "error" && <p className="error">{state.error} <button className="plain" onClick={reload}>{t("common.retry")}</button></p>}
      {state.data && !pages.length && (canBuild(user)
        ? <EmptyState icon="apps" title={t("pages.empty.title")} text={t("pages.empty.builder")} action={{ label: t("pages.new"), href: "#/pages/new" }} />
        : <EmptyState icon="apps" title={t("pages.empty.title")} text={t("pages.empty.viewer")} />)}
      {pages.length > 0 && (
        <ul className="bh-list">
          {pages.map((p) => (
            <li key={p.id}>
              <a className="bh-board" href={`#/pages/${p.id}`}>
                <span className="bh-board-top"><span className="bh-board-name">{p.name}</span><Icon name="chevron-right" size={14} /></span>
                <span className="bh-board-sub">{t("pages.list.parts", { count: p.parts })} · {t("pages.list.updated", { when: timeText(p.updated_at) })}</span>
                <span className="bh-facts">
                  <span className="bh-chip">{p.owner}{p.mine ? ` · ${t("boards.col.me")}` : ""}</span>
                  <span className="bh-chip">{scopeLabel(p.scope)}</span>
                  <span className="bh-chip">{expiryText(p)}</span>
                </span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}

/** A button on a page: the action's fixed values shown, the rest typed, a reason; pressing it submits a pending record for another builder to approve. */
function ButtonCard({ page, c, style }) {
  const t = useT();
  const [typed, setTyped] = useState({});
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);
  const [error, setError] = useState("");
  if (c.status !== "ok") {
    return <section className="board-card ap-button" style={style}><h2 className="item-title">{c.title}</h2><p className="muted">{c.message}</p></section>;
  }
  const r = c.result;
  const problem = pressProblem(r, typed, reason);
  const press = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const body = await pressPageButton(page, c.id, pressValues(r, typed), reason.trim());
      setDone(body.record);
      setTyped({});
      setReason("");
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  };
  return (
    <section className={`board-card ap-button${r.confirmed ? "" : " is-grey"}`} style={style}>
      <h2 className="item-title">{c.title}</h2>
      <p className="muted small">{r.says}</p>
      {r.grey && <p className="grey-banner small">{r.grey}</p>}
      {r.fixed.length > 0 && <p className="bh-facts">{r.fixed.map((f) => <span key={f.column} className="bh-chip">{f.name}: {f.label ? `${f.value} ${f.label}` : f.value}</span>)}</p>}
      <form className="stack" onSubmit={press}>
        {r.inputs.map((i) => (
          <label key={i.column} className="field"><span className="caption">{i.name}</span>
            {i.options ? (
              <Select label={i.name} value={typed[i.column] ?? ""} onChange={(v) => setTyped({ ...typed, [i.column]: v })}>
                <option value="">—</option>
                {i.options.map((o) => <option key={o.value} value={o.value}>{o.label && o.label !== o.value ? `${o.value} ${o.label}` : o.value}</option>)}
              </Select>
            ) : <input type="text" aria-label={i.name} value={typed[i.column] ?? ""} onChange={(e) => setTyped({ ...typed, [i.column]: e.target.value })} />}
          </label>
        ))}
        <label className="field"><span className="caption">{t("pages.button.reason")}</span>
          <input type="text" aria-label={t("pages.button.reason")} maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
        <div className="inline">
          <button className="primary" type="submit" disabled={busy || !r.can_submit || Boolean(problem)}>{busy ? t("pages.button.busy") : t("pages.button.submit")}</button>
          {r.confirmed && !r.can_submit && <span className="muted small">{t("pages.button.notAllowed")}</span>}
          {r.can_submit && problem && <span className="muted small">{problem}</span>}
        </div>
      </form>
      {done && <p className="small" role="status">{t("pages.button.submitted", { id: done })} <a href="#/confirm">{t("pages.button.queue")}</a></p>}
      {error && <p className="error small" role="alert">{error}</p>}
    </section>
  );
}

/** A page: its parts on a grid of its columns, each worked out for this reader; the parts a hand-edited spec could not read are listed above. */
export function AppPageView({ id }) {
  const t = useT();
  const { user } = useAuth();
  const [state, reload] = useLoad(() => getAppPage(id), [id]);
  const [error, setError] = useState("");
  const p = state.data;
  const remove = async () => {
    if (!window.confirm(t("pages.page.confirmDelete", { name: p.name }))) return;
    try {
      await deleteAppPage(id);
      window.location.hash = "#/pages";
    } catch (e) {
      setError(e.message);
    }
  };
  const skipped = skippedLines(p?.skipped);
  return (
    <main className="page">
      <PageHeader crumbs={[{ label: t("pages.title"), href: "#/pages" }, { label: p?.name ?? "…" }]} title={p?.name ?? t("pages.title")}
        actions={p && (
          <>
            <button className="secondary" onClick={reload}>{t("pages.page.refresh")}</button>
            {p.may_change && canBuild(user) && <a className="button secondary" href={`#/pages/${id}/edit`}>{t("pages.page.edit")}</a>}
            {p.may_change && canBuild(user) && <button className="plain" onClick={remove}>{t("pages.page.delete")}</button>}
          </>
        )} />
      {state.status === "error" && <p className="error">{state.error}</p>}
      {!p && state.status === "loading" && <p className="muted">{t("pages.loading")}</p>}
      {p && (
        <>
          <p className="bh-facts">
            <span className="bh-chip">{t("pages.page.owner", { owner: p.owner })}</span>
            <span className="bh-chip">{t("pages.page.publishedTo", { scope: scopeText(p) })}</span>
            <span className="bh-chip">{expiryText(p)}</span>
          </p>
          {error && <p className="error">{error}</p>}
          {skipped.length > 0 && (
            <div className="warn">
              <p className="small">{t("pages.skipped.title", { count: skipped.length })}</p>
              <ul className="small">{skipped.map((line, i) => <li key={i}>{line}</li>)}</ul>
            </div>
          )}
          <div className="ap-grid" style={{ gridTemplateColumns: `repeat(${p.columns}, minmax(0, 1fr))` }}>
            {p.components.map((c) => {
              const style = { gridColumn: `span ${spanOf(c, p.columns)}` };
              return c.kind === "action" ? <ButtonCard key={c.id} page={id} c={c} style={style} /> : <BoardCard key={c.id} c={c} style={style} />;
            })}
          </div>
          <p className="muted small">{t("pages.page.readAt", { when: timeText(p.read_at) })}</p>
        </>
      )}
    </main>
  );
}

/** One part's form: what it shows, its title and width, its place. */
function PartForm({ c, i, count, columns, parts, types, meta, onChange, onMove, onRemove }) {
  const t = useT();
  const set = (patch) => onChange({ ...c, ...patch });
  const board = parts.boards.find((b) => b.id === Number(c.board));
  const action = parts.actions.find((a) => a.name === c.action);
  const keyFields = (meta?.fields ?? []).filter((f) => f.is_key);
  const fields = (meta?.fields ?? []).filter((f) => !f.ai_generated || f.groupable !== false);
  return (
    <div className="ap-part">
      <div className="inline wide">
        <strong className="small">{t(`pages.kind.${c.kind}`)} · {c.id}</strong>
        <input type="text" aria-label={t("pages.form.title")} placeholder={c.kind === "object" ? t("pages.form.title") : t("pages.form.titleOptional")} maxLength={40} value={c.title} onChange={(e) => set({ title: e.target.value })} />
        <Select label={t("pages.form.width")} value={String(spanOf(c, columns))} onChange={(v) => set({ span: Number(v) })}>
          {Array.from({ length: columns }, (_, n) => <option key={n} value={n + 1}>{t("pages.form.span", { count: n + 1 })}</option>)}
        </Select>
        <button className="plain" disabled={i === 0} onClick={() => onMove(-1)}>{t("pages.form.up")}</button>
        <button className="plain" disabled={i === count - 1} onClick={() => onMove(1)}>{t("pages.form.down")}</button>
        <button className="plain" onClick={onRemove}>{t("pages.form.remove")}</button>
      </div>
      {c.kind === "board" && (
        <div className="inline wide">
          <Select label={t("pages.form.board")} value={String(c.board)} onChange={(v) => set({ board: v ? Number(v) : "", component: "" })}>
            <option value="">{t("pages.form.pickBoard")}</option>
            {parts.boards.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </Select>
          <Select label={t("pages.form.component")} value={c.component} onChange={(v) => set({ component: v })}>
            <option value="">{t("pages.form.pickComponent")}</option>
            {(board?.components ?? []).map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}
          </Select>
          {!parts.boards.length && <span className="muted small">{t("pages.form.noBoards")}</span>}
        </div>
      )}
      {c.kind === "object" && (
        <>
          <div className="inline wide">
            <Select label={t("pages.form.type")} value={c.type} onChange={(v) => set({ type: v, view: "", key: {}, filters: [] })}>
              <option value="">{t("pages.form.pickType")}</option>
              {types.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
            </Select>
            <Select label={t("pages.form.view")} value={c.view} onChange={(v) => set({ view: v })}>
              <option value="">{t("pages.form.allRows")}</option>
              {(meta?.views ?? []).map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
            </Select>
            <fieldset className="ways inline">
              <label><input type="radio" checked={c.by === "key"} onChange={() => set({ by: "key" })} /> {t("pages.form.byKey")}</label>
              <label><input type="radio" checked={c.by !== "key"} onChange={() => set({ by: "filter" })} /> {t("pages.form.byFilter")}</label>
            </fieldset>
          </div>
          {c.by === "key" && (
            <div className="inline wide">
              {keyFields.map((f) => (
                <label key={f.key} className="field"><span className="caption">{f.name}</span>
                  <input type="text" aria-label={f.name} value={c.key[f.key] ?? ""} onChange={(e) => set({ key: { ...c.key, [f.key]: e.target.value } })} />
                </label>
              ))}
            </div>
          )}
          {c.by !== "key" && (
            <>
              {c.filters.map((f, j) => (
                <div className="inline wide" key={j}>
                  <Select label={t("pages.form.field")} value={f.field} onChange={(v) => set({ filters: c.filters.map((x, k) => (k === j ? { ...x, field: v } : x)) })}>
                    <option value="">{t("pages.form.pickField")}</option>
                    {fields.map((x) => <option key={x.key} value={x.key}>{x.name}</option>)}
                  </Select>
                  <Select label={t("pages.form.op")} value={f.op} onChange={(v) => set({ filters: c.filters.map((x, k) => (k === j ? { ...x, op: v } : x)) })}>
                    {FILTER_OPS.map((op) => <option key={op} value={op}>{t(`objects.op.${op}`)}</option>)}
                  </Select>
                  <input type="text" aria-label={t("pages.form.value")} value={f.value} onChange={(e) => set({ filters: c.filters.map((x, k) => (k === j ? { ...x, value: e.target.value } : x)) })} />
                  <button className="plain" onClick={() => set({ filters: c.filters.filter((_, k) => k !== j) })}>{t("pages.form.remove")}</button>
                </div>
              ))}
              <div className="inline"><button className="secondary" disabled={!c.type || c.filters.length >= 8} onClick={() => set({ filters: [...c.filters, { field: "", op: "eq", value: "" }] })}>{t("pages.form.addFilter")}</button></div>
            </>
          )}
        </>
      )}
      {c.kind === "action" && (
        <>
          <div className="inline wide">
            <Select label={t("pages.form.action")} value={c.action} onChange={(v) => set({ action: v, fixed: {} })}>
              <option value="">{t("pages.form.pickAction")}</option>
              {parts.actions.map((a) => <option key={a.name} value={a.name}>{a.name} · {a.type_name}</option>)}
            </Select>
            {!parts.actions.length && <span className="muted small">{t("pages.form.noActions")}</span>}
          </div>
          {action && <p className="muted small">{action.says}</p>}
          {(action?.inputs ?? []).map((input) => {
            const fixed = input.column in c.fixed;
            return (
              <div className="inline wide" key={input.column}>
                <span className="small ap-input-name">{input.name}</span>
                <label className="small"><input type="checkbox" checked={fixed} onChange={(e) => {
                  const next = { ...c.fixed };
                  if (e.target.checked) next[input.column] = ""; else delete next[input.column];
                  set({ fixed: next });
                }} /> {t("pages.form.fixed")}</label>
                {fixed ? (input.options ? (
                  <Select label={input.name} value={c.fixed[input.column]} onChange={(v) => set({ fixed: { ...c.fixed, [input.column]: v } })}>
                    <option value="">—</option>
                    {input.options.map((o) => <option key={o.value} value={o.value}>{o.label && o.label !== o.value ? `${o.value} ${o.label}` : o.value}</option>)}
                  </Select>
                ) : <input type="text" aria-label={input.name} value={c.fixed[input.column]} onChange={(e) => set({ fixed: { ...c.fixed, [input.column]: e.target.value } })} />)
                  : <span className="muted small">{t("pages.form.asked")}</span>}
              </div>
            );
          })}
        </>
      )}
    </div>
  );
}

export function AppPageEditor({ id }) {
  const t = useT();
  const [saved] = useLoad(() => (id ? getAppPage(id) : Promise.resolve(null)), [id]);
  if (id && saved.status === "error") return <main className="page"><p className="error">{saved.error}</p></main>;
  if (id && !saved.data) return <main className="page"><p className="muted">{t("pages.loading")}</p></main>;
  return <Editor id={id} page={saved.data} />;
}

function Editor({ id, page }) {
  const t = useT();
  const [draft, setDraft] = useState(() => (page ? draftOf(page) : emptyDraft()));
  const [parts] = useLoad(() => getPageParts(), []);
  const [types] = useLoad(() => getTypes(), []);
  const [people] = useLoad(() => getAppPages().then((b) => b.people), []);
  const used = [...new Set(draft.components.filter((c) => c.kind === "object" && c.type).map((c) => c.type))];
  const [metas] = useLoad(() => Promise.all(used.map((x) => getExploreMeta(x))).then((all) => Object.fromEntries(all.map((m) => [m.type.id, m]))), [used.join("|")]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (patch) => setDraft({ ...draft, ...patch });
  const problem = draftProblem(draft);
  const available = parts.data ?? { boards: [], actions: [] };
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const body = id ? await updateAppPage({ ...payloadOf(draft), id, version: page.version }) : await createAppPage(payloadOf(draft));
      window.location.hash = `#/pages/${body.id}`;
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  return (
    <main className="page">
      <PageHeader crumbs={[{ label: t("pages.title"), href: "#/pages" }, ...(id ? [{ label: page.name, href: `#/pages/${id}` }] : []), { label: id ? t("pages.form.edit") : t("pages.form.new") }]}
        title={id ? t("pages.form.edit") : t("pages.form.new")} />
      <div className="stack wide">
        <div className="inline wide">
          <label className="field"><span className="caption">{t("pages.form.name")}</span>
            <input type="text" aria-label={t("pages.form.nameAria")} value={draft.name} maxLength={40} onChange={(e) => set({ name: e.target.value })} />
          </label>
          <label className="field"><span className="caption">{t("pages.form.columns")}</span>
            <Select label={t("pages.form.columns")} value={String(draft.columns)} onChange={(v) => set({ columns: Number(v), components: draft.components.map((c) => ({ ...c, span: Math.min(c.span ?? 1, Number(v)) })) })}>
              {Array.from({ length: MAX_COLUMNS }, (_, n) => <option key={n} value={n + 1}>{n + 1}</option>)}
            </Select>
          </label>
        </div>
        <h2 className="section">{t("pages.form.parts")}</h2>
        <div className="ap-grid ap-layout" style={{ gridTemplateColumns: `repeat(${draft.columns}, minmax(0, 1fr))` }}>
          {draft.components.map((c, i) => (
            <div key={c.id} style={{ gridColumn: `span ${spanOf(c, draft.columns)}` }}>
              <PartForm c={c} i={i} count={draft.components.length} columns={draft.columns} parts={available} types={types.data ?? []} meta={metas.data?.[c.type]}
                onChange={(next) => set({ components: draft.components.map((x, j) => (j === i ? next : x)) })}
                onMove={(step) => set({ components: moved(draft.components, i, step) })}
                onRemove={() => set({ components: draft.components.filter((_, j) => j !== i) })} />
            </div>
          ))}
        </div>
        <div className="inline">
          {KINDS.map((kind) => (
            <button key={kind} className="secondary" disabled={draft.components.length >= MAX_PARTS} onClick={() => set({ components: [...draft.components, newPart(kind, draft.components)] })}>
              <Icon name="plus" size={12} /> {t(`pages.kind.${kind}`)}
            </button>
          ))}
        </div>
        <h2 className="section">{t("pages.form.publish")}</h2>
        <fieldset className="ways">
          {scopeOptions().map(([k, label]) => (
            <label key={k}><input type="radio" name="scope" checked={draft.scope === k} onChange={() => set({ scope: k })} /> {label}</label>
          ))}
        </fieldset>
        {draft.scope === "named" && (
          <fieldset className="keys">
            <legend>{t("pages.form.people")}</legend>
            {(people.data ?? []).map((x) => (
              <label key={x.id}>
                <input type="checkbox" checked={draft.visible_to.includes(x.id)} onChange={(e) => set({ visible_to: e.target.checked ? [...draft.visible_to, x.id] : draft.visible_to.filter((v) => v !== x.id) })} /> {x.name}
              </label>
            ))}
          </fieldset>
        )}
        <label className="field"><span className="caption">{t("pages.form.expires")}</span>
          <input type="date" aria-label={t("pages.form.expiresAria")} value={draft.expires_at} onChange={(e) => set({ expires_at: e.target.value })} />
        </label>
        <div className="inline">
          <button className="primary" disabled={busy || Boolean(problem)} onClick={save}>{id ? t("pages.form.save") : t("pages.form.create")}</button>
          {problem && <span className="muted small">{problem}</span>}
        </div>
        {error && <p className="error" role="alert">{error}</p>}
      </div>
    </main>
  );
}
