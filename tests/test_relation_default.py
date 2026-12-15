"""Stage 6b row 23, a default for the treatment of objects with no link, stored on the relation.

A builder sets `link_default` (inner or kept) on a relation; it is edited and confirmed like any other change of what a confirmed relation says (another person
confirms), and the log says who set it. A relation with none behaves as it did. When nothing is chosen and a query (or an explorer chart) walks a relation that
has a default, both engines apply it and the answer says it came from the relation; a choice made in the question, a `LINKS` clause or the explorer toggle wins.

One walk takes the treatment of the relations on it (when they disagree, the stricter, inner, wins); two walks of one query each take their own. A link to a row
the reader may not read is no link, as in 6.1. The answer, once saved, keeps the treatment it was worked out with: a default changed later does not change it.
Invented data: LeakCase's customers and orders with an order whose customer is nobody's, and the planted tables for two relations in one query."""
import json
import unittest
from unittest import mock

from ontology_poc_generator import query_sql
from tests import test_row_rule_leaks as leaks
from tests.test_ask_in_steps import PlanModel, StepsCase, planted_sql
from tests.test_explorer import ORDER_Q, UseLayerCase
from tests.test_row_rule_leaks import LeakCase, ORDERS
from tests.test_workspace_questions import AskModel

ORPHAN = {'order_id': 'O7', 'customer_id': 'C9', 'region': 'north', 'amount': '50', 'status': '0', 'placed': '2026-01-07'}
BY_CUSTOMER = {'start': 'order', 'where': [], 'via': [], 'group_by': [{'via': ['order_customer'], 'field': 'name'}], 'share': None, 'measure': None}


def set_default(team, name, value, confirm=True):
    """ann puts the default forward on a relation; bob confirms it when the edit sent the relation back."""
    ann, bob = team['ann'], team['admin']   # the admin confirms: a builder a row rule limits may not (nor bob in the leak world)
    detail = ann.get(f'/api/workspace/relations/{name}')[1]
    status, body = ann.post('/api/workspace/relations/update', {'id': name, 'version': detail['version'], 'link_default': value})
    assert status == 200, body
    shown = bob.get(f'/api/workspace/relations/{name}')[1]
    if confirm and shown['state'] != 'confirmed':
        status, body = bob.post('/api/workspace/queue/confirm', {'element': f'relation:{name}', 'version': shown['version'], 'seen': shown['check']['signature']})
        assert status == 200, body
    return shown


class DefaultCase(LeakCase):
    def world(self, base, model=None, orders=None):
        with mock.patch.object(leaks, 'ORDERS', orders or [*ORDERS, ORPHAN]), mock.patch.object(leaks, 'STATISTICS', []):
            return super().world(base, model)

    def ask(self, team, model, who, query=BY_CUSTOMER, links=None):
        model.item = {'reasoning': 'orders by customer', 'query': {**query, **({'links': links} if links else {})}, 'definitions_used': []}
        status, answer = team[who].post('/api/workspace/ask', {'question': 'Orders by customer?'})
        self.assertEqual(status, 200, answer)
        return answer


class SettingTests(DefaultCase):
    def test_a_builder_sets_it_another_confirms_it_and_the_log_says_who(self):
        model = AskModel({})
        with self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            ann, bob = team['ann'], team['admin']
            self.assertNotIn('link_default', bob.get('/api/workspace/relations/order_customer')[1])   # an existing relation has none
            for bad in ('some', 7, ['inner']):
                detail = ann.get('/api/workspace/relations/order_customer')[1]
                self.assertEqual(ann.post('/api/workspace/relations/update', {'id': 'order_customer', 'version': detail['version'], 'link_default': bad})[0], 400, bad)
            sent = set_default(team, 'order_customer', 'inner', confirm=False)
            self.assertEqual((sent['state'], sent['link_default']), ('checked', 'inner'))   # a confirmed relation that is edited is put forward again
            self.assertNotIn('links', self.ask(team, model, 'admin').get('answer') or {})   # not applied until confirmed
            shown = bob.get('/api/workspace/relations/order_customer')[1]
            self.assertEqual(bob.post('/api/workspace/queue/confirm', {'element': 'relation:order_customer', 'version': shown['version'], 'seen': shown['check']['signature']})[0], 200)
            after = bob.get('/api/workspace/relations/order_customer')[1]
            self.assertEqual((after['state'], after['link_default']), ('confirmed', 'inner'))
            listed = bob.get('/api/workspace/relations')[1]
            self.assertEqual(next(r for r in (listed['relations'] if isinstance(listed, dict) else listed) if r['id'] == 'order_customer')['link_default'], 'inner')
            log = json.dumps(bob.get('/api/workspace/relations/order_customer/log')[1], ensure_ascii=False)
            self.assertIn('inner', log)
            detail = ann.get('/api/workspace/relations/order_customer')[1]
            self.assertEqual(ann.post('/api/workspace/relations/update', {'id': 'order_customer', 'version': detail['version'], 'link_default': ''})[0], 200)   # an empty one takes it away
            self.assertNotIn('link_default', ann.get('/api/workspace/relations/order_customer')[1])


class AnswerTests(DefaultCase):
    def test_nothing_set_nothing_moves_and_a_default_is_applied_and_named_in_both_engines(self):
        model = AskModel({})
        with self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            plain = {who: self.ask(team, model, who)['answer'] for who in ('admin', 'lim')}
            self.assertTrue(all('links' not in a for a in plain.values()))
            set_default(team, 'order_customer', 'inner')
            for engine in (True, False):
                query_sql.ON = engine
                try:
                    for who in ('admin', 'lim'):
                        got = self.ask(team, model, who)['answer']
                        left = plain[who]['without_value']
                        self.assertEqual(got['links'], {'mode': 'inner', 'kept_without_link': 0, 'left_out': left, 'from': 'relation', 'by': [{'relation': 'order_customer', 'mode': 'inner'}]}, (engine, who))
                        self.assertEqual((got['without_value'], got['groups']), (0, plain[who]['groups']))
                        explicit = self.ask(team, model, who, links='kept')['answer']
                        self.assertEqual(explicit['links'], {'mode': 'kept', 'kept_without_link': left, 'left_out': 0}, (engine, who))   # the choice made wins, and says no relation was behind it
                        self.assertEqual(self.ask(team, model, who, links='inner')['answer']['links'], {'mode': 'inner', 'kept_without_link': 0, 'left_out': left})
                finally:
                    query_sql.ON = True
            set_default(team, 'order_customer', 'kept')
            got = self.ask(team, model, 'admin')['answer']
            self.assertEqual((got['links']['mode'], got['links']['kept_without_link'], got['links']['from']), ('kept', plain['admin']['without_value'], 'relation'))
            self.assertEqual({k: v for k, v in got.items() if k != 'links'}, plain['admin'])

    def test_a_reader_is_told_what_the_same_data_without_the_hidden_rows_tells_someone_who_reads_it_all(self):
        model = AskModel({})
        with self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            rules = [{'column': 'name', 'value': f'Customer {c}', 'user_ids': [self.ids['lim']]} for c in ('C4', 'C5')]
            self.assertEqual(team['admin'].post('/api/workspace/row-rules', {'type': 'customer', 'rules': rules})[0], 200)
            set_default(team, 'order_customer', 'inner')
            limited = self.ask(team, model, 'lim')['answer']
        kept = [c for c in leaks.CUSTOMERS if c['name'] in ('Customer C4', 'Customer C5')]
        north = [o for o in [*ORDERS, ORPHAN] if o['region'] == 'north']
        with mock.patch.object(leaks, 'CUSTOMERS', kept), mock.patch.object(leaks, 'ORDER', {**leaks.ORDER, 'enums': {'status': leaks.STATES[:1]}}), self.service(gateway=model) as (base, out):
            team = self.world(base, model, north)
            set_default(team, 'order_customer', 'inner')
            twin = self.ask(team, model, 'admin')['answer']
        self.assertEqual(limited, twin)
        self.assertEqual(limited['links']['left_out'], 2)   # O4 (customer C3, hidden) and O7 (customer nobody's)

    def test_a_saved_answer_keeps_the_treatment_it_had_and_names_the_relation_version_it_read(self):
        model = AskModel({})
        with self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            set_default(team, 'order_customer', 'inner')
            made = self.ask(team, model, 'admin')
            version = next(d['version'] for d in made['definitions'] if d['id'] == 'relation:order_customer')
            set_default(team, 'order_customer', 'kept')
            reopened = team['admin'].get(f'/api/workspace/ask/{made["id"]}')[1]
            self.assertEqual(reopened['answer']['links']['mode'], 'inner')
            self.assertEqual(next(d['version'] for d in reopened['definitions'] if d['id'] == 'relation:order_customer'), version)
            self.assertNotEqual(self.ask(team, model, 'admin')['answer']['links']['mode'], 'inner')   # asked again, the relation's default now is another


STEPS_ORDERS = 'SELECT c.城市, p.品类, count(o) FROM (o:订单)-[:订单属于客户]->(c:客户), (o)-[:订单买的产品]->(p:产品) GROUP BY c.城市, p.品类'
BY_TICKET = 'SELECT c.城市, count(t) FROM (t:售后工单)-[:工单属于订单]->(o:订单)-[:订单属于客户]->(c:客户) GROUP BY c.城市'


class ManyRelationsTests(StepsCase):
    def asked(self, model, team, text):
        model.replies.append({'reasoning': 'r', 'steps': [{'purpose': 'p', 'query': text}]})
        return team['ann'].post('/api/workspace/ask', {'question': f'q{len(model.replies)}', 'writes': 'steps'})[1]

    def test_two_walks_of_one_query_each_take_their_own_default_and_the_answer_says_so(self):
        model = PlanModel()
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            plain = self.asked(model, team, STEPS_ORDERS)['answer']
            self.assertNotIn('links', plain)
            set_default(team, 'order_customer', 'inner')
            set_default(team, 'order_product', 'kept')
            for engine in (True, False):
                query_sql.ON = engine
                try:
                    got = self.asked(model, team, STEPS_ORDERS)['answer']
                finally:
                    query_sql.ON = True
                self.assertEqual(got['links']['mode'], 'mixed', engine)
                self.assertEqual(got['links']['left_out'], 3, engine)   # the orders of the customer who is not there
                self.assertEqual(got['links']['by'], [{'relation': 'order_customer', 'mode': 'inner'}, {'relation': 'order_product', 'mode': 'kept'}])
            explicit = self.asked(model, team, f'{STEPS_ORDERS} LINKS KEPT')['answer']
            self.assertEqual((explicit['links']['mode'], 'from' in explicit['links']), ('kept', False))

    def test_relations_that_disagree_on_one_walk_take_the_stricter_treatment(self):
        model = PlanModel()
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            set_default(team, 'ticket_order', 'kept')
            set_default(team, 'order_customer', 'inner')
            got = self.asked(model, team, BY_TICKET)['answer']
            self.assertEqual((got['links']['mode'], got['links']['from']), ('inner', 'relation'))


class ExplorerTests(UseLayerCase):
    def test_a_chart_through_a_relation_applies_the_default_and_a_choice_overrides_it(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            bob = team['bob']
            chart = {'kind': 'bar', 'group': 'via:order_customer:客户名称', 'fn': 'count'}
            plain = self.chart(bob, ORDER_Q, chart)
            self.assertNotIn('links', plain)
            reach = {f['key']: f for f in self.meta(bob)['reach']}
            self.assertNotIn('link_default', reach['via:order_customer:客户名称'])
            set_default(team, 'order_customer', 'kept')
            reach = {f['key']: f for f in self.meta(bob)['reach']}
            self.assertEqual(reach['via:order_customer:客户名称']['link_default'], 'kept')
            got = self.chart(bob, ORDER_Q, chart)
            self.assertEqual((got['links']['mode'], got['links']['from'], got['links']['kept_without_link']), ('kept', 'relation', 3))
            self.assertTrue(any(g.get('no_link') for g in got['groups']))
            over = self.chart(bob, ORDER_Q, {**chart, 'links': 'inner'})
            self.assertEqual((over['links']['mode'], 'from' in over['links']), ('inner', False))


class UnconfirmedDefaultTests(UseLayerCase):
    """A default nobody has confirmed changes nothing: not a chart's counts, not what the explorer says of a relation."""

    def test_the_explorer_ignores_a_default_that_is_not_confirmed_yet(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            bob = team['bob']
            chart = {'kind': 'bar', 'group': 'via:order_customer:客户名称', 'fn': 'count'}
            before = self.chart(bob, ORDER_Q, chart)
            set_default(team, 'order_customer', 'kept', confirm=False)   # put forward by ann, not confirmed
            self.assertEqual(team['admin'].get('/api/workspace/relations/order_customer')[1]['state'], 'checked')
            waiting = self.chart(bob, ORDER_Q, chart)   # (drawn grey: its relation waits; the counts are what they were)
            self.assertNotIn('links', waiting)
            self.assertEqual({k: waiting[k] for k in ('groups', 'rows', 'unplaced', 'unplaced_rows')}, {k: before[k] for k in ('groups', 'rows', 'unplaced', 'unplaced_rows')})
            self.assertNotIn('link_default', json.dumps(self.meta(bob)))
            self.assertNotIn('link_default', json.dumps(self.meta(bob, 'customer')))
            set_default(team, 'order_customer', 'kept')   # confirmed now
            self.assertEqual(self.chart(bob, ORDER_Q, chart)['links']['from'], 'relation')


class UnconfirmedAnswerTests(DefaultCase):
    def test_a_question_ignores_a_default_that_is_not_confirmed_in_both_engines_and_when_asked_again_in_steps_form(self):
        model = AskModel({})
        with self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            self.assertEqual(self.ask(team, model, 'admin')['status'], 'answered')
            set_default(team, 'order_customer', 'inner', confirm=False)
            for engine in (True, False):
                query_sql.ON = engine
                try:
                    got = self.ask(team, model, 'admin')   # the relation waits to be confirmed again, so the question is not answered over it at all
                    self.assertNotEqual(got['status'], 'answered', engine)
                    self.assertNotIn('links', got.get('answer') or {})
                finally:
                    query_sql.ON = True


if __name__ == '__main__':
    unittest.main()
