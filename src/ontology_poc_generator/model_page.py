"""The Model page (GET /api/workspace/model, an admin's): which model each place of the product calls, whether the service has one and how its last call
went, the limits on calls, and the recent calls with their cost. It reads the gateway's call log (agent_harness.LoggedGateway) and the limits' own
constants, and writes nothing.

What it never holds: a key or any part of one (the answer says only whether a model is configured), an environment variable's value, an endpoint
address, a prompt, a reply, or a person's text. A recent call is metadata only: when, which agent, prompt version, model, time, outcome, tokens and
the cost estimate. The estimate is made at the operator's prices (EIP_MODEL_PRICE_IN, EIP_MODEL_PRICE_OUT); without them it is null."""
from __future__ import annotations

import re

from ontology_poc_generator import ask_budget, ask_steps, outside_mcp, pipeline_llm
from ontology_poc_generator.agent_harness import AGENTS, MODEL_NAME_MAX, tokens_of
from ontology_poc_generator.ontopoc_query import MAX_STEPS

RECENT = 50   # calls listed
HTTP = re.compile(r'HTTP Error (\d{3})')
CALL_FIELDS = ('at', 'agent', 'label', 'prompt_version', 'model', 'ms', 'outcome', 'tokens_in', 'tokens_out', 'cost')


def _name(model):
    """A model name as the provider sent it, cut: a line from before the cut may hold a longer one."""
    return model[:MODEL_NAME_MAX] if isinstance(model, str) else model


def _call(record: dict) -> dict:
    """One call as the page shows it: the metadata fields only, whatever else the line holds."""
    tokens_in, tokens_out = record.get('tokens_in'), record.get('tokens_out')
    if tokens_in is None and tokens_out is None:
        tokens_in, tokens_out = tokens_of(record.get('usage'))
    shown = {**record, 'tokens_in': tokens_in, 'tokens_out': tokens_out}
    return {**{k: shown.get(k) for k in CALL_FIELDS}, 'model': _name(shown.get('model'))}


def _last(record: dict | None) -> dict | None:
    if record is None:
        return None
    found = HTTP.search(str(record.get('error') or ''))
    return {'at': record.get('at'), 'agent': record.get('agent'), 'outcome': record.get('outcome'), 'http_status': int(found.group(1)) if found and record.get('outcome') == 'request' else None}


def limits() -> dict:
    return {'token_hourly': ask_budget.TOKEN_LIMIT, 'person_hourly': ask_budget.PERSON_LIMIT, 'guest_hourly': ask_budget.GUEST_LIMIT,
            'demo_daily': ask_budget.demo_daily_asks(), 'window_seconds': ask_budget.WINDOW,
            'calls_per_question': ask_steps.MAX_CALLS, 'steps_per_question': MAX_STEPS, 'outside_tool_calls_per_question': outside_mcp.CALLS_PER_QUESTION,
            'calls_per_pipeline_run': pipeline_llm.MAX_RUN_CALLS}


def snapshot(gateway) -> dict:
    """The page's body. `gateway` is the service's LoggedGateway, or None when it runs with no model."""
    records = gateway.records() if gateway is not None else []
    calls = [_call(r) for r in records]
    model = getattr(gateway, 'model', None)
    places = []
    for agent, label in AGENTS.items():
        mine = [r for r in records if r.get('agent') == agent]
        last = mine[-1] if mine else None
        chosen = gateway.chosen(agent) if gateway is not None else None
        places.append({'agent': agent, 'label': label, 'model': chosen or model, 'choice': chosen, 'last_model': _name(last.get('model')) if last else None, 'calls': len(mine),
                       'last_at': last.get('at') if last else None, 'last_outcome': last.get('outcome') if last else None})
    ok = next((r for r in reversed(records) if r.get('outcome') == 'ok'), None)
    costs = [c['cost'] for c in calls if c['cost'] is not None]
    service = {'configured': gateway is not None, 'model': model, 'provider': getattr(gateway, 'provider', None), 'reads_images': bool(getattr(gateway, 'reads_images', False)),
               'prices_set': gateway is not None and gateway.price_in is not None and gateway.price_out is not None,
               'last_call': _last(records[-1] if records else None), 'last_ok': {'at': ok.get('at')} if ok else None}
    ledger = getattr(gateway, 'ledger', None)
    return {'service': service, 'models': list(gateway.models) if gateway is not None else [], 'places': places, 'limits': limits(),
            'month': ledger.month() if ledger is not None else None,   # this month's use against the cap and share: the figures a refusal leaves out
            'recent': sorted(calls, key=lambda c: c['at'] or '', reverse=True)[:RECENT],
            'totals': {'calls': len(calls), 'failed': sum(1 for c in calls if c['outcome'] != 'ok'), 'tokens_in': sum(c['tokens_in'] or 0 for c in calls),
                       'tokens_out': sum(c['tokens_out'] or 0 for c in calls), 'cost': round(sum(costs), 6) if costs else None, 'costed': len(costs)}}
