"""The Model page (GET /api/workspace/model, an admin's): the model each place of the product uses, the service state, the call limits and the recent calls with
their cost. The gateway is fake and holds a made-up key; the page and the call log must never show it, and the log holds no prompt, reply or user text."""
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ontology_poc_generator import agent_harness, ask_budget
from ontology_poc_generator.agent_harness import AGENTS, LoggedGateway, ask_model
from ontology_poc_generator.recognition import ModelCompletion, RecognitionError
from tests.test_access import GateTestCase
from tests.test_ontology_ask_server import CSV, QuestionModel

KEY = 'sk-test-PLANTEDKEY-0123456789abcdef'
PURPOSE = '哪个客户订单最多？ planted-question-text'


class UsageModel(QuestionModel):
    """A fake service that holds a key, reports token usage and the provider it runs at, as OpenAICompatibleGateway does."""
    _api_key = KEY
    provider = 'deepseek'
    reads_images = False

    def __init__(self):
        self.model = 'deepseek-flash'

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        done = super().complete_json(system_prompt=system_prompt, user_prompt=user_prompt)
        return ModelCompletion(provider=done.provider, model=done.model, content=done.content, usage={'prompt_tokens': 1000, 'completion_tokens': 500})


class Plain:
    """A gateway with nothing but complete_json; the log wraps it."""
    model = 'some-model'

    def __init__(self, reply=None):
        self.reply = reply if reply is not None else ModelCompletion(provider='f', model='some-model', content='{}', usage={'prompt_tokens': 2000, 'completion_tokens': 1000})

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def lines_of(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


class CallLogTests(unittest.TestCase):
    def logged(self, gateway, **kw):
        out = tempfile.TemporaryDirectory()
        self.addCleanup(out.cleanup)
        path = Path(out.name) / 'model_calls.jsonl'
        return LoggedGateway(gateway, path, **kw), path

    def test_a_line_carries_tokens_and_the_cost_estimate_at_the_operators_prices(self):
        gateway, path = self.logged(Plain(), price_in=0.5, price_out=2.0)   # per million tokens
        ask_model(gateway, 'question_writer', 'p.v1', 'system words', {'q': 'user words'})
        line = lines_of(path)[0]
        self.assertEqual((line['tokens_in'], line['tokens_out']), (2000, 1000))
        self.assertAlmostEqual(line['cost'], (2000 * 0.5 + 1000 * 2.0) / 1_000_000)
        self.assertEqual((line['agent'], line['outcome'], line['model']), ('question_writer', 'ok', 'some-model'))

    def test_without_prices_the_cost_is_null_not_guessed(self):
        gateway, path = self.logged(Plain())
        ask_model(gateway, 'question_writer', 'p.v1', 's', {})
        line = lines_of(path)[0]
        self.assertIsNone(line['cost'])
        self.assertEqual(line['tokens_in'], 2000)

    def test_a_failed_call_is_a_line_with_its_outcome_and_no_tokens(self):
        gateway, path = self.logged(Plain(RecognitionError('model request failed: HTTP Error 402: Payment Required')), price_in=1, price_out=1)
        ask_model(gateway, 'question_writer', 'p.v1', 's', {})
        line = lines_of(path)[0]
        self.assertEqual(line['outcome'], 'request')
        self.assertIsNone(line['cost'])

    def test_no_prompt_reply_user_text_or_key_is_in_the_file(self):
        gateway, path = self.logged(Plain(ModelCompletion(provider='f', model='m', content='{"answer": "planted-reply-text"}', usage={'prompt_tokens': 1, 'completion_tokens': 1})))
        gateway._gateway._api_key = KEY
        ask_model(gateway, 'question_writer', 'p.v1', 'planted-system-text', {'question': 'planted-user-text'})
        text = path.read_text(encoding='utf-8')
        for secret in ('planted-system-text', 'planted-user-text', 'planted-reply-text', KEY, 'sk-test'):
            self.assertNotIn(secret, text)

    def test_the_file_is_pruned_to_the_newest_lines(self):
        gateway, path = self.logged(Plain(), keep=50)
        for n in range(200):
            gateway.log_call({'at': f'2026-12-15T00:00:{n % 60:02d}+00:00', 'agent': 'question_writer', 'prompt_version': f'v{n}', 'model': 'm', 'ms': 1, 'outcome': 'ok'})
        kept = lines_of(path)
        self.assertLessEqual(len(kept), 60)   # a little over keep is allowed between prunes
        self.assertGreaterEqual(len(kept), 50)
        self.assertEqual(kept[-1]['prompt_version'], 'v199')   # the newest stay
        self.assertEqual([r['prompt_version'] for r in kept], [f'v{n}' for n in range(200 - len(kept), 200)])

    def test_a_restart_counts_the_lines_already_in_the_file(self):
        gateway, path = self.logged(Plain(), keep=20)
        for n in range(15):
            gateway.log_call({'agent': 'question_writer', 'prompt_version': f'v{n}', 'outcome': 'ok'})
        again = LoggedGateway(Plain(), path, keep=20)
        for n in range(15, 60):
            again.log_call({'agent': 'question_writer', 'prompt_version': f'v{n}', 'outcome': 'ok'})
        self.assertLessEqual(len(lines_of(path)), 30)


class ModelPageTests(GateTestCase):
    def asked(self, base, admin):
        status, run = admin.post('/api/ontology/build', {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode(), 'purpose': PURPOSE})
        self.assertEqual(status, 200, run)

    def test_an_admin_reads_the_model_the_state_the_limits_and_the_recent_calls(self):
        with mock.patch.dict(os.environ, {'EIP_MODEL_PRICE_IN': '1.0', 'EIP_MODEL_PRICE_OUT': '2.0'}), self.service(gateway=UsageModel()) as (base, out):
            admin = self.team(base)['admin']
            self.asked(base, admin)
            status, page = admin.get('/api/workspace/model')
            self.assertEqual(status, 200, page)
            self.assertEqual(page['service']['configured'], True)
            self.assertEqual((page['service']['model'], page['service']['provider']), ('deepseek-flash', 'deepseek'))
            self.assertEqual(page['service']['prices_set'], True)
            self.assertEqual(page['service']['last_call']['outcome'], 'ok')
            places = {p['agent']: p for p in page['places']}
            self.assertEqual(set(places), set(AGENTS))   # every place the product calls a model, once
            self.assertEqual(places['question_writer']['model'], 'deepseek-flash')
            self.assertGreaterEqual(places['table_modeller']['calls'], 3)
            self.assertEqual(places['variant_matcher']['calls'], 0)
            limits = page['limits']
            self.assertEqual((limits['token_hourly'], limits['person_hourly'], limits['guest_hourly']), (ask_budget.TOKEN_LIMIT, ask_budget.PERSON_LIMIT, ask_budget.GUEST_LIMIT))
            self.assertEqual((limits['calls_per_question'], limits['steps_per_question']), (3, 5))
            self.assertEqual(limits['calls_per_pipeline_run'], 500)
            recent = page['recent']
            self.assertTrue(recent and recent == sorted(recent, key=lambda r: r['at'], reverse=True))
            self.assertEqual(set(recent[0]), {'at', 'agent', 'label', 'prompt_version', 'model', 'ms', 'outcome', 'tokens_in', 'tokens_out', 'cost'})
            self.assertAlmostEqual(recent[0]['cost'], 0.002)
            self.assertEqual(page['totals']['calls'], len(lines_of(out / 'model_calls.jsonl')))
            self.assertAlmostEqual(page['totals']['cost'], 0.002 * page['totals']['calls'])

    def test_no_key_and_no_question_text_is_in_the_response(self):
        with mock.patch.dict(os.environ, {'DEEPSEEK_API_KEY': 'sk-env-PLANTEDENV-99887766', 'EIP_MODEL_PRICE_IN': '1', 'EIP_MODEL_PRICE_OUT': '1'}), self.service(gateway=UsageModel()) as (base, out):
            admin = self.team(base)['admin']
            self.asked(base, admin)
            status, page = admin.get('/api/workspace/model')
            self.assertEqual(status, 200)
            text = json.dumps(page, ensure_ascii=False)
            for secret in (KEY, 'sk-test', 'PLANTEDKEY', 'PLANTEDENV', 'sk-env', 'planted-question-text', '哪个客户订单最多', 'api_key', 'API_KEY', 'Bearer'):
                self.assertNotIn(secret, text)
            self.assertNotIn(str(len(KEY)), [str(v) for v in page['service'].values()])   # not the key's length either
            self.assertEqual(set(page['service']), {'configured', 'model', 'provider', 'reads_images', 'prices_set', 'last_call', 'last_ok'})

    def test_a_service_with_no_model_says_not_configured_and_nothing_more(self):
        with self.service(gateway=None) as (base, out):
            status, page = self.team(base)['admin'].get('/api/workspace/model')
            self.assertEqual(status, 200)
            self.assertEqual(page['service']['configured'], False)
            self.assertIsNone(page['service']['model'])
            self.assertIsNone(page['service']['last_call'])
            self.assertEqual(page['recent'], [])
            self.assertEqual(len(page['places']), len(AGENTS))

    def test_a_failed_last_call_shows_its_outcome_only(self):
        gateway = UsageModel()
        gateway.complete_json = mock.Mock(side_effect=RecognitionError('model request failed: HTTP Error 402: Payment Required planted-provider-words'))
        with self.service(gateway=gateway) as (base, out):
            admin = self.team(base)['admin']
            admin.post('/api/ontology/build', {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode(), 'purpose': PURPOSE})
            status, page = admin.get('/api/workspace/model')
            self.assertEqual(status, 200)
            self.assertEqual(page['service']['last_call']['outcome'], 'request')
            self.assertEqual(page['service']['last_call']['http_status'], 402)
            self.assertIsNone(page['service']['last_ok'])
            self.assertNotIn('planted-provider-words', json.dumps(page))

    def test_builder_viewer_token_and_guest_get_403_and_the_log_gains_no_line(self):
        with self.service(gateway=UsageModel()) as (base, out):
            team = self.team(base)
            admin = team['admin']
            _, made = admin.post('/api/auth/tokens', {'label': 'script'})
            bearer = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
            before = self.audit_lines(out)
            self.assertEqual(team['builder'].get('/api/workspace/model')[0], 403)
            self.assertEqual(team['viewer'].get('/api/workspace/model')[0], 403)
            self.assertEqual(admin.get('/api/workspace/model', **bearer)[0], 403)   # a token of an admin is a token
            self.assertEqual(self.audit_lines(out), before)
            self.assertEqual(admin.get('/api/workspace/model')[0], 200)
            self.assertEqual(self.audit_lines(out), before)   # an admin's read writes nothing either

    def test_a_demo_guest_gets_403(self):
        from tests.test_demo_mode import Browser, serving
        with serving(True) as (base, _):
            guest = Browser(base)
            guest.call('POST', '/api/auth/demo', {})
            self.assertEqual(guest.call('GET', '/api/workspace/model')[0], 403)

    def test_a_signed_out_request_is_401(self):
        from tests.test_access import Client
        with self.service(gateway=UsageModel()) as (base, out):
            self.assertEqual(Client(base).get('/api/workspace/model')[0], 401)

    def audit_lines(self, out):
        import sqlite3
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return conn.execute('SELECT COUNT(*) FROM log').fetchone()[0]
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
