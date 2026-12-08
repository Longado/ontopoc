"""What this server is set up for (GET /api/workspace/readiness) and what its routes refuse agree, capability by capability, set up and not: the answer comes
from the same check the refusing route makes, so the page never offers what the service refuses. A person signed in reads a boolean and a reason code for each
capability; only an admin reads the name of the setting to change, and nobody reads a host list."""
import re
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from ontology_poc_generator import access, notices, pipeline_python, readiness as readiness_module, source_connect
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_access import Client, GateTestCase
from tests.test_outside_mcp import ENV as MCP_ENV, OutsideCase
from tests.test_pipeline_python import csv_part, spec
from tests.test_source_rest import ENV as REST_ENV, RestCase
from tests.test_sources import PASSWORD, SourceCase
from tests.test_two_person import SigningTestCase
from tests.test_writeback import ACTION, ENV as WRITEBACK_ENV, Receiver, WritebackCase, config

READINESS = '/api/workspace/readiness'
CAPABILITIES = ['model', 'rest_hosts', 'postgresql', 'mysql', 'sqlserver', 'python_step', 'writeback_hosts', 'mcp_hosts', 'email']
REAL_DRIVER_MISSING = getattr(source_connect, 'driver_missing', None)


def readiness(client, name):
    status, body = client.get(READINESS)
    assert status == 200, body
    return body['capabilities'][name]


class StubModel:
    """A model that is configured and is never asked: the route under test refuses or goes on before any call."""
    model = 'stub'

    def complete_json(self, **_):
        raise AssertionError('the model was asked')


class AnswerTests(GateTestCase):
    def test_the_route_is_for_anyone_signed_in(self):
        self.assertEqual(access.route_role('GET', READINESS), access.SESSION)
        with self.service() as (base, out):
            self.assertEqual(Client(base).get(READINESS)[0], 401)

    def test_every_capability_answers_and_only_an_admin_reads_the_setting_and_nobody_a_host(self):
        with mock.patch.dict('os.environ', {REST_ENV: 'orders-api.example.test', WRITEBACK_ENV: 'hooks.example.test:8443', MCP_ENV: '10.9.8.0/24'}), \
                self.service() as (base, out):
            team = self.team(base)
            for who in ('viewer', 'builder', 'admin'):
                status, body = team[who].get(READINESS)
                self.assertEqual(status, 200, body)
                self.assertEqual(list(body['capabilities']), CAPABILITIES)
                self.assertEqual(body['admin'], who == 'admin')
                for name, state in body['capabilities'].items():
                    self.assertIsInstance(state['available'], bool, name)
                    self.assertEqual(state['reason'] is None, state['available'], name)
                    self.assertIn(state['reason'], (None, *readiness_module.REASONS), name)
                    self.assertEqual('setting' in state, who == 'admin', (who, name))
                said = str(body)
                for host in ('orders-api.example.test', 'hooks.example.test', '10.9.8.0'):
                    self.assertNotIn(host, said, who)
                if who != 'admin':
                    self.assertNotIn('ONTOPOC_', said)
            admin = team['admin'].get(READINESS)[1]['capabilities']
            self.assertEqual((admin['rest_hosts']['setting'], admin['writeback_hosts']['setting'], admin['mcp_hosts']['setting']), (REST_ENV, WRITEBACK_ENV, MCP_ENV))
            self.assertTrue(admin['rest_hosts']['available'] and admin['writeback_hosts']['available'] and admin['mcp_hosts']['available'])

    def test_the_page_knows_every_reason_code_an_answer_can_carry(self):
        page = (Path(__file__).resolve().parents[1] / 'landing-page/src/app/readinessModel.js').read_text(encoding='utf-8')
        listed = re.search(r'READINESS_REASONS = \[([^\]]*)\]', page).group(1)
        self.assertEqual(tuple(re.findall(r'"([a-z_]+)"', listed)), readiness_module.REASONS)
        self.assertTrue({*readiness_module.PYTHON_STEP, 'nobody', 'token', 'demo'} <= set(readiness_module.REASONS))


class ModelAgreementTests(GateTestCase):
    def test_the_model_is_ready_exactly_when_a_model_route_does_not_refuse_for_want_of_a_key(self):
        for gateway in (None, StubModel()):
            with self.subTest(configured=gateway is not None), self.service(gateway=gateway) as (base, out):
                builder = self.team(base)['builder']
                state = readiness(builder, 'model')
                status, body = builder.post('/api/workspace/dashboards/draft', {'sentence': ''})
                self.assertEqual(state['available'], status != 503, body)
                self.assertEqual(state['reason'], None if gateway else 'no_model_key')
                self.assertEqual(state['action'], None if gateway else 'set_env')


class RestAgreementTests(RestCase):
    def test_rest_hosts_are_ready_exactly_when_a_rest_source_is_saved(self):
        with self.service() as (base, out):
            admin = self.people(base)['admin']
            for listed in ('', f'127.0.0.1:{self.api.port}'):
                with self.subTest(listed=listed), mock.patch.dict('os.environ', {REST_ENV: listed}):
                    state = readiness(admin, 'rest_hosts')
                    status, body = self.ask(admin, 'post', '/api/workspace/sources', self.rest(name=f'api{len(listed)}'))
                    self.assertEqual(state['available'], status == 200, body)
                    if not listed:
                        self.assertEqual((state['reason'], state['action'], state['setting']), ('no_hosts', 'set_env', REST_ENV))
                        self.assertIn('not_set_up', body['error'])


class DriverAgreementTests(SourceCase):
    def test_each_database_type_is_ready_exactly_when_a_source_of_it_is_saved(self):
        real = source_connect.importlib.util.find_spec
        with self.service() as (base, out), mock.patch.object(source_connect, 'driver_missing', REAL_DRIVER_MISSING):
            admin = self.people(base)['admin']
            for kind in source_connect.KINDS:
                for here in (False, True):
                    module = source_connect.DRIVERS[kind][0]
                    found = lambda name, *a, module=module, here=here: (object() if here else None) if name == module else real(name, *a)
                    with self.subTest(kind=kind, here=here), mock.patch.object(source_connect.importlib.util, 'find_spec', side_effect=found):
                        state = readiness(admin, kind)
                        fields = {'name': f'{kind}-{here}', 'kind': kind, 'host': 'localhost', 'database': 'd', 'username': 'u', 'password': PASSWORD}
                        status, body = self.ask(admin, 'post', '/api/workspace/sources', fields)
                        self.assertEqual(state['available'], here)
                        self.assertEqual(state['available'], status == 200, body)
                        if not here:
                            self.assertEqual((state['reason'], state['action'], state['setting']), ('no_driver', 'install', 'ontopoc[sources]'))
                            self.assertIn(source_connect.DRIVERS[kind][1], body['error'])


def fake_sandbox(step, rows, on_row=None):
    """The sandbox as if it ran: one value per row, nothing run."""
    for rid, values in rows:
        on_row(rid, [str(values.get('note', '')).upper()])
    return [], {'outcome': 'ok', 'stderr_tail': ''}


class PythonAgreementTests(SigningTestCase):
    def setUp(self):
        super().setUp()
        pipeline_python._CHECKED.clear()

    def test_the_python_step_is_ready_exactly_when_its_preview_is_not_refused(self):
        here = {'available': True, 'reason': None, 'code': None, 'runtime': {}}
        missing = {'available': False, 'reason': 'the pinned wasmtime is not installed', 'code': 'no_wasmtime', 'runtime': {}}
        with self.service() as (base, out):
            team = self.people(base, 'ann')
            admin, ann = team['admin'], team['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [csv_part()]})[0], 200)
            self.assertEqual(ann.post('/api/workspace/pipelines', {'name': 'shout', 'spec': spec()})[0], 200)
            for found, on, reason in ((missing, True, 'no_wasmtime'), (here, False, 'switched_off'), (here, True, None)):
                with self.subTest(reason=reason), mock.patch.object(pipeline_python, 'availability', return_value=found), \
                        mock.patch.object(pipeline_python, '_sandbox_run', side_effect=fake_sandbox):
                    self.assertEqual(admin.post('/api/settings', {'python_steps': on})[0], 200)
                    state = readiness(ann, 'python_step')
                    status, body = ann.post('/api/workspace/pipelines/preview', {'id': 'shout', 'node': 'py'})
                    self.assertEqual(state['available'], status != 409, body)
                    self.assertEqual(state['reason'], reason)
                    self.assertEqual(readiness(admin, 'python_step').get('setting') is not None, reason is not None)


class WritebackAgreementTests(WritebackCase):
    def test_writeback_hosts_are_ready_exactly_when_a_writeback_is_saved(self):
        with Receiver() as hook, self.service() as (base, out):
            team = self.ready(base)
            for listed in ('', f'127.0.0.1:{hook.port}'):
                with self.subTest(listed=listed), mock.patch.dict('os.environ', {WRITEBACK_ENV: listed}):
                    state = readiness(team['ann'], 'writeback_hosts')
                    status, body = self.save(team['ann'], config(hook.url))
                    self.assertEqual(state['available'], status == 200, body)
                    if not listed:
                        self.assertEqual((state['reason'], state['action']), ('no_hosts', 'set_env'))
                        self.assertNotIn('setting', state)   # a builder: the reason code, not the setting
                        self.assertIn('not_set_up', body['error'])
                        self.assertNotIn(WRITEBACK_ENV, body['error'])


class McpAgreementTests(OutsideCase):
    def test_mcp_hosts_are_ready_exactly_when_an_outside_server_is_registered(self):
        with self.service() as (base, out):
            admin = self.people(base)['admin']
            for listed in ('', f'127.0.0.1:{self.mcp.port}'):
                with self.subTest(listed=listed), mock.patch.dict('os.environ', {MCP_ENV: listed}):
                    state = readiness(admin, 'mcp_hosts')
                    status, body = admin.post('/api/workspace/mcp-servers', self.server_fields(name=f'depot{len(listed)}'))
                    self.assertEqual(state['available'], status == 200, body)
                    if not listed:
                        self.assertEqual((state['reason'], state['setting']), ('no_hosts', MCP_ENV))
                        self.assertIn('not_set_up', body['error'])


class EmailAgreementTests(GateTestCase):
    def test_email_is_ready_exactly_when_a_notice_by_email_is_queued_and_not_skipped(self):
        with self.service() as (base, out):
            team = self.team(base)
            for configured in (False, True):
                if configured:
                    status, body = team['admin'].post('/api/settings', {'smtp': {'host': 'localhost', 'port': 2525, 'from_address': 'ontopoc@example.test', 'tls': 'none'}})
                    self.assertEqual(status, 200, body)
                with self.subTest(configured=configured):
                    state = readiness(team['builder'], 'email')
                    conn = open_workspace(out / 'workspace.sqlite')
                    try:
                        run = notices.open_run(conn, 'action', 'readiness', None, 'test')
                        notices.send(conn, run, {'id': 2, 'attrs': {'email': 'ann@example.test'}}, 'email', 'readiness', None, 'text', 'subject')
                        outcome, reason = conn.execute("SELECT outcome, reason FROM notify_delivery WHERE run_id = ? AND channel = 'email'", (run,)).fetchone()
                        conn.commit()
                    finally:
                        conn.close()
                    self.assertEqual(state['available'], outcome == 'queued', (outcome, reason))
                    if not configured:
                        self.assertEqual((state['reason'], reason), ('no_mail_server', 'no_mail_server'))


if __name__ == '__main__':
    unittest.main()
