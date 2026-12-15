import React, { useEffect, useState } from "react";
import { createRelation, getRelation, getRelationForm, previewRelation, updateRelation } from "./api.js";
import { typeLabel } from "./format.js";
import { t } from "./i18n/index.js";
import { CARDINALITY_LABEL, linkDefaultOptions, previewPayload, previewText, relationPayload, relationProblem, sentenceParts, sideLines, suggestedColumns } from "./relationModel.js";
import { RelationPage, RelationsPage } from "./RelationsPage.jsx";
import { hrefFor } from "./routeModel.js";
import { Select } from "./Select.jsx";
import { useLoad } from "./useLoad.js";
import { Drawer } from "./ui/Drawer.jsx";

/** What the two columns would connect, read before anything is saved: a line under the two ends ("157/160 rows can connect, 3 have no match"). */
function Preview({ form }) {
  const [state, setState] = useState({ status: "idle" });
  const payload = previewPayload(form);
  const key = payload ? JSON.stringify(payload) : "";
  useEffect(() => {
    if (!key) {
      setState({ status: "idle" });
      return undefined;
    }
    let alive = true;
    setState({ status: "loading" });
    const timer = setTimeout(() => {
      previewRelation(JSON.parse(key)).then((data) => alive && setState({ status: "ready", data }), (e) => alive && setState({ status: "error", error: e.message }));
    }, 250);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [key]);
  if (state.status === "idle") return <p className="preview muted small">{t("relations.form.previewIdle")}</p>;
  if (state.status === "loading") return <p className="preview muted small">{t("relations.form.previewLoading")}</p>;
  if (state.status === "error") return <p className="preview warn small">{state.error}</p>;
  const d = state.data;
  const bad = d.unmatched > 0 || d.empty > 0 || d.matched < d.rows;
  if (d.sides) {   // many to many: one line per side
    return (
      <div className={`preview ${bad ? "preview-warn" : "preview-ok"}`} role="status">
        {sideLines(d).map((line) => <span key={line} className="small">{line}</span>)}
      </div>
    );
  }
  return (
    <div className={`preview ${bad ? "preview-warn" : "preview-ok"}`} role="status">
      <strong>{previewText(d)}</strong>
      <span className="muted small">{t("relations.form.previewNote", { many: d.many_name, one: d.one_name, fan: d.fan_keys > 0 ? t("relations.form.previewFan", { one: d.one_name, count: d.fan_keys }) : "" })}</span>
    </div>
  );
}

/** The sentence the form is building, filled in as the types and the cardinality are picked: "Each Order belongs to one ___". */
function Building({ form, byId }) {
  const blank = t("relations.form.blank");
  const [each, from, mid, to] = sentenceParts({ cardinality: form.cardinality, from_name: byId[form.from]?.name ?? "", to_name: byId[form.to]?.name ?? "" });
  const name = (value) => (value ? <strong>{value}</strong> : <span className="rel-blank">{blank}</span>);
  return <>{each}{name(from)}{mid}{name(to)}</>;
}

/** Making a relation and changing one, in a drawer over the relation's own page: the names, then the two ends side by side (From / To, each a type and its column) with the
 * cardinality between them, and the match preview before anything is saved. */
const asList = (c) => (Array.isArray(c) ? c : [c ?? ""]);
/** A list with one entry changed. */
const put = (list, i, value) => list.map((c, j) => (j === i ? value : c));

export function RelationForm({ id }) {
  const editing = id != null;
  const [saved] = useLoad(() => (editing ? getRelation(id) : Promise.resolve(null)), [id]);
  const [loaded] = useLoad(getRelationForm, []);
  const types = { ...loaded, data: loaded.data?.types };
  const datasets = loaded.data?.datasets ?? [];
  const [form, setForm] = useState(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const ready = saved.status === "ready" && types.status === "ready";

  useEffect(() => {
    if (!ready || form) return;
    const r = saved.data;
    setForm(r
      ? { english: r.id, name: r.name, reverseName: r.reverse_name ?? "", linkDefault: r.link_default ?? "", description: r.description, from: r.from, to: r.to, cardinality: r.cardinality, fromColumn: asList(r.from_column), toColumn: asList(r.to_column),
          link: r.link ? { dataset: r.link.dataset, fromColumn: asList(r.link.from_column), toColumn: asList(r.link.to_column) } : null }
      : { english: "", name: "", reverseName: "", linkDefault: "", description: "", from: "", to: "", cardinality: "many_to_one", fromColumn: [""], toColumn: [""], link: null });
  }, [ready]);

  const byId = Object.fromEntries((types.data ?? []).map((ty) => [ty.id, ty]));
  const pickType = (end, value) => {
    const next = { ...form, [end]: value, [`${end}Column`]: [""] };
    const suggested = suggestedColumns(byId[next.from], byId[next.to], next.cardinality);
    setForm(fitted({ ...next, fromColumn: suggested.fromColumn ? asList(suggested.fromColumn) : next.fromColumn, toColumn: suggested.toColumn ? asList(suggested.toColumn) : next.toColumn }));
  };
  const pickCardinality = (value) => {   // the one side changes with it: start from that side's key again; a link table only goes with many to many
    const suggested = suggestedColumns(byId[form.from], byId[form.to], value);
    setForm(fitted({ ...form, cardinality: value, link: value === "many_to_many" ? form.link : null,
      fromColumn: suggested.fromColumn ? asList(suggested.fromColumn) : form.fromColumn, toColumn: suggested.toColumn ? asList(suggested.toColumn) : form.toColumn }));
  };
  /** The same number of pairs on both sides (and in the link table): a side with fewer gets empty pickers. */
  const fitted = (f) => {
    const n = Math.max(asList(f.fromColumn).length, asList(f.toColumn).length);
    const pad = (c, len) => [...asList(c), ...Array(Math.max(0, len - asList(c).length)).fill("")];
    const link = f.link ? { ...f.link, fromColumn: pad(f.link.fromColumn, asList(f.fromColumn).length), toColumn: pad(f.link.toColumn, asList(f.toColumn).length) } : null;
    return { ...f, fromColumn: pad(f.fromColumn, n), toColumn: pad(f.toColumn, n), link };
  };
  const pairs = form ? asList(form.fromColumn).length : 1;
  const addPair = () => setForm(fitted({ ...form, fromColumn: [...asList(form.fromColumn), ""], toColumn: [...asList(form.toColumn), ""] }));
  const removePair = () => setForm(fitted({ ...form, fromColumn: asList(form.fromColumn).slice(0, -1), toColumn: asList(form.toColumn).slice(0, -1),
    link: form.link ? { ...form.link, fromColumn: asList(form.link.fromColumn).slice(0, -1), toColumn: asList(form.link.toColumn).slice(0, -1) } : null }));
  const pickLink = (dataset) => setForm(fitted({ ...form, link: dataset ? { dataset, fromColumn: [], toColumn: [] } : null }));
  const linkColumns = datasets.find((d) => d.name === form?.link?.dataset)?.columns ?? [];
  const back = editing ? hrefFor({ page: "relation", id }) : hrefFor({ page: "relations" });
  const close = () => { window.location.hash = back; };
  const save = async () => {
    setSending(true);
    setError("");
    try {
      const payload = relationPayload(form);
      const done = editing ? await updateRelation({ ...payload, id, version: saved.data.version }) : await createRelation(payload);
      window.location.hash = hrefFor({ page: "relation", id: done.id });
    } catch (e) {
      setError(e.message);
      setSending(false);
    }
  };
  const columns = (typeId) => byId[typeId]?.columns ?? [];
  const problem = form ? relationProblem(form, editing) : "";
  const end = (which, label, hint) => (
    <div className="end">
      <h3 className="end-title">{label}<span className="muted small"> {hint}</span></h3>
      <div className="field">
        <span className="caption">{t("relations.form.type")}</span>
        <Select label={t("relations.form.typeLabel", { end: label })} value={form[which]} onChange={(v) => pickType(which, v)}>
          <option value="">{t("relations.form.pickType")}</option>
          {(types.data ?? []).map((ty) => <option key={ty.id} value={ty.id}>{t("relations.form.typeOption", { name: ty.name, dataset: ty.dataset })}</option>)}
        </Select>
      </div>
      {asList(form[`${which}Column`]).map((value, i) => (
        <div className="field" key={i}>
          {i === 0 && <span className="caption">{t("relations.form.column")}</span>}
          <Select label={t("relations.form.columnLabel", { end: label })} value={value} disabled={!form[which]} onChange={(v) => setForm({ ...form, [`${which}Column`]: put(asList(form[`${which}Column`]), i, v) })}>
            <option value="">{t("relations.form.pickColumn")}</option>
            {columns(form[which]).map((c) => <option key={c.name} value={c.name}>{t("relations.form.columnOption", { name: c.name, type: typeLabel(c.type), key: byId[form[which]].key.includes(c.name) ? t("relations.form.keyMark") : "" })}</option>)}
          </Select>
        </div>
      ))}
    </div>
  );
  /** The link table of a many-to-many relation: the dataset, and for each side the column (one per pair) that names that side's object. */
  const linkBlock = () => (
    <div className="end">
      <h3 className="end-title">{t("relations.form.link")}<span className="muted small"> {t("relations.form.linkHint")}</span></h3>
      <div className="field">
        <span className="caption">{t("relations.form.linkDataset")}</span>
        <Select label={t("relations.form.link")} value={form.link?.dataset ?? ""} onChange={pickLink}>
          <option value="">{t("relations.form.linkNone")}</option>
          {datasets.map((d) => <option key={d.name} value={d.name}>{d.name}</option>)}
        </Select>
      </div>
      {form.link && ["from", "to"].map((end) => asList(form.link[`${end}Column`]).map((value, i) => (
        <div className="field" key={`${end}-${i}`}>
          <span className="caption">{t("relations.form.linkColumn", { end: byId[form[end]]?.name ?? t(`relations.form.${end}`) })}</span>
          <Select label={t("relations.form.linkColumn", { end: byId[form[end]]?.name ?? t(`relations.form.${end}`) })} value={value}
            onChange={(v) => setForm({ ...form, link: { ...form.link, [`${end}Column`]: put(asList(form.link[`${end}Column`]), i, v) } })}>
            <option value="">{t("relations.form.pickColumn")}</option>
            {linkColumns.map((c) => <option key={c.name} value={c.name}>{t("relations.form.columnOption", { name: c.name, type: typeLabel(c.type), key: "" })}</option>)}
          </Select>
        </div>
      )))}
    </div>
  );
  return (
    <>
      {editing ? <RelationPage route={{ id }} /> : <RelationsPage route={{}} />}
      <Drawer open title={editing ? t("relations.form.edit") : t("relations.form.new")} onClose={close} width={760}
        footer={(
          <>
            {problem && <span className="save-reason" role="status">{problem}</span>}
            <button className="secondary" onClick={close}>{t("common.cancel")}</button>
            <button className="primary" onClick={save} disabled={Boolean(problem) || sending}>{sending ? t("relations.form.saving") : editing ? t("common.save") : t("relations.form.create")}</button>
          </>
        )}>
        {[saved, types].map((s, i) => s.status === "error" && <p key={i} className="error">{s.error}</p>)}
        {!form && !(saved.status === "error" || types.status === "error") && <p className="muted">{t("common.loading")}</p>}
        {form && (
          <div className="rel-form">
            <section className="rel-form-lead" aria-label={t("relations.form.leadAria")}>
              <p className="caption">{t("relations.form.lead")}</p>
              <p className="rel-form-sentence"><Building form={form} byId={byId} /></p>
              <Preview form={form} />
            </section>
            <div className="rel-form-ends">
              {end("from", t("relations.form.from"), t("relations.form.fromHint"))}
              <span className="rel-arrow" aria-hidden="true">→</span>
              {end("to", t("relations.form.to"), t("relations.form.toHint"))}
            </div>
            <p className="rel-form-pairs">
              <button type="button" className="secondary" onClick={addPair} disabled={pairs >= 4}>{t("relations.form.addPair")}</button>
              {pairs > 1 && <button type="button" className="plain" onClick={removePair}>{t("relations.form.removePair")}</button>}
            </p>
            {form.cardinality === "many_to_many" && linkBlock()}
            <div className="field">
              <span className="caption">{t("relations.form.cardinality")}</span>
              <Select label={t("relations.form.cardinalityLabel")} value={form.cardinality} onChange={pickCardinality}>
                {Object.entries(CARDINALITY_LABEL).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
              </Select>
            </div>
            <div className="rel-form-names">
              <label className="field">
                <span className="caption">{t("relations.form.name")}</span>
                <input type="text" value={form.name} maxLength={40} onChange={(e) => setForm({ ...form, name: e.target.value })} />
              </label>
              <label className="field">
                <span className="caption">{t("relations.form.reverseName")}</span>
                <input type="text" value={form.reverseName} maxLength={40} placeholder={t("relations.form.reverseNameHint")} onChange={(e) => setForm({ ...form, reverseName: e.target.value })} />
              </label>
              <label className="field">
                <span className="caption">{t("relations.form.linkDefault")}</span>
                <span className="muted small">{t("relations.form.linkDefaultHelp")}</span>
                <select value={form.linkDefault ?? ""} onChange={(e) => setForm({ ...form, linkDefault: e.target.value })}>
                  {linkDefaultOptions().map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                </select>
              </label>
              <label className="field">
                <span className="caption">{t("relations.form.english", { fixed: editing ? t("relations.form.fixedEdit") : t("relations.form.fixedNew") })}</span>
                <input type="text" value={form.english} disabled={editing} onChange={(e) => setForm({ ...form, english: e.target.value })} />
              </label>
              <label className="field">
                <span className="caption">{t("relations.form.description")}</span>
                <input type="text" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
              </label>
            </div>
            <p className="hint">{t("relations.form.manyToMany")}</p>
            {error && <div className="refusal"><p className="error">{error}</p></div>}
          </div>
        )}
      </Drawer>
    </>
  );
}
