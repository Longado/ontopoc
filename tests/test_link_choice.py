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


if __name__ == '__main__':
    unittest.main()
