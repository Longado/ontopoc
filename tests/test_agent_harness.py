import base64
import json
import unittest

from ontology_poc_generator.agent_harness import AGENTS, ask_model
from ontology_poc_generator.recognition import ModelCompletion, RecognitionError
from tests.test_ontology_ask_server import QuestionModel, call
from tests.test_ontology_server import CSV, OntologyServerTests


class Gateway:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete_json(self, *, system_prompt, user_prompt):
        self.calls.append(json.loads(user_prompt))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ModelCompletion(provider='fake', model='deepseek-flash', content=reply)


class Logged(Gateway):
    def __init__(self, *replies):
        super().__init__(*replies)
        self.records = []

    def log_call(self, record):
        self.records.append(record)


class AskModelTests(unittest.TestCase):
    def test_a_reply_is_parsed_and_the_call_is_recorded_under_the_agent_that_made_it(self):
        gateway = Logged('{"groups": []}')
        judgement = ask_model(gateway, 'variant_matcher', 'company_name_variants.v1', 'system', {'names': ['甲']})
        self.assertEqual((judgement.reply, judgement.model, judgement.failure), ({'groups': []}, 'deepseek-flash', None))
        self.assertEqual(gateway.calls, [{'names': ['甲']}])
        record = gateway.records[0]
        self.assertEqual((record['agent'], record['label'], record['prompt_version'], record['outcome']),
                         ('variant_matcher', '名称对应员', 'company_name_variants.v1', 'ok'))
        self.assertIsInstance(record['ms'], int)

    def test_a_failed_request_and_a_reply_that_is_not_json_are_told_apart(self):
        failed = ask_model(Logged(RecognitionError('model request failed: timed out')), 'question_writer', 'v', 's', {})
        self.assertEqual((failed.reply, failed.failure), (None, 'request'))
        self.assertIn('timed out', failed.message)
        garbled = ask_model(Logged('not json'), 'question_writer', 'v', 's', {})
        self.assertEqual((garbled.reply, garbled.model, garbled.failure), (None, 'deepseek-flash', 'not_json'))

    def test_an_empty_account_is_recognised_as_such(self):
        empty = ask_model(Gateway(RecognitionError('model request failed: HTTP Error 402: Payment Required')), 'table_modeller', 'v', 's', {})
        self.assertTrue(empty.account_empty)
        self.assertFalse(ask_model(Gateway(RecognitionError('model request failed: timed out')), 'table_modeller', 'v', 's', {}).account_empty)

    def test_every_agent_the_product_calls_has_a_name_a_person_can_read(self):
        self.assertEqual(AGENTS, {'table_modeller': '表格建模员', 'document_modeller': '文档建模员',
                                  'question_writer': '出题员', 'variant_matcher': '名称对应员', 'field_describer': '字段释义员',
                                  'org_mapper': '组织梳理员', 'type_suggester': '对象类型建议员',
                                  'row_judge': '管道逐行判断员', 'condition_parser': '条件解析员', 'pipeline_planner': '管道编排员',
                                  'pipeline_explainer': '管道说明员',
                                  'rule_drafter': '规则起草员',
                                  'case_drafter': '用例起草员', 'board_drafter': '看板起草员', 'memory_writer': '记忆起草员'})
        with self.assertRaises(KeyError):
            ask_model(Gateway('{}'), 'free_chat', 'v', 's', {})   # no call goes out under a name nobody defined


class EmptyAccountTests(unittest.TestCase):
    def test_the_modeller_stops_at_once_when_the_account_is_empty(self):
        from ontology_poc_generator.company_ontology import build_company_ontology
        from tests.test_company_ontology import BUNDLE
        gateway = Gateway(*[RecognitionError('model request failed: HTTP Error 402: Payment Required')] * 3)
        result = build_company_ontology(BUNDLE, gateway)
        self.assertEqual(len(result['attempts']), 1)   # retrying cannot fill the account
        self.assertEqual(result['status'], 'blocked')


class CallLogTests(unittest.TestCase):
    def test_the_service_keeps_one_line_per_model_call(self):
        with OntologyServerTests().server(gateway=QuestionModel()) as (base, out):
            upload = {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode(), 'purpose': '哪个客户订单最多？'}
            status, run = call(base, '/api/ontology/build', upload)
            self.assertEqual(status, 200, run)
            lines = [json.loads(line) for line in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
        agents = [r['agent'] for r in lines]
        self.assertEqual(agents.count('question_writer'), 1)   # the question written as the purpose
        self.assertGreaterEqual(agents.count('table_modeller'), 3)   # the build, and the two runs beside it for stability
        self.assertTrue(all(r['outcome'] == 'ok' for r in lines))


class Detailed:
    """A gateway whose replies carry a finish reason and usage, as OpenAICompatibleGateway's do; it keeps the limits each call asked for."""

    def __init__(self, reply):
        self.reply, self.limits, self.records = reply, [], []

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        self.limits.append(limits)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def log_call(self, record):
        self.records.append(record)


class FailureDetailsTests(unittest.TestCase):
    """The first real-model rule-drafter run failed twice with only "invalid model response" to go on."""

    def test_a_failed_call_logs_its_finish_reason_and_usage_and_the_reason_stays_short(self):
        exc = RecognitionError('invalid model response (finish_reason: length)')
        exc.raw, exc.finish_reason, exc.usage = 'x' * 20000, 'length', {'completion_tokens': 8192}
        gateway = Detailed(exc)
        judgement = ask_model(gateway, 'rule_drafter', 'v', 's', {})
        self.assertEqual((judgement.failure, judgement.finish_reason, judgement.usage), ('request', 'length', {'completion_tokens': 8192}))
        record = gateway.records[0]
        self.assertEqual((record['finish_reason'], record['usage']), ('length', {'completion_tokens': 8192}))
        self.assertEqual(record['error'], 'invalid model response (finish_reason: length)')
        self.assertNotIn('x' * 201, json.dumps(record))   # the body goes to a scorer's own folder, never into the service's log

    def test_a_reply_cut_off_mid_json_keeps_its_text_and_finish_reason(self):
        gateway = Detailed(ModelCompletion(provider='fake', model='m', content='{"items": [{"clause": "R1.1"}, {"cla', finish_reason='length'))
        judgement = ask_model(gateway, 'rule_drafter', 'v', 's', {})
        self.assertEqual((judgement.failure, judgement.finish_reason), ('not_json', 'length'))
        self.assertEqual(judgement.content, '{"items": [{"clause": "R1.1"}, {"cla')
        self.assertEqual(gateway.records[0]['finish_reason'], 'length')

    def test_max_tokens_goes_to_the_gateway_only_when_asked(self):
        gateway = Detailed(ModelCompletion(provider='fake', model='m', content='{}'))
        ask_model(gateway, 'rule_drafter', 'v', 's', {})
        ask_model(gateway, 'rule_drafter', 'v', 's', {}, max_tokens=8192)
        self.assertEqual(gateway.limits, [{}, {'max_tokens': 8192}])
        self.assertNotIn('finish_reason', gateway.records[0])   # a gateway that says nothing of it adds nothing to the log line


class SettingsTests(unittest.TestCase):
    def test_the_settings_a_call_went_out_with_are_logged_and_on_the_judgement(self):
        said = ModelCompletion(provider='fake', model='m', content='{}', sent={'max_tokens': 16000})   # a gateway that says what it sent
        gateway = Detailed(said)
        judgement = ask_model(gateway, 'rule_drafter', 'v', 's', {}, max_tokens=16000, reasoning={'max_tokens': 3000})
        self.assertEqual(gateway.limits, [{'max_tokens': 16000, 'reasoning': {'max_tokens': 3000}}])
        self.assertEqual((judgement.settings, gateway.records[0]['settings']), ({'max_tokens': 16000}, {'max_tokens': 16000}))

    def test_a_gateway_that_does_not_say_is_logged_with_what_was_asked(self):
        exc = RecognitionError('invalid model response (finish_reason: length)')
        gateway = Detailed(exc)
        judgement = ask_model(gateway, 'rule_drafter', 'v', 's', {}, 60, max_tokens=16000, reasoning={'max_tokens': 3000})
        self.assertEqual(judgement.settings, {'max_tokens': 16000, 'reasoning': {'max_tokens': 3000}})
        self.assertEqual(gateway.records[0]['settings'], {'max_tokens': 16000, 'reasoning': {'max_tokens': 3000}})
        quiet = Detailed(ModelCompletion(provider='fake', model='m', content='{}'))
        ask_model(quiet, 'rule_drafter', 'v', 's', {})
        self.assertNotIn('settings', quiet.records[0])   # nothing asked, nothing said


class SurrogateTests(unittest.TestCase):
    def test_a_reply_holding_a_lone_surrogate_is_not_json(self):
        """Review of 553641b6: a term "flow\\ud800" was refused, and echoing it made the answer fail to encode: the connection dropped."""
        for content in ('{"items": [{"term": "flow\\ud800"}]}', '{"items": [{"fl\\udc00ow": 1}]}'):
            with self.subTest(content=content):
                judgement = ask_model(Logged(content), 'rule_drafter', 'v', 's', {})
                self.assertEqual((judgement.reply, judgement.failure), (None, 'not_json'))
        self.assertEqual(ask_model(Logged('{"term": "\\ud83d\\ude00"}'), 'rule_drafter', 'v', 's', {}).reply, {'term': '\U0001F600'})   # a pair is a character


class DepthTests(unittest.TestCase):
    def test_a_reply_nested_past_the_depth_limit_is_not_json_and_never_raises(self):
        """Review of the case drafter (4970738f): a reply nested 100000 deep raised RecursionError in json.loads, uncaught, and the route dropped the
        connection. One nested past MAX_JSON_DEPTH is read as not JSON, however deep."""
        from ontology_poc_generator.agent_harness import MAX_JSON_DEPTH
        deep = MAX_JSON_DEPTH
        self.assertEqual(ask_model(Logged('[' * deep + ']' * deep), 'rule_drafter', 'v', 's', {}).failure, None)
        for depth in (deep + 1, 100000):
            with self.subTest(depth=depth):
                judgement = ask_model(Logged('{"a": ' * depth + '1' + '}' * depth), 'rule_drafter', 'v', 's', {})
                self.assertEqual((judgement.reply, judgement.failure), (None, 'not_json'))


if __name__ == '__main__':
    unittest.main()
