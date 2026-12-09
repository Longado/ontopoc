"""Every write leaves a line in the workspace log naming who did it (V6): the D-2 world (tests/test_every_route_twice.build_state) is built through the real
service with each POST recorded, plus the writes it does not make and a token's writes; each POST that writes (POST_CLASSES' WRITES, its previews and trials
set aside) must add at least one line with the actor's account id, and with a token also the token's id and the caller's address. NOT_LOGGED names the
routes that write elsewhere and leave no line, each with its reason; NOT_DRIVEN the write patterns no call here reaches, each with its reason."""
import functools
import re
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import accounts
from tests import test_every_route_twice as d2
from tests.test_access import Client

# a POST path that matches a WRITES pattern but only reads, previews or tries (POST_CLASSES: DRAFT, RUN_TWICE)
READS = re.compile(r'.*/(preview|reach|key-check|suggest|meanings-draft|trial|shape|expression|draw|summary|columns|review|format-guess|check|debug|explain|parse|draft|state|label|clear-cache)$')
NOT_LOGGED = {   # POST pattern -> why a write there leaves no log line
    '/api/workspace/notices/read': "one's own notices marked read: nothing of the team's changes (access.NO_CAP)",
}
MODEL = 'asks the model, which the fake model here does not answer in that shape'
NOT_DRIVEN = {   # POST pattern -> why no call here reaches it (a limit of this sweep: these are not shown to log)
    '/api/workspace/rule-items/draft': MODEL + ' (rule_drafter)',
    '/api/workspace/case-sets/draft': MODEL + ' (case_drafter)',
    '/api/workspace/assistant/turns(/[0-9]+/(outcome|delete))?': MODEL + ' (assistant_history)',
    '/api/workspace/types/derived/ai(/(update|draw|label|review|recompute))?': MODEL + ' (ai_properties)',
    '/api/workspace/case-check/run': 'needs a case set, which the case drafter makes with the model (case_check)',
    '/api/workspace/questions-queue/rule': 'needs a judgement call, which a drafted rule item with two readings makes (question_queue)',
    '/api/workspace/case-templates(/(update|confirm))?': "needs a lab's template workbook (case_template)",
    '/api/workspace/datasets/own': 'needs columns the model wrote (workspace_datasets.own_words)',
    '/api/workspace/datasets/own/confirm': 'needs columns the model wrote (workspace_datasets.confirm_own)',
    '/api/workspace/types/dbt-import': 'needs a dbt manifest (dbt_import)',
    '/api/workspace/agent-requests': 'reached only as a refusal (409: the action waits for a second person); its record is in agent_request',
    '/api/workspace/mcp-servers(/(update|delete|test))?': 'reaches an outside MCP server, whose host must be on the allow list (outside_mcp)',
    '/api/workspace/writeback(/(preview|test|resend))?': 'sends to an outside host (writeback)',
    '/api/workspace/sources/(pull|refresh)': 'reads an outside database (workspace_sources)',
    '/api/workspace/sources(/(update|delete|test))?': 'registers an outside database (workspace_sources)',
    '/api/ontology/library/import': 'a reference ontology from the library, not part of this world',
}


def write_patterns() -> list[str]:
    return [p for p, why in d2.POST_CLASSES.items() if d2.WRITES in why]


def pattern_of(path: str) -> str | None:
    return next((p for p in write_patterns() if re.fullmatch(p, path)), None)


@functools.lru_cache(maxsize=None)
def recorded() -> tuple[list, dict]:
    """[(path, status, actor id, token id or None, [(user_id, token_id, ip)])] for every POST the world makes, and the people's ids."""
    calls = []
    harness = d2._Harness('build')
    with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10):
        with harness.service(gateway=d2.RecordingModel(), trusted_proxies=['127.0.0.1']) as (base, out):
            team = harness.people(base, 'ann', 'bob', 'vera', 'lena', roles={'vera': 'viewer'})
            ids = {u['username']: u['id'] for u in team['admin'].get('/api/users')[1]['users']}
            who = {id(client): ids['root' if name == 'admin' else name] for name, client in team.items()}
            db = out / 'workspace.sqlite'
            last = lambda: sqlite3.connect(db).execute('SELECT coalesce(MAX(rowid), 0) FROM log').fetchone()[0]
            added = lambda since: sqlite3.connect(db).execute('SELECT user_id, token_id, ip FROM log WHERE rowid > ?', (since,)).fetchall()
            call, raw_call = Client.call, d2.raw_call

            def person(self, method, path, payload=None, origin='same', headers=None):
                since = last()
                status, body = call(self, method, path, payload, origin, headers)
                if method == 'POST':
                    calls.append((path.split('?')[0], status, who.get(id(self)), None, added(since)))
                return status, body

            def agent(base_, path, payload, headers):   # a token's POST (build_state's agent request)
                since = last()
                status, text = raw_call(base_, path, payload, headers)
                calls.append((path, status, ids['ann'], 'token', added(since)))
                return status, text
            with mock.patch.object(Client, 'call', person), mock.patch.object(d2, 'raw_call', agent):
                d2.build_state(team, 'base')
                extra_writes(team, ids)
            for name, payload in TOKEN_WRITES:
                made = team['ann'].post('/api/auth/tokens', {'label': 'sweep', 'scope': 'all'})[1]
                since = last()
                status, _ = call(Client(base), 'POST', name, payload, None, {'Authorization': f'Bearer {made["token"]}', 'X-Forwarded-For': '198.51.100.7'})
                calls.append((name, status, ids['ann'], 'token', added(since)))
    return calls, ids


TOKEN_WRITES = [('/api/workspace/type-groups', {'name': 'Swept', 'types': ['order']})]


def extra_writes(team, ids):
    """The writes build_state does not make, each once, as the person who may."""
    must, admin, ann, bob, vera = d2.must, team['admin'], team['ann'], team['bob'], team['vera']
    thread = must(vera.get('/api/workspace/ask/threads'), 'threads')['threads'][0]['id']
    must(vera.post('/api/workspace/ask/threads/delete', {'id': thread}), 'delete thread')
    notices = must(vera.get('/api/workspace/notices'), 'notices')['notices']
    must(vera.post('/api/workspace/notices/read', {'ids': [notices[0]['id']]}), 'notice read')
    watch = must(ann.get('/api/workspace/watches'), 'watches')['watches'][0]['id']
    must(vera.post('/api/workspace/watches/subscribe', {'id': watch, 'on': True}), 'subscribe')
    for name, op in (('Sent back orders', 'New'), ('Queued orders', 'Cancelled')):
        must(ann.post('/api/workspace/types/views', {'name': name, 'type': 'order', 'filters': [{'column': 'status_code', 'op': 'is_not', 'label': op}]}), name)
    views = {v['name']: v for v in must(admin.get('/api/workspace/types/order/views'), 'views')['views']}
    must(bob.post('/api/workspace/queue/send-back', {'element': 'objview:Sent back orders', 'version': views['Sent back orders']['version'], 'reason': 'twice'}), 'send back')
    queued = views['Queued orders']
    must(admin.post('/api/workspace/queue/confirm', {'element': 'objview:Queued orders', 'version': queued['version'], 'seen': queued['seen']}), 'queue confirm')
    board = must(ann.get('/api/workspace/dashboards'), 'boards')['dashboards'][0]['id']
    must(admin.post('/api/workspace/checked', {'board': board, 'component': 'all_count', 'note': 'weekly report'}), 'checked')
    must(admin.post('/api/workspace/needed', {'question': d2.QUESTION, 'expect': {'kind': 'number', 'value': 30}}), 'needed')
    listed = must(ann.get('/api/workspace/editors?kind=type&id=order'), 'edit list')
    must(ann.post('/api/workspace/editors', {'kind': 'type', 'id': 'order', 'people': [ids['bob']], 'version': listed['version']}), 'editors')
    must(admin.post('/api/workspace/column-access', {'type': 'customer', 'column': 'city', 'visible_to': [ids['ann']]}), 'column access')
    must(admin.post('/api/workspace/permissions', {'type': 'order_term', 'visible_to': [ids['ann'], ids['bob']]}), 'permissions')
    must(admin.post('/api/users', {'username': 'carl', 'display_name': 'Carl', 'role': 'viewer', 'password': 'first password 1'}), 'user')
    must(admin.post('/api/users/update', {'id': ids['lena'], 'role': 'viewer'}), 'role')
    must(admin.post('/api/users/disable', {'id': ids['lena'], 'disabled': True}), 'disable')
    must(admin.post('/api/users/reset-password', {'id': ids['lena'], 'password': 'a new password 7'}), 'reset')
    made = must(admin.post('/api/users/tokens', {'user_id': ids['ann'], 'label': 'desk'}), 'admin token')
    must(admin.post('/api/users/tokens/revoke', {'id': made['id']}), 'revoke')
    must(admin.post('/api/users/roles', {'name': 'Reader', 'base': 'viewer', 'caps': []}), 'custom role')
    shown = must(admin.get('/api/workspace/pipelines/customer_copy'), 'pipeline')
    must(admin.post('/api/workspace/pipelines/confirm', {'id': 'customer_copy', 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}}), 'confirm pipeline')
    must(admin.post('/api/workspace/schedules', {'name': 'Nightly copy', 'kind': 'pipeline', 'target': 'customer_copy', 'cadence': 'daily', 'time': '02:00', 'tz': 'UTC'}), 'schedule')


class EveryWriteLogsTests(unittest.TestCase):
    def test_every_write_route_adds_a_line_with_its_actor(self):
        calls, ids = recorded()
        unlogged, reached = {}, set()
        for path, status, actor, token, lines in calls:
            pattern = pattern_of(path)
            if pattern is None or READS.fullmatch(path) or status != 200:
                continue
            reached.add(pattern)
            own = [line for line in lines if line[0] == actor]
            if token:
                own = [line for line in own if line[1] is not None and line[2]]
            if not own:
                unlogged.setdefault(pattern, []).append(path)
        self.assertEqual(sorted(set(unlogged) - set(NOT_LOGGED)), [], unlogged)
        self.assertEqual(sorted(set(write_patterns()) - reached - set(NOT_DRIVEN)), [])
        self.assertLessEqual(len(NOT_LOGGED), 5)

    def test_a_tokens_write_keeps_its_id_and_address(self):
        calls, _ = recorded()
        mine = [lines for path, status, _, token, lines in calls if token and path == '/api/workspace/type-groups' and status == 200]
        self.assertTrue(mine and all(any(line[1] is not None and line[2] == '198.51.100.7' for line in lines) for lines in mine))


if __name__ == '__main__':
    unittest.main()
