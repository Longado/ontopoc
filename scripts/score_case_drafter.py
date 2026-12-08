"""Score the case drafter (agent case_drafter) on the invented dosing-pump fixture: the specification (tests/fixtures/dosing/spec-v1.md), its rule items as a
person wrote them (rule-items-v1.json, confirmed by a second builder; R12.2, which fits no form, stays a question) and the executed records
(executed-records.csv).

Starts the service in this process on a throwaway folder, sets the workspace up, presses "Draft cases with AI" once (the clauses the rule items cite, at most
3 model calls), and reports what OntoPoc's own checks say of the set it drafted:
  required           required checks of the rule items covered by some case, of 66 (case_check's omissions)
  errors, notes      the case check's errors and notes on the drafted cases, by kind
  citation_failures  cited sources that do not exist, or clauses that name terms of the vocabulary but none of their case's (D25, names only)
  citation_notes     cited clauses that name no term of the vocabulary at all: not checkable by name, so notes, never errors (D26)
  defaults           expected values (and times) the check could not trace to a rule or a passed run, and the most frequent of them
  cases, refused     cases kept, and cases refused with their reason (a term outside the vocabulary, a field of the wrong type)
Beside it, `reference`: the same numbers for the independent case sets written for the same version (tests/fixtures/dosing/independent/, v1), run through
the same case check. They were written by a direct AI from the same inputs, so the comparison is drafter-with-checks against the same model without them.

The fixture is invented and small: a score here says how the drafter does on this one fixture, nothing about real documents.

Real model (reads DEEPSEEK_API_KEY, or OPENROUTER_API_KEY for deepseek/deepseek-v4.1-flash through OpenRouter; --model or EIP_MODEL_NAME names another
on the same endpoint; temperature 0; max_tokens by provider (case_drafter.OUTPUT_LIMITS: OpenRouter 32000, DeepSeek direct 8192); the thinking setting by
provider and model (model_gateway.reasoning_for: on OpenRouter effort low for deepseek/*, a 3000-token cap for others), or --reasoning off|low|cap:N):

    hk run "OpenRouter" -- sh -c 'PYTHONPATH=src .venv/bin/python scripts/score_case_drafter.py --out /tmp/case-drafter-score'
    hk run "OpenRouter" -- sh -c 'PYTHONPATH=src .venv/bin/python scripts/score_case_drafter.py --model anthropic/claude-sonnet-5.5 --out /tmp/case-drafter-sonnet'
    hk run "OpenRouter" -- sh -c 'PYTHONPATH=src .venv/bin/python scripts/score_case_drafter.py --reasoning off --out /tmp/case-drafter-off'

Replies written beforehand (no model; what the tests run):

    PYTHONPATH=src .venv/bin/python scripts/score_case_drafter.py --recorded tests/fixtures/dosing/case-drafter-replies-v1.json

Writes report.json, report.md and replies.jsonl to --out when given; prints the totals. replies.jsonl holds each raw model reply with the clauses it was
asked about, its finish reason and token usage; for a failed call the error and the body as received (at most 20,000 characters). Never the key.
"""
from __future__ import annotations

import argparse
import base64
import dataclasses
import json
import os
import sys
import tempfile
import threading
from collections import Counter
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote as url_quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))

from ontology_poc_generator import accounts, case_drafter, ontology_server  # noqa: E402
from ontology_poc_generator.recognition import ModelCompletion  # noqa: E402
from ontology_poc_generator.workspace_store import open_workspace  # noqa: E402

FIXTURE = ROOT / 'tests' / 'fixtures' / 'dosing'
REFERENCE = ('direct-ai-cases-v1', 'direct-ai-compact-v1')   # the independent sets written for version 1 of the specification
PASSWORD = 'correct horse battery staple'
STATES = {'type': 'pump_state_map', 'column': 'pump_state'}
NO_FORM = 'R12.2'
ITEMS_URL = '/api/workspace/rule-items'
DRAFT_URL = '/api/workspace/case-sets/draft'


class Recorded:
    """A model whose replies were written beforehand: for each call, the cases listed in the file ({model, by_clause, interactions?}) for the clauses it asks
    about, and a coverage report that claims every asked clause covered; the interaction call (case_drafter.INTERACTION_PROMPT) gets the file's
    `interactions` (none when it has none). It is replayed at OpenRouter's limits (case_drafter.OUTPUT_LIMITS), the endpoint the recording stands for:
    at the default 8192 tokens a call takes 3 clauses, and the 27 clauses would not fit the 2 clause calls."""
    provider = 'openrouter'

    def __init__(self, path: Path):
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        self.model, self.by_clause, self.interactions = data['model'], data['by_clause'], data.get('interactions', [])

    def complete_json(self, *, system_prompt, user_prompt, **_):
        if system_prompt == case_drafter.INTERACTION_PROMPT:
            return ModelCompletion(provider='recorded', model=self.model, content=json.dumps({'cases': self.interactions, 'report': {
                'contradictions': [], 'decisions': [], 'not_automatable': []}}))
        asked = [c['id'] for c in json.loads(user_prompt).get('clauses', [])]
        cases = [c for a in asked for c in self.by_clause.get(a, [])]
        report = {'covered': asked, 'uncovered': [], 'contradictions': [], 'decisions': [], 'not_automatable': []}
        return ModelCompletion(provider='recorded', model=self.model,
                               content=json.dumps({'covering': {'clauses': asked, 'cannot_read': []}, 'cases': cases, 'report': report}))


KEY_VARIABLES = ('DEEPSEEK_API_KEY', 'EIP_MODEL_API_KEY', 'OPENROUTER_API_KEY')   # the ones gateway_from_env reads a key from


class Kept:
    """The model as the service asks it, with each raw reply kept for replies.jsonl: call number, clauses asked, model, the reply's text, finish reason and
    token usage; for a failed call the error, and the body as received (at most 20,000 characters). Never the gateway itself, its settings or its key (a key
    that comes back inside a body is blanked). Each entry also says what the call went out with (`sent`: max_tokens, reasoning). `reasoning` (from
    --reasoning) replaces the thinking setting of every call for this run."""

    def __init__(self, gateway, reasoning: dict | None = None):
        self._gateway, self.replies, self._reasoning = gateway, [], reasoning

    @property
    def model(self):
        return getattr(self._gateway, 'model', None)

    @property
    def provider(self):
        return getattr(self._gateway, 'provider', None)

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        try:
            clauses = [c.get('id') for c in json.loads(user_prompt).get('clauses', [])]
        except (ValueError, AttributeError):
            clauses = []
        entry = {'call': len(self.replies) + 1, 'pass': 'interactions' if system_prompt == case_drafter.INTERACTION_PROMPT else 'clauses', 'clauses': clauses}
        self.replies.append(entry)
        if self._reasoning is not None:
            limits = {**limits, 'reasoning': self._reasoning}
        asked = {k: limits[k] for k in ('max_tokens', 'reasoning') if k in limits}   # what a gateway that does not say what it sent was asked for
        try:
            completion = self._gateway.complete_json(system_prompt=system_prompt, user_prompt=user_prompt, **limits)
        except Exception as exc:
            if getattr(exc, 'sent', None) is None:
                exc.sent = asked
            raw = getattr(exc, 'raw', None)
            entry.update(error=_blank(str(exc)[:500]), raw=_blank(raw[:20000] if isinstance(raw, str) else raw),
                         finish_reason=getattr(exc, 'finish_reason', None), usage=getattr(exc, 'usage', None), sent=exc.sent)
            raise
        if getattr(completion, 'sent', None) is None:
            completion = dataclasses.replace(completion, sent=asked)
        entry.update(model=completion.model, content=_blank(completion.content), finish_reason=getattr(completion, 'finish_reason', None),
                     usage=getattr(completion, 'usage', None), sent=completion.sent)
        return completion


def reasoning_flag(text: str) -> dict:
    """--reasoning as the call sends it: off ({"enabled": false}), low ({"effort": "low"}) or cap:N ({"max_tokens": N}), in OpenRouter's documented form."""
    given = (text or '').strip().lower()
    if given == 'off':
        return {'enabled': False}
    if given == 'low':
        return {'effort': 'low'}
    if given.startswith('cap:') and given[4:].isdigit() and int(given[4:]) > 0:
        return {'max_tokens': int(given[4:])}
    raise ValueError(f'--reasoning is off, low or cap:N (N above 0), not {text!r}')


def _blank(text):
    """`text` with any key the run could hold replaced by [key]."""
    if not isinstance(text, str):
        return text
    for name in KEY_VARIABLES:
        key = os.environ.get(name, '').strip()
        if len(key) >= 8:
            text = text.replace(key, '[key]')
    return text


class _Person:
    """One signed-in person's browser: keeps the session cookie."""

    def __init__(self, base: str):
        self.base, self.cookie = base, None

    def call(self, method: str, path: str, payload=None) -> tuple[int, dict]:
        head = {'Content-Type': 'application/json', 'Accept-Language': 'en'}
        if method == 'POST':
            head['Origin'] = self.base
        if self.cookie:
            head['Cookie'] = self.cookie
        data = None if method == 'GET' else json.dumps(payload or {}).encode()
        try:
            with urlopen(Request(self.base + path, data=data, headers=head, method=method), timeout=900) as response:
                status, body, headers = response.status, json.load(response), response.headers
        except HTTPError as exc:
            status, body, headers = exc.code, json.load(exc), exc.headers
        if headers.get('Set-Cookie'):
            self.cookie = headers['Set-Cookie'].split(';')[0]
        return status, body

    def ok(self, method: str, path: str, payload=None) -> dict:
        status, body = self.call(method, path, payload)
        if status != 200:
            raise RuntimeError(f'{method} {path}: {status} {body}')
        return body


def _part(name: str, path: Path | None = None) -> dict:
    return {'filename': name, 'content_base64': base64.b64encode((path or FIXTURE / name).read_bytes()).decode()}


def _confirm_type(bob: _Person, name: str, column: str | None = None) -> None:
    page = bob.ok('GET', f'/api/workspace/types/{name}')
    node = next(p for p in page['properties'] if p['column'] == column)['meanings'] if column else page
    bob.ok('POST', '/api/workspace/types/confirm', {'id': name, 'version': node['version'], 'seen': node['seen'], **({'column': column} if column else {})})


def _filled(value, ids: dict):
    """The fixture's "@R4.1" placeholders replaced by the ids the items on those clauses were given."""
    if isinstance(value, str) and value.startswith('@'):
        return ids[value[1:]]
    if isinstance(value, list):
        return [_filled(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: _filled(v, ids) for k, v in value.items()}
    return value


def _setup(base: str) -> tuple[_Person, dict]:
    """ann puts forward the vocabulary, the state map, the specification and its rule items, and uploads the executed records; bob confirms what she put
    forward. Returns ann and the document."""
    ann, bob = _Person(base), _Person(base)
    ann.ok('POST', '/api/auth/login', {'username': 'ann', 'password': PASSWORD})
    bob.ok('POST', '/api/auth/login', {'username': 'bob', 'password': PASSWORD})
    ann.ok('POST', '/api/workspace/datasets/upload', {'files': [_part('vocabulary.csv'), _part('pump-states.csv')]})
    ann.ok('POST', '/api/workspace/types', {'english_name': 'term', 'name': 'Term', 'dataset': 'vocabulary', 'key': ['term'],
                                            'properties': [{'column': c} for c in ('term', 'kind', 'values', 'unit', 'description')]})
    ann.ok('POST', '/api/workspace/types', {'english_name': 'pump_state_map', 'name': 'Pump state', 'dataset': 'pump-states', 'key': ['state_id'],
                                            'properties': [{'column': 'state_id'}, {'column': 'pump_state', 'enum': True}, {'column': 'description'}],
                                            'enums': {'pump_state': json.loads((FIXTURE / 'state-map.json').read_text(encoding='utf-8'))}})
    _confirm_type(bob, 'term')
    _confirm_type(bob, 'pump_state_map', 'pump_state')
    _confirm_type(bob, 'pump_state_map')
    doc = ann.ok('POST', '/api/workspace/documents/upload', {**_part('spec-v1.md'), 'filename': 'dosing-spec.md'})
    doc = bob.ok('POST', '/api/workspace/documents/confirm', {'id': doc['id'], 'version': doc['version']})
    passages = ann.ok('GET', f'/api/workspace/documents/{url_quote(doc["id"], safe="")}')['passages']
    ids = {}
    for e in json.loads((FIXTURE / 'rule-items-v1.json').read_text(encoding='utf-8'))['items']:
        passage = next(p['id'] for p in passages if e['quote'] in p['text'])
        body = {'document': doc['id'], 'passage': passage, 'quote': e['quote'], 'suffix': 'a', 'vocabulary': 'term', 'states': STATES,
                **{k: _filled(v, ids) for k, v in e.items() if k in ('kind', 'start', 'when', 'then', 'links', 'no_form')}}
        ids[e['clause']] = ann.ok('POST', ITEMS_URL, body)['id']
        if e['clause'] != NO_FORM:
            item = bob.ok('GET', f'{ITEMS_URL}/{url_quote(ids[e["clause"]], safe="")}')
            bob.ok('POST', f'{ITEMS_URL}/confirm', {'id': item['id'], 'version': item['version'],
                                                     'answered': [q['key'] for q in item['questions'] if q['kind'] == 'near_miss']})
    ann.ok('POST', '/api/workspace/datasets/upload', {'files': [_part('executed-records.csv')] +
                                                     [_part(f'{name}.csv', FIXTURE / 'independent' / f'{name}.csv') for name in REFERENCE]})
    return ann, doc


def _numbers(run: dict) -> dict:
    """What a case check run says of a set, in the scorer's words."""
    return {'cases': run['cases'], 'passes': run['passes'], 'fails': run['fails'],
            'required': {'covered': run['omissions']['of'] - run['omissions']['count'], 'of': run['omissions']['of']},
            'errors': {'count': run['errors']['count'], 'by_kind': {k: n for k, n in run['errors']['by_kind'].items() if n}},
            'notes': {'count': run['notes']['count'], 'by_kind': {k: n for k, n in run['notes']['by_kind'].items() if n}},
            'defaults': run['defaults']}


# --- the run --------------------------------------------------------------------------------------------------------------------------------------------

def score(gateway, out: Path | None = None, reasoning: dict | None = None) -> dict:
    """Draft once through the service and report the checks' numbers, beside the independent sets'. `gateway`: a real model or Recorded."""
    kept = Kept(gateway, reasoning)
    with tempfile.TemporaryDirectory() as folder:
        data = Path(folder)
        server = ontology_server.make_server(port=0, gateway=kept, output_dir=data)
        conn = open_workspace(data / 'workspace.sqlite')
        for name in ('ann', 'bob'):
            accounts.create_user(conn, name, name.title(), 'builder', PASSWORD, 'host', must_change=False)
        conn.close()
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{server.server_port}'
            ann, doc = _setup(base)
            reference = {name: _numbers(ann.ok('POST', '/api/workspace/case-check/run', {'document': doc['id'], 'cases': name, 'records': 'executed-records'})['run'])
                         for name in REFERENCE}   # before the draft: what the model will write cannot be in what was held before it was asked
            status, body = ann.call('POST', DRAFT_URL, {'document': doc['id'], 'records': 'executed-records'})
            if out is not None:   # the raw replies first, so a run that fails can still be read
                _save_replies(out, kept.replies)
            if status != 200:
                raise RuntimeError(f'the draft action answered {status}: {body}')
            made, run = body['set'], body['run']
            logged = [json.loads(line) for line in (data / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()] if (data / 'model_calls.jsonl').exists() else []
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
    numbers = _numbers(run) if run else {'cases': 0, 'passes': 0, 'fails': 0, 'required': {'covered': 0, 'of': 66}, 'errors': {'count': 0, 'by_kind': {}},
                                         'notes': {'count': 0, 'by_kind': {}}, 'defaults': {'count': 0, 'of': 0}}
    reasons = Counter(r['reason']['en'] if isinstance(r.get('reason'), dict) else str(r.get('reason')) for r in made['refused'])
    report = {'model': made['model'], 'prompt_version': made['prompt_version'], 'calls': made['calls'], 'settings': made['settings'], 'reasoning_override': reasoning,
              'failed': made['failed'],
              'not_returned': made['not_returned'], **numbers,
              'cases': len(made['cases']), 'refused': len(made['refused']), 'refused_reasons': [{'reason': r, 'count': n} for r, n in reasons.most_common()],
              'citation_failures': made['citation_failures'], 'citation_notes': made['citation_notes'], 'to_be_confirmed': made['to_be_confirmed'],
              'defaults': {**numbers['defaults'], 'by_value': made['defaults']['by_value'][:5]},
              'coverage': {k: made['coverage'][k] for k in ('asked', 'covered', 'uncovered', 'differs')},
              'logged_calls': [{k: c.get(k) for k in ('agent', 'prompt_version', 'model', 'ms', 'outcome')} for c in logged],
              'reference': reference}
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        (out / 'report.md').write_text(_markdown(report), encoding='utf-8')
    return report


def _save_replies(out: Path, replies: list[dict]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / 'replies.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in replies), encoding='utf-8')


def _row(name: str, n: dict, citations='', refused='') -> str:
    return (f'| {name} | {n["cases"] if isinstance(n["cases"], int) else n["cases"]} | {refused} | {n["required"]["covered"]} of {n["required"]["of"]} | '
            f'{n["errors"]["count"]} | {n["notes"]["count"]} | {citations} | {n["defaults"]["count"]} of {n["defaults"]["of"]} |')


def _markdown(report: dict) -> str:
    lines = [f'# Case drafter on the dosing fixture ({report["prompt_version"]}, {report["model"]}, {report["calls"]} calls; settings {json.dumps(report.get("settings"))}'
             + (f', reasoning override {json.dumps(report["reasoning_override"])}, from --reasoning' if report.get('reasoning_override') is not None else '') + ')', '',
             '| set | cases | refused | required checks covered | errors | notes | citation failures | defaults |', '|---|---|---|---|---|---|---|---|',
             _row('drafted', report, report['citation_failures'], report['refused'])]
    lines += [_row(name, n) for name, n in report['reference'].items()]
    lines += ['', f'Citations not checkable by name (notes, drafted): {report["citation_notes"]}']
    lines += ['', 'Errors by kind (drafted): ' + (', '.join(f'{k} {n}' for k, n in report['errors']['by_kind'].items()) or 'none')]
    if report['defaults']['by_value']:
        lines.append('Most frequent defaults: ' + ', '.join(f'{d["value"]} x {d["count"]}' for d in report['defaults']['by_value']))
    if report['refused_reasons']:
        lines += ['', 'Refused: ' + '; '.join(f'{r["reason"]} (x {r["count"]})' for r in report['refused_reasons'])]
    if report['coverage']['uncovered']:
        lines += ['', 'Clauses no case covers (worked out by code): ' + ', '.join(report['coverage']['uncovered'])]
    if report.get('not_returned'):
        lines += ['', 'Cut off at the output limit before these clauses: ' + ', '.join(report['not_returned'])]
    if report['failed']:
        lines += ['', 'Calls that brought nothing back: ' + '; '.join(f'{", ".join(f.get("clauses", []))}' for f in report['failed'])]
    return '\n'.join(lines) + '\n'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--recorded', type=Path, help='replies written beforehand ({model, by_clause}); without it, the real model from the environment')
    parser.add_argument('--out', type=Path, help='a folder for report.json, report.md and replies.jsonl')
    parser.add_argument('--reasoning', type=reasoning_flag, help='off, low or cap:N: the thinking setting of every call in this run, in place of the table '
                        '(model_gateway.reasoning_for); sent only where the endpoint takes one (OpenRouter)')
    parser.add_argument('--model', help='another model on the same endpoint (an OpenRouter name such as anthropic/claude-sonnet-5.5); default as the service')
    args = parser.parse_args(argv)
    if args.recorded and args.model:
        parser.error('--model asks a real model; --recorded uses replies written beforehand: give one')
    if args.recorded:
        gateway = Recorded(args.recorded)
    else:
        gateway = ontology_server.gateway_from_env(args.model)
        if gateway is None:
            print('No model key: set DEEPSEEK_API_KEY or OPENROUTER_API_KEY (for example through hk run), or pass --recorded.', file=sys.stderr)
            return 2
    r = score(gateway, args.out, reasoning=args.reasoning)
    print(f'{r["model"]} ({r["prompt_version"]}), {r["calls"]} calls: {r["cases"]} cases kept, {r["refused"]} refused; required checks covered '
          f'{r["required"]["covered"]} of {r["required"]["of"]}; {r["errors"]["count"]} errors, {r["notes"]["count"]} notes; {r["citation_failures"]} citation '
          f'failures, {r["citation_notes"]} citation notes; {r["defaults"]["count"]} of {r["defaults"]["of"]} expected values on a default')
    for name, n in r['reference'].items():
        print(f'  {name}: {n["cases"]} cases; required checks covered {n["required"]["covered"]} of {n["required"]["of"]}; {n["errors"]["count"]} errors, '
              f'{n["notes"]["count"]} notes; {n["defaults"]["count"]} of {n["defaults"]["of"]} on a default')
    return 0


if __name__ == '__main__':
    sys.exit(main())
