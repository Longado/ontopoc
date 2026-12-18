"""Every OntoPoc feature as a standard MCP tool: JSON-RPC over stdio, calling the same local service the page calls."""
import json
from pathlib import Path
import tempfile
import unittest

from ontology_poc_generator import mcp_server
from ontology_poc_generator.mcp_server import LocalService, handle
from tests.test_ontology_ask_server import QuestionModel
from tests.test_ontology_server import CSV, OntologyServerTests


def rpc(method, params=None, id=1):
    return {'jsonrpc': '2.0', 'id': id, 'method': method, **({'params': params} if params is not None else {})}


def call(service, name, arguments):
    reply = handle(rpc('tools/call', {'name': name, 'arguments': arguments}), service)
    result = reply['result']
    return result, (json.loads(result['content'][0]['text']) if not result.get('isError') else result['content'][0]['text'])


class ProtocolTests(unittest.TestCase):
    def test_a_token_is_not_sent_to_a_service_that_is_not_this_machine_over_plain_http(self):
        with self.assertRaises(ValueError):
            LocalService('http://ontopoc.example.com', token='otp_x')
        LocalService('https://ontopoc.example.com', token='otp_x')
        LocalService('http://127.0.0.1:8767', token='otp_x')
        LocalService('http://ontopoc.example.com')   # no token, nothing to leak

    def test_the_handshake_says_it_serves_tools(self):
        reply = handle(rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '0'}}), None)
        self.assertEqual(reply['result']['protocolVersion'], '2025-06-18')
        self.assertIn('tools', reply['result']['capabilities'])
        self.assertEqual(reply['result']['serverInfo']['name'], 'ontopoc')
        self.assertIsNone(handle({'jsonrpc': '2.0', 'method': 'notifications/initialized'}, None))   # a notification gets no reply
        self.assertEqual(handle(rpc('ping'), None)['result'], {})

    def test_every_feature_is_listed_as_a_tool_with_an_object_schema(self):
        tools = handle(rpc('tools/list'), None)['result']['tools']
        names = {t['name'] for t in tools}
        for feature in ('health', 'list_runs', 'preview_upload', 'build_ontology', 'run_overview', 'list_objects', 'object_fields',
                        'object_rows', 'list_relations', 'data_layout', 'data_check', 'ask_question', 'list_questions',
                        'fix_question', 'confirm_ontology', 'compare_reference', 'find_name_variants'):
            self.assertIn(feature, names)
        for t in tools:
            self.assertEqual(t['inputSchema']['type'], 'object', t['name'])
            self.assertTrue(t['description'], t['name'])

    def test_the_handshake_is_a_short_manual_that_says_what_costs_money_and_what_only_a_person_may_decide(self):
        text = handle(rpc('initialize', {'protocolVersion': '2025-06-18'}), None)['result']['instructions']
        self.assertTrue(20 <= len(text.strip().splitlines()) <= 30, len(text.splitlines()))
        self.assertLess(text.index('health'), text.index('list_runs'))
        self.assertLess(text.index('list_runs'), text.index('run_overview'))
        self.assertLess(text.index('run_overview'), text.index('open_items'))
        self.assertIn('不花钱', text)
        for tool in ('build_ontology', 'ask_question', 'draft_form', 'find_name_variants',     # call the model: slow and paid
                     'confirm_ontology', 'fix_question', 'set_rules', 'confirm_derived', 'save_form',   # the person's judgements
                     'drop_filter'):
            self.assertIn(tool, mcp_server.BY_NAME)
            self.assertIn(tool, text)
        for meaning in ('not_in_question', 'merged', 'found_elsewhere', 'query_limit', 'ontology_gap', 'needs_derived', 'answered', 'no_data'):
            self.assertIn(meaning, text)

    def test_the_pipeline_requirements_sheet_is_gone_from_the_tools_and_the_manual(self):
        text = handle(rpc('initialize', {'protocolVersion': '2025-06-18'}), None)['result']['instructions']
        names = {t['name'] for t in handle(rpc('tools/list'), None)['result']['tools']}
        self.assertNotIn('export_pipeline_spec', names)
        self.assertNotIn('export_pipeline_spec', mcp_server.BY_NAME)
        self.assertNotIn('export_pipeline_spec', text)
        self.assertNotIn('编排需求单', text)
        self.assertTrue({'export_ttl', 'export_mermaid'} <= names)
        self.assertNotIn('export_forms', names)

    def test_the_pipeline_requirements_sheet_has_no_module_and_no_route(self):
        import importlib.util
        from urllib.error import HTTPError
        from urllib.request import urlopen
        self.assertIsNone(importlib.util.find_spec('ontology_poc_generator.pipeline_spec'))
        with OntologyServerTests().server() as (base, _):
            run = LocalService(base).request('/api/ontology/build', {'filename': 'orders.csv', 'content_base64': __import__('base64').b64encode(CSV).decode()})
            with self.assertRaises(HTTPError) as caught:
                urlopen(f"{base}/api/ontology/runs/{run['saved_as']}/export/pipeline", timeout=30)
            self.assertEqual(caught.exception.code, 404)

    def test_every_parameter_says_what_it_is_and_where_to_get_it(self):
        tools = {t['name']: t for t in handle(rpc('tools/list'), None)['result']['tools']}
        for name, tool in tools.items():
            for key, spec in tool['inputSchema']['properties'].items():
                self.assertTrue(spec.get('description'), f'{name}.{key}')
        props = tools['object_rows']['inputSchema']['properties']
        self.assertIn('list_runs', props['saved_as']['description'])
        self.assertIn('list_objects', props['type']['description'])
        self.assertIn('drop_filter', tools)

    def test_the_question_tools_explain_the_states_and_the_evidence(self):
        tools = {t['name']: t for t in handle(rpc('tools/list'), None)['result']['tools']}
        for name in ('ask_question', 'list_questions'):
            for word in ('answered', 'no_data', 'query_limit', 'ontology_gap', 'needs_derived', 'filters', 'not_in_question', 'merged', 'found_elsewhere'):
                self.assertIn(word, tools[name]['description'], f'{name}: {word}')

    def test_query_limit_and_ontology_gap_are_the_models_word_only_when_reason_from_model_says_so(self):
        text = handle(rpc('initialize', {'protocolVersion': '2025-06-18'}), None)['result']['instructions']
        tools = {t['name']: t for t in handle(rpc('tools/list'), None)['result']['tools']}
        self.assertIn('reason_from_model', text)
        self.assertNotIn('query_limit、ontology_gap：是模型的判断', text)
        for name in ('ask_question', 'list_questions'):
            self.assertIn('reason_from_model', tools[name]['description'], name)
            self.assertNotIn('这两种是模型的判断', tools[name]['description'], name)

    def test_a_question_carries_whose_reason_it_is_when_the_service_says(self):
        base = {'question': 'q', 'status': 'query_limit', 'reason': 'r'}
        self.assertIs(mcp_server._question({**base, 'reason_from_model': True})['reason_from_model'], True)
        self.assertIs(mcp_server._question({**base, 'reason_from_model': False})['reason_from_model'], False)
        self.assertNotIn('reason_from_model', mcp_server._question(base))   # absent: the reason is the code's own

    def test_ask_passes_on_that_a_refusal_reason_is_the_models_and_says_what_that_means(self):
        class Service:
            def __init__(self, body):
                self.body = body

            def request(self, path, payload=None):
                return self.body
        refused = {'id': 1, 'question': 'q', 'status': 'query_limit', 'reason': 'r', 'refusal': {'kind': 'not_in_scope'}}
        self.assertIs(mcp_server.ask(Service({**refused, 'reason_from_model': True}), {'question': 'q'})['reason_from_model'], True)
        self.assertNotIn('reason_from_model', mcp_server.ask(Service(refused), {'question': 'q'}))   # absent: the reason is the code's own
        self.assertIs(mcp_server.ask(Service({**refused, 'quotes_model': True}), {'question': 'q'})['quotes_model'], True)
        for label in ('reason_from_model', 'quotes_model'):   # the handshake of the read entry says what each means (the ask description is pinned to main's)
            self.assertIn(label, mcp_server.READ_INSTRUCTIONS)

    def test_the_handshake_says_what_to_ask_about_an_item_that_was_asked_again_without_its_condition(self):
        text = handle(rpc('initialize', {'protocolVersion': '2025-06-18'}), None)['result']['instructions']
        entry = next(e for e in text.split('\n- ') if 'requeried' in e)   # one entry of the manual, which may run over several lines
        self.assertIn('drop_filter', entry)
        self.assertIn('替换', entry)

    def test_unknown_methods_and_tools_are_refused_the_standard_way(self):
        self.assertEqual(handle(rpc('resources/list'), None)['error']['code'], -32601)
        self.assertEqual(handle(rpc('tools/call', {'name': 'nope', 'arguments': {}}), None)['error']['code'], -32602)


class InstanceNameTests(unittest.TestCase):
    def test_an_object_without_a_name_field_is_found_under_its_identifying_value(self):
        class Service(LocalService):
            def request(self, path, payload=None):
                return {'type': 'contractor', 'total': 2, 'items': [{'id': 'contractor:E3FHA9RLL6B1', 'label': 'E3FHA9RLL6B1', 'name': None},
                                                                  {'id': 'contractor:X1', 'label': 'X1', 'name': 'Stantec'}]}
        out = mcp_server.find_instances(Service('http://x'), {'saved_as': 'r.json', 'type': 'contractor', 'query': 'e3f'})
        self.assertEqual([(i['id'], i['label'], i['name']) for i in out['items']],
                         [('contractor:E3FHA9RLL6B1', 'E3FHA9RLL6B1', 'E3FHA9RLL6B1'), ('contractor:X1', 'X1', 'Stantec')])
        self.assertEqual((out['type'], out['total']), ('contractor', 2))


class EndToEndTests(unittest.TestCase):
    def test_a_client_builds_reads_asks_and_fixes_a_question_through_the_tools(self):
        with OntologyServerTests().server(gateway=QuestionModel()) as (base, _), tempfile.TemporaryDirectory() as tmp:
            service = LocalService(base, poll_seconds=0.05)
            path = Path(tmp) / 'orders.csv'
            path.write_bytes(CSV)
            _, health = call(service, 'health', {})
            self.assertTrue(health['model_ready'])
            _, built = call(service, 'build_ontology', {'files': [str(path)], 'purpose': '看清客户和订单'})
            self.assertEqual(built['status'], 'auto_built_verified')
            run = built['saved_as']
            _, objects = call(service, 'list_objects', {'saved_as': run})
            self.assertEqual({o['key'] for o in objects['objects']}, {'order', 'customer'})
            _, rows = call(service, 'object_rows', {'saved_as': run, 'type': 'customer'})
            self.assertEqual(rows['total'], 2)
            _, asked = call(service, 'ask_question', {'saved_as': run, 'question': '哪个客户订单最多？'})
            self.assertEqual(asked['items'][0]['status'], 'answered')
            _, fixed = call(service, 'fix_question', {'saved_as': run, 'question': '哪个客户订单最多？', 'note': '按订单号数'})
            self.assertEqual([i['question'] for i in fixed['acceptance']['items']], ['哪个客户订单最多？'])
            _, runs = call(service, 'list_runs', {})
            self.assertIn(run, [r['saved_as'] for r in runs['runs']])
            result, error = call(service, 'object_rows', {'saved_as': run, 'type': 'invoice'})
            self.assertTrue(result['isError'])   # the service's own refusal comes back as a tool error, not a crash
            self.assertIn('invoice', error)


if __name__ == '__main__':
    unittest.main()
