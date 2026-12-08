"""Scores the question writer's plan in steps (prompt workspace_query_text.v2, writes: "steps") with a real model, against labelled samples.

Builds the planted workspace of scripts/real_model_check.py on a fresh data folder (types, relations, the 已取消订单数 statistic and the 有效订单 view, each
confirmed by a second builder), starts the real service, and asks two sets of questions with {"writes": "steps"}:

  - the old samples: real_model_check.QUESTIONS, the questions v1 is scored on, which one query answers (the plan form must keep them right);
  - the chained samples below, invented over the same planted tables, each needing a later query to use the objects an earlier one found.

Every truth is a hand-written SQL query over the planted CSV rows, never the service. A miss (refused, stopped, not answered) is counted apart from a wrong
number; the run fails only when an answer gives a number the rows do not. The set is written once here and is not tuned on.

    hk run "OpenRouter" -- sh -c 'PYTHONPATH=src:. .venv/bin/python scripts/score_ask_in_steps.py --out /tmp/steps'

The model comes from the environment (DEEPSEEK_API_KEY, or OPENROUTER_API_KEY; see ontology_server.gateway_from_env); --model names another one (it is
passed on as EIP_MODEL_NAME). Writes report.json, report.md and replies.jsonl (each question's plan as the model wrote it, with what each step found) to --out.
"""
from __future__ import annotations

import argparse
import base64
import csv
import importlib.util
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent


def _real_model_check():
    spec = importlib.util.spec_from_file_location('real_model_check', HERE / 'real_model_check.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def planted_sql() -> sqlite3.Connection:
    """The planted tables, 客户 as the mended upload has it, in a plain SQLite database for the joins a person would write by hand."""
    from tests import test_workspace_store as planted
    from tests.test_object_relations import customers_mended
    sources = planted.planted_bundle()['sources']
    db = sqlite3.connect(':memory:')
    customers = list(csv.DictReader(io.StringIO(base64.b64decode(customers_mended()['content_base64']).decode('utf-8'))))
    for name, rows in (('产品', sources['产品']['records']), ('订单', sources['订单']['records']), ('售后工单', sources['售后工单']['records']), ('客户', customers)):
        columns = list(rows[0])
        db.execute(f'CREATE TABLE "{name}" ({", ".join(f"{chr(34)}{c}{chr(34)} TEXT" for c in columns)})')
        db.executemany(f'INSERT INTO "{name}" VALUES ({", ".join("?" for _ in columns)})', [tuple(r[c] for c in columns) for r in rows])
    return db


CUSTOMERS_OF = '''SELECT DISTINCT c."客户编号" FROM "客户" c JOIN "订单" o ON o."客户编号" = c."客户编号" JOIN "产品" p ON p."产品编号" = o."产品编号" WHERE p."品类" = ?'''
CHAINED = [   # (question, truth as hand-written SQL, its parameters)
    ('买过电机类产品的客户，他们的订单一共有多少售后工单？',
     f'SELECT count(*) FROM "售后工单" t JOIN "订单" o ON o."订单号" = t."订单号" WHERE o."客户编号" IN ({CUSTOMERS_OF})', ('电机',)),
    ('买过电机类产品的客户有多少个？', f'SELECT count(*) FROM ({CUSTOMERS_OF})', ('电机',)),
    ('宁波的客户下的订单，一共有多少售后工单？',
     '''SELECT count(*) FROM "售后工单" t JOIN "订单" o ON o."订单号" = t."订单号" JOIN "客户" c ON c."客户编号" = o."客户编号" WHERE c."城市" = ?''', ('宁波',)),
    ('买过传感器类产品的客户里，有多少个是 A 级客户？',
     f'SELECT count(*) FROM "客户" WHERE "客户等级" = ? AND "客户编号" IN ({CUSTOMERS_OF})', ('A', '传感器')),
    ('有售后工单的订单所属的客户，一共下了多少张订单？',
     '''SELECT count(*) FROM "订单" WHERE "客户编号" IN (SELECT DISTINCT c."客户编号" FROM "售后工单" t JOIN "订单" o ON o."订单号" = t."订单号"
                                                       JOIN "客户" c ON c."客户编号" = o."客户编号")''', ()),
    ('合肥的客户买过的产品里，有几种是电机？',
     '''SELECT count(DISTINCT p."产品编号") FROM "产品" p JOIN "订单" o ON o."产品编号" = p."产品编号" JOIN "客户" c ON c."客户编号" = o."客户编号"
        WHERE p."品类" = ? AND c."城市" = ?''', ('电机', '合肥')),
    ('宁波的客户买过的电机类产品有几种？',   # the products step 1 found, held at the end of a walk that starts from the customers
     '''SELECT count(DISTINCT p."产品编号") FROM "客户" c JOIN "订单" o ON o."客户编号" = c."客户编号" JOIN "产品" p ON p."产品编号" = o."产品编号"
        WHERE c."城市" = ? AND p."品类" = ?''', ('宁波', '电机')),
]


def chained_truths() -> list[int]:
    db = planted_sql()
    try:
        return [db.execute(sql, params).fetchone()[0] for _, sql, params in CHAINED]
    finally:
        db.close()


CODE = re.compile(r'[A-Za-z0-9_-]+')   # an object's key as the planted tables write it (KH004): letters, digits, - and _


def _named(label):
    """A group label shown as "CODE · name" or "name · CODE" (an object named with its key), read by its name: the one part that is a code is dropped. A label
    with no such part, or two, stays whole."""
    if not isinstance(label, str):
        return label
    parts = label.split(' · ')
    codes = [bool(CODE.fullmatch(p)) for p in parts]
    return next(p for p, code in zip(parts, codes) if not code) if len(parts) == 2 and sum(codes) == 1 else label


def judge(case: dict, status: int | None, body: dict | None) -> str:
    """real_model_check.judge, with a group label the answer shows with its code, either side of " · ", read by its name (_named)."""
    if case['expect'] == 'groups' and isinstance(body, dict) and isinstance(body.get('answer'), dict) and isinstance(body['answer'].get('groups'), list):
        groups = [[_named(g[0]), *g[1:]] if isinstance(g, list) and g else g for g in body['answer']['groups']]
        body = {**body, 'answer': {**body['answer'], 'groups': groups}}
    return _real_model_check().judge(case, status, body)


def replies_line(question: str, kind: str, verdict: str, truth, seconds: float, body: dict | None) -> dict:
    """One line of replies.jsonl: the plan as the model wrote it (each step's purpose and query) and what code made of each step. Counts, never rows."""
    body = body if isinstance(body, dict) else {}
    return {'question': question, 'kind': kind, 'verdict': verdict, 'truth': truth, 'seconds': seconds, 'model': body.get('model'), 'status': body.get('status'),
            'reasoning': body.get('reasoning'), 'reason': body.get('reason') or body.get('error'), 'answer_total': (body.get('answer') or {}).get('total'),
            'plan': [{k: s.get(k) for k in ('step', 'purpose', 'written', 'status', 'count', 'reason') if k in s} for s in body.get('trace') or []]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True, help='folder for the report, replies.jsonl, the server log and a data folder (only that one is emptied first)')
    parser.add_argument('--model', help='the model to ask (passed on as EIP_MODEL_NAME; an OpenRouter name looks like vendor/model)')
    parser.add_argument('--repeat', type=int, default=1, help='ask each question this many times')
    args = parser.parse_args(argv)
    if args.model:
        os.environ['EIP_MODEL_NAME'] = args.model
    rmc = _real_model_check()
    from ontology_poc_generator import accounts
    from ontology_poc_generator.ontology_server import gateway_from_env
    from ontology_poc_generator.workspace_store import open_workspace
    from tests import test_access
    from tests.test_access import Client

    gateway = gateway_from_env()
    if gateway is None:
        print('No model key in the environment: run it inside hk run "OpenRouter" (or with DEEPSEEK_API_KEY).', file=sys.stderr)
        return 2
    out = Path(args.out)
    data = rmc.fresh_data_dir(out)
    conn = open_workspace(data / 'workspace.sqlite')
    for name, display, role in (('root', '管理员', 'admin'), ('ann', 'Ann', 'builder'), ('bob', 'Bob', 'builder')):
        accounts.create_user(conn, name, display, role, rmc.PASSWORD, 'host', must_change=False)
    conn.close()
    port = rmc.free_port()
    base, origin = f'http://127.0.0.1:{port}', f'http://127.0.0.1:{port + 1}'
    opener = test_access.urlopen
    test_access.urlopen = lambda request, timeout=30: opener(request, timeout=rmc.WAIT_SECONDS)

    class Person(Client):
        def call(self, method, path, payload=None, origin_=None, headers=None, **_):
            return super().call(method, path, payload, origin=origin, headers=headers)

    log = open(out / 'server.log', 'w')
    server = subprocess.Popen([sys.executable, '-m', 'ontology_poc_generator.ontology_server', '--port', str(port), '--data-dir', str(data), '--origin', origin],
                              stdout=log, stderr=subprocess.STDOUT, env=os.environ.copy())
    results, lines = [], []
    try:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError(f'the service stopped at start; see {out / "server.log"}')
            try:
                urlopen(base + '/api/auth/me', timeout=1)
                break
            except URLError as exc:
                if getattr(exc, 'code', None):
                    break
                time.sleep(0.1)
        ann, bob = Person(base), Person(base)
        for person, name in ((ann, 'ann'), (bob, 'bob')):
            status, body = person.login(name, rmc.PASSWORD)
            if status != 200:
                raise RuntimeError(f'sign-in {name}: {status} {body}')
        rmc.build_workspace(ann, bob)
        old = rmc.truths()
        cases = [(q, 'old', {'expect': expect, 'truth': old[key]}) for q, expect, key in rmc.QUESTIONS]
        cases += [(q, 'chained', {'expect': 'count', 'truth': truth}) for (q, _, _), truth in zip(CHAINED, chained_truths())]
        for question, kind, case in cases:
            for _ in range(args.repeat):
                status, body, seconds = rmc.ask(ann, question, 'steps')
                verdict = judge(case, status, body)
                results.append({'question': question, 'writes': kind, 'verdict': verdict, 'seconds': seconds, 'http': status, 'truth': case['truth'], 'got': rmc.summary(body)})
                lines.append(replies_line(question, kind, verdict, case['truth'], seconds, body))
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        log.close()
    counts = defaultdict(int)
    for r in results:
        counts[r['verdict']] += 1
    report = {'at': time.strftime('%Y-%m-%d %H:%M'), 'model': gateway.model, 'prompt': 'workspace_query_text.v2', 'counts': dict(counts), 'by_form': rmc.tally(results), 'results': results}
    (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
    (out / 'report.md').write_text(rmc.markdown(report).replace('| Form |', '| Set |'), encoding='utf-8')
    (out / 'replies.jsonl').write_text(''.join(json.dumps(line, ensure_ascii=False) + '\n' for line in lines), encoding='utf-8')
    print(rmc.markdown(report))
    return 1 if counts.get('wrong') else 0


if __name__ == '__main__':
    sys.exit(main())
