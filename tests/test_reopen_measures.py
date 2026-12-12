"""A kept answer that reads a confirmed measure over a derived statistic (measure(Revenue): the sum of customer.all_amount, which walks the orders) is shown
again, and carried into a follow-up, only under the row rules it was worked out under, on every type the measure's number is worked out over.

C1/C2: two worlds that differ only in orders the rule later keeps from Ann (customer C015's). What she is shown when she reopens the answer, what the model is
sent for her next question in the conversation, and what she is told of the turn dropped, must be the same in both."""
import json
import re
import unittest

from tests.test_ask_in_steps import PlanModel
from tests.test_every_route_twice import must
from tests import test_measures
from tests.test_measures import HIDDEN_ORDERS, REVENUE, MeasureCase

PLAN = {'reasoning': 'revenue', 'steps': [{'purpose': 'revenue', 'query': 'SELECT measure(Revenue) FROM (c:customer)'}]}
EN = {'Accept-Language': 'en'}


def plain(body) -> str:
    return re.sub(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+00:00', 'T', json.dumps(body, ensure_ascii=False, sort_keys=True))


class ReopenMeasureTests(MeasureCase):
    def seen(self, extra: str) -> tuple:
        """Ann asks for the revenue in conversation f1; then the rule lets her read only customer C012's orders; she reopens the answer and asks again in f1."""
        model = PlanModel(PLAN)
        with self.service(gateway=model) as (base, _):
            team = self.world(base, extra)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            test_measures.DerivedPathTests.statistic(self, team)
            self.put(ann, bob, REVENUE)
            status, first = ann.post('/api/workspace/ask', {'question': 'What is the revenue?', 'writes': 'steps', 'conversation': 'f1'}, headers=EN)
            self.assertEqual((status, first['status']), (200, 'answered'), first)
            ids = team['ids']
            must(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': 'customer_id', 'value': 'C012', 'user_ids': [ids[n] for n in ('ann', 'lena', 'vera')]},
                                                                                       {'column': '', 'value': '', 'user_ids': [ids[n] for n in ('bob', 'hal')]}]}), 'row rule')
            status, reopened = ann.get(f'/api/workspace/ask/{first["id"]}', headers=EN)
            self.assertEqual(status, 200, reopened)
            status, body = ann.post('/api/workspace/ask', {'question': 'And again?', 'writes': 'steps', 'conversation': 'f1'}, headers=EN)
            self.assertEqual(status, 200, body)
            return first, reopened, body, model.requests[1]

    def test_reopening_and_a_follow_up_withhold_a_measure_figure_worked_out_over_rows_a_later_rule_keeps(self):
        (first1, reopened1, body1, sent1), (first2, reopened2, body2, sent2) = self.seen(''), self.seen(HIDDEN_ORDERS)
        self.assertNotEqual(json.dumps(first1.get('answer'), sort_keys=True), json.dumps(first2.get('answer'), sort_keys=True))   # the two worlds differ to her then
        self.assertEqual(plain(reopened1), plain(reopened2))
        self.assertNotIn('answer', reopened1)
        self.assertEqual(reopened1['withheld'], {'types': ['Order']})   # the orders the statistic under the measure walks
        self.assertEqual(json.dumps(sent1, ensure_ascii=False, sort_keys=True), json.dumps(sent2, ensure_ascii=False, sort_keys=True))
        self.assertNotIn('earlier', sent1)
        self.assertEqual(plain(body1.get('carried')), plain(body2.get('carried')))
        (dropped,) = body1['carried']['dropped']
        self.assertEqual((dropped['question_id'], dropped['why']), (first1['id'], 'access_changed'))


if __name__ == '__main__':
    unittest.main()
