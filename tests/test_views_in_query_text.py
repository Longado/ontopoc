"""The query an answer shows names the view its rows were chosen by: `o IN VIEW 视图名`, written by the same code (ontopoc_query.to_text) wherever a query is
shown (a board's component, a Q&A answer, each step of a plan, a needed question's answer). Copied back into the query box it runs: OntoPoc Query reads
`o IN VIEW 视图名` as the confirmed view, and gives the same answer.

Measured 2026-12-08 (eval-rehearsal/drafters-2026-12-08 RESULT §3): a card on the view 有效订单 showed the total's text; the same held for every answer on a
view, whose query_text left the view out, so run again it gave another number."""
import json

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from tests.test_ask_in_steps import PlanModel, StepsCase
from tests.test_needed_questions import ByQuestion, NeededCase
from tests.test_object_types import VALID
from tests.test_which_ones import URGENT_HIGH, VIEW_USED, Sample, Scripted, item, keys
from tests.test_workspace_questions import ALL_ORDERS, CANCELLED, ORDERS

HIGH = 'SELECT count(o) AS 数量\nFROM (o:订单)\nWHERE o IN VIEW 高风险加急订单'


class QaAnswers(Sample):
    def test_an_answer_on_a_view_shows_the_view_and_its_text_runs_to_the_same_answer(self):
        model = Scripted('not json')
        with self.service(gateway=model) as (base, out):
            ann = self.setup(base)['ann']
            counted = self.ask(ann, model, '高风险加急订单有多少？', item({'start': 'order', 'where': []}, VIEW_USED))
            self.assertEqual((counted['status'], counted['answer']['total']), ('answered', len(URGENT_HIGH)), counted)
            self.assertEqual(counted['query_text'], HIGH)
            written = self.ask(ann, model, '高风险加急订单有多少？', {'text': 'SELECT count(o) FROM (o:订单)', 'views': ['高风险加急订单']}, writes='query')
            self.assertEqual((written['answer']['total'], written['query_text']), (len(URGENT_HIGH), HIGH))
            listed = self.ask(ann, model, '哪些加急订单是高风险的？', item({'start': 'order', 'where': [], 'list': {}}, VIEW_USED))
            self.assertEqual(listed['query_text'], 'SELECT LIST o\nFROM (o:订单)\nWHERE o IN VIEW 高风险加急订单')
            for body in (counted, written, listed):   # copied back into the query box: the same answer, on the same view
                status, again = self.query(ann, body['query_text'])
                self.assertEqual((status, again['answer']['total']), (200, len(URGENT_HIGH)), again)
                self.assertEqual(again['text'], body['query_text'])
                self.assertEqual([d['name'] for d in again['definitions'] if d['kind'] == 'view'], ['高风险加急订单'])
            self.assertEqual(keys(self.query(ann, listed['query_text'])[1]), URGENT_HIGH)
            # beside a condition of the query's own, the view comes first
            status, both = self.query(ann, 'SELECT count(o) FROM (o:订单) WHERE o IN VIEW 高风险加急订单 AND o.金额 > 60000')
            self.assertEqual((status, both['text']), (200, f'{HIGH}\n  AND o.金额 > 60000'), both)

    def test_a_view_a_person_may_not_use_or_that_does_not_fit_is_refused_in_words(self):
        model = Scripted('not json')
        with self.service(gateway=model) as (base, out):
            ann = self.setup(base)['ann']
            for text, said in (('SELECT count(o) FROM (o:订单) WHERE o IN VIEW 没有这个视图', '没有这个视图'),
                               ('SELECT count(m) FROM (m:处置措施) WHERE m IN VIEW 高风险加急订单', '高风险加急订单'),
                               ('SELECT GRAPH FROM (o:订单) WHERE o IN VIEW 高风险加急订单', 'GRAPH')):
                with self.subTest(text=text):
                    status, body = self.query(ann, text)
                    self.assertEqual(status, 400, body)
                    self.assertIn(said, body['error'])


class Steps(StepsCase):
    def test_each_step_on_a_view_shows_the_view(self):
        plan = {'reasoning': '数有效订单', 'steps': [{'purpose': '有效订单', 'query': 'SELECT count(o) FROM (o:订单)', 'views': ['有效订单']}]}
        model = PlanModel(plan)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/types/views', VALID)[0], 200)
            shown = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == '有效订单')
            self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': '有效订单', 'version': shown['version'], 'seen': shown['seen']})[0], 200)
            status, body = self.ask(ann, '有效订单有多少？')
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', len(ORDERS) - CANCELLED), body)
            text = 'SELECT count(o) AS 数量\nFROM (o:订单)\nWHERE o IN VIEW 有效订单'
            self.assertEqual((body['trace'][0]['query_text'], body['query_text'], body['numbers'][0]['query_text']), (text, text, text))


class Needed(NeededCase):
    def test_a_needed_questions_answer_on_a_view_shows_the_view(self):
        question = '有效订单有多少？'
        model = ByQuestion({question: [{'reasoning': 'test', 'query': ALL_ORDERS, 'definitions_used': [{'id': '有效订单', 'direction': 'include', 'basis': '有效订单'}]}]})
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            shown = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == '有效订单')
            self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': '有效订单', 'version': shown['version'], 'seen': shown['seen']})[0], 200)
            self.write(ann, question)
            answer = self.results(self.run_list(bob, 1))[question]['answer']
            self.assertEqual(answer['number'], len(ORDERS) - CANCELLED)
            self.assertEqual(answer['query_text'], 'SELECT count(o) AS 数量\nFROM (o:订单)\nWHERE o IN VIEW 有效订单')


if __name__ == '__main__':
    import unittest
    unittest.main()
