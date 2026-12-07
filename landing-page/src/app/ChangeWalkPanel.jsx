import React, { useState } from "react";
import { fileToBase64, getChangeWalk, previewChangeWalk } from "./api.js";
import { useAuth } from "./Auth.jsx";
import { canBuild } from "./authModel.js";
import { confirmerLines, conflictLines, referrerLines, walkClauses, walkCounts, walkHead } from "./changeWalkModel.js";
import { DOC_ACCEPT } from "./documentModel.js";
import { useT } from "./i18n/index.js";
import { useLoad } from "./useLoad.js";
import { StatusChip } from "./ui/StatusChip.jsx";

/** A document's change walk (change_walk.py): its latest change (GET), or a file tried as its next version (POST, worked out on a copy: nothing written).
 * The counts at the top are the service's own; below, each changed clause with the items citing it. */
export function ChangeWalkPanel({ doc }) {
  const t = useT();
  const mayBuild = canBuild(useAuth().user);
  const [state] = useLoad(() => getChangeWalk(doc.id), [doc.id, doc.version]);
  const [preview, setPreview] = useState(null);
  const walk = preview ?? state.data;
  return (
    <>
      {mayBuild && <TryVersion doc={doc} onWalk={setPreview} />}
      {preview && <p><button type="button" className="plain" onClick={() => setPreview(null)}>{t("documents.walk.latest")}</button></p>}
      {!preview && state.status === "error" && <p className="error">{state.error}</p>}
      {!walk && state.status === "loading" && <p className="muted">{t("documents.walk.loading")}</p>}
      {walk && <Walk walk={walk} />}
    </>
  );
}

/** A file to try as the document's next version. */
function TryVersion({ doc, onWalk }) {
  const t = useT();
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const go = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onWalk(await previewChangeWalk(doc.name, await fileToBase64(file), Boolean(doc.builders_only)));
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  };
  return (
    <form className="ri-try" onSubmit={go}>
      <label className="field"><span className="caption">{t("documents.walk.try")}</span><input type="file" accept={DOC_ACCEPT} onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
      <button className="secondary" disabled={!file || busy}>{busy ? t("documents.walk.trying") : t("documents.walk.trySend")}</button>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  );
}

function ItemLine({ item }) {
  const t = useT();
  return (
    <li data-item={item.id}>
      <strong>{item.clause}</strong> <span className={item.changed ? "warn" : "muted"}>{item.labelWord}</span>
      {item.changeWord && <span className="muted small"> · {item.changeWord}</span>}
      {item.alsoAt && <span className="muted small"> · {item.alsoAt}</span>} <StatusChip state={item.state} />
      {item.confirmers.length > 0 && <span className="muted small block">{t("documents.walk.confirmersOf", { names: item.confirmers.join(t("ask.sep")) })}</span>}
      {item.siblings.length > 0 && <ul className="ri-checks small">{item.siblings.map((s) => <li key={s.key}>{s.text}</li>)}</ul>}
    </li>
  );
}

function ClauseLine({ c }) {
  const t = useT();
  return (
    <li className="ri-item" data-kind={c.kind}>
      <div className="ri-head"><strong>{c.from ?? "—"}{c.to !== c.from ? ` → ${c.to ?? "—"}` : ""}</strong> <span className="chip chip-orange"><span className="chip-dot" aria-hidden="true" />{c.kindWord}</span> <span className="muted small">{c.where}</span></div>
      {c.alsoAt && <p className="muted small">{c.alsoAt}</p>}
      <div className="ri-diff small">
        {c.oldText && <p><span className="caption">{t("documents.walk.was")}</span> {c.oldText}</p>}
        {c.newText && <p><span className="caption">{t("documents.walk.now")}</span> {c.newText}</p>}
      </div>
      {c.items.length ? <ul className="ri-walk-items">{c.items.map((i) => <ItemLine key={i.id} item={i} />)}</ul> : <p className="muted small">{t("documents.walk.noItems")}</p>}
    </li>
  );
}

function Walk({ walk }) {
  const t = useT();
  const head = walkHead(walk);
  const view = walkClauses(walk);
  const referrers = referrerLines(walk);
  const conflicts = conflictLines(walk);
  const confirmers = confirmerLines(walk);
  return (
    <section className="ri-walk">
      <p><strong>{head.versions}</strong>{head.preview && <span className="ok small"> · {head.preview}</span>}</p>
      {head.unanchored && <p className="warn small">{head.unanchored}</p>}
      {walk.from && <ul className="ri-counts">{walkCounts(walk).map((c) => <li key={c.key} data-count={c.key} data-n={c.n} className={c.n ? "" : "muted"}>{c.text}</li>)}</ul>}
      {view.clauses.length > 0 && <><h3 className="section">{t("documents.walk.clauses")}</h3><ol className="ri-list">{view.clauses.map((c) => <ClauseLine key={c.key} c={c} />)}</ol></>}
      {view.other.length > 0 && <><h3 className="section">{t("documents.walk.other")}</h3><ol className="ri-list">{view.other.map((c) => <ClauseLine key={c.key} c={c} />)}</ol></>}
      {referrers.length > 0 && <><h3 className="section">{t("documents.walk.referrers")}</h3><ul className="ri-walk-items">{referrers.map((r) => <li key={r.id}>{r.text} <StatusChip state={r.state} /></li>)}</ul></>}
      {conflicts.added.length > 0 && <><h3 className="section">{t("documents.walk.conflicts.added")}</h3><ul className="ri-walk-items">{conflicts.added.map((c) => <li key={c.key}>{c.text}</li>)}</ul></>}
      {conflicts.removed.length > 0 && <><h3 className="section">{t("documents.walk.conflicts.removed")}</h3><ul className="ri-walk-items">{conflicts.removed.map((c) => <li key={c.key}>{c.text}</li>)}</ul></>}
      {confirmers.length > 0 && <><h3 className="section">{t("documents.walk.confirmers")}</h3><ul className="ri-walk-items">{confirmers.map((p) => <li key={p.person}><strong>{p.person}</strong> <span className="muted small">{p.text}</span></li>)}</ul></>}
      {view.unplaced.length > 0 && <><h3 className="section">{t("documents.walk.unplaced")}</h3><ul className="ri-walk-items">{view.unplaced.map((i) => <ItemLine key={i.id} item={i} />)}</ul></>}
      {view.rest.length > 0 && <><h3 className="section">{t("documents.walk.rest")}</h3><ul className="ri-walk-items">{view.rest.map((i) => <ItemLine key={i.id} item={i} />)}</ul></>}
    </section>
  );
}
