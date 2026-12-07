import React, { useState } from "react";
import { createSource, pullTable, testSource, updateSource } from "./api.js";
import { t, useT } from "./i18n/index.js";
import { hrefFor } from "./routeModel.js";
import { Select } from "./Select.jsx";
import { REST_AUTH, REST_CAP, REST_PAGING, newRestForm, restBody, restProblem, runSummary } from "./sourceModel.js";
import { Drawer } from "./ui/Drawer.jsx";
import { Icon } from "./ui/Icon.jsx";

function Field({ label, hint, children }) {
  return <label className="field"><span className="caption">{label}</span>{children}{hint && <span className="hint tight">{hint}</span>}</label>;
}

/** The settings of a REST source. The token is never filled in: blank keeps the saved one while the address's host and the way it is sent stay the same. */
function RestFields({ f, setF, editing, savedSecret }) {
  const [show, setShow] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const text = (k, label, hint, extra = {}) => <Field label={label} hint={hint}><input type="text" value={f[k]} autoComplete="off" spellCheck={false} onChange={set(k)} {...extra} /></Field>;
  return (
    <>
      {!editing && text("name", t("sources.form.name"), null, { maxLength: 60, placeholder: t("sources.rest.form.namePlaceholder") })}
      {text("url", t("sources.rest.form.url"), t("sources.rest.form.urlHint"), { placeholder: "https://api.example.com/v1/orders" })}
      <div className="field">
        <span className="caption">{t("sources.rest.form.auth")}</span>
        <Select label={t("sources.rest.form.auth")} value={f.auth} onChange={(auth) => setF({ ...f, auth })}>
          {REST_AUTH.map((a) => <option key={a.key} value={a.key}>{a.label}</option>)}
        </Select>
      </div>
      {f.auth === "header" && text("header_name", t("sources.rest.form.headerName"), null, { placeholder: "X-Api-Key" })}
      {f.auth === "query" && text("query_param", t("sources.rest.form.queryParam"), t("sources.rest.form.queryParamHint"), { placeholder: "api_key" })}
      {f.auth !== "none" && (
        <label className="field">
          <span className="caption">{editing && savedSecret ? t("sources.rest.form.secretEdit") : t("sources.rest.form.secret")}</span>
          <span className="secret">
            <input type={show ? "text" : "password"} value={f.secret} autoComplete="new-password" onChange={set("secret")} />
            <button type="button" className="plain" onClick={() => setShow(!show)} aria-pressed={show}>{show ? t("users.hide") : t("users.show")}</button>
          </span>
        </label>
      )}
      {text("records_path", t("sources.rest.form.recordsPath"), t("sources.rest.form.recordsPathHint"), { placeholder: "data.items" })}
      <div className="field">
        <span className="caption">{t("sources.rest.form.paging")}</span>
        <Select label={t("sources.rest.form.paging")} value={f.mode} onChange={(mode) => setF({ ...f, mode })}>
          {REST_PAGING.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
        </Select>
      </div>
      {f.mode === "page" && (
        <div className="field-row">
          {text("page_param", t("sources.rest.form.pageParam"))}
          {text("start", t("sources.rest.form.start"), null, { inputMode: "numeric" })}
          {text("size_param", t("sources.rest.form.sizeParam"))}
          {text("size", t("sources.rest.form.size"), null, { inputMode: "numeric" })}
        </div>
      )}
      {f.mode === "offset" && (
        <div className="field-row">
          {text("offset_param", t("sources.rest.form.offsetParam"))}
          {text("limit_param", t("sources.rest.form.limitParam"))}
          {text("limit", t("sources.rest.form.limit"), null, { inputMode: "numeric" })}
        </div>
      )}
      {f.mode === "next" && text("next_field", t("sources.rest.form.nextField"), t("sources.rest.form.nextFieldHint"), { placeholder: "links.next" })}
      <div className="field-row">
        {text("max_pages", t("sources.rest.form.maxPages"), null, { inputMode: "numeric" })}
        <div className="field grow">
          <span className="caption">{t("sources.rest.form.onCap")}</span>
          <Select label={t("sources.rest.form.onCap")} value={f.on_cap} onChange={(on_cap) => setF({ ...f, on_cap })}>
            {REST_CAP.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
          </Select>
        </div>
      </div>
      <div className="field-row">
        {text("timeout_seconds", t("sources.rest.form.timeout"), null, { inputMode: "numeric" })}
        {text("deadline_seconds", t("sources.rest.form.deadline"), null, { inputMode: "numeric" })}
        {text("max_bytes", t("sources.rest.form.maxBytes"), null, { inputMode: "numeric" })}
        {text("max_total_bytes", t("sources.rest.form.maxTotalBytes"), null, { inputMode: "numeric" })}
      </div>
      <p className="hint">{t("sources.rest.form.allowNote")}</p>
      <p className="hint">{t("sources.rest.form.secretNote")}</p>
    </>
  );
}

/** What the test fetch found on page 1: the columns after flattening, how many records, which fields are lists kept as JSON text. */
export function FirstPage({ result }) {
  useT();
  if (result.status !== "ok") return <p className="error" role="alert">{result.note}</p>;
  const arrays = Object.keys(result.arrays ?? {});
  return (
    <div className="wiz-result ok-card">
      <p className="wiz-result-title"><Icon name="check" /> {t("sources.rest.test.ok", { count: result.records ?? 0 })}</p>
      <p className="caption">{t("sources.rest.test.columns", { count: result.columns?.length ?? 0 })}</p>
      <p>{(result.columns ?? []).map((c) => <span key={c} className="output-chip">{c} </span>)}</p>
      {arrays.length > 0 && <p className="hint">{t("sources.rest.test.arrays", { fields: arrays.join(t("data.listSep")) })}</p>}
    </div>
  );
}

/** Add a REST source (or, with `source`, change its settings), test-fetch its first page, and read it into a dataset. Closing keeps what was already saved. */
export function RestSourceDialog({ source, onClose, onDone }) {
  useT();
  const editing = !!source;
  const [f, setF] = useState(() => newRestForm(source));
  const [saved, setSaved] = useState(source ?? null);   // the settings as last saved, to tell whether a blank token may stand
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [dataset, setDataset] = useState(source?.tables?.[0]?.dataset ?? "");
  const [pulled, setPulled] = useState(null);
  const bound = !!source?.tables?.length;
  const problem = restProblem(f, !!saved, saved);

  const saveAndTest = async () => {
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const body = restBody(f);
      const kept = saved ? await updateSource({ ...body, name: saved.name }) : await createSource(body);
      setSaved(kept);
      setF((x) => ({ ...x, secret: "" }));
      if (!dataset) setDataset(kept.name);
      setResult(await testSource(kept.name));
      onDone();
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  const pull = async () => {
    setBusy(true);
    setError("");
    try {
      const run = await pullTable({ source: saved.name, table: "records", name: dataset.trim(), mode: "overwrite" });
      setPulled(run);
      onDone();
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  const finish = () => { onClose(); window.location.hash = hrefFor({ page: "source", name: saved.name }); };
  const canPull = result?.status === "ok" && !bound && pulled?.status !== "success";

  const footer = (
    <>
      <span className="foot-note">{problem && (f.name || editing) ? problem : ""}</span>
      <button className="plain" onClick={saved && !editing ? finish : onClose}>{saved && !editing ? t("common.close") : t("common.cancel")}</button>
      {canPull
        ? <button className="primary" disabled={busy || !dataset.trim()} onClick={pull}>{busy ? t("sources.wiz.reading") : t("sources.rest.pull")}</button>
        : <button className="primary" disabled={busy || !!problem} onClick={saveAndTest}>{busy ? t("sources.wiz.busy") : t("sources.rest.saveTest")}</button>}
    </>
  );
  return (
    <Drawer open title={editing ? t("sources.rest.editTitle", { name: source.name }) : t("sources.rest.add")} onClose={onClose} width={620} footer={footer}>
      <RestFields f={f} setF={setF} editing={!!saved} savedSecret={saved?.has_secret} />
      {error && <p className="error" role="alert">{error}</p>}
      {result && <FirstPage result={result} />}
      {canPull && (
        <label className="field"><span className="caption">{t("sources.pull.name")}</span><input type="text" value={dataset} maxLength={100} onChange={(e) => setDataset(e.target.value)} /></label>
      )}
      {pulled && (pulled.status === "success"
        ? <p className="ok">{t("sources.rest.pulled", { dataset: pulled.dataset, summary: runSummary(pulled) })}</p>
        : <p className="error" role="alert">{pulled.error || t("sources.pull.failed")}</p>)}
    </Drawer>
  );
}
