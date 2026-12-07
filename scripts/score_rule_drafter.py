"""Score the rule drafter (agent rule_drafter) on labelled samples: the invented dosing-pump specification (tests/fixtures/dosing/spec-v1.md) and the rule
items a person wrote for it by hand (rule-items-v1.json), one per clause.

Starts the service in this process on a throwaway folder, sets up the dosing workspace (the vocabulary and the state map confirmed by a second builder, the
specification uploaded and confirmed), asks the drafter for every labelled clause in one action (at most 3 model calls), then reads the items back and
compares them with the hand-written ones, clause by clause:
  matched   a drafted item that says exactly what the hand-written one says: the same forms, terms and values (the `said` of a reference aside); for a sentence
            the hand-written set leaves as a question (fits no form), a drafted question
  extra     drafted items that match no hand-written one
  missing   hand-written items no drafted item matches
  refused   items the validator refused (a term not in the vocabulary, a threshold in a term name, a field that does not check)
  dropped   items whose quote is not word for word in the clause
For a missing item, `close` says whether an extra one on the clause at least has its forms, or its terms.

The sample is invented and small (27 clauses, written by the team): a score here says how the drafter does on this one fixture, nothing about real documents.

Real model (reads DEEPSEEK_API_KEY, or OPENROUTER_API_KEY for deepseek/deepseek-v4.1-flash through OpenRouter; --model or EIP_MODEL_NAME names another
on the same endpoint; temperature 0; max_tokens by provider (rule_drafter.OUTPUT_LIMITS: OpenRouter 16000, DeepSeek direct 8192); the thinking setting by
provider and model (model_gateway.reasoning_for: on OpenRouter effort low for deepseek/*, a 3000-token cap for others), or --reasoning off|low|cap:N):

    hk run "OpenRouter" -- sh -c 'PYTHONPATH=src .venv/bin/python scripts/score_rule_drafter.py --out /tmp/rule-drafter-score'
    hk run "OpenRouter" -- sh -c 'PYTHONPATH=src .venv/bin/python scripts/score_rule_drafter.py --model anthropic/claude-sonnet-5.5 --out /tmp/rule-drafter-sonnet'
    hk run "OpenRouter" -- sh -c 'PYTHONPATH=src .venv/bin/python scripts/score_rule_drafter.py --reasoning off --out /tmp/rule-drafter-off'

Replies written beforehand (no model; what the tests run):

    PYTHONPATH=src .venv/bin/python scripts/score_rule_drafter.py --recorded tests/fixtures/dosing/drafter-replies-v1.json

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
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote as url_quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))

from ontology_poc_generator import accounts, ontology_server, rule_drafter, rule_items  # noqa: E402
from ontology_poc_generator.recognition import ModelCompletion  # noqa: E402
from ontology_poc_generator.workspace_store import open_workspace  # noqa: E402

FIXTURE = ROOT / 'tests' / 'fixtures' / 'dosing'
PASSWORD = 'correct horse battery staple'
STATES = {'type': 'pump_state_map', 'column': 'pump_state'}
ITEMS_URL = '/api/workspace/rule-items'


class Recorded:
    """A model whose replies were written beforehand: for each clause asked, the items listed for it in the file ({model, by_clause})."""

    def __init__(self, path: Path):
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        self.model, self.by_clause = data['model'], data['by_clause']

    def complete_json(self, *, system_prompt, user_prompt, **_):
        request = json.loads(user_prompt)
        items = [it for c in request.get('clauses', []) for it in self.by_clause.get(c['id'], [])]
        return ModelCompletion(provider='recorded', model=self.model, content=json.dumps({'items': items}))


KEY_VARIABLES = ('DEEPSEEK_API_KEY', 'EIP_MODEL_API_KEY', 'OPENROUTER_API_KEY')   # the ones gateway_from_env reads a key from


class Kept:
    """The model as the service asks it, with each raw reply kept for replies.jsonl: call number, clauses asked, model, the reply's text, finish reason and
    token usage; for a failed call the error, and the body as received (at most 20,000 characters) with its finish reason and usage. Only the reply is
    kept: never the gateway itself, its settings or its key (a key that comes back inside a body is blanked). Each entry also says what the call went out
    with (`sent`: max_tokens, reasoning). `reasoning` (from --reasoning) replaces the thinking setting of every call for this run."""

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
        entry = {'call': len(self.replies) + 1, 'clauses': clauses}
        self.replies.append(entry)
        if self._reasoning is not None:
            limits = {**limits, 'reasoning': self._reasoning}
        asked = {k: limits[k] for k in ('max_tokens', 'reasoning') if k in limits}   # what a gateway that does not say what it sent was asked for
        try:
            completion = self._gateway.complete_json(system_prompt=system_prompt, user_prompt=user_prompt, **limits)
        except Exception as exc:
            if getattr(exc, 'sent', None) is None:
                exc.sent = asked
            entry.update(error=_blank(str(exc)[:500]), raw=_blank(getattr(exc, 'raw', None)), finish_reason=getattr(exc, 'finish_reason', None),
                         usage=getattr(exc, 'usage', None), sent=exc.sent)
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
            with urlopen(Request(self.base + path, data=data, headers=head, method=method), timeout=600) as response:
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


def _part(name: str) -> dict:
    return {'filename': name, 'content_base64': base64.b64encode((FIXTURE / name).read_bytes()).decode()}


def _confirm_type(bob: _Person, name: str, column: str | None = None) -> None:
    page = bob.ok('GET', f'/api/workspace/types/{name}')
    node = next(p for p in page['properties'] if p['column'] == column)['meanings'] if column else page
    bob.ok('POST', '/api/workspace/types/confirm', {'id': name, 'version': node['version'], 'seen': node['seen'], **({'column': column} if column else {})})


def _setup(base: str) -> tuple[_Person, dict]:
    """ann puts forward the vocabulary, the state map and the specification; bob confirms them. Returns ann and the document."""
    ann, bob = _Person(base), _Person(base)
    ann.ok('POST', '/api/auth/login', {'username': 'ann', 'password': PASSWORD})
    bob.ok('POST', '/api/auth/login', {'username': 'bob', 'password': PASSWORD})
    ann.ok('POST', '/api/workspace/datasets/upload', {'files': [_part('vocabulary.csv'), {**_part('pump-states.csv')}]})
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
    return ann, doc


# --- comparing -----------------------------------------------------------------------------------------------------------------------------------------

def _named(node, names: dict):
    """The item with every item id it reads written as its clause number, and the `said` of a reference left out."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k == 'said' and node.get('form') in rule_items.REFERENCES:
                continue
            out[k] = names.get(v, v) if k in ('item', 'to') and isinstance(v, str) else _named(v, names)
        return out
    if isinstance(node, list):
        return [_named(v, names) for v in node]
    return node


def _shape(item: dict, names: dict) -> dict:
    then = item.get('then')
    if isinstance(then, list):
        then = {'ordered': False, 'results': then}
    return _named({'kind': item.get('kind'), 'start': item.get('start'), 'when': item.get('when'), 'then': then, 'links': item.get('links') or []}, names)


def _terms(item: dict) -> set:
    found = set()

    def walk(node):
        if isinstance(node, dict):
            found.update(v for k, v in node.items() if k in ('term', 'left', 'right') and isinstance(v, str))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk([item.get('when'), item.get('then')])
    return found


def _expected() -> list[dict]:
    items = json.loads((FIXTURE / 'rule-items-v1.json').read_text(encoding='utf-8'))['items']
    return [json.loads(json.dumps(e).replace('"@R', '"R')) for e in items]


def compare(expected: list[dict], drafted: list[dict], body: dict) -> dict:
    """The report, clause by clause, from the hand-written items, the drafted items read back, and what the draft action said. Only the items this action
    drafted are scored (each passed the validator before it was kept); the ones refused or dropped are counted with their reasons."""
    ours = {d['id'] for d in body['drafted']}
    drafted = [d for d in drafted if d['id'] in ours]
    names = {d['id']: d['clause'] for d in drafted if d.get('clause')}
    clauses = []
    for label in dict.fromkeys(e['clause'] for e in expected):
        wanted = [e for e in expected if e['clause'] == label]
        mine = [d for d in drafted if d.get('clause') == label]
        left = list(mine)
        matched, missing = 0, []
        for e in wanted:
            if e.get('expect_question'):
                hit = next((d for d in left if d['then'] is None), None)
            else:
                hit = next((d for d in left if d['then'] is not None and _shape(d, names) == _shape(e, {})), None)
            if hit is None:
                missing.append(e)
            else:
                matched += 1
                left.remove(hit)
        close = [{'same_forms': any(rule_items.forms_used(d) == rule_items.forms_used(e) for d in left),
                  'same_terms': any(_terms(d) == _terms(e) for d in left)} for e in missing if not e.get('expect_question')]
        clauses.append({'clause': label, 'expected': len(wanted), 'drafted': len(mine), 'matched': matched, 'extra': len(left), 'missing': len(missing),
                        'refused': sum(r['clause'] == label for r in body['refused']), 'dropped': sum(d['clause'] == label for d in body['dropped']),
                        'covered': sum(c['clause'] == label for c in body['covered']), 'close': close,
                        'reasons': [r['reason'] for r in body['refused'] if r['clause'] == label] + [d['reason'] for d in body['dropped'] if d['clause'] == label]})
    totals = {k: sum(c[k] for c in clauses) for k in ('expected', 'drafted', 'matched', 'extra', 'missing', 'refused', 'dropped', 'covered')}
    return {'clauses': clauses, 'totals': totals}


# --- the run --------------------------------------------------------------------------------------------------------------------------------------------

def score(gateway, out: Path | None = None, reasoning: dict | None = None) -> dict:
    """Run the drafter once on every labelled clause, through the service, and compare. `gateway`: a real model or Recorded."""
    expected = _expected()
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
            labels = list(dict.fromkeys(e['clause'] for e in expected))
            status, body = ann.call('POST', ITEMS_URL + '/draft', {'document': doc['id'], 'clauses': labels, 'vocabulary': 'term', 'states': STATES})
            if out is not None:   # the raw replies first, so a run that fails can still be read
                _save_replies(out, kept.replies)
            if status != 200:
                raise RuntimeError(f'the draft action answered {status}: {body}')
            drafted = ann.ok('GET', f'{ITEMS_URL}?document={url_quote(doc["id"], safe="")}')['items']
            calls = [json.loads(line) for line in (data / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()] if (data / 'model_calls.jsonl').exists() else []
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
    report = {'model': body['model'], 'prompt_version': body['prompt_version'], 'calls': body['calls'], 'failed': body['failed'], 'reasoning_override': reasoning,
              'not_returned': body.get('not_returned', []), 'settings': body.get('settings'),
              'refused': [{'clause': r['clause'], 'reason': r['reason'], **({'near': r['near']} if r.get('near') else {}), 'wrote': _wrote(kept.replies, r['clause'])}
                          for r in body['refused']],
              'logged_calls': [{k: c[k] for k in ('agent', 'prompt_version', 'model', 'ms', 'outcome')} for c in calls], **compare(expected, drafted, body)}
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        (out / 'report.md').write_text(_markdown(report), encoding='utf-8')
    return report


def _wrote(replies: list[dict], clause: str) -> list:
    """The items the model wrote for `clause`, as it wrote them, from the kept replies (a reply cut off counts up to its cut)."""
    out = []
    for entry in replies:
        if clause not in entry.get('clauses', []) or not isinstance(entry.get('content'), str):
            continue
        try:
            items = json.loads(entry['content']).get('items')
        except (ValueError, AttributeError, RecursionError):
            try:
                items = rule_drafter._items_before_cut(entry['content'])
            except rule_drafter.TooDeep:
                items = []   # nested too deep to read: the draft kept nothing of it either
        out += [i for i in items or [] if isinstance(i, dict) and i.get('clause') == clause]
    return out


def _save_replies(out: Path, replies: list[dict]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / 'replies.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in replies), encoding='utf-8')


def _markdown(report: dict) -> str:
    t = report['totals']
    lines = [f'# Rule drafter on the dosing fixture ({report["prompt_version"]}, {report["model"]}, {report["calls"]} calls)', '',
             f'{t["matched"]} of {t["expected"]} hand-written items matched; {t["extra"]} extra, {t["missing"]} missing, {t["refused"]} refused, {t["dropped"]} dropped.',
             '', '| clause | expected | drafted | matched | extra | missing | refused | dropped |', '|---|---|---|---|---|---|---|---|']
    lines += [f'| {c["clause"]} | {c["expected"]} | {c["drafted"]} | {c["matched"]} | {c["extra"]} | {c["missing"]} | {c["refused"]} | {c["dropped"]} |' for c in report['clauses']]
    if report['failed']:
        lines += ['', 'Calls that brought nothing back: ' + '; '.join(f'{", ".join(f["clauses"])}: {f["reason"]}' for f in report['failed'])]
    if report.get('settings'):
        lines[0] += f'; settings {json.dumps(report["settings"])}'
    if report.get('reasoning_override') is not None:
        lines[0] += f' (reasoning override {json.dumps(report["reasoning_override"])}, from --reasoning)'
    if report.get('refused'):
        lines += ['', '## Refused', '', 'Each item the validator refused: its reason, then what the model wrote for the clause.']
        for r in report['refused']:
            near = f' (near: {", ".join(r["near"])})' if r.get('near') else ''
            lines += ['', f'- **{r["clause"]}**: {r["reason"]}{near}'] + [f'  - `{json.dumps(w, ensure_ascii=False)}`' for w in r['wrote']]
    if report.get('not_returned'):
        lines += ['', 'Cut off at the output limit before these clauses: ' + ', '.join(report['not_returned'])]
    return '\n'.join(lines) + '\n'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--recorded', type=Path, help='replies written beforehand ({model, by_clause}); without it, the real model from the environment')
    parser.add_argument('--out', type=Path, help='a folder for report.json and report.md')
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
    report = score(gateway, args.out, reasoning=args.reasoning)
    t = report['totals']
    print(f'{report["model"]} ({report["prompt_version"]}), {report["calls"]} calls: {t["matched"]} of {t["expected"]} matched, {t["extra"]} extra, '
          f'{t["missing"]} missing, {t["refused"]} refused, {t["dropped"]} dropped')
    return 0


if __name__ == '__main__':
    sys.exit(main())
