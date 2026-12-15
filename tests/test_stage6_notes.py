"""Review notes on stage 6: operator prices that are not finite and non-negative count as unset, a provider's model name is capped, the call log is read
and cut on newlines only, and a lookup carrying `links` is refused like the other shapes a lookup cannot take."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ontology_poc_generator import model_page
from ontology_poc_generator.agent_harness import LoggedGateway, ask_model
from ontology_poc_generator.ontology_server import prices_from_env
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_which_ones_fan import ListsOnARepeatedFigure, reply


def load_tests(loader, standard, pattern):
    return unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(PriceTests), unittest.defaultTestLoader.loadTestsFromTestCase(LogTests),
                               LookupLinks('test_a_lookup_with_links_is_refused')])


class PriceTests(unittest.TestCase):
    def test_only_finite_prices_of_zero_or_more_count(self):
        for bad in ('nan', 'inf', '-inf', '-1', '-0.5', 'x'):
            for pair in ((bad, '1'), ('1', bad)):
                with mock.patch.dict(os.environ, {'EIP_MODEL_PRICE_IN': pair[0], 'EIP_MODEL_PRICE_OUT': pair[1]}):
                    self.assertEqual(prices_from_env(), (None, None), pair)
        with mock.patch.dict(os.environ, {'EIP_MODEL_PRICE_IN': '0', 'EIP_MODEL_PRICE_OUT': '2.5'}):
            self.assertEqual(prices_from_env(), (0.0, 2.5))


class Plain:
    model = 'm'

    def __init__(self, served):
        self.served = served

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        return ModelCompletion(provider='f', model=self.served, content='{}', usage={'prompt_tokens': 1, 'completion_tokens': 1})


class LogTests(unittest.TestCase):
    def setUp(self):
        out = tempfile.TemporaryDirectory()
        self.addCleanup(out.cleanup)
        self.path = Path(out.name) / 'model_calls.jsonl'

    def test_a_long_model_name_is_cut_when_logged_and_shown(self):
        gateway = LoggedGateway(Plain('x' * 5000), self.path)
        ask_model(gateway, 'question_writer', 'v', 's', {})
        self.assertEqual(len(json.loads(self.path.read_text(encoding='utf-8'))['model']), 100)
        self.path.write_text(json.dumps({'at': 'a', 'agent': 'question_writer', 'model': 'y' * 5000, 'outcome': 'ok'}) + '\n', encoding='utf-8')   # a line from before
        page = model_page.snapshot(gateway)
        self.assertEqual(len(page['recent'][0]['model']), 100)
        self.assertLessEqual(len(next(p for p in page['places'] if p['agent'] == 'question_writer')['last_model']), 100)

    def test_lines_holding_unicode_line_separators_are_read_and_kept(self):
        gateway = LoggedGateway(Plain('m'), self.path, keep=5)
        for n in range(30):
            gateway.log_call({'at': f'{n:02d}', 'agent': 'question_writer', 'prompt_version': f'v{n}  \x85', 'outcome': 'ok'})
        kept = gateway.records()
        self.assertEqual(len(kept), len(self.path.read_text(encoding='utf-8').split('\n')) - 1)   # none dropped on reading
        self.assertEqual(kept[-1]['prompt_version'], 'v29  \x85')
        self.assertTrue(5 <= len(kept) <= 6)   # the cut counted lines, not separators


class LookupLinks(ListsOnARepeatedFigure):
    def test_a_lookup_with_links_is_refused(self):
        model = AskModel(reply({'start': 'order_line', 'lookup': {'line_id': 'L2'}}))
        with self.service(gateway=model) as (base, out):
            ann = self.world(base)['ann']
            body = self.ask(ann, model, {'start': 'order_line', 'lookup': {'line_id': 'L2'}, 'links': 'kept'})
            self.assertNotEqual(body['status'], 'answered', body)
            self.assertEqual(body['status'], 'query_limit', body)


from tests.test_workspace_questions import AskModel  # noqa: E402

if __name__ == '__main__':
    unittest.main()
