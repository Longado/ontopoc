"""Score the board drafter (board_drafter.v1) with a real model on the labelled requests (tests/fixtures/planted/board-requests-v1.json).

Starts the service in this process on a fresh folder inside --out, builds the planted workspace (scripts/real_model_check.build_workspace: put forward by Ann,
confirmed by Bob), then for each request asks POST /api/workspace/dashboards/draft as Ann, as the page does. The request's expected components (what a person
would write) are worked out through board_drafter.check_components, with no model, the same way a drafted component is; then each request reports:
  - matched: expected components whose numbers a drafted one gives (the same numbers, whatever the chart or the caption),
  - extra: drafted components that match no expected one; missing: expected components no drafted one matches,
  - dropped: the queries code dropped, with the reason; grey: the ones kept over a definition that is not confirmed.
Writes replies.jsonl (one line per request: the sentence, the HTTP status, every raw model reply of the action, the draft) and report.json to --out.

    hk run "OpenRouter" -- sh -c 'PYTHONPATH=src:. .venv/bin/python scripts/score_board_drafter.py --out /tmp/board-score'
    ... --model deepseek/deepseek-v4.1-flash --only r3,r7

The model comes from the environment as the service's does (DEEPSEEK_API_KEY, or OPENROUTER_API_KEY; ontology_server.gateway_from_env), at temperature 0;
--model names another model at the same endpoint. The thinking setting is the endpoint's own: this base has no per-provider limits table to override."""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests' / 'fixtures' / 'planted' / 'board-requests-v1.json'
DATA_FOLDER = 'board-score-data'   # the only folder the scorer empties, inside --out
PASSWORD = 'correct horse battery'
WAIT_SECONDS = 600   # three calls to a real model


class Recording:
    """The gateway, with every reply (or failure) of the current request kept as it came back."""

    def __init__(self, gateway):
        self._gateway, self.calls = gateway, []

    @property
    def model(self):
        return getattr(self._gateway, 'model', None)

    def complete_json(self, *, system_prompt: str, user_prompt: str, **limits):
        try:
            completion = self._gateway.complete_json(system_prompt=system_prompt, user_prompt=user_prompt, **limits)
        except Exception as exc:
            self.calls.append({'failed': str(exc)[:500], 'raw': getattr(exc, 'raw', None)})
            raise
        self.calls.append({'model': completion.model, 'content': completion.content})
        return completion


def _round(value):
    return round(float(value), 4) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def numbers(component: dict) -> tuple | None:
    """What a worked-out board component gives, as a sorted tuple of numbers (None when it gave none): two components match when these are equal, whatever their
    chart, caption or the labels of their groups."""
    if component.get('status') != 'ok':
        return None
    result = component['result']
    found: list = []
    if component['chart'].get('kind') == 'query':
        answer = result.get('answer') or {}
        if isinstance(answer.get('groups'), list):
            found = [g[-1] for g in answer['groups'] if isinstance(g, list)]
        elif isinstance(answer.get('measure'), dict):
            found = [answer['measure'].get('value')]
        elif isinstance(answer.get('share'), dict) and answer.get('total'):
            found = [answer.get('matched', 0) / answer['total']]
        else:
            found = [answer.get('total')]
    elif 'value' in result:
        found = [result['value']]
    elif isinstance(result.get('groups'), list):
        found = [g.get('value') for g in result['groups']]
    elif isinstance(result.get('table'), list):
        found = [v for row in result['table'] for v in row.get('values', [])]
    got = [_round(v) for v in found]
    return tuple(sorted(v for v in got if v is not None)) or None


def score(expected: list[dict], drafted: list[dict]) -> dict:
    """{'matched', 'extra', 'missing'}: expected and drafted components (worked out) paired by their numbers, each used once."""
    left = list(range(len(drafted)))
    matched, missing = [], []
    for e in expected:
        key = numbers(e)
        hit = next((i for i in left if key is not None and numbers(drafted[i]) == key), None)
        if hit is None:
            missing.append(e['title'])
        else:
            left.remove(hit)
            matched.append({'expected': e['title'], 'drafted': drafted[hit]['title']})
    return {'matched': matched, 'extra': [drafted[i]['title'] for i in left], 'missing': missing}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True, help=f'folder for replies.jsonl, report.json and a {DATA_FOLDER} folder (only that one is emptied first)')
    parser.add_argument('--model', help='the model to ask at the endpoint the key names (EIP_MODEL_NAME); the service default when left out')
    parser.add_argument('--requests', default=str(FIXTURE), help='the labelled requests (default: the planted fixture)')
    parser.add_argument('--only', help='request ids, comma separated')
    args = parser.parse_args(argv)
    if args.model:
        os.environ['EIP_MODEL_NAME'] = args.model
    import shutil
    from ontology_poc_generator import accounts, board_drafter, ontology_server
    from ontology_poc_generator.workspace_store import open_workspace
    from scripts.real_model_check import build_workspace
    from tests import test_access
    from tests.test_access import Client

    gateway = ontology_server.gateway_from_env()
    if gateway is None:
        print('No model key in the environment: run it inside hk run "OpenRouter" (or with DEEPSEEK_API_KEY).', file=sys.stderr)
        return 2
    recording = Recording(gateway)
    cases = json.loads(Path(args.requests).read_text(encoding='utf-8'))['requests']
    if args.only:
        wanted = set(args.only.split(','))
        cases = [c for c in cases if c['id'] in wanted]
    out = Path(args.out)
    data = out / DATA_FOLDER
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    conn = open_workspace(data / 'workspace.sqlite')
    users = {name: accounts.create_user(conn, name, display, role, PASSWORD, 'host', must_change=False)['id']
             for name, display, role in (('root', '管理员', 'admin'), ('ann', 'Ann', 'builder'), ('bob', 'Bob', 'builder'))}
    conn.close()
    opener = test_access.urlopen
    test_access.urlopen = lambda request, timeout=30: opener(request, timeout=WAIT_SECONDS)
    server = ontology_server.make_server(port=0, gateway=recording, output_dir=data)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True)
    thread.start()
    report = []
    try:
        base = f'http://127.0.0.1:{server.server_port}'
        ann, bob = Client(base), Client(base)
        for person, name in ((ann, 'ann'), (bob, 'bob')):
            status, body = person.login(name, PASSWORD)
            if status != 200:
                raise RuntimeError(f'sign-in {name}: {status} {body}')
        build_workspace(ann, bob)
        with (out / 'replies.jsonl').open('w', encoding='utf-8') as replies:
            for case in cases:
                recording.calls = []
                status, body = ann.post('/api/workspace/dashboards/draft', {'sentence': case['sentence']})
                replies.write(json.dumps({'id': case['id'], 'sentence': case['sentence'], 'http': status, 'replies': recording.calls, 'draft': body}, ensure_ascii=False) + '\n')
                replies.flush()
                conn = open_workspace(data / 'workspace.sqlite')
                try:
                    checked = board_drafter.check_components(conn, accounts.get_user(conn, users['ann']), case['expected'])
                finally:
                    conn.close()
                expected = checked['preview']['components'] if checked['preview'] else []
                drafted = (body.get('preview') or {}).get('components') or [] if status == 200 else []
                line = {'id': case['id'], 'sentence': case['sentence'], 'http': status, 'calls': body.get('calls') if status == 200 else None,
                        'refused': body.get('refused') if status == 200 else body.get('error'), **score(expected, drafted),
                        'dropped': [{'title': d['title'], 'said': d['said'], 'reason': d['reason']} for d in body.get('dropped', [])] if status == 200 else [],
                        'grey': [c['title'] for c in body.get('components', []) if c.get('grey')] if status == 200 else [],
                        'expected_dropped': checked['dropped']}   # a labelled component the workspace no longer takes: the fixture needs another look
                report.append(line)
                print(f'{case["id"]}: matched {len(line["matched"])}/{len(case["expected"])}, extra {len(line["extra"])}, dropped {len(line["dropped"])}'
                      + (f', refused: {line["refused"]}' if line['refused'] else ''))
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        test_access.urlopen = opener
    totals = {'requests': len(report), 'expected': sum(len(c['expected']) for c in cases), 'matched': sum(len(r['matched']) for r in report),
              'extra': sum(len(r['extra']) for r in report), 'missing': sum(len(r['missing']) for r in report), 'dropped': sum(len(r['dropped']) for r in report),
              'model': recording.model, 'prompt_version': board_drafter.PROMPT_VERSION}
    (out / 'report.json').write_text(json.dumps({'totals': totals, 'requests': report}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(totals, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
