"""A16: an agent submits an action request over MCP into the approval queue. A token's request is a pending record like a person's submission, checked the
same way; it never runs, writes a row or queues a write-back until a person signed in on the page approves it, and neither the token nor the person who owns
it may approve it. The token's scope and the agent profile it asks through (if any) limit which actions it may request; a column the requester may not read
cannot be referenced; at most N requests of one token wait at once (N is a setting). Every call, refused or not, is a line of an append-only log (who or which
token, through which profile, when, the inputs, the outcome and the approver) that outlives the action, is read in full by builders and admins (values of a
column or a row kept from the reader left out), and by a token only for its own calls."""
import json
import sqlite3
from urllib.parse import quote

from ontology_poc_generator import access, agent_requests, mcp_server
from tests.test_access import Client
from tests.test_derived_properties import CUSTOMER, DerivedTestCase, ORDER
from tests.test_explorer import ORDERS

ACTION = {'name': 'set_days', 'type': 'order', 'properties': ['交付天数'], 'description': 'delivery days agreed again with the customer'}
REQUESTS = '/api/workspace/agent-requests'
FIRST, SECOND = ORDERS[0], ORDERS[1]   # KH022's order, KH020's order
PROFILE = {'english_name': 'desk', 'name': 'Order desk', 'instructions': 'Keep it short.', 'scope': {'types': ['order']},
           'style': {'language': 'en', 'brevity': 'short', 'units': ''}, 'skills': ['documents']}


def bearer(token, english=True):
    return {'headers': {'Authorization': f'Bearer {token}', **({'Accept-Language': 'en'} if english else {})}, 'origin': None}


def ask(order=FIRST, days='45', **more):
    return {'action': ACTION['name'], 'key': {'订单号': order['订单号']}, 'params': {'交付天数': days}, 'reason': 'customer asked', **more}


class AgentRequestCase(DerivedTestCase):
    def ready(self, base, types=(ORDER,)):
        """Orders confirmed (Ann proposes, Bob confirms), the action put forward by Ann and confirmed by Bob, and a token of scope all for each of them."""
        team = self.team(base)
        self.foundation(team, types=types, relations=[])
        self.assertEqual(team['ann'].post('/api/workspace/actions', ACTION)[0], 200)
        shown = team['bob'].get('/api/workspace/actions/' + quote(ACTION['name']))[1]
        status, body = team['bob'].post('/api/workspace/actions/confirm', {'id': ACTION['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)
        team['tokens'] = {name: team[name].post('/api/auth/tokens', {'label': f'{name} agent', 'scope': 'all'})[1]['token'] for name in ('ann', 'bob')}
        team['agent'] = Client(base)
        return team

    def user_id(self, admin, name):
        return next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == name)

    def request(self, team, payload, who='ann', path=REQUESTS):
        return team['agent'].post(path, payload, **bearer(team['tokens'][who]))

    def log(self, client, **more):
        status, body = client.get(REQUESTS, **more)
        self.assertEqual(status, 200, body)
        return body['requests']

    def queue_item(self, client, record):
        status, body = client.get('/api/workspace/queue')
        self.assertEqual(status, 200, body)
        return next((i for i in body['items'] if i.get('record') == record), None)

    def version(self, out):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return conn.execute("SELECT d.version FROM current_dataset c JOIN dataset d ON d.id = c.dataset_id WHERE c.name = '订单'").fetchone()[0]
        finally:
            conn.close()


class WaitingTests(AgentRequestCase):
    def test_a_request_waits_and_writes_nothing_until_a_person_who_does_not_own_the_token_approves_it(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            before = self.version(out)
            status, body = self.request(team, ask())
            self.assertEqual(status, 200, body)
            self.assertEqual(body['state'], 'waiting')
            record, request = body['record'], body['request']
            self.assertEqual(self.version(out), before)   # no row written
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                self.assertEqual(conn.execute('SELECT state FROM action_record WHERE id = ?', (record,)).fetchone()[0], 'pending')
                made = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'writeback_send'").fetchone()
                self.assertTrue(made is None or conn.execute('SELECT COUNT(*) FROM writeback_send').fetchone()[0] == 0)   # nothing queued to send
            finally:
                conn.close()
            # the token cannot approve it (a person at the page does that), and neither can the person who owns the token
            status, body = team['agent'].post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}, **bearer(team['tokens']['ann']))
            self.assertEqual(status, 403, body)
            self.assertEqual(team['agent'].post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}, **bearer(team['tokens']['bob']))[0], 403)
            status, body = ann.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})
            self.assertEqual(status, 403, body)
            self.assertEqual(self.version(out), before)
            mine = self.queue_item(ann, record)
            self.assertFalse(mine['can_confirm'])
            # the queue labels it: requested by an agent, with the token and the profile (none here)
            item = self.queue_item(bob, record)
            self.assertTrue(item['can_confirm'])
            self.assertEqual(item['agent'], {'token': 'ann agent', 'owner': 'Ann', 'profile': None})
            status, body = bob.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})
            self.assertEqual((status, body.get('state')), (200, 'approved'), body)
            self.assertEqual(self.version(out), before + 1)
            [line] = self.log(bob)
            self.assertEqual((line['id'], line['outcome'], line['state'], line['approver'], line['record']), (request, 'waiting', 'approved', 'Bob', record))
            self.assertEqual(line['token'], {'id': line['token']['id'], 'label': 'ann agent'})
            self.assertEqual((line['who'], line['action'], line['inputs']['key'], line['inputs']['params']), ('Ann', 'set_days', {'订单号': FIRST['订单号']}, {'交付天数': '45'}))
            # the agent reads its request's state
            status, body = team['agent'].get(f'{REQUESTS}/{request}', **bearer(team['tokens']['ann']))
            self.assertEqual((status, body.get('state'), body.get('approver')), (200, 'approved', 'Bob'), body)

    def test_the_owner_of_the_token_may_not_approve_even_with_two_person_confirmation_off(self):
        with self.service() as (base, _):
            team = self.ready(base)
            self.assertEqual(team['admin'].post('/api/settings', {'two_person': False})[0], 200)
            record = self.request(team, ask())[1]['record']
            status, body = team['ann'].post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})
            self.assertEqual(status, 403, body)
            self.assertFalse(self.queue_item(team['ann'], record)['can_confirm'])
            self.assertEqual(team['ann'].post('/api/workspace/actions/withdraw', {'id': record})[1].get('state'), 'withdrawn')   # taking it back stays open
            self.assertEqual(self.log(team['bob'])[0]['state'], 'withdrawn')

    def test_a_token_submit_through_the_actions_route_is_an_agent_request_too(self):
        with self.service() as (base, _):
            team = self.ready(base)
            status, body = self.request(team, ask(), path='/api/workspace/actions/submit')
            self.assertEqual(status, 200, body)
            self.assertEqual(body['state'], 'pending')   # the answer that route always gave, and the request it is in the log under
            [line] = self.log(team['bob'])
            self.assertEqual((line['id'], line['record']), (body['request'], body['record']))
            self.assertEqual(team['ann'].post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})[0], 403)
            # a person signed in submits as before: not an agent request
            status, body = team['ann'].post('/api/workspace/actions/submit', ask(SECOND))
            self.assertEqual(status, 200, body)
            self.assertNotIn('request', body)
            self.assertEqual(len(self.log(team['bob'])), 1)
            self.assertNotIn('agent', self.queue_item(team['bob'], body['record']))


class RefusalTests(AgentRequestCase):
    def test_every_refusal_has_a_reason_code_and_is_kept(self):
        with self.service() as (base, _):
            team = self.ready(base)
            read = team['ann'].post('/api/auth/tokens', {'label': 'reader', 'scope': 'read'})[1]['token']
            agent = team['agent']
            cases = [
                (agent.post(REQUESTS, ask(), **bearer(read)), 403, 'token_scope'),
                (self.request(team, {**ask(), 'action': 'nothing'}), 404, 'no_action'),
                (self.request(team, ask(days='soon')), 400, 'value'),
                (self.request(team, ask({'订单号': 'DD0000'})), 404, 'object'),
                (self.request(team, ask(days=FIRST['交付天数'])), 409, 'nothing_to_change'),
                (self.request(team, {**ask(), 'key': 'DD1'}), 400, 'key'),
                (team['ann'].post(REQUESTS, ask()), 403, 'token_required'),   # a person at the page submits on the action's own page
            ]
            for (status, body), wanted_status, code in cases:
                self.assertEqual((status, body.get('code')), (wanted_status, code), body)
                self.assertIsInstance(body.get('request'), int, body)
                self.assertTrue(body['error'])
            lines = {line['id']: line for line in self.log(team['bob'])}
            for (_, body), _, code in cases:
                line = lines[body['request']]
                self.assertEqual((line['outcome'], line['state'], line['code']), ('refused', 'refused', code))
                self.assertTrue(line['reason'])
            self.assertEqual(lines[cases[2][0][1]['request']]['inputs']['params'], {'交付天数': 'soon'})   # what was asked is kept
            self.assertEqual(lines[cases[0][0][1]['request']]['token']['label'], 'reader')
            self.assertIsNone(lines[cases[6][0][1]['request']]['token'])

    def test_an_unconfirmed_action_or_one_only_others_may_submit_is_refused(self):
        with self.service() as (base, _):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            bob_id = self.user_id(admin, 'bob')
            shown = ann.get('/api/workspace/actions/' + quote(ACTION['name']))[1]
            self.assertEqual(ann.post('/api/workspace/actions/update', {**ACTION, 'id': ACTION['name'], 'version': shown['version'], 'submitters': [bob_id]})[0], 200)
            status, body = self.request(team, ask())
            self.assertEqual((status, body.get('code')), (409, 'confirmed'), body)
            shown = team['bob'].get('/api/workspace/actions/' + quote(ACTION['name']))[1]
            self.assertEqual(team['bob'].post('/api/workspace/actions/confirm', {'id': ACTION['name'], 'version': shown['version']})[0], 200)
            status, body = self.request(team, ask())
            self.assertEqual((status, body.get('code')), (403, 'submitter'), body)
            self.assertEqual(self.request(team, ask(), who='bob')[0], 200)

    def test_a_column_the_requester_may_not_read_cannot_be_referenced_and_is_kept_from_readers_of_the_log(self):
        with self.service() as (base, _):
            team = self.ready(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)
            status, body = self.request(team, ask(params={'交付天数': '45', '金额': '1'}))
            self.assertEqual((status, body.get('code')), (403, 'hidden_column'), body)
            self.assertNotIn('金额', body['error'])
            status, body = self.request(team, ask(params={'交付天数': '45', '金额': '777777'}), who='bob')
            self.assertEqual((status, body.get('code')), (400, 'value'), body)   # Bob may read it: the action does not write it
            [bobs, _] = self.log(bob)
            self.assertEqual(bobs['inputs']['params'], {'交付天数': '45', '金额': '777777'})
            [anns, _] = self.log(ann)
            self.assertEqual(anns['inputs']['params'], {'交付天数': '45'})   # the value of the column kept from Ann is left out, and so is the refusal's text
            self.assertNotIn('777777', json.dumps(self.log(ann), ensure_ascii=False))

    def test_a_row_kept_from_a_reader_keeps_the_values_of_its_requests_from_them(self):
        with self.service() as (base, _):
            team = self.ready(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            ids = {u: self.user_id(admin, u) for u in ('ann', 'bob')}
            rules = [{'column': '客户编号', 'value': FIRST['客户编号'], 'user_ids': [ids['ann']]}, {'user_ids': [ids['bob']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)
            self.assertEqual(self.request(team, ask(SECOND, reason='a reason that names 24000'), who='bob')[0], 200)
            self.assertEqual(self.request(team, ask(FIRST), who='bob')[0], 200)
            status, body = self.request(team, ask(SECOND))   # Ann's own token cannot reach the row either
            self.assertEqual((status, body.get('code')), (404, 'object'), body)
            own, first, hidden = self.log(ann)   # newest first: Ann's own refusal, then Bob's two
            self.assertEqual(first['inputs']['key'], {'订单号': FIRST['订单号']})
            self.assertFalse(first['values_hidden'])
            for line in (own, hidden):   # a row Ann may not read: no key, no value, no reason, whoever asked
                self.assertIsNone(line['inputs'])
                self.assertTrue(line['values_hidden'])
            self.assertEqual(own['code'], 'object')
            text = json.dumps(self.log(ann), ensure_ascii=False)
            self.assertNotIn(SECOND['订单号'], text)
            self.assertNotIn('24000', text)
            self.assertEqual(self.log(bob)[2]['inputs']['key'], {'订单号': SECOND['订单号']})


class ScopeTests(AgentRequestCase):
    def test_a_profile_limits_the_actions_to_the_types_in_its_scope(self):
        with self.service() as (base, _):
            team = self.ready(base, types=(ORDER, CUSTOMER))
            ann, bob = team['ann'], team['bob']
            status, body = self.request(team, ask(profile='desk'))
            self.assertEqual((status, body.get('code')), (404, 'profile'), body)
            other = {**PROFILE, 'english_name': 'clients', 'name': 'Client desk', 'scope': {'types': ['customer']}}
            for p in (PROFILE, other):
                made = ann.post('/api/workspace/profiles', p)[1]
                status, body = self.request(team, ask(profile=p['english_name']))
                self.assertEqual((status, body.get('code')), (409, 'profile'), body)   # not confirmed yet: a token never uses one
                self.assertEqual(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            status, body = self.request(team, ask(profile='clients'))
            self.assertEqual((status, body.get('code')), (403, 'profile_scope'), body)
            status, body = self.request(team, ask(profile='desk'))
            self.assertEqual(status, 200, body)
            item = self.queue_item(bob, body['record'])
            self.assertEqual(item['agent'], {'token': 'ann agent', 'owner': 'Ann', 'profile': 'Order desk'})
            line = next(line for line in self.log(bob) if line['id'] == body['request'])
            self.assertEqual((line['profile']['id'], line['profile']['name']), ('desk', 'Order desk'))
            self.assertIsInstance(line['profile']['version'], int)


class LimitTests(AgentRequestCase):
    def test_at_most_n_requests_of_one_token_wait_and_n_is_a_setting(self):
        with self.service() as (base, _):
            team = self.ready(base)
            admin, bob = team['admin'], team['bob']
            self.assertEqual(admin.get('/api/settings')[1]['agent_requests_waiting'], agent_requests.WAITING_DEFAULT)
            for wrong in (0, -1, 'two', True, agent_requests.WAITING_MOST + 1):
                self.assertEqual(admin.post('/api/settings', {'agent_requests_waiting': wrong})[0], 400, wrong)
            self.assertEqual(team['ann'].post('/api/settings', {'agent_requests_waiting': 9})[0], 403)   # the admin's
            status, body = admin.post('/api/settings', {'agent_requests_waiting': 2})
            self.assertEqual((status, body.get('agent_requests_waiting')), (200, 2), body)
            first = self.request(team, ask(FIRST))[1]
            self.assertEqual(self.request(team, ask(SECOND))[0], 200)
            status, body = self.request(team, ask(ORDERS[2]))
            self.assertEqual((status, body.get('code')), (429, 'rate_limit'), body)
            self.assertEqual(self.request(team, ask(ORDERS[2]), who='bob')[0], 200)   # per token
            self.assertEqual(bob.post('/api/workspace/actions/decide', {'id': first['record'], 'decision': 'reject', 'note': 'not now'})[1]['state'], 'rejected')
            self.assertEqual(self.request(team, ask(ORDERS[2]))[0], 200)
            self.assertEqual([line['code'] for line in self.log(bob) if line['outcome'] == 'refused'], ['rate_limit'])


class LogTests(AgentRequestCase):
    def test_the_log_is_append_only_and_outlives_the_action(self):
        with self.service() as (base, out):
            team = self.ready(base)
            request = self.request(team, ask())[1]['request']
            self.request(team, ask(days='soon'))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                for sql in ('UPDATE agent_request SET outcome = ? WHERE id = ?', 'DELETE FROM agent_request WHERE id = ? OR ? IS NULL'):
                    with self.assertRaises(sqlite3.DatabaseError):
                        conn.execute(sql, ('refused', request) if sql.startswith('UPDATE') else (request, None))
                conn.execute("DELETE FROM element_state WHERE element_id = 'objaction:set_days'")   # the action is gone (no route deletes one today)
                conn.commit()
            finally:
                conn.close()
            lines = self.log(team['bob'])
            self.assertEqual([line['action'] for line in lines], ['set_days', 'set_days'])
            self.assertEqual(lines[1]['inputs']['params'], {'交付天数': '45'})
            self.assertTrue(all(line['action_gone'] for line in lines))
            self.assertEqual(lines[1]['state'], 'waiting')
            status, body = team['agent'].get(f'{REQUESTS}/{request}', **bearer(team['tokens']['ann']))
            self.assertEqual((status, body['action'], body['state']), (200, 'set_days', 'waiting'), body)

    def test_a_token_reads_only_its_own_calls_and_a_viewer_reads_none_of_the_others(self):
        with self.service() as (base, _):
            team = self.ready(base)
            mine = self.request(team, ask())[1]['request']
            theirs = self.request(team, ask(SECOND), who='bob')[1]['request']
            listed = self.log(team['agent'], **bearer(team['tokens']['ann']))
            self.assertEqual([line['id'] for line in listed], [mine])
            status, body = team['agent'].get(f'{REQUESTS}/{theirs}', **bearer(team['tokens']['ann']))
            self.assertEqual(status, 404, body)
            self.assertEqual(team['agent'].get(f'{REQUESTS}/{mine}', **bearer(team['tokens']['bob']))[0], 404)
            self.assertEqual(sorted(line['id'] for line in self.log(team['ann'])), sorted([mine, theirs]))   # a builder at the page reads every call
            self.assertEqual(self.log(team['vera']), [])
            self.assertEqual(team['vera'].get(f'{REQUESTS}/{mine}')[0], 404)
            self.assertEqual(team['ann'].get(f'{REQUESTS}/x')[0], 404)


class RouteTests(AgentRequestCase):
    def test_the_routes_are_in_the_table_and_open_to_a_token(self):
        self.assertEqual(access.required_role('POST', REQUESTS), 'viewer')   # a viewer's call is refused by the handler, and kept
        self.assertEqual(access.required_role('GET', REQUESTS), 'viewer')
        self.assertEqual(access.required_role('GET', REQUESTS + '/12'), 'viewer')
        self.assertTrue(access.token_allows('POST', REQUESTS))
        self.assertTrue(access.read_token_allows('POST', REQUESTS))   # so a read token's call is refused with its reason code and kept
        self.assertNotIn(REQUESTS, access.READ_TOKEN_POSTS)

    def test_a_request_through_api_v1_is_kept_like_the_workspace_route(self):
        """/api/v1/actions/request takes the same body and keeps the same record; the audit walk (tests/test_audit_writes.ELSEWHERE) reaches the v1 write through this test."""
        with self.service() as (base, _):
            team = self.ready(base)
            status, body = self.request(team, ask(), path='/api/v1/actions/request')
            self.assertEqual(status, 200, body)
            self.assertEqual(self.log(team['bob'])[0]['id'], body['data']['request'])

    def test_a_viewer_token_is_refused_by_role_and_kept(self):
        with self.service() as (base, _):
            team = self.ready(base)
            token = team['vera'].post('/api/auth/tokens', {'label': 'vera agent', 'scope': 'all'})[1]['token']
            status, body = team['agent'].post(REQUESTS, ask(), **bearer(token))
            self.assertEqual((status, body.get('code')), (403, 'role'), body)
            self.assertEqual(self.log(team['bob'])[0]['code'], 'role')


class McpTests(AgentRequestCase):
    def call(self, service, name, arguments):
        reply = mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}, service)
        return reply['result']

    def test_an_agent_requests_an_action_and_reads_its_state_over_mcp(self):
        with self.service() as (base, _):
            team = self.ready(base)
            service = mcp_server.LocalService(base, token=team['tokens']['ann'])
            self.assertIsNone(mcp_server.Toolset(service, None)())   # a token of scope all: every tool, request_action with them
            self.assertNotIn('request_action', mcp_server.Toolset(service, 'read')())
            read = team['ann'].post('/api/auth/tokens', {'label': 'reader', 'scope': 'read'})[1]['token']
            self.assertNotIn('request_action', mcp_server.Toolset(mcp_server.LocalService(base, token=read), None)())
            result = self.call(service, 'request_action', {'action': ACTION['name'], 'key': {'订单号': FIRST['订单号']}, 'params': {'交付天数': '45'}, 'reason': 'customer asked'})
            self.assertFalse(result['isError'], result)
            done = result['structuredContent']
            self.assertEqual(done['state'], 'waiting')
            result = self.call(service, 'request_action', {'action': ACTION['name'], 'key': {'订单号': FIRST['订单号']}, 'params': {'交付天数': 'soon'}})
            refused = result['structuredContent']
            self.assertEqual((refused['state'], refused['code']), ('refused', 'value'), result)
            self.assertTrue(refused['reason'])
            status = self.call(service, 'action_request_status', {'id': done['request']})['structuredContent']
            self.assertEqual((status['state'], status['record']), ('waiting', done['record']))
            listed = self.call(service, 'action_request_status', {})['structuredContent']
            self.assertEqual([line['id'] for line in listed['requests']], [refused['request'], done['request']])

    def test_the_tools_are_described_and_annotated(self):
        tools = {t['name']: t for t in mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}, None)['result']['tools']}
        self.assertEqual(tools['action_request_status']['annotations']['readOnlyHint'], True)
        self.assertEqual((tools['request_action']['annotations']['readOnlyHint'], tools['request_action']['annotations']['destructiveHint']), (False, False))
        for name in ('request_action', 'action_request_status'):
            self.assertNotIn(name, mcp_server.READ_TOOLS)
        self.assertIn('批准', tools['request_action']['description'])
        self.assertIn('request_action', mcp_server.INSTRUCTIONS)


class UndoTests(AgentRequestCase):
    """The review's probe: with two-person confirmation off, a token's undo of an approved change was a plain pending record its own owner could approve,
    outside the log and the waiting limit. An undo by a token is an agent's request like a submit."""

    def approved(self, team, order=FIRST, days='45'):
        """A change submitted at the page and approved: Bob's own when two-person confirmation is off (the probe), else Ann's."""
        bob = team['bob']
        by = bob if team['admin'].get('/api/settings')[1].get('two_person') is False else team['ann']
        status, body = by.post('/api/workspace/actions/submit', ask(order, days))
        self.assertEqual(status, 200, body)
        self.assertEqual(bob.post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})[1].get('state'), 'approved')
        return body['record']

    def test_a_token_undo_is_an_agent_request_its_owner_may_not_approve(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(team['admin'].post('/api/settings', {'two_person': False})[0], 200)
            first = self.approved(team)
            before = self.version(out)
            status, body = self.request(team, {'id': first}, path='/api/workspace/actions/undo')
            self.assertEqual(status, 200, body)
            self.assertEqual((body['state'], body['undo_of']), ('pending', first))
            record = body['record']
            [line] = self.log(bob)
            self.assertEqual((line['id'], line['record'], line['op'], line['inputs']['undo_of']), (body['request'], record, 'undo', first))
            self.assertEqual(line['inputs']['key'], {'订单号': FIRST['订单号']})
            status, body = ann.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})
            self.assertEqual(status, 403, body)
            self.assertEqual(self.version(out), before)
            self.assertEqual(self.queue_item(bob, record)['agent'], {'token': 'ann agent', 'owner': 'Ann', 'profile': None})
            self.assertEqual(bob.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})[1].get('state'), 'approved')
            self.assertEqual(self.log(bob)[0]['approver'], 'Bob')

    def test_a_token_undo_is_refused_with_a_code_and_kept(self):
        with self.service() as (base, _):
            team = self.ready(base, types=(ORDER, CUSTOMER))
            ann, bob = team['ann'], team['bob']
            first = self.approved(team)
            read = ann.post('/api/auth/tokens', {'label': 'reader', 'scope': 'read'})[1]['token']
            status, body = team['agent'].post('/api/workspace/actions/undo', {'id': first}, **bearer(read))   # refused at the door, as its submit is
            self.assertEqual(status, 403, body)
            status, body = self.request(team, {'id': 999}, path='/api/workspace/actions/undo')
            self.assertEqual((status, body.get('code')), (404, 'no_record'), body)
            made = ann.post('/api/workspace/profiles', {**PROFILE, 'english_name': 'clients', 'name': 'Client desk', 'scope': {'types': ['customer']}})[1]
            self.assertEqual(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            status, body = self.request(team, {'id': first, 'profile': 'clients'}, path='/api/workspace/actions/undo')
            self.assertEqual((status, body.get('code')), (403, 'profile_scope'), body)
            pending = self.request(team, ask(SECOND))[1]['record']
            status, body = self.request(team, {'id': pending}, path='/api/workspace/actions/undo')
            self.assertEqual((status, body.get('code')), (409, 'not_approved'), body)
            self.assertEqual(self.request(team, {'id': first}, path='/api/workspace/actions/undo')[0], 200)
            status, body = self.request(team, {'id': first}, path='/api/workspace/actions/undo')
            self.assertEqual((status, body.get('code')), (409, 'undone'), body)
            codes = [line['code'] for line in self.log(bob) if line['outcome'] == 'refused']
            self.assertEqual(codes, ['undone', 'not_approved', 'profile_scope', 'no_record'])
            # a person at the page undoes as before: not an agent request
            other = self.approved(team, SECOND, '46')
            status, body = ann.post('/api/workspace/actions/undo', {'id': other})
            self.assertEqual(status, 200, body)
            self.assertNotIn('request', body)

    def test_a_token_undo_counts_against_the_waiting_limit(self):
        with self.service() as (base, _):
            team = self.ready(base)
            self.assertEqual(team['admin'].post('/api/settings', {'agent_requests_waiting': 1})[0], 200)
            first = self.approved(team)
            self.assertEqual(self.request(team, ask(SECOND))[0], 200)
            status, body = self.request(team, {'id': first}, path='/api/workspace/actions/undo')
            self.assertEqual((status, body.get('code')), (429, 'rate_limit'), body)


class RaceTests(AgentRequestCase):
    def test_twelve_requests_at_once_through_both_routes_let_exactly_n_wait(self):
        from concurrent.futures import ThreadPoolExecutor
        with self.service() as (base, _):
            team = self.ready(base)
            self.assertEqual(team['admin'].post('/api/settings', {'agent_requests_waiting': 3})[0], 200)
            paths = [REQUESTS if i % 2 else '/api/workspace/actions/submit' for i in range(12)]
            with ThreadPoolExecutor(max_workers=12) as pool:
                answers = list(pool.map(lambda i: Client(base).post(paths[i], ask(ORDERS[i], str(60 + i)), **bearer(team['tokens']['ann'])), range(12)))
            statuses = sorted(status for status, _ in answers)
            self.assertEqual(statuses, [200] * 3 + [429] * 9, answers)
            lines = self.log(team['bob'])
            self.assertEqual(len(lines), 12)
            self.assertEqual(sum(line['state'] == 'waiting' for line in lines), 3)


class LinkTests(AgentRequestCase):
    """An agent link (A11) is for asking at the page: it is no way to request an action. A request names a profile by its name, and then the profile's own checks
    and its scope apply; a link it carries is refused, kept like every other call."""

    def test_a_link_is_no_way_to_request_an_action(self):
        with self.service() as (base, _):
            team = self.ready(base, types=(ORDER, CUSTOMER))
            ann, bob = team['ann'], team['bob']
            for p in (PROFILE, {**PROFILE, 'english_name': 'clients', 'name': 'Client desk', 'scope': {'types': ['customer']}}):
                made = ann.post('/api/workspace/profiles', p)[1]
                self.assertEqual(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            status, link = ann.post('/api/workspace/profile-links', {'profile': 'clients', 'readers': [self.user_id(team['admin'], 'ann')], 'days': 7})
            self.assertEqual(status, 200, link)
            token = link['token']
            status, body = ann.post(REQUESTS, ask(link=token))   # the reader at the page: a person submits on the action's page
            self.assertEqual((status, body.get('code')), (403, 'token_required'), body)
            for path in (REQUESTS, '/api/workspace/actions/submit'):
                for more in ({'link': token}, {'link': token, 'profile': 'desk'}, {'link': token, 'profile': 'clients'}):
                    status, body = self.request(team, ask(**more), path=path)
                    self.assertEqual((status, body.get('code')), (403, 'link'), (path, more, body))
            status, body = self.request(team, ask(profile='clients'))   # named, the profile's scope applies as before
            self.assertEqual((status, body.get('code')), (403, 'profile_scope'), body)
            lines = self.log(bob)
            self.assertEqual([line['code'] for line in lines], ['profile_scope'] + ['link'] * 6 + ['token_required'])
            self.assertFalse(any(token in json.dumps(line, ensure_ascii=False) for line in lines))   # the link's secret is never kept
            self.assertEqual(self.request(team, ask(profile='desk'))[0], 200)
