"""The results-back contract, slices 1 and 2 (card g7-stage7c, with its ontology review R-2 to R-9).

Slice 1: an optional idempotency_key on a single action request (the batch's pattern). The key is one attempt of the caller's own, scoped by
(person, token, action, key): the same key and the same request is a replay (replayed: true, the first request's own answer as the normal read path cuts it,
no second pending record, nothing charged to the waiting limit); the same key and another request is 409 idempotency_conflict; a refused call never holds the
key, and a rejected request's key answers `rejected` for ever, so a rerun is a new key. The replay is looked up after the checks of who asks, the action and
the hidden columns, never before them, and a caller who may no longer read what the first request named is answered as if the key did not exist.

Slice 2: a notice's `when`: approved (the default, and what an action without it always did), received (told when the request is waiting, with the words
"reported, not approved") or both (two runs, told apart by their trigger).

The invented plan is the order fixture of the agent-request tests: an edit action on the delivery days of an order stands for the plan row a bench reports on."""
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from unittest import mock

from ontology_poc_generator import agent_requests, api_v1, mcp_server, notices
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_access import Client
from tests.test_agent_action_requests import ACTION, FIRST, REQUESTS, SECOND, AgentRequestCase, ask, bearer

V1 = '/api/v1/actions/request'
OTHER_ACTION = {'name': 'set_quantity', 'type': 'order', 'properties': ['数量'], 'description': 'the quantity agreed again'}
NOTIFY = '/api/workspace/actions/notify'
ACTION_URL = '/api/workspace/actions/' + quote(ACTION['name'])
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'sdk' / 'python'))


def answer(status_body):
    """The body of a call, whichever route made it: /api/v1 wraps the data in an envelope."""
    status, body = status_body
    return status, (body['data'] if status == 200 and isinstance(body, dict) and 'data' in body else body.get('error') if isinstance(body, dict) and isinstance(body.get('error'), dict) else body)


class ResultsCase(AgentRequestCase):
    def sqlite(self, out):
        return sqlite3.connect(out / 'workspace.sqlite')

    def pending(self, out):
        conn = self.sqlite(out)
        try:
            return conn.execute("SELECT COUNT(*) FROM action_record WHERE state = 'pending'").fetchone()[0]
        finally:
            conn.close()

    def lines(self, team, outcome=None):
        got = self.log(team['bob'])
        return [line for line in got if outcome is None or line['outcome'] == outcome]

    def second_action(self, team):
        self.assertEqual(team['ann'].post('/api/workspace/actions', OTHER_ACTION)[0], 200)
        shown = team['bob'].get('/api/workspace/actions/' + quote(OTHER_ACTION['name']))[1]
        self.assertEqual(team['bob'].post('/api/workspace/actions/confirm', {'id': OTHER_ACTION['name'], 'version': shown['version']})[0], 200)

    def decide(self, team, record, decision='approve', note=None):
        return team['bob'].post('/api/workspace/actions/decide', {'id': record, 'decision': decision, **({'note': note} if note else {})})


class ReplayTests(ResultsCase):
    def test_the_same_key_and_request_is_a_replay_of_the_first_and_makes_no_second_record(self):
        with self.service() as (base, out):
            team = self.ready(base)
            status, first = self.request(team, ask(idempotency_key='RUN-1#1'))
            self.assertEqual((status, first['state']), (200, 'waiting'), first)
            self.assertNotIn('replayed', first)
            status, again = self.request(team, ask(idempotency_key='RUN-1#1'))
            self.assertEqual(status, 200, again)
            self.assertEqual((again['replayed'], again['record'], again['request'], again['state']), (True, first['record'], first['request'], 'waiting'))
            self.assertEqual(self.pending(out), 1)
            self.assertEqual([line['outcome'] for line in self.lines(team)], ['replayed', 'waiting'])
            # no key: as before, two records for the same object
            self.assertEqual(self.request(team, ask())[0], 200)
            self.assertEqual(self.request(team, ask())[0], 200)
            self.assertEqual(self.pending(out), 3)

    def test_a_replay_after_approval_answers_approved_and_writes_nothing_new(self):
        with self.service() as (base, out):
            team = self.ready(base)
            first = self.request(team, ask(idempotency_key='RUN-2#1'))[1]
            self.assertEqual(self.decide(team, first['record'])[1]['state'], 'approved')
            written = self.version(out)
            for path in (REQUESTS, '/api/workspace/actions/submit', V1):   # the plain submit of a token is the same request
                status, body = answer(self.request(team, ask(idempotency_key='RUN-2#1'), path=path))
                self.assertEqual(status, 200, (path, body))
                self.assertEqual((body['replayed'], body['record'], body['state']), (True, first['record'], 'approved'), (path, body))
            self.assertEqual((self.version(out), self.pending(out)), (written, 0))
            # without the key the repeat is the refusal it always was
            self.assertEqual(self.request(team, ask())[1].get('code'), 'nothing_to_change')

    def test_the_same_key_with_another_request_is_a_conflict_that_is_kept_and_holds_nothing(self):
        with self.service() as (base, out):
            team = self.ready(base)
            first = self.request(team, ask(idempotency_key='RUN-3#1'))[1]
            status, body = self.request(team, ask(days='60', idempotency_key='RUN-3#1'))
            self.assertEqual((status, body.get('code')), (409, 'idempotency_conflict'), body)
            self.assertEqual(self.pending(out), 1)
            self.assertEqual([(l['outcome'], l['code']) for l in self.lines(team)][:1], [('refused', 'idempotency_conflict')])
            status, body = self.request(team, ask(SECOND, idempotency_key='RUN-3#1'))   # another object under the key: another request, the same conflict
            self.assertEqual((status, body.get('code')), (409, 'idempotency_conflict'), body)
            self.assertEqual(self.request(team, ask(idempotency_key='RUN-3#1'))[1]['record'], first['record'])   # the first is still what the key answers
            # both languages say it, and the English one is not the Chinese one
            zh = team['agent'].post(REQUESTS, ask(days='60', idempotency_key='RUN-3#1'), **bearer(team['tokens']['ann'], english=False))[1]
            en = self.request(team, ask(days='60', idempotency_key='RUN-3#1'))[1]
            self.assertNotEqual(zh['error'], en['error'])
            self.assertTrue(any('一' <= c <= '鿿' for c in zh['error']) and not any('一' <= c <= '鿿' for c in en['error']))

    def test_the_key_is_per_person_token_and_action_and_a_stranger_reads_nothing_of_it(self):
        with self.service() as (base, out):
            team = self.ready(base)
            self.second_action(team)
            a = self.request(team, ask(idempotency_key='K1'))[1]
            b = self.request(team, ask(idempotency_key='K1'), who='bob')[1]   # another person's token: the same text, its own request
            self.assertNotIn('replayed', b)
            self.assertNotEqual(a['record'], b['record'])
            other = {'action': OTHER_ACTION['name'], 'key': {'订单号': FIRST['订单号']}, 'params': {'数量': '7'}, 'reason': 'again', 'idempotency_key': 'K1'}
            c = self.request(team, other)   # another action under the same text: not a conflict (R-3)
            self.assertEqual(c[0], 200, c)
            self.assertNotIn('replayed', c[1])
            self.assertEqual(self.request(team, other)[1]['record'], c[1]['record'])
            self.assertEqual(self.pending(out), 3)
            # the same owner, a second token: its own request too
            second = team['ann'].post('/api/auth/tokens', {'label': 'ann second', 'scope': 'all'})[1]['token']
            d = team['agent'].post(REQUESTS, ask(idempotency_key='K1'), **bearer(second))
            self.assertEqual(d[0], 200, d)
            self.assertNotIn('replayed', d[1])
            self.assertEqual(self.pending(out), 4)

    def test_a_bad_key_is_refused_and_a_refused_call_does_not_hold_the_key(self):
        with self.service() as (base, out):
            team = self.ready(base)
            for bad in ('', ' ', 'x' * 65, 'a\nb', 5, ['a']):
                status, body = self.request(team, ask(idempotency_key=bad))
                self.assertEqual((status, body.get('code')), (400, 'idempotency_key'), (bad, body))
            self.assertEqual(self.request(team, ask(idempotency_key='x' * 64))[0], 200)
            status, body = self.request(team, ask(SECOND, days='soon', idempotency_key='K9'))   # refused for its value
            self.assertEqual((status, body.get('code')), (400, 'value'), body)
            fixed = self.request(team, ask(SECOND, idempotency_key='K9'))   # corrected, the same key goes through
            self.assertEqual((fixed[0], fixed[1]['state']), (200, 'waiting'), fixed)
            self.assertNotIn('replayed', fixed[1])

    def test_a_key_is_one_attempt_a_rejected_request_answers_rejected_and_a_new_key_is_a_new_attempt(self):
        with self.service() as (base, out):
            team = self.ready(base)
            first = self.request(team, ask(idempotency_key='CUBE-0412#1'))[1]
            self.assertEqual(self.decide(team, first['record'], 'reject', note='retest')[1]['state'], 'rejected')
            again = self.request(team, ask(idempotency_key='CUBE-0412#1'))[1]
            self.assertEqual((again['replayed'], again['record'], again['state']), (True, first['record'], 'rejected'))
            self.assertEqual(self.pending(out), 0)
            retry = self.request(team, ask(idempotency_key='CUBE-0412#2'))[1]
            self.assertEqual(retry['state'], 'waiting')
            self.assertNotEqual(retry['record'], first['record'])
            self.assertNotIn('replayed', retry)
            # withdrawn is the same
            self.assertEqual(team['ann'].post('/api/workspace/actions/withdraw', {'id': retry['record']})[1]['state'], 'withdrawn')
            self.assertEqual(self.request(team, ask(idempotency_key='CUBE-0412#2'))[1]['state'], 'withdrawn')

    def test_twelve_sends_at_once_under_one_key_through_both_routes_make_one_record(self):
        with self.service() as (base, out):
            team = self.ready(base)
            paths = [REQUESTS if i % 2 else '/api/workspace/actions/submit' for i in range(12)]
            with ThreadPoolExecutor(max_workers=12) as pool:
                got = list(pool.map(lambda i: Client(base).post(paths[i], ask(idempotency_key='RACE'), **bearer(team['tokens']['ann'])), range(12)))
            self.assertEqual([s for s, _ in got], [200] * 12, got)
            self.assertEqual(len({b['record'] for _, b in got}), 1)
            self.assertEqual(sum(1 for _, b in got if b.get('replayed')), 11)
            self.assertEqual(self.pending(out), 1)
            self.assertEqual(sorted((l['outcome'] for l in self.lines(team))), ['replayed'] * 11 + ['waiting'])

    def test_a_replay_is_not_charged_to_the_waiting_limit(self):
        with self.service() as (base, out):
            team = self.ready(base)
            self.assertEqual(team['admin'].post('/api/settings', {'agent_requests_waiting': 1})[0], 200)
            self.assertEqual(self.request(team, ask(idempotency_key='A'))[0], 200)
            for _ in range(3):
                self.assertEqual(self.request(team, ask(idempotency_key='A'))[1]['replayed'], True)
            status, body = self.request(team, ask(SECOND, idempotency_key='B'))
            self.assertEqual((status, body.get('code')), (429, 'rate_limit'), body)

    def test_the_replay_still_meets_the_checks_of_who_asks_and_of_the_action(self):
        with self.service() as (base, out):
            team = self.ready(base)
            admin = team['admin']
            self.request(team, ask(idempotency_key='R'))
            status, body = self.request(team, ask(idempotency_key='R'))   # a request that waits is answered from its receipt
            self.assertEqual((status, body.get('replayed')), (200, True), body)
            # a column the owner may no longer name: refused as the request would be
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)
            status, body = self.request(team, ask(idempotency_key='R', params={'交付天数': '45', '金额': '1'}))   # a column kept from her: refused as without a key
            self.assertEqual((status, body.get('code')), (403, 'hidden_column'), body)

    def test_a_replay_is_read_as_the_reader_may_read_it_after_a_column_or_a_row_was_taken_away(self):
        with self.service() as (base, out):
            team = self.ready(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            other = {'action': ACTION['name'], 'key': {'订单号': FIRST['订单号']}, 'params': {'交付天数': '45'}, 'idempotency_key': 'Q'}
            first = self.request(team, other)[1]
            self.assertEqual(self.decide(team, first['record'], note='delivery 45 days, amount 巨额')[1]['state'], 'approved')
            seen = team['agent'].get(f'{REQUESTS}/{first["request"]}', **bearer(team['tokens']['ann']))[1]
            self.assertEqual(seen['note'], 'delivery 45 days, amount 巨额')
            # the owner loses the column the request wrote: the replay shows what the log shows her now, and no note or reason that might quote it
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)
            replay = self.request(team, other)[1]
            read = team['agent'].get(f'{REQUESTS}/{first["request"]}', **bearer(team['tokens']['ann']))[1]
            self.assertTrue(replay['replayed'])
            for field in ('id', 'record', 'state', 'inputs', 'note', 'why', 'reason', 'approver', 'values_hidden'):
                self.assertEqual(replay[field], read[field], field)
            self.assertIsNone(replay['note'])
            self.assertEqual(replay['request'], first['request'])
            # the row is taken from her by a row rule: the replay is what a new key would get (no such object, to her), not a receipt of a row she cannot read
            rule = [{'column': '客户编号', 'value': SECOND['客户编号'], 'user_ids': [self.user_id(admin, 'ann')]}, {'user_ids': [self.user_id(admin, 'bob')]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rule})[0], 200)
            replay = self.request(team, other)
            fresh = self.request(team, {**other, 'idempotency_key': 'never-used'})
            self.assertEqual((replay[0], replay[1].get('code'), replay[1].get('error')), (fresh[0], fresh[1].get('code'), fresh[1].get('error')), (replay, fresh))
            self.assertEqual(replay[0], 404)

    def test_the_hash_reads_a_key_as_the_object_lookup_does(self):
        same = agent_requests._request_hash('objaction:a', {'订单号': '3'}, {'x': '1'}, 'why')
        self.assertEqual(same, agent_requests._request_hash('objaction:a', {'订单号': '3.00'}, {'x': '1'}, 'why'))   # D-4: 3 and 3.00 are one object
        self.assertNotEqual(same, agent_requests._request_hash('objaction:a', {'订单号': '3'}, {'x': '2'}, 'why'))
        self.assertNotEqual(same, agent_requests._request_hash('objaction:b', {'订单号': '3'}, {'x': '1'}, 'why'))
        self.assertNotEqual(same, agent_requests._request_hash('objaction:a', {'订单号': '3'}, {'x': '1'}, 'other'))

    def test_a_workspace_made_before_the_key_opens_gains_the_columns_and_reports_once(self):
        conn = open_workspace(':memory:')
        try:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('''CREATE TABLE agent_request (
                id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, op TEXT NOT NULL CHECK (op IN ('submit', 'undo')), token_id INTEGER, token_label TEXT, user_id INTEGER, who TEXT,
                profile TEXT, profile_name TEXT, profile_version INTEGER, action TEXT, action_id TEXT, type_id TEXT, inputs_json TEXT NOT NULL,
                outcome TEXT NOT NULL CHECK (outcome IN ('waiting', 'refused', 'replayed')), code TEXT, reason TEXT, status INTEGER, record_id INTEGER, batch_id INTEGER)''')
            conn.execute("INSERT INTO agent_request(at, op, inputs_json, outcome) VALUES ('2026-01-01', 'submit', '{}', 'waiting')")
            conn.execute('COMMIT')
            self.assertIsNone(agent_requests._held(conn, {'token_id': 1, 'user_id': 1, 'action_id': 'a'}, 'k'))   # read before any write: nothing to find, no error
            conn.execute('BEGIN IMMEDIATE')
            agent_requests._tables(conn)
            conn.execute('COMMIT')
            columns = {r[1] for r in conn.execute('PRAGMA table_info(agent_request)')}
            self.assertLessEqual({'idempotency_key', 'request_hash'}, columns)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM agent_request').fetchone()[0], 1)   # the old line is kept
        finally:
            conn.close()


class SurfaceTests(ResultsCase):
    def test_mcp_takes_the_key_and_says_replayed(self):
        with self.service() as (base, out):
            team = self.ready(base)
            service = mcp_server.LocalService(base, token=team['tokens']['ann'])

            def call(arguments):
                return mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'request_action', 'arguments': arguments}}, service)['result']
            args = {'action': ACTION['name'], 'key': {'订单号': FIRST['订单号']}, 'params': {'交付天数': '45'}, 'idempotency_key': 'M1'}
            first, again = call(args)['structuredContent'], call(args)['structuredContent']
            self.assertEqual((first['state'], again['replayed'], again['record']), ('waiting', True, first['record']))
            conflict = call({**args, 'params': {'交付天数': '46'}})['structuredContent']
            self.assertEqual((conflict['state'], conflict['code']), ('refused', 'idempotency_conflict'))
            props = next(t for t in mcp_server.TOOLS if t['name'] == 'request_action')['inputSchema']['properties']
            self.assertIn('idempotency_key', props)

    def test_the_sdk_takes_the_key_and_the_answer_says_replayed(self):
        import ontopoc_client
        with self.service() as (base, out):
            team = self.ready(base)
            client = ontopoc_client.Client(base, token=team['tokens']['ann'])
            first = client.actions.request(ACTION['name'], {'订单号': FIRST['订单号']}, {'交付天数': '45'}, reason='sdk', idempotency_key='S1')
            again = client.actions.request(ACTION['name'], {'订单号': FIRST['订单号']}, {'交付天数': '45'}, reason='sdk', idempotency_key='S1')
            self.assertEqual((first['state'], again['replayed'], again['record']), ('waiting', True, first['record']))
            self.assertNotIn('replayed', first)
            with self.assertRaises(ontopoc_client.Refused) as no:
                client.actions.request(ACTION['name'], {'订单号': FIRST['订单号']}, {'交付天数': '46'}, reason='sdk', idempotency_key='S1')
            self.assertEqual(no.exception.code, 'idempotency_conflict')
            plain = client.actions.request(ACTION['name'], {'订单号': SECOND['订单号']}, {'交付天数': '45'})   # no key: as before
            self.assertNotIn('replayed', plain)

    def test_the_contract_names_the_field_and_says_what_a_key_is(self):
        doc = api_v1.openapi()
        field = doc['components']['schemas']['ActionRequest']['properties']['idempotency_key']
        self.assertEqual(field['type'], 'string')
        for words in ('ATTEMPT', 'rejected', 'replayed'):
            self.assertIn(words, field['description'])
        self.assertEqual(doc['components']['schemas']['ActionRequestData']['properties']['replayed'], {'type': 'boolean'})
        self.assertNotIn('idempotency_key', doc['components']['schemas']['ActionRequest'].get('required', []))
        for name in ('API.md', 'API.zh.md'):
            text = (Path(__file__).resolve().parents[1] / 'docs' / name).read_text(encoding='utf-8')
            self.assertIn('idempotency_key', text, name)
            self.assertIn('replayed', text, name)


def notified(out):
    conn = sqlite3.connect(out / 'workspace.sqlite')
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'notify_run'").fetchone():
            return []
        return conn.execute("SELECT trigger, outcome, record_id FROM notify_run WHERE kind = 'action' ORDER BY id").fetchall()
    finally:
        conn.close()


class ReceivedNoticeTests(ResultsCase):
    def setup_notice(self, team, when=None, recipients=('vera', 'root'), conditions=(), template=None, channel='in_app', **more):
        admin = team['admin']
        ids = [self.user_id(admin, name) for name in recipients]
        payload = {'action': ACTION['name'], 'recipients': [{'kind': 'people', 'user_ids': ids}], 'channel': channel, 'conditions': list(conditions), **more}
        if when is not None:
            payload['when'] = when
        if template is not None:
            payload['template'] = template
        status, body = team['ann'].post(NOTIFY, payload)
        self.assertEqual(status, 200, body)
        return body

    def told(self, client):
        return client.get('/api/workspace/notices', headers={'Accept-Language': 'en'})[1]['notices']

    def test_without_when_nobody_is_told_at_receipt_and_the_setting_reads_back_as_approved(self):
        with self.service() as (base, out):
            team = self.ready(base)
            said = self.setup_notice(team)
            self.assertEqual(said['when'], 'approved')
            self.assertEqual(team['ann'].get(ACTION_URL)[1]['notify']['when'], 'approved')
            record = self.request(team, ask())[1]['record']
            self.assertEqual((self.told(team['vera']), notified(out)), ([], []))   # as pinned on main: no run at receipt
            self.decide(team, record)
            self.assertEqual([t for t, _, _ in notified(out)], ['approved'])
            self.assertEqual(len(self.told(team['vera'])), 1)
            conn = self.sqlite(out)
            try:   # the stored setting of an action that never said when keeps its bytes
                stored = conn.execute('SELECT spec_json FROM action_notify').fetchone()[0]
            finally:
                conn.close()
            self.assertNotIn('when', json.loads(stored))

    def test_when_is_checked_and_a_save_that_does_not_send_it_keeps_the_one_on_file(self):
        with self.service() as (base, out):
            team = self.ready(base)
            for bad in ('later', 'Received', '', None, 3, ['received']):
                status, body = team['ann'].post(NOTIFY, {'action': ACTION['name'], 'recipients': [], 'when': bad})
                self.assertEqual(status, 400, (bad, body))
            self.setup_notice(team, when='received')
            both = [self.user_id(team['admin'], n) for n in ('vera', 'root')]
            status, body = team['ann'].post(NOTIFY, {'action': ACTION['name'], 'recipients': [{'kind': 'people', 'user_ids': both}], 'channel': 'in_app'})
            self.assertEqual((status, body['when']), (200, 'received'), body)   # the page before `when` saves the rest and leaves it
            log = [e for e in team['ann'].get(ACTION_URL)[1]['log'] if e['change'] == 'notify_changed']
            self.assertEqual(len(log), 1)
            self.assertIn('收到请求时', json.dumps(log[0], ensure_ascii=False))   # a change of when is in the action's log like the other notice changes

    def test_received_tells_at_receipt_in_words_that_say_reported_and_not_approved_and_the_approval_tells_nobody_again(self):
        with self.service() as (base, out):
            team = self.ready(base)
            self.setup_notice(team, when='received', recipients=('vera', 'root', 'ann'))
            first = self.request(team, ask(idempotency_key='N1'))[1]
            [note] = self.told(team['vera'])
            self.assertEqual(note['record'], first['record'])
            self.assertIn('not approved', note['text'])
            self.assertIn('reported', note['text'])
            self.assertIn('ann agent', note['text'])   # who reported, by the token's label
            self.assertEqual(note['state'], 'pending')   # the notice carries the record's state as it is now (R-8)
            self.assertEqual([(t, o) for t, o, _ in notified(out)], [('received', 'sent')])
            self.assertEqual(len(self.told(team['admin'])), 1)
            self.assertEqual(self.told(team['ann']), [])   # the owner of the token is not told of what their own token reported: skipped as the approver is
            conn = self.sqlite(out)
            try:
                self.assertEqual(conn.execute("SELECT reason FROM notify_delivery WHERE user_id = ? AND outcome = 'skipped'", (self.user_id(team['admin'], 'ann'),)).fetchall(), [('approver',)])
            finally:
                conn.close()
            self.request(team, ask(idempotency_key='N1'))   # a replay tells nobody
            self.assertEqual(len(notified(out)), 1)
            self.assertEqual(len(self.told(team['vera'])), 1)
            self.decide(team, first['record'])
            self.assertEqual(len(notified(out)), 1)   # `received` alone: the approval is not told
            self.assertEqual(self.told(team['vera'])[0]['state'], 'approved')   # a later decision is on the same line

    def test_both_makes_two_runs_told_apart_by_their_trigger_and_two_notices_that_say_two_things(self):
        with self.service() as (base, out):
            team = self.ready(base)
            self.setup_notice(team, when='both')
            first = self.request(team, ask())[1]
            self.decide(team, first['record'])
            self.assertEqual([t for t, _, _ in notified(out)], ['received', 'approved'])
            texts = [n['text'] for n in self.told(team['vera'])]
            self.assertEqual(len(texts), 2)
            self.assertTrue(any('not approved' in t for t in texts) and any('not approved' not in t for t in texts))
            runs = team['ann'].get(ACTION_URL)[1]['notify']['runs']
            self.assertEqual(sorted(r['trigger'] for r in runs), ['approved', 'received'])

    def test_a_condition_on_the_reported_value_decides_at_receipt(self):
        with self.service() as (base, out):
            team = self.ready(base)
            self.setup_notice(team, when='received', conditions=[{'column': '交付天数', 'op': 'lt', 'value': '30'}])
            self.request(team, ask(FIRST, days='27'))
            self.request(team, ask(SECOND, days='99'))
            self.assertEqual([(t, o) for t, o, _ in notified(out)], [('received', 'sent'), ('received', 'condition_false')])
            self.assertEqual(len(self.told(team['vera'])), 1)

    def test_a_recipient_who_may_not_read_the_row_is_skipped_at_receipt_and_the_run_is_not_there_for_a_reader_limited_the_same_way(self):
        with self.service() as (base, out):
            team = self.ready(base)
            admin = team['admin']
            self.setup_notice(team, when='received', recipients=('vera', 'bob', 'root'))
            vera, bob = self.user_id(admin, 'vera'), self.user_id(admin, 'bob')
            rule = [{'column': '客户编号', 'value': SECOND['客户编号'], 'user_ids': [vera, bob]}, {'user_ids': [self.user_id(admin, 'ann'), self.user_id(admin, 'root')]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rule})[0], 200)
            self.assertEqual(self.request(team, ask(days='45'))[0], 200)   # FIRST's customer is not the one they may read
            self.assertEqual((self.told(team['vera']), self.told(team['bob'])), ([], []))
            self.assertEqual(len(self.told(admin)), 1)
            conn = self.sqlite(out)
            try:
                reasons = dict(conn.execute("SELECT user_id, reason FROM notify_delivery WHERE outcome = 'skipped'").fetchall())
            finally:
                conn.close()
            self.assertEqual(reasons, {vera: 'no_access', bob: 'no_access'})
            # what the limited builder reads of the action's runs is what they would read if the row did not exist: none; the admin reads the run
            self.assertEqual(team['bob'].get(ACTION_URL)[1]['notify']['runs'], [])
            self.assertEqual([r['trigger'] for r in admin.get(ACTION_URL)[1]['notify']['runs']], ['received'])

    def test_a_recipient_kept_from_a_column_the_notice_quotes_is_skipped_at_receipt(self):
        with self.service() as (base, out):
            team = self.ready(base)
            admin = team['admin']
            self.setup_notice(team, when='received', recipients=('vera', 'root'))
            vera = self.user_id(admin, 'vera')
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '交付天数', 'visible_to': [self.user_id(admin, n) for n in ('root', 'ann', 'bob')]})[0], 200)
            self.assertEqual(self.request(team, ask(days='45'))[0], 200)
            self.assertEqual(self.told(team['vera']), [])
            self.assertEqual(len(self.told(admin)), 1)
            conn = self.sqlite(out)
            try:
                self.assertEqual(conn.execute("SELECT user_id, reason FROM notify_delivery WHERE outcome = 'skipped'").fetchall(), [(vera, 'no_access')])
            finally:
                conn.close()

    def test_a_notice_of_one_run_is_read_by_its_own_columns_not_the_other_runs(self):
        template = {'subject': 'Order {{订单号}}', 'body': 'Amount: [{{金额}}]'}
        with self.service() as (base, out):
            team = self.ready(base)
            admin = team['admin']
            vera = self.user_id(admin, 'vera')
            ann, bob, root = (self.user_id(admin, n) for n in ('ann', 'bob', 'root'))
            self.setup_notice(team, when='both', recipients=('vera',), template=template)
            kept = lambda who: admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': who})
            self.assertEqual(kept([ann, bob, root])[0], 200)   # Vera may not read the amount at receipt: blank in her text, not named
            first = self.request(team, ask())[1]
            self.assertEqual(kept([ann, bob, root, vera])[0], 200)   # and may at approval
            self.decide(team, first['record'])
            self.assertEqual(len(self.told(team['vera'])), 2)
            self.assertEqual(kept([ann, bob, root])[0], 200)   # taken again: the approval's notice quotes the amount and goes; the receipt's quoted none and stays
            [left] = self.told(team['vera'])
            self.assertIn('not approved', left['text'])
            self.assertEqual(left['state'], 'approved')

    def test_a_request_the_waiting_limit_refuses_tells_nobody(self):
        with self.service() as (base, out):
            team = self.ready(base)
            self.setup_notice(team, when='received')
            self.assertEqual(team['admin'].post('/api/settings', {'agent_requests_waiting': 1})[0], 200)
            self.assertEqual(self.request(team, ask())[0], 200)
            self.assertEqual(self.request(team, ask(SECOND))[0], 429)
            self.assertEqual(len(notified(out)), 1)
            self.assertEqual(len(self.told(team['vera'])), 1)


class ReviewNotesTests(ResultsCase):
    """The reviewers' notes on the first build: a fixed line a template cannot remove, wording that stays true after a decision, a clean 400 for a key that is not
    text, a notice that fails never loses the report, and the e-mail counts of the two runs."""

    def notice_setup(self, team, **more):
        return ReceivedNoticeTests.setup_notice(self, team, **more)

    told = ReceivedNoticeTests.told

    def test_a_template_cannot_hide_that_a_notice_at_receipt_is_reported_and_not_approved(self):
        from tests.test_notify_more import SECRET, Sink
        template = {'subject': 'Order {{订单号}}', 'body': 'Approved: the delivery is now 45 days.'}
        with Sink() as sink, self.service() as (base, out):
            team = self.ready(base)
            admin = team['admin']
            self.assertEqual(admin.post('/api/users/update', {'id': self.user_id(admin, 'vera'), 'attrs': {'email': 'vera@example.test'}})[0], 200)
            self.assertEqual(admin.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': sink.port, 'from_address': 'ontopoc@example.test', 'tls': 'none',
                                                                   'username': 'mailer', 'password': SECRET}})[0], 200)
            self.notice_setup(team, when='both', recipients=('vera',), template=template, channel='both')
            first = self.request(team, ask())[1]
            en = team['vera'].get('/api/workspace/notices', headers={'Accept-Language': 'en'})[1]['notices'][0]['text']
            self.assertIn('Reported, not approved when it was reported', en)
            self.assertLess(en.index('Reported, not approved when it was reported'), en.index('Approved: the delivery'))   # first, before what the template says
            conn = self.sqlite(out)
            try:   # the queued e-mail's plain text carries it too, ahead of the template's body
                [(plain,)] = conn.execute("SELECT d.text FROM notify_delivery d JOIN notify_run r ON r.id = d.run_id WHERE d.channel = 'email' AND r.trigger = 'received'").fetchall()
            finally:
                conn.close()
            self.assertIn('Reported, not approved when it was reported', plain)
            self.assertLess(plain.index('Reported, not approved when it was reported'), plain.index('Approved: the delivery'))
            again = team['agent'].post(REQUESTS, ask(SECOND), **bearer(team['tokens']['ann'], english=False))   # a template is written in the language of the call that made it
            self.assertEqual(again[0], 200, again)
            self.assertIn('已报告，报告时还没批准', team['vera'].get('/api/workspace/notices')[1]['notices'][0]['text'])
            self.decide(team, first['record'])
            texts = [n['text'] for n in self.told(team['vera'])]
            self.assertEqual(sum('Reported, not approved when it was reported' in t for t in texts), 1)   # the approval's notice carries no such line

    def test_the_wording_at_receipt_stays_true_after_a_decision(self):
        with self.service() as (base, out):
            team = self.ready(base)
            self.notice_setup(team, when='received', recipients=('vera',))
            first = self.request(team, ask())[1]
            self.decide(team, first['record'])
            [note] = self.told(team['vera'])
            self.assertEqual(note['state'], 'approved')
            self.assertNotIn('not approved yet', note['text'])
            self.assertIn('not approved when reported', note['text'])

    def test_a_key_that_is_not_text_is_a_clean_400_and_the_call_is_kept(self):
        with self.service() as (base, out):
            team = self.ready(base)
            status, body = self.request(team, ask(idempotency_key='a\ud800b'))
            self.assertEqual((status, body.get('code')), (400, 'idempotency_key'), body)
            self.assertNotIn('codec', body['error'])
            self.assertEqual(self.lines(team)[0]['code'], 'idempotency_key')
            status, body = self.request(team, ask(SECOND, reason='x\ud800', idempotency_key='ok'))   # the other fields of the route: never a codec message either
            self.assertNotIn('codec', json.dumps(body))

    def test_a_notice_that_fails_at_receipt_does_not_lose_the_report_and_is_recorded(self):
        with self.service() as (base, out):
            team = self.ready(base)
            self.notice_setup(team, when='received', recipients=('vera',))
            real = notices.send

            def broken(*args, **kwargs):
                real(*args, **kwargs)
                raise RuntimeError('mail layer down')
            with mock.patch.object(notices, 'send', broken):
                status, body = self.request(team, ask(idempotency_key='F1'))
            self.assertEqual((status, body['state']), (200, 'waiting'), body)
            self.assertEqual(self.pending(out), 1)
            self.assertEqual(self.told(team['vera']), [])   # what the failed run wrote is gone
            self.assertEqual([(t, o) for t, o, _ in notified(out)], [('received', 'not_evaluated')])   # and the failure is a run of its own, as a notice that could not be worked out is
            conn = self.sqlite(out)
            try:
                self.assertNotIn('mail layer down', conn.execute('SELECT COALESCE(reason, "") FROM notify_run').fetchone()[0])   # no internals in the record
            finally:
                conn.close()
            self.assertEqual(self.request(team, ask(idempotency_key='F1'))[1]['record'], body['record'])   # and the retry is the replay it should be

    def test_the_email_counts_of_a_record_are_those_of_each_run(self):
        from tests.test_notify_more import SECRET, Sink
        for when, at_receipt, at_approval in (('received', 1, 0), ('both', 1, 1), ('approved', 0, 1)):
            with Sink() as sink, self.service() as (base, out):
                team = self.ready(base)
                admin = team['admin']
                self.assertEqual(admin.post('/api/users/update', {'id': self.user_id(admin, 'vera'), 'attrs': {'email': 'vera@example.test'}})[0], 200)
                self.assertEqual(admin.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': sink.port, 'from_address': 'ontopoc@example.test', 'tls': 'none',
                                                                       'username': 'mailer', 'password': SECRET}})[0], 200)
                self.notice_setup(team, when=when, recipients=('vera',), channel='email')
                first = self.request(team, ask())[1]
                conn = self.sqlite(out)
                try:
                    made = lambda: conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'notify_delivery'").fetchone() is not None
                    count = lambda trigger: conn.execute("SELECT COUNT(*) FROM notify_delivery d JOIN notify_run r ON r.id = d.run_id WHERE d.channel = 'email' AND r.trigger = ?", (trigger,)).fetchone()[0] if made() else 0
                    self.assertEqual(count('received'), at_receipt, when)
                    answer = self.decide(team, first['record'])[1]
                    self.assertEqual(answer.get('email_queued'), at_approval, (when, answer))   # the approval says what its own run queued, not the receipt's
                    self.assertEqual(count('approved'), at_approval, when)
                finally:
                    conn.close()

    def test_the_fixed_line_is_in_the_plain_text_the_html_and_the_in_app_text_of_an_e_mail_notice(self):
        from tests.test_notify_more import SECRET, Sink
        template = {'subject': 'S {{订单号}}', 'body': 'B {{交付天数}}'}
        with Sink() as sink, self.service() as (base, out):
            team = self.ready(base)
            admin = team['admin']
            self.assertEqual(admin.post('/api/users/update', {'id': self.user_id(admin, 'vera'), 'attrs': {'email': 'vera@example.test'}})[0], 200)
            self.assertEqual(admin.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': sink.port, 'from_address': 'ontopoc@example.test', 'tls': 'none',
                                                                   'username': 'mailer', 'password': SECRET}})[0], 200)
            self.notice_setup(team, when='received', recipients=('vera',), channel='both', template=template)
            self.assertEqual(self.request(team, ask(days='45'))[0], 200)
            conn = self.sqlite(out)
            try:
                text, html = conn.execute("SELECT text, html FROM notify_delivery WHERE channel = 'email'").fetchone()
                in_app = conn.execute("SELECT text FROM notice").fetchone()[0]
            finally:
                conn.close()
            line = 'Reported, not approved when it was reported'
            for where, body in (('plain text', text), ('html', html), ('in-app', in_app)):
                self.assertIn(line, body, where)
                self.assertIn('B 45', body, where)

    def test_a_deeply_nested_request_is_never_a_500_and_a_reason_is_taken_as_before(self):
        import urllib.error
        import urllib.request
        with self.service() as (base, out):
            team = self.ready(base)

            def raw(depth, **part):   # too deep for the test client to encode or read back: sent as text, the log read from the file
                nest = '[' * depth + ']' * depth
                head = json.dumps({'action': ACTION['name'], 'key': {'订单号': FIRST['订单号']}})[:-1]
                body = head + ', ' + ', '.join(f'"{k}": {v.replace("NEST", nest)}' for k, v in part.items()) + '}'
                call = urllib.request.Request(base + REQUESTS, data=body.encode(), method='POST',
                                              headers={'Authorization': f'Bearer {team["tokens"]["ann"]}', 'Content-Type': 'application/json', 'Accept-Language': 'en'})
                try:
                    with urllib.request.urlopen(call) as got:
                        return got.status
                except urllib.error.HTTPError as exc:
                    return exc.code
            conn = self.sqlite(out)
            try:
                kept = lambda: conn.execute("SELECT COUNT(*) FROM agent_request WHERE outcome = 'refused'").fetchone()[0] if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'agent_request'").fetchone() else 0
                for depth in (300, 900):   # what the route read before: a value that is not a number or text is refused and kept; a reason is taken
                    before = kept()
                    self.assertEqual(raw(depth, params='{"交付天数": NEST}'), 400, depth)
                    self.assertEqual(kept(), before + 1, depth)
                    self.assertEqual(raw(depth, params='{"交付天数": "4%d"}' % (depth % 10), reason='NEST'), 200, depth)
                self.assertIn(raw(1000, params='{"交付天数": NEST}'), (400,))   # deeper than the reader takes: still an answer, never a dropped connection
                self.assertIn(raw(1000, params='{"交付天数": "46"}', reason='NEST'), (200, 400))
            finally:
                conn.close()
