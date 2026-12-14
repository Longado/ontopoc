import React, { useEffect, useId, useRef, useState } from "react";
import { ChartResult, Standing } from "./ChartView.jsx";
import { CheckForm, CheckMark } from "./CheckedNumber.jsx";
import { cardNumber, summaryText } from "./checkedModel.js";
import { createBoard, deleteBoard, draftBoard, getBoard, getBoardData, getBoardSources, getBoards } from "./api.js";
import { sourceRows } from "./boardChatModel.js";
import { useAuth } from "./Auth.jsx";
import { canBuild } from "./authModel.js";
import { applyPayload, controlsOf, draftNotes, expiryText, headlineStands, paramValues, refreshText, scopeLabel, scopeText, shareLink, unavailableText } from "./boardModel.js";
import { useT } from "./i18n/index.js";
import { Answer, Basis } from "./QaPage.jsx";
import { queryRecord } from "./qaModel.js";
import { timeText } from "./format.js";
import { scheduleThisHref } from "./scheduleModel.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { Icon } from "./ui/Icon.jsx";
import { PageHeader } from "./ui/PageHeader.jsx";
import "./boards-home.css";
import { EmptyState } from "./ui/EmptyState.jsx";
import { EditOrBlocked } from "./WhoCanEdit.jsx";

/** The view a result was worked out on, by name, when its caliber names one. */
const viewOf = (result) => result.standing?.lines?.find((l) => l.kind === "view")?.name ?? "";

/** "Show basis": the full evidence (the caliber, one line for each definition) kept behind a button, quiet until asked for. */
function BasisToggle({ children }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="bh-basis">
      <button type="button" className="bh-basis-btn" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        <Icon name={open ? "chevron-down" : "chevron-right"} size={12} />{open ? t("boards.card.hideBasis") : t("boards.card.showBasis")}
      </button>
      <div id={id} className="bh-basis-body" hidden={!open}>{children}</div>
    </div>
  );
}

/** One short line under a number or chart: "107 rows · Valid orders view", plus the confirmed (or not) chip. */
function CardMeta({ result }) {
  const t = useT();
  const view = viewOf(result);
  const confirmed = result.standing.confirmed;
  const count = typeof result.rows === "number" ? result.rows : typeof result.total === "number" ? result.total : null;   // a rows card carries the rows themselves in result.rows
  return (
    <div className="bh-meta">
      <span className="bh-meta-line">{[count === null ? "" : t("boards.card.rows", { count }), view && t("boards.card.viewName", { name: view })].filter(Boolean).join(" · ")}</span>
      <span className={`bh-chip ${confirmed ? "bh-chip-ok" : "bh-chip-grey"}`}>{confirmed ? <Icon name="check" size={11} /> : null}{confirmed ? t("boards.card.confirmed") : t("boards.card.notConfirmed")}</span>
    </div>
  );
}

/** The board's note on who can open a shared link: an info button; hover, focus or a tap shows the full sentence. */
function SignInNote({ note }) {
  const [open, setOpen] = useState(false);
  return (
    <button type="button" className={`bh-info${open ? " open" : ""}`} aria-label={note} onClick={() => setOpen(!open)} onBlur={() => setOpen(false)}>
      <Icon name="info" size={14} /><span className="bh-info-text">{note}</span>
    </button>
  );
}

function BasisLines({ result }) {
  const t = useT();
  // only the definition lines: the reason a result is grey is shown on the card itself, above the disclosure
  return result.standing.lines.length ? (
    <div className="standing">
      <ul className="caliber">{result.standing.lines.map((l) => <li key={l.id} className={l.confirmed ? "" : "grey"}>{l.line}</li>)}</ul>
    </div>
  ) : (
    <div className="standing">
      <p className="muted small">{t("boards.card.caliber")}{result.query.filters.length ? t("boards.card.extra", { count: result.query.filters.length }) : ""}</p>
    </div>
  );
}

/** The components of a board as cards: title (small, muted), the number or chart (grey with the reason when what it stands on is not confirmed), one short line, and the caliber behind "Show basis".
 *  A number the team checked carries its mark; `check` ({board, onDone}) lets a builder mark a number as checked, on a board read with no filter and the default parameters. */
export function BoardCards({ data, check }) {
  return <div className="board-grid">{data.components.map((c) => <BoardCard key={c.id} c={c} check={check} />)}</div>;
}

/** One card of a board (also a board card or an object view on a low-code page): `style` places it on a grid of the caller's. */
export function BoardCard({ c, check, style }) {
  const t = useT();
  return (
        <section className={`board-card kind-${c.chart?.kind}`} style={style}>
          <h2 className="item-title">{c.title}</h2>
          {c.status === "waiting" ? (
            <>
              <p className="muted">{unavailableText(c)}</p>
              {c.last ? (
                <div className="last-confirmed">
                  <p className="muted small">{t("boards.card.lastConfirmed", { when: timeText(c.last.at) })}</p>
                  <ChartResult result={c.last.result} withStanding={false} bare />
                  <CardMeta result={c.last.result} />
                  {c.last.result.standing.lines.length > 0 && <BasisToggle><Standing standing={c.last.result.standing} /></BasisToggle>}
                </div>
              ) : <p className="muted small">{t("boards.card.noneConfirmed")}</p>}
            </>
          ) : c.status !== "ok" ? <p className="muted">{unavailableText(c)}</p> : c.chart?.kind === "query" ? (
            <>
              <Answer record={queryRecord(c.result)} />
              <Basis record={queryRecord({ ...c.result, query_text: c.result.text })} />
            </>
          ) : (
            <>
              <ChartResult result={c.result} withStanding={false} bare />
              <CardMeta result={c.result} />
              {!c.result.standing.confirmed && <Standing standing={{ ...c.result.standing, lines: [] }} />}
              <BasisToggle><BasisLines result={c.result} /></BasisToggle>
            </>
          )}
          {c.check && <CheckMark check={c.check} reasonShown={c.status === "ok" && c.chart?.kind !== "query" && !c.result.standing.confirmed} />}
          {check && cardNumber(c) != null && <CheckForm number={cardNumber(c)} target={{ board: check.board, component: c.id }} again={Boolean(c.check)} onDone={check.onDone} />}
        </section>
  );
}

function BarPicks({ bar, picked, setPicked }) {
  const t = useT();
  if (!bar.length) return null;
  return (
    <div className="inline wide board-bar" role="group" aria-label={t("boards.bar.aria")}>
      {bar.map((f) => (
        <label key={f.field} className="field">
          <span className="caption">{f.label}</span>
          {f.options ? (
            <Select label={f.label} value={picked[f.field] ?? ""} onChange={(v) => setPicked({ ...picked, [f.field]: v })}>
              <option value="">{t("boards.bar.all")}</option>
              {f.options.map((o) => <option key={o.value} value={o.value}>{o.label ? `${o.value} ${o.label}` : o.value}</option>)}
            </Select>
          ) : <input type="text" aria-label={f.label} value={picked[f.field] ?? ""} onChange={(e) => setPicked({ ...picked, [f.field]: e.target.value })} />}
        </label>
      ))}
    </div>
  );
}

/** The board's parameters: typed once at the top, sent to every query card when the reader presses Enter or leaves the box; empty is the default. */
function ParamInputs({ params, typed, setTyped }) {
  const t = useT();
  const [draft, setDraft] = useState(typed);
  if (!params?.length) return null;
  const apply = () => setTyped(paramValues(params, draft));
  return (
    <form className="inline wide board-bar" role="group" aria-label={t("boards.params.aria")} onSubmit={(e) => { e.preventDefault(); apply(); }}>
      {params.map((p) => (
        <label key={p.name} className="field">
          <span className="caption">{p.label}</span>
          <input type="text" aria-label={p.label} placeholder={p.default} value={draft[p.name] ?? ""} onChange={(e) => setDraft({ ...draft, [p.name]: e.target.value })} onBlur={apply} />
        </label>
      ))}
      <button className="secondary" type="submit">{t("boards.params.apply")}</button>
    </form>
  );
}

export function BoardPage({ route }) {
  const t = useT();
  const { id } = route;
  const { user } = useAuth();
  const [picked, setPicked] = useState({});
  const [typed, setTyped] = useState({});
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");
  const [board] = useLoad(() => getBoard(id), [id]);
  const [sources] = useLoad(() => getBoardSources(id), [id]);
  const [data, reload] = useLoad(() => getBoardData(id, picked, typed), [id, JSON.stringify(picked), JSON.stringify(typed)]);
  const last = useRef();
  if (data.data) last.current = { id, data: data.data };
  const controls = controlsOf(data.data, last.current, id);   // the filter bar stays while a pick loads or fails, so the pick can be changed back
  const seconds = board.data?.refresh_seconds ?? 0;
  useEffect(() => {
    if (!seconds) return undefined;
    const timer = setInterval(reload, seconds * 1000);   // the same request again: the figures stay on screen until the new ones arrive
    return () => clearInterval(timer);
  }, [seconds]);
  useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  const b = board.data;
  const remove = async () => {
    if (!window.confirm(t("boards.page.confirmDelete", { name: b.name }))) return;
    try {
      await deleteBoard(id);
      window.location.hash = "#/boards";
    } catch (e) {
      setError(e.message);
    }
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(shareLink(window.location.origin, id));
      setCopied(true);
      setError("");
    } catch {
      setCopied(false);
      setError(t("boards.page.copyFailed"));
    }
  };
  return (
    <main className="page">
      <PageHeader crumbs={[{ label: t("boards.title"), href: "#/boards" }, { label: b?.name ?? "…" }]} title={b?.name ?? t("boards.title")}
        actions={b && (
          <>
            <button className="secondary" onClick={copy}>{copied ? t("boards.page.copied") : t("boards.page.copy")}</button>
            <button className="secondary" onClick={reload}>{t("boards.page.refresh")}</button>
            {b.may_change && canBuild(user) && <a className="button secondary" href={`#/boards/${id}/edit`}>{t("boards.page.edit")}</a>}
            {!b.may_change && b.edit_blocked && <EditOrBlocked blocked={b.edit_blocked} />}
            {b.may_change && canBuild(user) && <button className="plain" onClick={remove}>{t("boards.page.delete")}</button>}
          </>
        )} />
      {board.status === "error" && <p className="error">{board.error}</p>}
      {b && (
        <>
          <p className="bh-facts">
            <span className="bh-chip">{t("boards.page.owner", { owner: b.owner })}</span>
            <span className="bh-chip">{t("boards.page.publishedTo", { scope: scopeText(b) })}</span>
            <span className="bh-chip">{expiryText(b)}</span>
            <span className="bh-chip">{refreshText(b.refresh_seconds)}</span>
            {b.sign_in_note && <SignInNote note={b.sign_in_note} />}
          </p>
          {error && <p className="error">{error}</p>}
        </>
      )}
      {board.status !== "error" && data.status === "error" && <p className="error" role="alert">{data.error}</p>}
      {controls && (
        <>
          {data.data && <p className={headlineStands(data.data.headline) ? "grey-banner" : "muted small"}>{data.data.headline.text}</p>}
          {data.data && summaryText(data.data.headline.checked) && <p className="ck-summary">{summaryText(data.data.headline.checked)}</p>}
          <BarPicks bar={controls.bar} picked={picked} setPicked={setPicked} />
          <ParamInputs params={controls.params} typed={typed} setTyped={setTyped} />
          {data.data && <BoardCards data={data.data} check={canBuild(user) && !Object.keys(paramValues(controls.params, typed)).length && !Object.values(picked).some((v) => String(v).trim()) ? { board: id, onDone: reload } : null} />}
          {data.data && <p className="muted small">{t("boards.page.readAt", { when: timeText(data.data.read_at) })}</p>}
        </>
      )}
      {!data.data && data.status === "loading" && <p className="muted">{t("boards.loading")}</p>}
      <BoardSources rows={sourceRows(sources.data)} />
    </main>
  );
}

/** What each tile reads: its query and the types and properties under it, as the person who may edit the board reads them. A reader is given none. */
function BoardSources({ rows }) {
  const t = useT();
  if (!rows.length) return null;
  return (
    <section className="stack wide board-sources">
      <h2 className="section">{t("boards.sources.title")}</h2>
      <ul>
        {rows.map((r) => (
          <li key={r.key}>
            <h3 className="item-title">{r.title}</h3>
            <p className="muted small">{t("boards.sources.reads", { types: r.types, properties: r.properties })}</p>
            <pre className="query-text">{r.query}</pre>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** "Describe a board": one sentence, a draft the model writes and code checks, shown as a preview with what was kept grey and what was dropped. Apply is the
 *  ordinary save of a private board; until then nothing is kept. */
function DescribeBoard() {
  const t = useT();
  const [sentence, setSentence] = useState("");
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const notes = draftNotes(draft);
  const ask = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    setDraft(null);
    try {
      setDraft(await draftBoard(sentence));
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  };
  const apply = async () => {
    setBusy(true);
    setError("");
    try {
      const saved = await createBoard(applyPayload(draft));
      window.location.hash = `#/boards/${saved.id}`;
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  };
  return (
    <section className="stack wide board-draft">
      <h2 className="section">{t("boards.draft.title")}</h2>
      <p className="muted small">{t("boards.draft.note")}</p>
      <form className="inline wide" onSubmit={ask}>
        <input type="text" aria-label={t("boards.draft.aria")} placeholder={t("boards.draft.placeholder")} value={sentence} maxLength={300} onChange={(e) => setSentence(e.target.value)} />
        <button className="secondary" type="submit" disabled={busy || !sentence.trim()}>{busy && !draft ? t("boards.draft.busy") : t("boards.draft.go")}</button>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      {draft && (
        <>
          {draft.refused && <p className="warn">{t("boards.draft.refused", { reason: draft.refused })}</p>}
          {draft.title && <h3 className="item-title">{t("boards.draft.heading", { title: draft.title })}</h3>}
          <p className="muted small">{t("boards.draft.byAi", { model: draft.model ?? "?", calls: draft.calls, max: draft.max_calls })}</p>
          {notes.grey.length > 0 && (
            <div className="grey-banner">
              <p className="small">{t("boards.draft.grey")}</p>
              <ul>{notes.grey.map((g) => <li key={g.id}><strong>{g.title}</strong> · {g.waiting}</li>)}</ul>
            </div>
          )}
          {notes.dropped.length > 0 && (
            <div className="board-draft-dropped">
              <p className="small">{t("boards.draft.dropped")}</p>
              <ul>{notes.dropped.map((d) => <li key={d.key}><strong>{d.title}</strong>: {d.reason}{d.said && <pre className="muted small">{d.said}</pre>}</li>)}</ul>
            </div>
          )}
          {!notes.applicable && !draft.refused && <p className="muted">{t("boards.draft.empty")}</p>}
          {draft.preview && <BoardCards data={draft.preview} />}
          <div className="inline">
            {notes.applicable && <button className="primary" disabled={busy} onClick={apply}>{busy ? t("boards.draft.applying") : t("boards.draft.apply")}</button>}
            <button className="plain" disabled={busy} onClick={() => setDraft(null)}>{t("boards.draft.discard")}</button>
          </div>
        </>
      )}
    </section>
  );
}

export function BoardsPage() {
  const t = useT();
  const { user } = useAuth();
  const [state, reload] = useLoad(() => getBoards(), []);
  const boards = state.data?.dashboards ?? [];
  return (
    <main className="page">
      <PageHeader crumbs={[{ label: t("boards.title") }]} title={t("boards.title")} sub={t("boards.sub")}
        actions={canBuild(user) && <a className="button primary" href="#/boards/new">{t("boards.new")}</a>} />
      {state.status === "error" && <p className="error">{state.error} <button className="plain" onClick={reload}>{t("common.retry")}</button></p>}
      {canBuild(user) && <DescribeBoard />}
      {state.data && boards.length === 0 && (canBuild(user)
        ? <EmptyState icon="board" title={t("boards.empty.title")} text={t("boards.empty.builder")} action={{ label: t("boards.new"), href: "#/boards/new" }} />
        : <EmptyState icon="board" title={t("boards.empty.title")} text={t("boards.empty.viewer")} action={{ label: t("boards.empty.ask"), href: "#/qa" }} />)}
      {boards.length > 0 && (
        <ul className="bh-list">
          {boards.map((b) => (
            <li key={b.id}>
              <a className="bh-board" href={`#/boards/${b.id}`}>
                <span className="bh-board-top"><span className="bh-board-name">{b.name}</span><Icon name="chevron-right" size={14} /></span>
                <span className="bh-board-sub">{t("boards.list.components", { count: b.components })} · {t("boards.list.updated", { when: timeText(b.updated_at) })}</span>
                <span className="bh-facts">
                  <span className="bh-chip">{b.owner}{b.mine ? ` · ${t("boards.col.me")}` : ""}</span>
                  <span className="bh-chip">{scopeLabel(b.scope)}</span>
                  <span className="bh-chip">{expiryText(b)}</span>
                </span>
              </a>
              {b.may_change && <a className="small" href={scheduleThisHref("board", b.id)}>{t("asksched.scheduleThis")}</a>}
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
