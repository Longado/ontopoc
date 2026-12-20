"""The route table, and the sign-in gate in front of the real service: who may call what, the cookie, the Origin check, the first admin."""
import base64
from contextlib import contextmanager
import contextvars
from http.client import HTTPMessage
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from ontology_poc_generator import access, accounts, auth_http, ontology_server
from ontology_poc_generator.access import PUBLIC, SESSION, required_role, route_role, UNLIMITED
from ontology_poc_generator.auth_http import Gate
from ontology_poc_generator.workspace_store import open_workspace

GOOD = 'correct horse battery'
SOURCES = Path(ontology_server.__file__).parent


class RouteTableTests(unittest.TestCase):
    def test_every_route_the_service_has_is_in_the_table(self):
        """A route added to the service without a line in access.py is admin-only by default; this makes that a failing test instead of a surprise."""
        literals = set()
        for name in ('ontology_server.py', 'auth_http.py', 'use_layer.py', 'api_v1.py'):
            literals |= set(re.findall(r"""['"](/api/[A-Za-z0-9_/-]*)['"]""", (SOURCES / name).read_text(encoding='utf-8')))
        literals -= {'/api/ontology', '/api/workspace', '/api/auth/', '/api/users/', '/api/workspace/', '/api/ontology/runs/', '/api/ontology/library/',
                     '/api/ontology/jobs/', '/api/workspace/datasets/', '/api/workspace/types/', '/api/workspace/relations/', '/api/workspace/ask/', '/api/workspace/actions/', '/api/workspace/pipelines/',
                     '/api/workspace/explore', '/api/workspace/documents/', '/api/v1', '/api/v1/'}   # prefixes the code compares against; their routes are checked below
        self.assertGreater(len(literals), 25)
        missing = sorted(p for p in literals if route_role('GET', p) is None and route_role('POST', p) is None)
        self.assertEqual(missing, [])
        for prefix in ('/api/ontology/runs/', '/api/ontology/library/', '/api/ontology/jobs/', '/api/workspace/datasets/', '/api/workspace/types/', '/api/workspace/relations/', '/api/workspace/ask/', '/api/workspace/actions/', '/api/workspace/pipelines/',
                       '/api/workspace/documents/'):
            self.assertIsNotNone(route_role('GET', prefix + 'x'), prefix)

    def test_a_route_not_in_the_table_needs_an_admin(self):
        self.assertEqual(required_role('POST', '/api/ontology/something-new'), 'admin')
        self.assertEqual(required_role('GET', '/api/anything'), 'admin')
        self.assertEqual(required_role('DELETE', '/api/workspace/datasets/x'), 'admin')   # a method the table does not list
        self.assertEqual(required_role('POST', '/api/workspace/datasets/x'), 'admin')

    def test_who_may_do_what(self):
        for method, path, role in (
                ('GET', '/api/workspace/datasets', 'viewer'), ('GET', '/api/workspace/datasets/%E8%AE%A2%E5%8D%95', 'viewer'), ('GET', '/api/workspace/tasks', 'builder'),
                ('GET', '/api/ontology/runs', UNLIMITED), ('GET', '/api/ontology/runs/a.json/objects/x', UNLIMITED), ('GET', '/api/ontology/jobs/abc', UNLIMITED),
                ('POST', '/api/ontology/ask', UNLIMITED), ('GET', '/api/ontology/library', 'viewer'),   # the early screen's runs hold whole tables: only someone no rule limits
                ('POST', '/api/workspace/ask', 'viewer'), ('POST', '/api/workspace/query', 'viewer'), ('POST', '/api/workspace/query/text', 'viewer'), ('GET', '/api/workspace/ask', 'viewer'), ('GET', '/api/workspace/ask/3', 'viewer'), ('GET', '/api/workspace/ask/tally', 'builder'), ('GET', '/api/workspace/agent/standing', 'viewer'),
                ('POST', '/api/workspace/types/privacy', 'builder'), ('POST', '/api/workspace/types/views', 'builder'), ('POST', '/api/workspace/types/views/update', 'builder'),
                ('POST', '/api/workspace/types/views/confirm', 'builder'), ('GET', '/api/workspace/types/order/views', 'viewer'),
                ('GET', '/api/workspace/types', 'viewer'), ('GET', '/api/workspace/types/order/objects', 'viewer'),
                ('POST', '/api/workspace/types', 'builder'), ('POST', '/api/workspace/types/confirm', 'builder'), ('POST', '/api/workspace/types/suggest', 'builder'), ('POST', '/api/workspace/types/dbt-import', 'builder'),
                ('GET', '/api/workspace/relations', 'viewer'), ('GET', '/api/workspace/relations/order_customer/log', 'viewer'), ('GET', '/api/workspace/queue', 'builder'),
                ('GET', '/api/workspace/queue/group', 'builder'), ('POST', '/api/workspace/queue/confirm-group', 'builder'),
                ('GET', '/api/workspace/relation-form', 'builder'), ('POST', '/api/workspace/relations/confirm', 'builder'), ('POST', '/api/workspace/queue/send-back', 'builder'),
                ('GET', '/api/workspace/permissions', 'admin'), ('POST', '/api/workspace/permissions', 'admin'),
                ('POST', '/api/workspace/datasets/upload', 'builder'), ('POST', '/api/workspace/datasets/stage', 'builder'), ('POST', '/api/workspace/datasets/stage/discard', 'builder'), ('POST', '/api/workspace/datasets/delete', 'builder'), ('POST', '/api/workspace/datasets/own', 'builder'), ('POST', '/api/workspace/datasets/own/confirm', 'builder'), ('POST', '/api/ontology/build', UNLIMITED),
                ('POST', '/api/ontology/confirm', UNLIMITED), ('POST', '/api/ontology/code-meanings/withdraw', UNLIMITED), ('POST', '/api/ontology/pipelines/run', UNLIMITED),
                ('POST', '/api/ontology/review/confirm', UNLIMITED), ('POST', '/api/ontology/requery', UNLIMITED), ('POST', '/api/ontology/library/import', 'builder'),
                ('GET', '/api/workspace/pipelines', 'builder'), ('GET', '/api/workspace/pipelines/options', 'builder'), ('GET', '/api/workspace/pipelines/x/runs/2', 'builder'),
                ('POST', '/api/workspace/pipelines', 'builder'), ('POST', '/api/workspace/pipelines/run', 'builder'), ('POST', '/api/workspace/pipelines/expression/trial', 'builder'),
                ('POST', '/api/workspace/pipelines/delete', 'admin'), ('POST', '/api/workspace/actions/undo', 'builder'),
                ('GET', '/api/users', 'admin'), ('POST', '/api/users/disable', 'admin'),
                ('GET', '/api/workspace/mcp-servers', 'builder'), ('GET', '/api/workspace/mcp-servers/depot', 'builder'), ('GET', '/api/workspace/outside-calls', 'viewer'),
                ('POST', '/api/workspace/mcp-servers', 'admin'), ('POST', '/api/workspace/mcp-servers/test', 'admin'), ('POST', '/api/workspace/mcp-servers/update', 'admin'),
                ('POST', '/api/workspace/mcp-servers/delete', 'admin'),
                ('POST', '/api/workspace/model/choose', 'admin'), ('POST', '/api/workspace/model/limits', 'admin'), ('GET', '/api/workspace/model/calls', 'admin'),
                ('GET', '/api/workspace/case-sets/history', 'builder'), ('GET', '/api/workspace/case-sets/choices', 'builder'), ('GET', '/api/workspace/case-sets/export', 'builder'),
                ('GET', '/api/workspace/case-templates', 'builder'), ('POST', '/api/workspace/case-templates', 'builder'), ('POST', '/api/workspace/case-templates/update', 'builder'),
                ('POST', '/api/workspace/case-templates/confirm', 'builder'),
                ('GET', '/api/workspace/ask/3/download', 'viewer'), ('GET', '/api/workspace/types/order/download', 'viewer'),   # downloads with provenance (V3)
                ('GET', '/api/workspace/type-groups', 'viewer'), ('POST', '/api/workspace/type-groups', 'builder'), ('GET', '/api/workspace/graph/relations', 'viewer'),   # groups on types (V4)
                ('POST', '/api/auth/login', PUBLIC), ('POST', '/api/auth/setup', PUBLIC), ('GET', '/api/auth/setup', 'admin'), ('GET', '/api/ontology/health', PUBLIC), ('GET', '/api/auth/me', SESSION), ('POST', '/api/auth/tokens/revoke', SESSION)):
            self.assertEqual(required_role(method, path), role, (method, path))

    def test_checked_numbers_are_recorded_and_read_in_full_by_builders(self):
        for method, path, role in (('POST', '/api/workspace/checked', 'builder'), ('GET', '/api/workspace/checked/question/3', 'builder'), ('GET', '/api/workspace/checked/question/x', None)):
            self.assertEqual(route_role(method, path), role, (method, path))

    def test_every_post_route_has_a_capability_or_a_reason(self):
        """A POST that changes anything names the capability a custom role may withdraw (rights.CAPS); one with none says why in access.NO_CAP."""
        from ontology_poc_generator import access, rights
        self.assertEqual([r[:3] for r in access.TABLE], [tuple(r) for r in access.ROUTES])   # ROUTES is the table without its capability column
        missing = [p for m, p, _, cap in access.TABLE if m == 'POST' and not access.caps_named(cap) and p not in access.NO_CAP]
        self.assertEqual(missing, [])
        self.assertTrue(all(isinstance(why, str) and why for why in access.NO_CAP.values()))
        self.assertEqual(sorted(set(access.NO_CAP) - {p for m, p, _, cap in access.TABLE if m == 'POST' and not access.caps_named(cap)}), [])
        named = {c for *_, cap in access.TABLE for c in access.caps_named(cap)}
        self.assertEqual(named, set(rights.CAPS))   # every capability is used, and none is made up
        for path in access.PERSON_ONLY_POSTS:
            self.assertTrue(access.route_cap('POST', path), path)
        for path in ('/api/workspace/types/confirm', '/api/workspace/queue/confirm', '/api/workspace/pipelines/confirm', '/api/workspace/profiles/confirm'):
            self.assertEqual(access.route_cap('POST', path), 'confirm', path)
        self.assertEqual(access.route_cap('POST', '/api/workspace/types/update'), 'edit_types')
        self.assertIsNone(access.route_cap('GET', '/api/workspace/types'))

    def test_a_pattern_matches_the_whole_path(self):
        self.assertEqual(required_role('GET', '/api/workspace/datasets/../../users'), 'viewer')   # no traversal on the server: it is a name, so this is a viewer read of a dataset
        self.assertEqual(required_role('POST', '/api/ontology/confirm/extra'), 'admin')
        self.assertEqual(required_role('POST', '/prefix/api/ontology/ask'), 'admin')


class Client:
    """One person's browser: keeps the cookie the service sets."""
    def __init__(self, base):
        self.base, self.cookie, self.cookie_name, self.last_headers = base, None, auth_http.COOKIE, None

    def call(self, method, path, payload=None, origin='same', headers=None):
        head = {'Content-Type': 'application/json', **(headers or {})}
        if origin == 'same':
            origin = self.base
        if origin and method == 'POST':
            head['Origin'] = origin
        if self.cookie:
            head['Cookie'] = f'{self.cookie_name}={self.cookie}'
        request = Request(self.base + path, data=None if payload is None and method == 'GET' else json.dumps(payload or {}).encode(), headers=head, method=method)
        try:
            with urlopen(request, timeout=30) as response:
                status, body, self.last_headers = response.status, json.load(response), response.headers
        except HTTPError as exc:
            status, body, self.last_headers = exc.code, json.load(exc), exc.headers
        set_cookie = self.last_headers.get('Set-Cookie')
        if set_cookie:
            self.cookie_name, value = set_cookie.split(';')[0].split('=', 1)
            self.cookie = value or None
        return status, body

    def get(self, path, **more):
        return self.call('GET', path, **more)

    def post(self, path, payload=None, **more):
        return self.call('POST', path, payload, **more)

    def login(self, username, password=GOOD):
        return self.post('/api/auth/login', {'username': username, 'password': password})


class GateTestCase(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10)
        patcher.start()
        self.addCleanup(patcher.stop)

    @contextmanager
    def service(self, first_admin=True, gateway=None, **more):
        with tempfile.TemporaryDirectory() as out:
            out = Path(out)
            server = ontology_server.make_server(port=0, gateway=gateway, output_dir=out, **more)
            if first_admin:
                conn = open_workspace(out / 'workspace.sqlite')
                accounts.create_user(conn, 'root', '管理员', 'admin', GOOD, 'host', must_change=False)
                conn.close()
            thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
            thread.start()
            try:
                yield f'http://127.0.0.1:{server.server_port}', out
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def team(self, base):
        """An admin, a builder and a viewer, each signed in with their own client; the two new ones have changed their first password."""
        admin = Client(base)
        self.assertEqual(admin.login('root')[0], 200)
        people = {'admin': admin}
        for name, role in (('builder', 'builder'), ('viewer', 'viewer')):
            self.assertEqual(admin.post('/api/users', {'username': name, 'display_name': name.title(), 'role': role, 'password': 'first password 1'})[0], 200)
            client = Client(base)
            self.assertEqual(client.login(name, 'first password 1')[0], 200)
            self.assertEqual(client.post('/api/auth/password', {'current': 'first password 1', 'new': GOOD})[0], 200)
            people[name] = client
        return people


def table_part(name='t.csv'):
    return {'filename': name, 'content_base64': base64.b64encode('编号,数量\n1,2\n'.encode()).decode()}


class GateTests(GateTestCase):
    def test_a_stranger_gets_nothing_but_the_sign_in_page_and_a_pulse(self):
        with self.service() as (base, _):
            guest = Client(base)
            self.assertEqual(guest.get('/api/ontology/health'), (200, {'ok': True}))   # no code fingerprint, no model state
            for path in ('/api/workspace/datasets', '/api/ontology/runs', '/api/users', '/api/auth/me', '/api/nothing'):
                self.assertEqual(guest.get(path)[0], 401, path)
            self.assertEqual(guest.post('/api/workspace/datasets/upload', {'files': [table_part()]})[0], 401)

    def test_me_carries_the_feedback_link_from_the_environment_or_the_default(self):
        from unittest import mock
        from ontology_poc_generator.auth_http import DEFAULT_FEEDBACK_URL
        with self.service() as (base, _):
            admin = Client(base)
            admin.login('root')
            with mock.patch.dict(os.environ, {'ONTOPOC_FEEDBACK_URL': ''}):
                self.assertEqual(admin.get('/api/auth/me')[1]['feedback_url'], DEFAULT_FEEDBACK_URL)
            with mock.patch.dict(os.environ, {'ONTOPOC_FEEDBACK_URL': 'https://forms.example.com/pilot'}):
                self.assertEqual(admin.get('/api/auth/me')[1]['feedback_url'], 'https://forms.example.com/pilot')
            with mock.patch.dict(os.environ, {'ONTOPOC_FEEDBACK_URL': 'javascript:alert(1)'}):
                self.assertEqual(admin.get('/api/auth/me')[1]['feedback_url'], DEFAULT_FEEDBACK_URL)

    def test_no_account_yet_means_the_service_says_how_to_make_one_and_does_nothing_else(self):
        with self.service(first_admin=False) as (base, _):
            guest = Client(base)
            status, body = guest.get('/api/workspace/datasets')
            self.assertEqual((status, body['setup']), (503, True))
            self.assertIn('create-admin', body['error'])
            self.assertEqual(guest.get('/api/ontology/health'), (200, {'ok': True}))
            self.assertEqual(guest.login('anyone', GOOD)[0], 503)   # there is no setup page to sign in to: the admin is made on the host
            self.assertEqual(guest.get('/api/auth/me')[1]['setup'], True)   # so the sign-in form can say so

    def test_signing_in_sets_a_cookie_that_javascript_cannot_read_and_other_sites_cannot_send(self):
        with self.service() as (base, out):
            admin = Client(base)
            status, body = admin.login('root')
            self.assertEqual((status, body['user']['role'], body['auth']), (200, 'admin', True))
            cookie = admin.last_headers['Set-Cookie']
            self.assertRegex(cookie, r'^ontopoc_session=[\w-]{40,}; HttpOnly; SameSite=Strict; Path=/; Max-Age=1209600$')
            self.assertNotIn('Secure', cookie)   # plain http on this machine
            self.assertEqual(admin.get('/api/auth/me')[1]['user']['username'], 'root')
            self.assertEqual(admin.get('/api/ontology/health')[1]['stale'], False)   # a signed-in person gets the whole answer
            self.assertEqual(oct(os.stat(out / 'workspace.sqlite').st_mode & 0o777), '0o600')

    def test_the_wrong_password_and_the_wrong_name_get_the_same_answer_and_the_sixth_try_waits(self):
        with self.service() as (base, _):
            guest = Client(base)
            self.assertEqual(guest.login('root', 'wrong password!!'), (401, {'error': accounts.GENERIC}))
            self.assertEqual(guest.login('nobody', 'wrong password!!'), (401, {'error': accounts.GENERIC}))
            for _ in range(4):   # five wrong passwords for root in all
                self.assertEqual(guest.login('root', 'wrong password!!')[0], 401)
            status, body = guest.login('root', GOOD)   # the sixth try is not even checked, so the right password does not get in
            self.assertEqual((status, guest.last_headers['Retry-After']), (429, '60'))
            self.assertIn('请 60 秒后再试', body['error'])

    def test_a_post_must_come_from_this_site_unless_it_carries_a_token(self):
        with self.service() as (base, _):
            admin = Client(base)
            admin.login('root')
            for origin in (None, 'http://evil.example', 'http://127.0.0.1:1', 'http://localhost:9999', 'null'):
                status, body = admin.post('/api/users', {'username': 'x', 'display_name': 'x', 'role': 'viewer', 'password': GOOD}, origin=origin)
                self.assertEqual(status, 403, origin)
            self.assertEqual(len(admin.get('/api/users')[1]['users']), 1)   # nothing was made
            _, made = admin.post('/api/auth/tokens', {'label': 'script'})
            script = Client(base)
            status, _ = script.post('/api/workspace/datasets/upload', {'files': [table_part()]}, origin=None, headers={'Authorization': f'Bearer {made["token"]}'})
            self.assertEqual(status, 200)   # a script sends no Origin; a token is not sent by a browser by itself

    def test_an_empty_bearer_header_does_not_switch_the_origin_check_off_for_a_cookie(self):
        with self.service() as (base, _):
            admin = Client(base)
            admin.login('root')
            for value in ('Bearer ', 'Bearer    ', 'bearer'):
                status, _ = admin.post('/api/auth/tokens', {'label': 'x'}, origin=None, headers={'Authorization': value})
                self.assertEqual(status, 403, value)   # a cookie with no Origin is refused, whatever the header says
            self.assertEqual(admin.post('/api/auth/tokens', {'label': 'x'})[0], 200)

    def test_a_viewer_reads_a_builder_changes_data_and_only_an_admin_manages_people(self):
        with self.service() as (base, _):
            team = self.team(base)
            upload = {'who': 'ignored', 'files': [table_part()]}
            self.assertEqual(team['viewer'].get('/api/workspace/datasets')[0], 200)
            status, body = team['viewer'].post('/api/workspace/datasets/upload', upload)
            self.assertEqual((status, body['error']), (403, '你的角色不能做这个'))
            self.assertEqual(team['builder'].post('/api/workspace/datasets/upload', upload)[0], 200)
            self.assertEqual(team['viewer'].get('/api/workspace/datasets')[1]['datasets'][0]['name'], 't')
            # a viewer reads the list and the metadata of a dataset, never its rows, their values or a download of them (the route table is by path, so the service checks the role itself)
            seen = team['viewer'].get('/api/workspace/datasets/t')
            self.assertEqual(seen[0], 200)
            self.assertEqual((seen[1]['rows_hidden'], seen[1]['preview']['rows'], seen[1]['preview']['total'], seen[1]['rows']), (True, [], seen[1]['rows'], seen[1]['rows']))
            self.assertTrue(all(c['values'] is None and c['near_key'] is None and c['key_check'] is None for c in seen[1]['columns']))
            self.assertEqual(team['viewer'].get('/api/workspace/datasets/t?format=csv')[0], 403)
            shown = team['builder'].get('/api/workspace/datasets/t')[1]
            self.assertTrue(shown['preview']['rows'] and 'rows_hidden' not in shown)
            for who in ('builder', 'viewer'):
                self.assertEqual(team[who].get('/api/users')[0], 403, who)
                self.assertEqual(team[who].post('/api/users', {'username': 'x', 'display_name': 'x', 'role': 'admin', 'password': GOOD})[0], 403, who)
                self.assertEqual(team[who].post('/api/users/update', {'id': 2, 'role': 'admin'})[0], 403, who)
            self.assertEqual(team['viewer'].post('/api/ontology/confirm', {})[0], 403)   # a definition write
            self.assertEqual(team['builder'].post('/api/ontology/no-such-thing', {})[0], 403)   # not in the table: admin only, not even a 404 to a builder
            self.assertEqual(team['admin'].post('/api/ontology/no-such-thing', {})[0], 404)

    def test_a_new_person_changes_the_first_password_before_anything_else(self):
        with self.service() as (base, _):
            admin = Client(base)
            admin.login('root')
            admin.post('/api/users', {'username': 'newbie', 'display_name': '新人', 'role': 'builder', 'password': 'first password 1'})
            newbie = Client(base)
            self.assertTrue(newbie.login('newbie', 'first password 1')[1]['user']['must_change'])
            self.assertEqual(newbie.get('/api/auth/me')[0], 200)
            status, body = newbie.get('/api/workspace/datasets')
            self.assertEqual((status, body.get('must_change')), (403, True))
            self.assertEqual(newbie.post('/api/auth/password', {'current': 'first password 1', 'new': 'first password 1'})[0], 200)   # not forbidden to keep it, but they were asked
            self.assertEqual(newbie.get('/api/workspace/datasets')[0], 200)

    def test_disabling_and_demoting_take_effect_on_the_next_request(self):
        with self.service() as (base, _):
            team = self.team(base)
            self.assertEqual(team['admin'].post('/api/users/update', {'id': 2, 'role': 'viewer'})[1]['user']['role'], 'viewer')
            self.assertEqual(team['builder'].post('/api/workspace/datasets/upload', {'files': [table_part()]})[0], 401)   # a role change signs the person out
            builder = Client(base)
            builder.login('builder')
            self.assertEqual(builder.post('/api/workspace/datasets/upload', {'files': [table_part()]})[0], 403)
            self.assertEqual(team['admin'].post('/api/users/disable', {'id': 3, 'disabled': True})[0], 200)
            self.assertEqual(team['viewer'].get('/api/workspace/datasets')[0], 401)   # the session died with the account
            status, body = Client(base).login('viewer')
            self.assertEqual((status, body['error']), (403, '这个账号已停用，找管理员'))   # the right password, so the person is told why

    def test_an_admin_cannot_lock_themselves_out_or_leave_the_workspace_without_one(self):
        with self.service() as (base, _):
            admin = Client(base)
            admin.login('root')
            self.assertEqual(admin.post('/api/users/update', {'id': 1, 'role': 'viewer'})[0], 400)
            self.assertEqual(admin.post('/api/users/disable', {'id': 1, 'disabled': True})[0], 400)
            self.assertEqual(admin.post('/api/users/update', {'id': 99, 'role': 'viewer'})[0], 404)
            self.assertEqual(admin.post('/api/users/update', {'id': 1})[0], 400)
            self.assertEqual(admin.get('/api/auth/me')[1]['user']['role'], 'admin')

    def test_a_token_works_as_its_owner_but_cannot_make_tokens_or_manage_people(self):
        with self.service() as (base, _):
            team = self.team(base)
            _, made = team['builder'].post('/api/auth/tokens', {'label': 'mcp'})
            script = Client(base)
            bearer = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
            self.assertEqual(script.get('/api/workspace/datasets', **bearer)[0], 200)
            self.assertEqual(script.post('/api/workspace/datasets/upload', {'files': [table_part()]}, **bearer)[0], 200)
            self.assertEqual(script.get('/api/users', **bearer)[0], 403)
            self.assertEqual(script.post('/api/auth/tokens', {'label': 'more'}, **bearer)[0], 403)
            self.assertEqual(script.post('/api/auth/password', {'current': GOOD, 'new': 'another long one'}, **bearer)[0], 403)
            self.assertEqual(script.get('/api/auth/me', headers={'Authorization': 'Bearer otp_nope'})[0], 401)
            team['builder'].post('/api/auth/tokens/revoke', {'id': made['id']})
            self.assertEqual(script.get('/api/workspace/datasets', **bearer)[0], 401)
            _, later = team['builder'].post('/api/auth/tokens', {'label': 'later'})
            bearer = {'headers': {'Authorization': f'Bearer {later["token"]}'}, 'origin': None}
            team['admin'].post('/api/users/update', {'id': 2, 'role': 'viewer'})
            self.assertEqual(script.post('/api/workspace/datasets/upload', {'files': [table_part('u.csv')]}, **bearer)[0], 401)   # a role change revokes the tokens too
            builder = Client(base)
            builder.login('builder')
            _, again = builder.post('/api/auth/tokens', {'label': 'viewer now'})
            self.assertEqual(script.post('/api/workspace/datasets/upload', {'files': [table_part('u.csv')]}, headers={'Authorization': f'Bearer {again["token"]}'}, origin=None)[0], 403)

    def test_logging_out_ends_the_session_on_the_server(self):
        with self.service() as (base, _):
            admin = Client(base)
            admin.login('root')
            stolen = admin.cookie
            self.assertEqual(admin.post('/api/auth/logout')[0], 200)
            self.assertIn('Max-Age=0', admin.last_headers['Set-Cookie'])
            replay = Client(base)
            replay.cookie = stolen
            self.assertEqual(replay.get('/api/auth/me')[0], 401)

    def test_every_sign_in_starts_a_new_session(self):
        with self.service() as (base, _):
            first, second = Client(base), Client(base)
            first.login('root')
            second.login('root')
            self.assertNotEqual(first.cookie, second.cookie)

    def test_a_person_cannot_reset_their_own_password_without_the_current_one(self):
        with self.service() as (base, _):
            admin = Client(base)
            admin.login('root')
            status, body = admin.post('/api/users/reset-password', {'id': 1, 'password': 'a stolen session picks'})
            self.assertEqual(status, 403)
            self.assertIn('现在的密码', body['error'])
            self.assertEqual(Client(base).login('root')[0], 200)   # the old password still works

    def test_a_token_dies_with_the_password_it_was_made_under(self):
        with self.service() as (base, _):
            team = self.team(base)
            _, made = team['builder'].post('/api/auth/tokens', {'label': 'mcp'})
            script = Client(base)
            bearer = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
            self.assertEqual(script.get('/api/workspace/datasets', **bearer)[0], 200)
            self.assertEqual(team['builder'].post('/api/auth/password', {'current': GOOD, 'new': 'a newer long password'})[0], 200)
            self.assertEqual(script.get('/api/workspace/datasets', **bearer)[0], 401)

    def test_signing_in_again_ends_the_session_the_browser_had(self):
        with self.service() as (base, _):
            browser = Client(base)
            browser.login('root')
            old = browser.cookie
            browser.login('root')
            self.assertNotEqual(browser.cookie, old)
            stale = Client(base)
            stale.cookie = old
            self.assertEqual(stale.get('/api/auth/me')[0], 401)

    def test_a_sign_in_body_is_capped_at_four_kilobytes_and_every_answer_carries_security_headers(self):
        with self.service() as (base, _):
            guest = Client(base)
            status, body = guest.login('root', 'x' * 5000)
            self.assertEqual((status, body['error']), (413, '请求太大。'))
            self.assertEqual(guest.get('/api/ontology/health')[0], 200)
            headers = guest.last_headers
            self.assertEqual((headers['X-Content-Type-Options'], headers['Referrer-Policy']), ('nosniff', 'no-referrer'))
            self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
            self.assertEqual(headers['Server'], 'ontopoc')

    def test_a_request_for_another_host_name_is_refused(self):
        with self.service() as (base, _):
            guest = Client(base)
            self.assertEqual(guest.get('/api/ontology/health', headers={'Host': 'evil.example'})[0], 403)


class BehindAProxyTests(GateTestCase):
    def test_an_https_address_makes_the_cookie_secure_and_is_the_origin_a_post_must_carry(self):
        with self.service(origins=['https://onto.example.com']) as (base, _):
            admin = Client(base)
            host = {'Host': 'onto.example.com'}
            status, _ = admin.call('POST', '/api/auth/login', {'username': 'root', 'password': GOOD}, origin='https://onto.example.com', headers=host)
            self.assertEqual(status, 200)
            self.assertTrue(admin.last_headers['Set-Cookie'].endswith('; Secure'))
            self.assertEqual(admin.call('POST', '/api/users', {'username': 'x', 'display_name': 'x', 'role': 'viewer', 'password': GOOD}, origin='http://onto.example.com', headers=host)[0], 403)
            self.assertTrue(admin.cookie_name.startswith('__Host-'))   # a browser refuses it unless it is Secure and for this host alone
            self.assertEqual(admin.call('GET', '/api/auth/me', headers=host)[0], 200)

    def test_a_plain_http_address_that_is_not_this_machine_is_refused_at_start(self):
        with tempfile.TemporaryDirectory() as out, self.assertRaises(ValueError) as caught:
            ontology_server.make_server(port=0, gateway=None, output_dir=Path(out), origins=['http://onto.example.com'])
        self.assertIn('必须用 https', str(caught.exception))
        with tempfile.TemporaryDirectory() as out, self.assertRaises(ValueError):
            ontology_server.make_server(port=0, gateway=None, output_dir=Path(out), origins=['onto.example.com'])

    def test_the_caller_is_the_address_the_proxy_saw_and_not_what_came_before_it(self):
        class Fake:
            def __init__(self, peer='127.0.0.1', *lines):
                self.client_address, self.headers = (peer, 5), HTTPMessage()
                for line in lines:
                    self.headers['X-Forwarded-For'] = line   # one header line each, as a proxy that appends its own sends them
        proxied = Gate(':memory:', 0, ['https://onto.example.com'])
        self.assertEqual(proxied.client(Fake('127.0.0.1', '1.1.1.1, 2.2.2.2')), '2.2.2.2')   # the left-hand entries are whatever the caller wrote
        self.assertEqual(proxied.client(Fake('127.0.0.1', '9.9.9.9', '2.2.2.2')), '2.2.2.2')   # a second header line: the proxy's own is the last
        self.assertEqual(proxied.client(Fake('10.1.1.1', '2.2.2.2')), '10.1.1.1')   # a peer that is not the configured proxy is not believed
        self.assertEqual(Gate(':memory:', 0, ['https://onto.example.com'], trusted_proxies=['10.1.1.1']).client(Fake('10.1.1.1', '2.2.2.2')), '2.2.2.2')
        self.assertEqual(Gate(':memory:', 0).client(Fake('127.0.0.1', '1.1.1.1, 2.2.2.2')), '127.0.0.1')   # with no proxy configured the header is ignored


class NoAuthTests(GateTestCase):
    def test_no_auth_needs_the_dev_switch_and_refuses_an_origin_and_a_proxied_request(self):
        with tempfile.TemporaryDirectory() as out:
            with mock.patch.dict(os.environ, {'ONTOPOC_DEV': ''}), self.assertRaises(ValueError) as caught:
                ontology_server.make_server(port=0, gateway=None, output_dir=Path(out), no_auth=True)
            self.assertIn('ONTOPOC_DEV=1', str(caught.exception))
            with self.assertRaises(ValueError) as caught:
                ontology_server.make_server(port=0, gateway=None, output_dir=Path(out), no_auth=True, origins=['https://onto.example.com'])
            self.assertIn('--origin', str(caught.exception))
        with self.service(first_admin=False, no_auth=True) as (base, _):
            guest = Client(base)
            for header in ('X-Forwarded-For', 'X-Forwarded-Host', 'Forwarded', 'X-Real-IP'):
                self.assertEqual(guest.get('/api/workspace/datasets', headers={header: '203.0.113.9'})[0], 403, header)
            self.assertEqual(guest.get('/api/workspace/datasets')[0], 200)

    def test_no_auth_keeps_the_old_local_behaviour_and_makes_everyone_the_local_admin(self):
        with self.service(first_admin=False, no_auth=True) as (base, _):
            guest = Client(base)
            self.assertEqual(guest.get('/api/workspace/datasets')[0], 200)
            self.assertEqual(guest.get('/api/ontology/health')[1]['stale'], False)
            status, body = guest.get('/api/auth/me')
            self.assertEqual((status, body['user']['role'], body['auth']), (200, 'admin', False))
            self.assertEqual(guest.post('/api/users', {'username': 'x'})[0], 400)
            self.assertEqual(guest.get('/api/workspace/datasets', headers={'Host': 'evil.example'})[0], 403)


FROZEN_ROUTES = Path(__file__).parent / 'golden' / 'route_roles_0ada7294.json'   # the role table as it was at 0ada7294, before custom roles (method, pattern, role)
FROZEN_RANK = {'viewer': 1, 'builder': 2, 'admin': 3}


def frozen_allows(role: str, needed: str) -> bool:
    """access.allows as it was at 0ada7294."""
    return needed in (PUBLIC, SESSION) or FROZEN_RANK[role] >= FROZEN_RANK['builder' if needed == UNLIMITED else needed]


class _SharedConnection:
    """The gate's own connections, served from one: closing it is a no-op, so a sweep of every route does not open the file thousands of times."""
    def __init__(self, conn):
        self.conn = conn

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def close(self):
        pass


class BuiltinRolesTests(unittest.TestCase):
    """Custom roles (rights.py) narrow a built-in role; the three built-in roles themselves must decide every route exactly as the role table did before."""

    def test_builtin_roles_decide_every_route_as_before(self):
        frozen = [(m, re.compile(p), r) for m, p, r in json.loads(FROZEN_ROUTES.read_text(encoding='utf-8'))]

        def frozen_role(method, path):
            return next((r for m, p, r in frozen if m == method and p.fullmatch(path)), 'admin')

        from tests.test_token_no_confirm import paths
        concrete = sorted({c for _, p, _ in frozen for c in paths(p.pattern)})
        with tempfile.TemporaryDirectory() as out:
            conn = open_workspace(Path(out) / 'workspace.sqlite')
            cookies = {}
            for role in ('viewer', 'builder', 'admin'):
                made = accounts.create_user(conn, f'{role}1', f'{role.title()} One', role, GOOD, 'test', must_change=False)
                cookies[role] = accounts.start_session(conn, made['id'])
            gate = Gate(str(Path(out) / 'workspace.sqlite'), 8000)
            shared = _SharedConnection(conn)
            decided, differ = 0, []
            with mock.patch.object(gate, 'connect', lambda: shared):
                for path in concrete:
                    for method in ('GET', 'POST'):
                        for role, cookie in cookies.items():
                            replies = []

                            class Handler:
                                client_address = ('127.0.0.1', 5)

                                def __init__(self):
                                    self.path, self.headers = path, HTTPMessage()
                                    self.headers['Host'] = '127.0.0.1:8000'
                                    self.headers['Origin'] = 'http://127.0.0.1:8000'
                                    self.headers['Cookie'] = f'{auth_http.COOKIE}={cookie}'

                                def reply(self, status, body, headers=None):
                                    replies.append(status)

                            let_in = contextvars.copy_context().run(gate.admit, Handler(), method)   # what the gate sets for the request (actor, reader) ends with it
                            expected = frozen_allows(role, frozen_role(method, path))
                            decided += 1
                            if (let_in, replies) != (expected, [] if expected else [403]):
                                differ.append((role, method, path, let_in, replies))
            conn.close()
        self.assertEqual(differ, [])
        self.assertEqual(decided, len(concrete) * 2 * 3)
        self.assertGreater(len(concrete), 200)


# Every route added after the frozen table (FROZEN_ROUTES): which built-in roles it lets in. Extend it with each new route: the test below fails until it is.
NEW_ROUTES = {
    ('POST', r'/api/workspace/dashboards/chat/(start|propose|apply)'): ('builder', 'admin'),   # a board made from the chat (board_chat): a builder at the page, nothing saved
    ('GET', r'/api/users/roles'): ('admin',),
    ('POST', r'/api/users/roles(/(update|delete))?'): ('admin',),
    ('GET', r'/api/workspace/editors'): ('builder', 'admin'),
    ('POST', r'/api/workspace/editors'): ('builder', 'admin'),
    ('GET', r'/api/workspace/skills(/.+)?'): ('viewer', 'builder', 'admin'),   # the skill library (skill_library): a builder every space skill, anyone else the confirmed ones their use list lets them use
    ('POST', r'/api/workspace/skills(/(update|confirm))?'): ('builder', 'admin'),
    ('POST', r'/api/workspace/skills/run'): ('viewer', 'builder', 'admin'),   # a skill's script asked to run, by the person who reads what the script reads
    ('POST', r'/api/workspace/skills/decide'): ('builder', 'admin'),
    ('GET', r'/api/workspace/memory(/[0-9]+)?'): ('viewer', 'builder', 'admin'),   # memory items (memory_items): what a reader may read of them, with their own switch
    ('POST', r'/api/workspace/memory/propose'): ('viewer', 'builder', 'admin'),   # a person's own proposal
    ('POST', r'/api/workspace/memory/edit'): ('viewer', 'builder', 'admin'),   # its proposer or a builder, checked on the item
    ('POST', r'/api/workspace/memory/switch'): ('viewer', 'builder', 'admin'),   # one's own switch
    ('POST', r'/api/workspace/memory/decide'): ('builder', 'admin'),   # confirmed, rejected, replaced or kept by a builder who did not write it
    ('GET', r'/api/workspace/type-groups'): ('viewer', 'builder', 'admin'),
    ('POST', r'/api/workspace/type-groups'): ('builder', 'admin'),
    ('GET', r'/api/workspace/shared(/[^/]+)?'): ('viewer', 'builder', 'admin'),
    ('POST', r'/api/workspace/shared(/(update|confirm|delete|reach))?'): ('builder', 'admin'),
    ('POST', r'/api/workspace/datasets/stage/discard'): ('builder', 'admin'),   # streaming import: staged files, as the upload that names them
    ('POST', r'/api/workspace/datasets/stage'): ('builder', 'admin'),
    ('GET', r'/api/workspace/measures(/[^/]+)?'): ('viewer', 'builder', 'admin'),   # confirmed measures (measures): a viewer the confirmed ones on what they may read
    ('POST', r'/api/workspace/measures(/(update|confirm|delete))?'): ('builder', 'admin'),
    ('GET', r'/api/workspace/ask-schedules(/[0-9]+)?'): ('viewer', 'builder', 'admin'),   # scheduled questions (ask_schedules): who may edit one is checked on the row, not by role
    ('POST', r'/api/workspace/ask-schedules(/(update|delete|pause|resume))?'): ('viewer', 'builder', 'admin'),
    ('POST', r'/api/workspace/ask-schedules/subscribe'): ('viewer', 'builder', 'admin'),
    ('GET', r'/api/workspace/report-templates(/[0-9]+)?'): ('viewer', 'builder', 'admin'),   # report templates (report_templates): who may open one is checked on the row
    ('POST', r'/api/workspace/report-templates(/(update|delete))?'): ('builder', 'admin'),
    ('POST', r'/api/workspace/report-templates/run'): ('viewer', 'builder', 'admin'),
    # /api/v1 (api_v1): reads for everyone signed in; the action request reaches a viewer, whose handler refuses them with its code (BELOW_RANK)
    ('GET', r'/api/v1/ontology'): ('viewer', 'builder', 'admin'),
    ('GET', r'/api/v1/types/[^/]+'): ('viewer', 'builder', 'admin'),
    ('POST', r'/api/v1/objects/load'): ('viewer', 'builder', 'admin'),
    ('POST', r'/api/v1/objects/aggregate'): ('viewer', 'builder', 'admin'),
    ('POST', r'/api/v1/functions/call'): ('viewer', 'builder', 'admin'),
    ('GET', r'/api/v1/functions/runs/[0-9]+'): ('viewer', 'builder', 'admin'),
    ('POST', r'/api/v1/actions/request'): ('viewer', 'builder', 'admin'),
    ('GET', r'/api/v1/actions/requests(/[^/]+)?'): ('viewer', 'builder', 'admin'),
    ('GET', r'/api/v1/openapi\.json'): ('viewer', 'builder', 'admin'),
    ('GET', r'/api/workspace/audit(/export)?'): ('viewer', 'builder', 'admin'),   # the workspace log, each reader's own share of it (audit_log)
    ('GET', r'/api/workspace/audit/verify'): ('admin',),   # the chain check reads every line
    ('GET', r'/api/workspace/model'): ('admin',),   # the Model page (model_page): the model, the service state, the limits and the recent calls; never a key
    ('GET', r'/api/workspace/model/calls'): ('admin',),   # the record of model calls as CSV or JSON (model_export); never a token
    ('POST', r'/api/workspace/model/choose'): ('admin',),   # an admin chooses the active model for a place (model_choice); never a token
    ('POST', r'/api/workspace/model/limits'): ('admin',),   # an admin sets the month's cap, the share of it one person may use and the off switch (model_ledger); never a token
    ('POST', r'/api/workspace/actions/batch(/(decide|withdraw|undo))?'): ('builder', 'admin'),   # one action over an object set (action_batches)
    ('POST', r'/api/workspace/actions/notify/(preview|test|resend)'): ('builder', 'admin'),   # a notice's text for one object, a test send to oneself, an e-mail sent again (notices)
}


class LiveRouteTableTests(unittest.TestCase):
    """The frozen table proves the routes it holds decide as before; a route added since is stated here, and the gate is held to it."""

    def test_every_route_added_since_the_frozen_table_is_stated_and_decided_as_stated(self):
        frozen = {(m, p) for m, p, _ in json.loads(FROZEN_ROUTES.read_text(encoding='utf-8'))}
        live = {(m, p) for m, p, _, _ in access.TABLE}
        self.assertEqual(sorted(frozen - live), [], 'a frozen route left the table')
        self.assertEqual(sorted(live - frozen), sorted(NEW_ROUTES), 'a route was added: state which built-in roles it lets in (NEW_ROUTES)')
        for method, pattern, _, cap in access.TABLE:
            if method == 'POST':
                self.assertTrue(cap is not None or pattern in access.NO_CAP, pattern)   # a capability, or the reason it has none
        from tests.test_token_no_confirm import paths
        with tempfile.TemporaryDirectory() as out:
            conn = open_workspace(Path(out) / 'workspace.sqlite')
            cookies = {role: accounts.start_session(conn, accounts.create_user(conn, f'{role}1', f'{role.title()} One', role, GOOD, 'test', must_change=False)['id'])
                       for role in ('viewer', 'builder', 'admin')}
            gate = Gate(str(Path(out) / 'workspace.sqlite'), 8000)
            shared, differ, decided = _SharedConnection(conn), [], 0
            with mock.patch.object(gate, 'connect', lambda: shared):
                for (method, pattern), let_in in NEW_ROUTES.items():
                    for path in paths(pattern):
                        for role, cookie in cookies.items():
                            replies = []

                            class Handler:
                                client_address = ('127.0.0.1', 5)

                                def __init__(self):
                                    self.path, self.headers = path, HTTPMessage()
                                    self.headers['Host'] = '127.0.0.1:8000'
                                    self.headers['Origin'] = 'http://127.0.0.1:8000'
                                    self.headers['Cookie'] = f'{auth_http.COOKIE}={cookie}'

                                def reply(self, status, body, headers=None):
                                    replies.append(status)

                            decided += 1
                            if contextvars.copy_context().run(gate.admit, Handler(), method) != (role in let_in):   # as above: nothing outlives the request
                                differ.append((role, method, path))
            conn.close()
        self.assertEqual(differ, [])
        self.assertGreaterEqual(decided, len(NEW_ROUTES) * 3)


class ImpactRouteTests(unittest.TestCase):
    def test_the_impact_of_a_change_and_the_receipts_are_for_builders(self):
        for method, path in (('POST', '/api/workspace/impact'), ('GET', '/api/workspace/receipt'), ('POST', '/api/workspace/receipt')):
            self.assertEqual(required_role(method, path), 'builder', (method, path))


if __name__ == '__main__':
    unittest.main()
