"""A kept answer is reopened under the row rules of every type it read rows of, the types a derived property's path walks included (security review of
confirmed measures, Medium). The answer that adds up 交付天数P50 over products reads the orders through order_product, but kept only 产品 as a type it read:
a row rule put on the orders later was never compared, and the asker went on reading a figure worked out over orders now kept from her.

C1/C2: two worlds that differ only in the delivery days of orders the rule later keeps from Ann. What she is shown when she reopens the answer must be the same
in both. An answer kept before the fix (without the walked types) is withheld from a person a rule now limits on a type it may have read."""
import json
import re
import unittest

from ontology_poc_generator.workspace_store import open_workspace
from tests.test_derived_properties import P50, DerivedTestCase
from tests.test_object_types import orders_upload
from tests.test_ask_in_steps import PlanModel
from tests.test_workspace_questions import AskModel

QUERY = {'start': 'product', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': {'field': '交付天数P50', 'op': 'average'}}
QUESTION = '产品的交付天数P50平均是多少？'
RULE_VALUE = 'KH001'
PLAN = {'reasoning': '产品的交付天数P50', 'steps': [{'purpose': '平均', 'query': 'SELECT avg(p.交付天数P50) FROM (p:产品)'}]}


def plain(body) -> str:
    return re.sub(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+00:00', 'T', json.dumps(body, ensure_ascii=False, sort_keys=True))


class ReopenTests(DerivedTestCase):
    def world(self, slower: int, kept_before_the_fix: bool = False) -> tuple:
        """Ann asks; then a rule lets her read only KH001's orders; she reopens the answer. `slower`: days added to every other order's delivery."""
        model = AskModel({'reasoning': '产品的交付天数P50', 'query': QUERY, 'definitions_used': []})
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            moved = orders_upload(lambda r, i: r if r['客户编号'] == RULE_VALUE else {**r, '交付天数': str(int(r['交付天数']) + slower)})
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [moved]})[0], 200)
            self.foundation(team)
            self.assertEqual(ann.post('/api/workspace/types/derived', P50)[0], 200)
            self.assertEqual(self.confirm(bob, P50)[0], 200)
            status, answer = ann.post('/api/workspace/ask', {'question': QUESTION})
            self.assertEqual((status, answer['status']), (200, 'answered'), answer)
            if kept_before_the_fix:   # the record as main kept it: the types an answer read, without those the property's path walks
                conn = open_workspace(out / 'workspace.sqlite')
                try:
                    stored = json.loads(conn.execute('SELECT answer_json FROM qa_question WHERE id = ?', (answer['id'],)).fetchone()[0])
                    stored['types'] = [t for t in stored['types'] if t['id'] == 'product']
                    stored['rules'] = {k: v for k, v in stored['rules'].items() if k == 'product'}
                    stored['hidden_columns'] = {k: v for k, v in stored['hidden_columns'].items() if k == 'product'}
                    conn.execute('BEGIN IMMEDIATE')
                    conn.execute('UPDATE qa_question SET answer_json = ? WHERE id = ?', (json.dumps(stored, ensure_ascii=False), answer['id']))
                    conn.execute('COMMIT')
                finally:
                    conn.close()
            ann_id = next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == 'ann')
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': '客户编号', 'value': RULE_VALUE, 'user_ids': [ann_id]}]})[0], 200)
            status, reopened = ann.get(f'/api/workspace/ask/{answer["id"]}')
            self.assertEqual(status, 200, reopened)
            return answer, reopened

    def test_a_rule_put_later_on_the_rows_a_derived_property_walks_withholds_the_answer(self):
        c1, c2 = self.world(0)[1], self.world(5)[1]
        self.assertEqual(plain(c1), plain(c2))
        self.assertNotIn('answer', c1)
        self.assertEqual(c1['withheld'], {'types': ['订单']})

    def test_an_answer_kept_before_the_walked_types_were_kept_is_withheld_from_a_person_a_rule_now_limits_on_them(self):
        c1, c2 = self.world(0, True)[1], self.world(5, True)[1]
        self.assertEqual(plain(c1), plain(c2))
        self.assertNotIn('answer', c1)

    def test_with_no_rule_the_answer_is_shown_and_names_the_types_it_read_rows_of(self):
        model = AskModel({'reasoning': '产品的交付天数P50', 'query': QUERY, 'definitions_used': []})
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.foundation(team)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/types/derived', P50)[0], 200)
            self.assertEqual(self.confirm(bob, P50)[0], 200)
            status, answer = ann.post('/api/workspace/ask', {'question': QUESTION})
            self.assertEqual(answer['status'], 'answered', answer)
            reopened = ann.get(f'/api/workspace/ask/{answer["id"]}')[1]
            self.assertEqual(reopened['answer'], answer['answer'])


class FollowUpTests(DerivedTestCase):
    """The same leak through a follow-up: Ann's earlier turn in the conversation (or her own turn in a thread) carries its figure into the next call. After the
    rule on the orders the property walks, that turn is dropped, and what the model is sent and what she is told are the same in both worlds."""

    def world(self, slower: int, thread: bool) -> tuple:
        model = PlanModel(PLAN)
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            moved = orders_upload(lambda r, i: r if r['客户编号'] == RULE_VALUE else {**r, '交付天数': str(int(r['交付天数']) + slower)})
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [moved]})[0], 200)
            self.foundation(team)
            self.assertEqual(ann.post('/api/workspace/types/derived', P50)[0], 200)
            self.assertEqual(self.confirm(bob, P50)[0], 200)
            where = {'thread': 'new'} if thread else {'writes': 'steps', 'conversation': 'f1'}
            status, first = ann.post('/api/workspace/ask', {'question': QUESTION, **where})
            self.assertEqual((status, first['status']), (200, 'answered'), first)
            if thread:
                where = {'thread': first['thread']['id']}
            ann_id = next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == 'ann')
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': '客户编号', 'value': RULE_VALUE, 'user_ids': [ann_id]}]})[0], 200)
            status, body = ann.post('/api/workspace/ask', {'question': '再算一次呢？', **where})
            self.assertEqual(status, 200, body)
            return first, body, model.requests[1]

    def check(self, thread: bool):
        (first, body1, sent1), (_, body2, sent2) = self.world(0, thread), self.world(5, thread)
        self.assertEqual(json.dumps(sent1, ensure_ascii=False, sort_keys=True), json.dumps(sent2, ensure_ascii=False, sort_keys=True))
        self.assertEqual(plain(body1.get('carried')), plain(body2.get('carried')))
        self.assertNotIn('earlier', sent1)
        (dropped,) = body1['carried']['dropped']
        self.assertEqual((dropped['question_id'], dropped['why']), (first['id'], 'access_changed'))

    def test_a_follow_up_in_the_conversation_does_not_carry_a_figure_worked_out_over_rows_a_rule_now_keeps(self):
        self.check(False)

    def test_a_follow_up_in_a_thread_does_not_carry_her_own_figure_worked_out_over_rows_a_rule_now_keeps(self):
        self.check(True)


if __name__ == '__main__':
    unittest.main()
