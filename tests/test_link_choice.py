"""Stage 6.1, only objects with a link: when a question or an explorer view walks a relation from one type to another, the person chooses between two treatments of
the start objects that have no linked object: `inner` (they are left out) and `kept` (they stay, and the answer says how many had no link). Choosing nothing is
what it was before: the same answers, with no `links` in them.

  - OntoPoc Query writes it as a last clause, `LINKS INNER` or `LINKS KEPT`; a structured query carries `links`; a plan step may write it.
  - A link to a row this person may not read does not exist for them: a start object whose only links are hidden is one without a link, in the count and in
    `inner` (the twin world: the same answer as the same data without the hidden rows, read by someone who may read them all).
  - The explorer's chart takes `links` in the chart: `inner` leaves the objects with no link out and counts them, `kept` draws them as a group of their own.

Invented data: LeakCase's five customers and six orders (C1 has no order; both of C2's are south orders, which the builder lim may not read)."""
import json
import unittest
from unittest import mock

from ontology_poc_generator import query_sql
from ontology_poc_generator.ontopoc_query import QueryError, canonical, compile_query, to_text
from tests.test_ontopoc_query import CATALOG, q
from tests import test_row_rule_leaks as leaks
from tests.test_ask_in_steps import PlanModel, StepsCase
from tests.test_explorer import CUSTOMERS, ORDERS as PLANTED, ORDER_Q, UseLayerCase
from tests.test_row_rule_leaks import LeakCase, ORDERS
from tests.test_workspace_questions import AskModel

WALK = 'SELECT c.城市, count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) GROUP BY c.城市'
VIA = "SELECT count(c) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE o.状态码 = '已取消'"


class TextTests(unittest.TestCase):
    def test_the_clause_is_read_written_back_and_absent_when_not_written(self):
        for how, word in (('INNER', 'inner'), ('KEPT', 'kept'), ('inner', 'inner')):
            got = compile_query(f'{WALK} LINKS {how}', CATALOG)
            self.assertEqual(got, q(start='order', group_by=[{'via': ['order_customer'], 'field': '城市'}], links=word))
            self.assertTrue(to_text(got, CATALOG).endswith(f'LINKS {word.upper()}'), to_text(got, CATALOG))
            self.assertEqual(compile_query(to_text(got, CATALOG), CATALOG), got)
        self.assertNotIn('links', compile_query(WALK, CATALOG))
        self.assertNotIn('links', canonical(compile_query(WALK, CATALOG)))
        ordered = compile_query(f'{WALK} ORDER BY 数量 DESC LIMIT 2 LINKS KEPT', CATALOG)
        self.assertEqual((ordered['top'], ordered['order'], ordered['links']), (2, 'largest', 'kept'))
        counted = compile_query(f'{VIA} LINKS INNER', CATALOG)
        self.assertEqual((counted['via'], counted['links']), (['order_customer'], 'inner'))
        self.assertEqual(compile_query(to_text(counted, CATALOG), CATALOG), counted)

    def test_a_clause_without_a_walk_or_with_another_word_is_refused_in_words(self):
        for text in ('SELECT count(o) FROM (o:订单) LINKS INNER', f'{WALK} LINKS SOME', f'{WALK} LINKS', 'SELECT LIST o FROM (o:订单) LINKS INNER'):
            with self.assertRaises(QueryError, msg=text):
                compile_query(text, CATALOG, rows=True)
        with self.assertRaises(QueryError):
            to_text(q(start='order', links='some', group_by=[{'via': ['order_customer'], 'field': '城市'}]), CATALOG)


GROUP = {'start': 'customer', 'where': [], 'via': [], 'group_by': [{'via': ['order_customer'], 'field': 'region'}], 'share': None, 'measure': None}
COUNT = {'start': 'customer', 'where': [], 'via': ['order_customer'], 'group_by': None, 'share': None, 'measure': None}


class AnswerTests(LeakCase):
    def ask(self, client, model, query, links=None):
        model.item = {'reasoning': 'customers and their orders', 'query': {**query, **({'links': links} if links else {})}, 'definitions_used': []}
        status, answer = client.post('/api/workspace/ask', {'question': 'Which customers have orders?'})
        self.assertEqual(status, 200, answer)
        return answer

    def test_nothing_chosen_answers_as_before_and_each_choice_says_what_it_did_in_both_engines(self):
        model = AskModel({})
        with self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            for engine in (True, False):
                query_sql.ON = engine
                try:
                    for who, without in (('admin', 1), ('lim', 2)):   # lim may not read the south orders: C2 reads as C1 does
                        grouped = {links: self.ask(team[who], model, GROUP, links)['answer'] for links in (None, 'kept', 'inner')}
                        self.assertNotIn('links', grouped[None], (engine, who))
                        self.assertEqual(grouped[None]['without_value'], without, (engine, who))
                        self.assertEqual({k: v for k, v in grouped['kept'].items() if k != 'links'}, grouped[None], (engine, who))
                        self.assertEqual(grouped['kept']['links'], {'mode': 'kept', 'kept_without_link': without, 'left_out': 0}, (engine, who))
                        self.assertEqual(grouped['inner']['without_value'], 0, (engine, who))
                        self.assertEqual(grouped['inner']['links'], {'mode': 'inner', 'kept_without_link': 0, 'left_out': without}, (engine, who))
                        self.assertEqual(grouped['inner']['groups'], grouped[None]['groups'], (engine, who))
                        counted = {links: self.ask(team[who], model, COUNT, links)['answer'] for links in (None, 'kept', 'inner')}
                        self.assertEqual(counted['kept']['total'], counted[None]['total'], (engine, who))
                        self.assertEqual(counted['kept']['links'], {'mode': 'kept', 'kept_without_link': without, 'left_out': 0}, (engine, who))
                        self.assertEqual(counted['inner']['links'], {'mode': 'inner', 'kept_without_link': 0, 'left_out': without}, (engine, who))
                finally:
                    query_sql.ON = True

    def test_a_reader_is_told_what_the_same_data_without_the_hidden_orders_tells_someone_who_reads_it_all(self):
        model = AskModel({})
        with mock.patch.object(leaks, 'STATISTICS', []), self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            limited = {(name, links): self.ask(team['lim'], model, query, links)['answer'] for name, query in (('group', GROUP), ('count', COUNT)) for links in ('kept', 'inner')}
        north = [o for o in ORDERS if o['region'] == 'north']
        with mock.patch.object(leaks, 'STATISTICS', []), mock.patch.object(leaks, 'ORDERS', north), mock.patch.object(leaks, 'ORDER', {**leaks.ORDER, 'enums': {'status': leaks.STATES[:1]}}), self.service(gateway=model) as (base, out):   # the data the reader sees: the hidden orders were never there
            team = self.world(base, model)
            twin = {(name, links): self.ask(team['admin'], model, query, links)['answer'] for name, query in (('group', GROUP), ('count', COUNT)) for links in ('kept', 'inner')}
        self.assertEqual(limited, twin)
        self.assertEqual(limited[('count', 'kept')]['links']['kept_without_link'], 2)   # C1, and C2 whose orders are hidden

    def test_the_choice_is_kept_with_the_saved_answer(self):
        model = AskModel({})
        with self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            made = self.ask(team['admin'], model, GROUP, 'inner')
            kept = team['admin'].get(f'/api/workspace/ask/{made["id"]}')[1]
            self.assertEqual(kept['answer']['links']['mode'], 'inner')
            self.assertEqual(kept['query']['links'], 'inner')
            self.assertIn('LINKS INNER', kept['query_text'])

    def test_a_value_that_is_not_a_choice_is_not_run(self):
        model = AskModel({})
        with self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            made = self.ask(team['admin'], model, GROUP, 'some')
            self.assertNotEqual(made['status'], 'answered', made)
            self.assertNotIn('links', made.get('answer') or {})


ORPHAN = {'order_id': 'O7', 'customer_id': 'C9', 'region': 'north', 'amount': '50', 'status': '0', 'placed': '2026-01-07'}   # a customer nobody has
FROM_ORDERS = {'start': 'order', 'where': [], 'via': [], 'group_by': [{'via': ['order_customer'], 'field': 'name'}], 'share': None, 'measure': {'field': 'amount', 'op': 'sum'}}
ORDERS_COUNT = {'start': 'order', 'where': [], 'via': [], 'group_by': [{'via': ['order_customer'], 'field': 'name'}], 'share': None, 'measure': None}


class WalkToTheOneTests(LeakCase):
    """Orders walked to their customer (a walk SQLite works out): an order whose customer is not there, or is one the reader may not read, has no link."""

    def world(self, base, model=None):
        with mock.patch.object(leaks, 'ORDERS', [*ORDERS, ORPHAN]):
            team = super().world(base, model)
        rules = [{'column': 'name', 'value': f'Customer {c}', 'user_ids': [self.ids['lim']]} for c in ('C4', 'C5')]   # lim reads two customers
        self.assertEqual(team['admin'].post('/api/workspace/row-rules', {'type': 'customer', 'rules': rules})[0], 200)
        return team

    def asked(self, team, model, who, query, links):
        model.item = {'reasoning': 'orders by customer', 'query': {**query, **({'links': links} if links else {})}, 'definitions_used': []}
        status, answer = team[who].post('/api/workspace/ask', {'question': 'Orders by customer?'})
        self.assertEqual(status, 200, answer)
        return answer

    def test_both_engines_say_the_same_and_the_sql_one_answers(self):
        model = AskModel({})
        with mock.patch.object(leaks, 'STATISTICS', []), self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            for query in (FROM_ORDERS, ORDERS_COUNT):
                for who in ('admin', 'lim'):
                    said = {}
                    for engine in (True, False):
                        query_sql.ON = engine
                        before = query_sql.counts()['in_sql'].get('run_query', 0)
                        try:
                            said[engine] = {links: self.asked(team, model, who, query, links) for links in (None, 'kept', 'inner')}
                        finally:
                            query_sql.ON = True
                        if engine:
                            self.assertGreater(query_sql.counts()['in_sql'].get('run_query', 0), before, 'worked out in SQLite')
                    for links in (None, 'kept', 'inner'):
                        one, other = ({k: v for k, v in said[e][links].items() if k not in ('id', 'asked_at', 'took_ms')} for e in (True, False))
                        self.assertEqual(one, other, (who, links))
                    plain, kept, inner = (said[True][k]['answer'] for k in (None, 'kept', 'inner'))
                    self.assertNotIn('links', plain)
                    self.assertEqual({k: v for k, v in kept.items() if k != 'links'}, plain)
                    self.assertEqual(kept['links']['kept_without_link'], plain['without_value'])   # no order here has a customer without a name: the two are the same objects
                    self.assertEqual(inner['links'], {'mode': 'inner', 'kept_without_link': 0, 'left_out': plain['without_value']})
                    self.assertEqual(inner['without_value'], 0)
                    self.assertEqual(inner['groups'], plain['groups'])

    def test_a_link_to_a_customer_the_reader_may_not_read_is_no_link_as_if_that_customer_were_not_there(self):
        model = AskModel({})
        with mock.patch.object(leaks, 'STATISTICS', []), self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            limited = {(links, name): self.asked(team, model, 'lim', query, links)['answer'] for name, query in (('sum', FROM_ORDERS), ('count', ORDERS_COUNT)) for links in ('kept', 'inner')}
        kept = [c for c in leaks.CUSTOMERS if c['name'] in ('Customer C4', 'Customer C5')]
        north = [o for o in [*ORDERS, ORPHAN] if o['region'] == 'north']
        with mock.patch.object(leaks, 'STATISTICS', []), mock.patch.object(leaks, 'CUSTOMERS', kept), mock.patch.object(leaks, 'ORDERS', north), \
                mock.patch.object(leaks, 'ORDER', {**leaks.ORDER, 'enums': {'status': leaks.STATES[:1]}}), self.service(gateway=model) as (base, out):
            team = super().world(base, model)   # the same data without the rows lim may not read
            twin = {(links, name): self.asked(team, model, 'admin', query, links)['answer'] for name, query in (('sum', FROM_ORDERS), ('count', ORDERS_COUNT)) for links in ('kept', 'inner')}
        self.assertEqual(limited, twin)
        self.assertEqual(limited[('kept', 'count')]['links']['kept_without_link'], 2)   # O4 (customer C3, hidden) and O7 (customer C9, nobody's)


PLAN = '先按客户城市数订单'
BY_CITY = 'SELECT c.城市, count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) GROUP BY c.城市'


class InStepsTests(StepsCase):
    """A plan in steps: the model may write LINKS in a step when the asker lets the question choose (links: question); three of the planted orders name a
    customer who is not there."""

    def plan(self, tail=''):
        return {'reasoning': PLAN, 'steps': [{'purpose': '按城市数订单', 'query': f'{BY_CITY} {tail}'.strip()}]}

    def test_a_step_says_which_treatment_ran_and_the_prompt_changes_only_when_the_question_may_choose(self):
        model = PlanModel(self.plan(), self.plan('LINKS KEPT'), self.plan('LINKS INNER'), self.plan())
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            plain = ann.post('/api/workspace/ask', {'question': '各城市有多少订单？', 'writes': 'steps'})[1]
            self.assertNotIn('LINKS (optional', model.prompts[0])
            self.assertNotIn('links', plain['answer'])
            self.assertEqual(plain['answer']['without_value'], 3)
            said = [ann.post('/api/workspace/ask', {'question': q, 'writes': 'steps', 'links': 'question'})[1] for q in ('各城市有多少订单？包括没有客户的', '各城市有多少订单？只算有客户的')]
            self.assertTrue(all('LINKS (optional' in p for p in model.prompts[1:3]))
            kept, inner = (b['answer'] for b in said)
            self.assertEqual(kept['links'], {'mode': 'kept', 'kept_without_link': 3, 'left_out': 0})
            self.assertEqual(inner['links'], {'mode': 'inner', 'kept_without_link': 0, 'left_out': 3})
            self.assertEqual((kept['without_value'], inner['without_value']), (3, 0))
            self.assertTrue(said[1]['trace'][0]['query_text'].endswith('LINKS INNER'), said[1]['trace'][0])
            self.assertEqual(said[1]['trace'][0]['query']['links'], 'inner')
            again = ann.post('/api/workspace/ask', {'question': '各城市有多少订单？', 'writes': 'steps', 'links': 'question'})[1]   # the question says nothing: nothing changes
            self.assertEqual(again['answer'], plain['answer'])

    def test_links_is_asked_for_by_one_word_only(self):
        model = PlanModel(self.plan())
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = team['ann'].post('/api/workspace/ask', {'question': '各城市有多少订单？', 'writes': 'steps', 'links': 'inner'})
            self.assertEqual(status, 400, body)
            self.assertEqual(model.prompts, [])


VIA_NAME = 'via:order_customer:客户名称'


class ExplorerTests(UseLayerCase):
    """The explorer's chart of orders by their customer's name. Three of the 160 orders name a customer, KH099, who is not there."""

    def test_a_chart_through_a_relation_says_what_it_did_with_the_orders_that_have_no_customer(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            bob = team['bob']
            lost = [r for r in PLANTED if r['客户编号'] == 'KH099']
            self.assertEqual(len(lost), 3)
            chart = {'kind': 'bar', 'group': VIA_NAME, 'measure': '金额', 'fn': 'sum'}
            plain = self.chart(bob, ORDER_Q, chart)
            self.assertNotIn('links', plain)
            self.assertEqual((plain['rows'], plain['unplaced_rows']), (160, 3))
            inner = self.chart(bob, ORDER_Q, {**chart, 'links': 'inner'})
            self.assertEqual(inner['groups'], plain['groups'])
            self.assertEqual((inner['rows'], inner['links']), (157, {'mode': 'inner', 'kept_without_link': 0, 'left_out': 3, 'through': '客户'}))
            self.assertNotIn('unplaced', inner)
            kept = self.chart(bob, ORDER_Q, {**chart, 'links': 'kept'})
            self.assertEqual(kept['links'], {'mode': 'kept', 'kept_without_link': 3, 'left_out': 0, 'through': '客户'})
            self.assertEqual(kept['rows'], 160)
            apart = [g for g in kept['groups'] if g.get('no_link')]
            self.assertEqual([(g['rows'], float(g['value'])) for g in apart], [(3, sum(float(r['金额']) for r in lost))])
            self.assertTrue(all(g in plain['groups'] for g in kept['groups'] if not g.get('no_link')))   # thirty groups are drawn at most: the group of its own takes a place
            self.assertEqual(sum(g['rows'] for g in kept['groups']) + kept['rows_hidden'], 160)
            number = self.chart(bob, ORDER_Q, {'kind': 'number', 'group': VIA_NAME, 'measure': '金额', 'fn': 'sum', 'links': 'kept'})
            self.assertEqual(float(number['value']), sum(float(r['金额']) for r in PLANTED))   # every order, those with no customer too
            self.assertEqual(float(self.chart(bob, ORDER_Q, {**chart, 'kind': 'number', 'links': 'inner'})['value']), sum(float(r['金额']) for r in PLANTED if r['客户编号'] != 'KH099'))
            table = self.chart(bob, ORDER_Q, {'kind': 'table', 'group': VIA_NAME, 'measure': '金额', 'links': 'kept'})
            self.assertEqual(sum(r['rows'] for r in table['table']) + table['rows_hidden'], 160)

    def test_a_choice_for_a_group_that_walks_no_relation_or_that_is_not_one_is_refused(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            bob = team['bob']
            self.assertIn('关联', self.chart(bob, ORDER_Q, {'kind': 'bar', 'group': '状态码', 'links': 'inner'}, expect=400)['error'])
            self.assertIn('inner', self.chart(bob, ORDER_Q, {'kind': 'bar', 'group': VIA_NAME, 'links': 'some'}, expect=400)['error'])

    def test_a_customer_the_reader_may_not_read_leaves_their_orders_with_no_link_as_if_the_customer_were_not_there(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            bob, admin = team['bob'], team['admin']
            city = next(r['城市'] for r in CUSTOMERS if r['城市'])
            seen = {r['客户编号'] for r in CUSTOMERS if r['城市'] == city}
            bob_id = next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == 'bob')
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'customer', 'rules': [{'column': '城市', 'value': city, 'user_ids': [bob_id]}]})[0], 200)
            chart = {'kind': 'bar', 'group': VIA_NAME, 'fn': 'count'}
            orders_linked = sum(r['客户编号'] in seen for r in PLANTED)
            kept = self.chart(bob, ORDER_Q, {**chart, 'links': 'kept'})
            self.assertEqual(kept['links']['kept_without_link'], 160 - orders_linked)   # the orders of customers bob may not read have no link
            inner = self.chart(bob, ORDER_Q, {**chart, 'links': 'inner'})
            self.assertEqual((inner['rows'], inner['links']['left_out']), (orders_linked, 160 - orders_linked))
            self.assertEqual(sum(g['rows'] for g in inner['groups']), orders_linked)


if __name__ == '__main__':
    unittest.main()
