// The Model page (ModelPage.jsx, GET /api/workspace/model): what the service says about its model, as the page shows it. Only the fields the page knows are
// carried; the service sends no key, and nothing else in the body reaches the view.
import { formatDateTime, formatNumber, t } from "./i18n/index.js";

const DASH = "—";
const AGENTS = ["table_modeller", "document_modeller", "question_writer", "variant_matcher", "field_describer", "org_mapper", "type_suggester", "row_judge", "condition_parser", "pipeline_planner", "pipeline_explainer", "rule_drafter", "case_drafter", "board_drafter", "memory_writer"];
const LIMITS = [["token_hourly", "limit.tokenHourly"], ["person_hourly", "limit.personHourly"], ["guest_hourly", "limit.guestHourly"], ["demo_daily", "limit.demoDaily"],
  ["calls_per_question", "limit.callsPerQuestion"], ["steps_per_question", "limit.stepsPerQuestion"], ["outside_tool_calls_per_question", "limit.toolCalls"], ["calls_per_pipeline_run", "limit.callsPerRun"]];

/** An estimate at the operator's own prices, four decimals; a dash when the call has none (no prices given, or the provider sent no counts). */
export const costText = (cost) => (typeof cost === "number" ? formatNumber(cost, { minimumFractionDigits: 4, maximumFractionDigits: 4 }) : DASH);
const when = (iso) => (iso ? formatDateTime(iso) : DASH);
const outcomeText = (outcome) => (outcome ? t(`model.outcome.${["ok", "request", "not_json"].includes(outcome) ? outcome : "other"}`) : DASH);
const agentName = (agent, fallback) => (AGENTS.includes(agent) ? t(`model.agent.${agent}`) : fallback || agent);
const yesNo = (v) => t(v ? "model.yes" : "model.no");

/** The body of a choice: the place and the model's name, or null for the default. Nothing else goes out. */
export const choiceBody = (place, model) => ({ place, model: model || null });

const placeOptions = (body, s) => (body?.models ?? []).length > 1
  ? [{ value: "", label: t("model.choose.default", { model: s.model || DASH }) }, ...body.models.filter((m) => !m.default).map((m) => ({ value: m.name, label: m.group ? `${m.name} (${m.group})` : m.name }))] : [];

/** What the page draws: {configured, facts: [[label, text]], lastText, places, limits, recent, totals}. */
export function modelView(body) {
  const s = body?.service ?? {};
  const last = s.last_call;
  const lastText = last ? `${outcomeText(last.outcome)}${last.http_status ? ` (HTTP ${last.http_status})` : ""} · ${when(last.at)}` : DASH;
  return {
    configured: !!s.configured,
    facts: [
      [t("model.fact.configured"), yesNo(!!s.configured)],
      [t("model.fact.model"), s.model || DASH],
      [t("model.fact.provider"), s.provider || DASH],
      [t("model.fact.images"), s.configured ? yesNo(!!s.reads_images) : DASH],
      [t("model.fact.prices"), s.configured ? yesNo(!!s.prices_set) : DASH],
      [t("model.fact.lastCall"), lastText],
      [t("model.fact.lastOk"), when(s.last_ok?.at)],
    ],
    lastText,
    models: (body?.models ?? []).map((m) => ({ name: m.name, group: m.group || DASH, tagsText: m.tags?.length ? m.tags.join(", ") : DASH, isDefault: !!m.default })),
    places: (body?.places ?? []).map((p) => ({ agent: p.agent, name: agentName(p.agent, p.label), model: p.model || DASH, selected: p.choice || "", options: placeOptions(body, s), calls: p.calls ?? 0, lastText: p.last_at ? `${outcomeText(p.last_outcome)} · ${when(p.last_at)}` : DASH })),
    limits: LIMITS.filter(([k]) => body?.limits && k in body.limits).map(([k, label]) => ({ key: k, label: t(`model.${label}`), value: formatNumber(body.limits[k]) })),
    recent: (body?.recent ?? []).map((c) => ({ key: `${c.at}|${c.agent}|${c.ms}`, when: when(c.at), name: agentName(c.agent, c.label), promptVersion: c.prompt_version || DASH, model: c.model || DASH, ms: formatNumber(c.ms ?? 0),
      outcomeText: outcomeText(c.outcome), ok: c.outcome === "ok", tokens: c.tokens_in == null && c.tokens_out == null ? DASH : `${formatNumber(c.tokens_in ?? 0)} / ${formatNumber(c.tokens_out ?? 0)}`, costText: costText(c.cost) })),
    totals: { calls: formatNumber(body?.totals?.calls ?? 0), failed: formatNumber(body?.totals?.failed ?? 0), cost: costText(body?.totals?.cost), costed: body?.totals?.costed ?? 0 },
  };
}
