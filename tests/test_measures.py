"""Confirmed measures (card confirmed-measures, G7 P18, branch 1): a set-level number defined once, confirmed by a second person, and read by name through the one
door, `measure(name)` in OntoPoc Query, which code expands into the structured query the engine already runs.

Walked through the real service on the sample orders and customers (docs/pilot/sample, invented data). Every number a measure gives is compared with the same
query written out by hand, as each reader: the admin, a builder (bob), a builder a row rule limits (lena), a viewer under the same rule (vera), a builder kept
from a column (hal) and bob's read token. Expected whole-data figures come from a plain SQL query over the CSV, never from the service."""
import csv
import io
import json
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import access, ontopoc_query, query_sql
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_access import Client
from tests.test_every_route_twice import MEANINGS, SAMPLE, confirm_type, csv_part, must
from tests.test_two_person import SigningTestCase

EN = {'Accept-Language': 'en'}
MEASURES = '/api/workspace/measures'
WEIGHT = {'kind': 'value_type', 'english_name': 'Weight', 'name': 'Weight', 'base': 'decimal', 'unit': 'kg'}
VALID_AMOUNT = {'english_name': 'ValidAmount', 'name': 'Valid amount', 'description': 'What valid orders add up to', 'type': 'order', 'agg': 'sum', 'column': 'amount',
                'view': 'Valid orders', 'time': {'column': 'order_date', 'grains': ['month', 'year']},
                'by': [{'column': 'status_code'}, {'via': ['order_customer'], 'column': 'city'}]}
ORDER_COUNT = {'english_name': 'OrderCount', 'name': 'Order count', 'type': 'order', 'agg': 'count', 'time': {'column': 'order_date', 'grains': ['month']},
               'by': [{'via': ['order_customer'], 'column': 'city'}, {'via': ['order_customer'], 'column': 'tier'}]}
VALID_COUNT = {'english_name': 'ValidCount', 'name': 'Valid order count', 'type': 'order', 'agg': 'count', 'view': 'Valid orders',
               'time': {'column': 'order_date', 'grains': ['month', 'year']}, 'by': [{'via': ['order_customer'], 'column': 'city'}]}
CANCEL_SHARE = {'english_name': 'CancelShare', 'name': 'Cancelled share', 'type': 'order', 'agg': 'share', 'column': 'status_code', 'equals': 'Cancelled',
                'by': [{'via': ['order_customer'], 'column': 'city'}]}
PER_ORDER = {'english_name': 'ValuePerOrder', 'name': 'Value per valid order', 'type': 'order', 'agg': 'ratio', 'ratio': {'numerator': 'ValidAmount', 'denominator': 'ValidCount'},
             'time': {'column': 'order_date', 'grains': ['month', 'year']}, 'by': [{'via': ['order_customer'], 'column': 'city'}]}
VALID = "o IN VIEW `Valid orders`"
STOCK = 'product_id,snapshot_month,qty\nP1,2026-01,5\nP1,2026-02,7\nP2,2026-01,3\nP2,2026-02,4\n'


def sample_rows(name: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO((SAMPLE / name).read_text(encoding='utf-8'))))


def plain_sql() -> sqlite3.Connection:
    """The sample orders and customers in a plain SQLite database, for the sums a person would write by hand."""
    db = sqlite3.connect(':memory:')
    for name, table in (('orders.csv', 'orders'), ('customers.csv', 'customers')):
        rows = sample_rows(name)
        db.execute(f'CREATE TABLE {table} ({", ".join(rows[0])})')
        db.executemany(f'INSERT INTO {table} VALUES ({", ".join("?" for _ in rows[0])})', [tuple(r.values()) for r in rows])
    return db


VALID_CODES = ('1', '2', '3')   # Paid, Shipped, Delivered: not New, Cancelled or Refunded


class CountingModel:
    """A fake model that counts its calls and answers with a plan or a structured query that counts the orders."""

    def __init__(self):
        self.calls = 0

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        self.calls += 1
        sent = json.loads(user_prompt)
        if 'steps' in system_prompt[:400].lower():
            return ModelCompletion('test', 'test-model', json.dumps({'reasoning': 'test', 'steps': [{'purpose': 'count', 'query': 'SELECT count(o) FROM (o:order)'}]}))
        query = {'start': 'order', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}
        return ModelCompletion('test', 'test-model', json.dumps({'questions': [{'question': sent.get('asked'), 'reasoning': 'test', 'query': query, 'definitions_used': []}]}))


class MeasureCase(SigningTestCase):
    def world(self, base, extra: str = ''):
        """ann puts forward, bob confirms: the orders (status meanings, a weight unit on amount), the customers, the relation, the view Valid orders. lena (a builder)
        and vera (a viewer) read only customer C012's orders; hal (a builder) is kept from order.amount and customer.tier."""
        team = self.people(base, 'ann', 'bob', 'lena', 'vera', 'hal', roles={'vera': 'viewer'})
        admin, ann, bob = team['admin'], team['ann'], team['bob']
        ids = {u['username']: u['id'] for u in must(admin.get('/api/users'), 'users')['users']}
        must(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('orders.csv', (SAMPLE / 'orders.csv').read_text(encoding='utf-8') + extra),
                                                                 csv_part('customers.csv', (SAMPLE / 'customers.csv').read_text(encoding='utf-8')),
                                                                 csv_part('stock.csv', STOCK)]}), 'upload')
        weight = must(ann.post('/api/workspace/shared', WEIGHT), 'value type')
        must(bob.post('/api/workspace/shared/confirm', {'id': weight['id'], 'version': weight['version']}), 'confirm value type')
        must(ann.post('/api/workspace/types', {'english_name': 'order', 'name': 'Order', 'dataset': 'orders', 'key': ['order_id'],
                                               'properties': [{'column': c, **({'enum': True} if c == 'status_code' else {}), **({'value_type': 'Weight'} if c == 'amount' else {})}
                                                              for c in ('order_id', 'customer_id', 'order_date', 'amount', 'status_code')],
                                               'enums': {'status_code': MEANINGS}}), 'order')
        confirm_type(bob, 'order', 'status_code')
        confirm_type(bob, 'order')
        must(ann.post('/api/workspace/types', {'english_name': 'customer', 'name': 'Customer', 'dataset': 'customers', 'key': ['customer_id'],
                                               'properties': [{'column': c} for c in ('customer_id', 'name', 'city', 'tier')]}), 'customer')
        confirm_type(bob, 'customer')
        must(ann.post('/api/workspace/types', {'english_name': 'stock', 'name': 'Stock', 'dataset': 'stock', 'key': ['product_id', 'snapshot_month'],
                                               'properties': [{'column': c} for c in ('product_id', 'snapshot_month', 'qty')]}), 'stock')
        confirm_type(bob, 'stock')
        must(ann.post('/api/workspace/relations', {'english_name': 'order_customer', 'name': 'Order belongs to customer', 'from': 'order', 'to': 'customer',
                                                   'cardinality': 'many_to_one', 'from_column': 'customer_id', 'to_column': 'customer_id'}), 'relation')
        relation = must(bob.get('/api/workspace/relations/order_customer'), 'relation page')
        must(bob.post('/api/workspace/relations/confirm', {'id': 'order_customer', 'version': relation['version'], 'seen': relation['check']['signature']}), 'confirm relation')
        must(ann.post('/api/workspace/types/views', {'name': 'Valid orders', 'type': 'order', 'filters': [{'column': 'status_code', 'op': 'is_not', 'label': l} for l in ('New', 'Cancelled', 'Refunded')]}), 'view')
        self.confirm_view(bob)
        must(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': 'customer_id', 'value': 'C012', 'user_ids': [ids['lena'], ids['vera']]},
                                                                                   {'column': '', 'value': '', 'user_ids': [ids[n] for n in ('ann', 'bob', 'hal')]}]}), 'row rule')
        others = [ids[n] for n in ('ann', 'bob', 'lena', 'vera')]
        for type_, column in (('order', 'amount'), ('customer', 'tier')):
            must(admin.post('/api/workspace/column-access', {'type': type_, 'column': column, 'visible_to': others}), 'column access')
        token = must(bob.post('/api/auth/tokens', {'label': 'script', 'scope': 'read'}), 'token')['token']
        team['token'] = TokenClient(base, token)
        team['ids'] = ids
        return team

    def confirm_view(self, bob):
        view = next(v for v in must(bob.get('/api/workspace/types/order/views'), 'views')['views'] if v['name'] == 'Valid orders')
        must(bob.post('/api/workspace/types/views/confirm', {'id': 'Valid orders', 'version': view['version'], 'seen': view['seen']}), 'confirm view')

    def put(self, ann, bob, payload, confirm=True):
        made = must(ann.post(MEASURES, payload), payload['english_name'])
        if confirm:
            made = must(bob.post(f'{MEASURES}/confirm', {'id': made['id'], 'version': made['version']}), 'confirm ' + payload['english_name'])
        return made

    def query(self, client, text, expect=200, headers=None):
        status, body = client.post('/api/workspace/query', {'text': text}, headers=headers)
        self.assertEqual(status, expect, (text, body))
        return body


class TokenClient(Client):
    def __init__(self, base, token):
        super().__init__(base)
        self.token = token

    def call(self, method, path, payload=None, origin='same', headers=None):
        return super().call(method, path, payload, origin=None, headers={'Authorization': f'Bearer {self.token}', **(headers or {})})


PAIRS = [   # (with the measure, written out by hand)
    ('SELECT measure(ValidAmount) FROM (o:order)', f'SELECT sum(o.amount) FROM (o:order) WHERE {VALID}'),
    ('SELECT measure(`Valid amount`) FROM (o:order) WHERE o.status_code = \'Delivered\'', f'SELECT sum(o.amount) FROM (o:order) WHERE {VALID} AND o.status_code = \'Delivered\''),
    ('SELECT c.city, measure(ValidAmount) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city',
     f'SELECT c.city, sum(o.amount) FROM (o:order)-[:order_customer]->(c:customer) WHERE {VALID} GROUP BY c.city'),
    ('SELECT month(o.order_date), measure(ValidAmount) FROM (o:order) GROUP BY month(o.order_date)',
     f'SELECT month(o.order_date), sum(o.amount) FROM (o:order) WHERE {VALID} GROUP BY month(o.order_date)'),
    ('SELECT measure(ValidAmount) FROM (o:order) WHERE o.order_date BETWEEN \'2026-06-01\' AND \'2026-06-30\'',
     f'SELECT sum(o.amount) FROM (o:order) WHERE {VALID} AND o.order_date BETWEEN \'2026-06-01\' AND \'2026-06-30\''),
    ('SELECT c.city, measure(OrderCount) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city ORDER BY `Order count` DESC LIMIT 2',
     'SELECT c.city, count(o) AS n FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city ORDER BY n DESC LIMIT 2'),
    ('SELECT c.city, measure(CancelShare) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city',
     "SELECT c.city, share(o.status_code = 'Cancelled') FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city"),
]


class OneDoorTests(MeasureCase):
    def test_a_measure_gives_what_its_hand_expanded_query_gives_as_every_reader(self):
        with self.service() as (base, _):
            team = self.world(base)
            for m in (VALID_AMOUNT, ORDER_COUNT, CANCEL_SHARE):
                self.put(team['ann'], team['bob'], m)
            seen = {}
            for who in ('admin', 'bob', 'lena', 'vera', 'token'):
                for named, written in PAIRS:
                    got, want = self.query(team[who], named), self.query(team[who], written)
                    self.assertEqual(got['status'], 'answered', (who, named, got))
                    self.assertEqual(got['answer'], want['answer'], (who, named))
                    seen[(who, named)] = got['answer']
            for named, _ in PAIRS:
                self.assertEqual(seen[('token', named)], seen[('bob', named)])
                self.assertNotEqual(seen[('lena', named)], seen[('bob', named)], named)   # the row rule is applied before anything is counted
            # the whole-data total against plain SQL
            truth = plain_sql().execute(f'SELECT sum(amount) FROM orders WHERE status_code IN {VALID_CODES}').fetchone()[0]
            self.assertEqual(seen[('bob', PAIRS[0][0])]['measure']['value'], truth)
            lena = plain_sql().execute(f"SELECT sum(amount) FROM orders WHERE status_code IN {VALID_CODES} AND customer_id = 'C012'").fetchone()[0]
            self.assertEqual(seen[('lena', PAIRS[0][0])]['measure']['value'], lena)

    def test_the_answer_names_the_measure_and_shows_the_query_that_ran(self):
        with self.service() as (base, _):
            team = self.world(base)
            self.put(team['ann'], team['bob'], VALID_AMOUNT)
            got = self.query(team['bob'], 'SELECT month(o.order_date), measure(ValidAmount) FROM (o:order) GROUP BY month(o.order_date)', headers=EN)
            self.assertIn('measure(ValidAmount)', got['text'].replace('`', ''))
            self.assertNotIn('sum(', got['text'])
            self.assertEqual(got['measure']['id'], 'measure:ValidAmount')
            self.assertEqual(got['measure']['confirmed_by'], 'Bob')
            self.assertEqual(got['measure']['unit']['symbol'], 'kg')
            self.assertTrue(any('Valid amount' in s['text'] and 'Bob' in s['text'] for s in got['steps']), got['steps'])
            again = self.query(team['bob'], got['text'])   # the text shown runs as it reads
            self.assertEqual(again['answer'], got['answer'])

    def test_the_engines_give_the_same_bytes(self):
        with self.service() as (base, _):
            team = self.world(base)
            for m in (VALID_AMOUNT, ORDER_COUNT, CANCEL_SHARE):
                self.put(team['ann'], team['bob'], m)
            for who in ('bob', 'lena'):
                for named, _ in PAIRS:
                    with mock.patch.object(query_sql, 'ON', True):
                        sql = self.query(team[who], named)
                    with mock.patch.object(query_sql, 'ON', False):
                        python = self.query(team[who], named)
                    self.assertEqual(sql, python, (who, named))

    def test_a_slice_the_measure_does_not_allow_is_refused_naming_what_it_allows(self):
        with self.service() as (base, _):
            team = self.world(base)
            self.put(team['ann'], team['bob'], VALID_AMOUNT)
            for text in ('SELECT o.customer_id, measure(ValidAmount) FROM (o:order) GROUP BY o.customer_id',
                         "SELECT measure(ValidAmount) FROM (o:order) WHERE o.customer_id = 'C012'",
                         'SELECT c.tier, measure(ValidAmount) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.tier'):
                body = self.query(team['bob'], text, 400, headers=EN)
                self.assertIn('Valid amount', body['error'])
                for allowed in ('status_code', 'city', 'order_date'):
                    self.assertIn(allowed, body['error'])
            body = self.query(team['bob'], 'SELECT measure(ValidAmount) FROM (c:customer)', 400, headers=EN)
            self.assertIn('Order', body['error'])
            body = self.query(team['bob'], 'SELECT measure(OrderCount) FROM (o:order)', 400, headers=EN)   # not put forward: not there
            self.assertIn('no measure', body['error'].lower())
            body = self.query(team['bob'], f'SELECT measure(ValidAmount) FROM (o:order) WHERE {VALID}', 400, headers=EN)
            self.assertIn('view', body['error'])

    def test_compile_and_to_text_turn_into_each_other(self):
        catalog = {'types': {'order': {'name': 'Order', 'properties': ['order_id', 'order_date', 'amount', 'status_code']}, 'customer': {'name': 'Customer', 'properties': ['customer_id', 'city']}},
                   'relations': {'order_customer': {'name': 'order_customer', 'from': 'order', 'to': 'customer'}},
                   'views': {'Valid orders': {'name': 'Valid orders', 'type': 'order'}},
                   'measures': {'Valid amount': {'id': 'measure:ValidAmount', 'name': 'Valid amount', 'english_name': 'ValidAmount', 'version': 3, 'type': 'order', 'agg': 'sum',
                                                 'column': 'amount', 'view': 'Valid orders', 'time': {'column': 'order_date', 'grains': ['month', 'year']},
                                                 'by': [{'via': [], 'column': 'status_code'}, {'via': ['order_customer'], 'column': 'city'}]}}}
        text = 'SELECT c.city, measure(ValidAmount) FROM (o:order)-[:order_customer]->(c:customer) WHERE o.status_code = \'1\' GROUP BY c.city'
        compiled = ontopoc_query.compile_query(text, catalog)
        self.assertEqual(compiled['measure'], {'field': 'amount', 'op': 'sum'})
        self.assertEqual(compiled['views'], ['Valid orders'])
        self.assertEqual(compiled['named_measure'], {'element': 'measure:ValidAmount', 'version': 3})
        shown = ontopoc_query.to_text(compiled, catalog)
        self.assertIn('measure(ValidAmount)', shown)
        self.assertNotIn('IN VIEW', shown)
        self.assertEqual(ontopoc_query.canonical(ontopoc_query.compile_query(shown, catalog)), ontopoc_query.canonical(compiled))
        without = {k: v for k, v in catalog.items() if k != 'measures'}
        with self.assertRaises(ontopoc_query.QueryError):
            ontopoc_query.compile_query(text, without)


class ElementTests(MeasureCase):
    def test_a_measure_waits_for_a_second_person_and_no_token_or_limited_builder_confirms_it(self):
        with self.service() as (base, _):
            team = self.world(base)
            made = must(team['ann'].post(MEASURES, VALID_AMOUNT), 'measure')
            self.assertEqual(made['state'], 'checked')
            self.assertEqual(made['unit']['symbol'], 'kg')
            self.assertTrue(made['additive'])
            confirm = {'id': made['id'], 'version': made['version']}
            self.assertEqual(team['ann'].post(f'{MEASURES}/confirm', confirm)[0], 403)
            self.assertEqual(team['lena'].post(f'{MEASURES}/confirm', confirm)[0], 403)   # a row rule limits her
            self.assertEqual(team['hal'].post(f'{MEASURES}/confirm', confirm)[0], 404)   # a column it reads is kept from him: it is not there
            self.assertEqual(team['vera'].post(f'{MEASURES}/confirm', confirm)[0], 403)
            self.assertEqual(team['token'].post(f'{MEASURES}/confirm', confirm)[0], 403)
            self.assertEqual(team['token'].post(MEASURES, {**ORDER_COUNT, 'english_name': 'Tokened', 'name': 'Tokened'})[0], 403)
            done = must(team['bob'].post(f'{MEASURES}/confirm', confirm), 'confirm')
            self.assertEqual(done['state'], 'confirmed')
            truth = plain_sql().execute(f'SELECT sum(amount) FROM orders WHERE status_code IN {VALID_CODES}').fetchone()[0]
            self.assertEqual(done['confirmed']['value'], truth)
            self.assertEqual(done['confirmed']['by'], 'Bob')
            self.assertEqual(done['confirmed']['datasets'], {'orders': 1})

    def test_the_stored_confirmation_value_never_reaches_a_limited_reader(self):
        with self.service() as (base, _):
            team = self.world(base)
            self.put(team['ann'], team['bob'], VALID_AMOUNT)
            bob = must(team['bob'].get(f'{MEASURES}/measure:ValidAmount'), 'bob')
            self.assertIn('value', bob['confirmed'])
            for who in ('lena', 'vera'):
                for path in (f'{MEASURES}/measure:ValidAmount', MEASURES):
                    status, body = team[who].get(path)
                    self.assertEqual(status, 200, body)
                    text = json.dumps(body)
                    self.assertNotIn('"value"', text, who)
                    self.assertNotIn(str(bob['confirmed']['value']), text, who)
                    self.assertIn('Valid amount', text)   # she reads that it exists, by whom it was confirmed

    def test_a_measure_over_a_hidden_column_is_absent_in_the_words_of_a_missing_one(self):
        with self.service() as (base, _):
            team = self.world(base)
            for m in (VALID_AMOUNT, ORDER_COUNT):
                self.put(team['ann'], team['bob'], m)
            hal = team['hal']
            self.assertEqual(hal.get(f'{MEASURES}/measure:ValidAmount', headers=EN), hal.get(f'{MEASURES}/measure:Nothing', headers=EN))
            listed = must(hal.get(MEASURES), 'list')['measures']
            self.assertEqual([m['id'] for m in listed], ['measure:OrderCount'])
            self.assertEqual(listed[0]['by'], [{'via': ['order_customer'], 'column': 'city'}])   # tier is kept from him: absent from what it is sliced by
            hidden = self.query(hal, 'SELECT measure(ValidAmount) FROM (o:order)', 400, headers=EN)['error']
            missing = self.query(hal, 'SELECT measure(Nothing) FROM (o:order)', 400, headers=EN)['error']
            self.assertEqual(hidden.replace('ValidAmount', 'X'), missing.replace('Nothing', 'X'))
            tier = self.query(hal, 'SELECT c.tier, measure(OrderCount) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.tier', 400, headers=EN)['error']
            name = self.query(hal, 'SELECT c.name, measure(OrderCount) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.name', 400, headers=EN)['error']
            nothing = self.query(hal, 'SELECT c.nothing, measure(OrderCount) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.nothing', 400, headers=EN)['error']
            self.assertEqual(tier.replace('tier', 'X'), nothing.replace('nothing', 'X'))   # in the words of a column that is not there
            self.assertNotIn('tier', name)
            self.assertEqual(self.query(hal, 'SELECT measure(OrderCount) FROM (o:order)')['answer'], self.query(hal, 'SELECT count(o) FROM (o:order)')['answer'])

    def test_what_save_refuses(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann = team['ann']
            for m in (VALID_AMOUNT, VALID_COUNT, PER_ORDER):   # put forward only: a ratio of a ratio is refused all the same
                self.put(ann, team['bob'], m, confirm=False)
            cases = [
                ({**VALID_AMOUNT, 'english_name': 'AvgAmount', 'name': 'Average amount'}, 'average'),   # the name says one statistic, the calculation is another
                ({'english_name': 'StockQty', 'name': 'Stock quantity', 'type': 'stock', 'agg': 'sum', 'column': 'qty'}, 'snapshot'),
                ({**VALID_AMOUNT, 'english_name': 'CodeSum', 'name': 'Code sum', 'column': 'status_code'}, 'code'),
                ({**VALID_AMOUNT, 'english_name': 'NoTime', 'name': 'No time', 'time': {'column': 'amount', 'grains': ['month']}}, 'date'),
                ({**VALID_AMOUNT, 'english_name': 'Weekly', 'name': 'Weekly', 'time': {'column': 'order_date', 'grains': ['week']}}, 'month'),
                ({**CANCEL_SHARE, 'english_name': 'Lost', 'name': 'Lost share', 'equals': 'Lost'}, 'Cancelled'),
                ({**ORDER_COUNT, 'english_name': 'Wide', 'name': 'Wide', 'by': [{'column': 'order_id'}] * 13}, '12'),
                ({**PER_ORDER, 'english_name': 'Nested', 'name': 'Nested', 'ratio': {'numerator': 'ValuePerOrder', 'denominator': 'ValidCount'}}, 'ratio'),
            ]
            for payload, word in cases:
                status, body = ann.post(MEASURES, payload, headers=EN)
                self.assertEqual(status, 400, (payload['english_name'], body))
                self.assertIn(word, body['error'], payload['english_name'])
            self.assertEqual(team['hal'].post(MEASURES, VALID_AMOUNT)[0], 403)   # a column of the type is kept from him: he does not write on it
            self.assertEqual(team['vera'].post(MEASURES, VALID_AMOUNT)[0], 403)

    def test_an_edit_of_its_view_sends_it_back_once_and_a_query_naming_it_waits(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.put(ann, bob, VALID_AMOUNT)
            view = next(v for v in must(ann.get('/api/workspace/types/order/views'), 'views')['views'] if v['name'] == 'Valid orders')
            must(ann.post('/api/workspace/types/views/update', {'id': 'Valid orders', 'name': 'Valid orders', 'type': 'order', 'version': view['version'],
                                                                'filters': [{'column': 'status_code', 'op': 'is_not', 'label': l} for l in ('New', 'Cancelled')]}), 'edit view')
            self.assertEqual(must(bob.get(f'{MEASURES}/measure:ValidAmount'), 'measure')['state'], 'needs_look')
            db = self.db(out)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM log WHERE element_id = 'measure:ValidAmount' AND change = 'needs_look'").fetchone()[0], 1)
            db.close()
            for who in ('bob', 'vera'):
                body = self.query(team[who], 'SELECT measure(ValidAmount) FROM (o:order)', headers=EN)
                self.assertEqual(body['status'], 'refused')
                self.assertNotIn('answer', body)
            self.confirm_view(bob)
            shown = must(bob.get(f'{MEASURES}/measure:ValidAmount'), 'measure')
            self.assertEqual(ann.post(f'{MEASURES}/confirm', {'id': 'measure:ValidAmount', 'version': shown['version']})[0], 403)   # she wrote it: another confirms it again
            must(bob.post(f'{MEASURES}/confirm', {'id': 'measure:ValidAmount', 'version': shown['version']}), 'confirm again')
            self.assertEqual(self.query(bob, 'SELECT measure(ValidAmount) FROM (o:order)')['status'], 'answered')

    def test_a_wording_edit_puts_it_forward_again_and_a_value_edit_sends_its_ratio_back(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            for m in (VALID_AMOUNT, VALID_COUNT, PER_ORDER):
                self.put(ann, bob, m)
            shown = must(bob.get(f'{MEASURES}/measure:ValidCount'), 'count')
            edited = must(bob.post(f'{MEASURES}/update', {'id': 'measure:ValidCount', 'version': shown['version'], 'description': 'Orders that count'}), 'wording')
            self.assertEqual((edited['state'], edited['edit']), ('checked', 'wording'))
            self.assertEqual(must(bob.get(f'{MEASURES}/measure:ValuePerOrder'), 'ratio')['state'], 'confirmed')
            self.assertEqual(self.query(bob, 'SELECT measure(ValidCount) FROM (o:order)')['status'], 'refused')
            again = must(ann.post(f'{MEASURES}/confirm', {'id': 'measure:ValidCount', 'version': edited['version']}), 'confirm wording')
            edited = must(bob.post(f'{MEASURES}/update', {'id': 'measure:ValidCount', 'version': again['version'], 'view': None}), 'value')
            self.assertEqual(edited['edit'], 'value')
            ratio = must(bob.get(f'{MEASURES}/measure:ValuePerOrder'), 'ratio')
            self.assertEqual(ratio['state'], 'needs_look')
            worded = must(bob.post(f'{MEASURES}/update', {'id': ratio['id'], 'version': ratio['version'], 'description': 'Per valid order'}), 'ratio wording')
            self.assertEqual((worded['edit'], worded['ratio']), ('wording', {'numerator': 'measure:ValidAmount', 'denominator': 'measure:ValidCount'}))


ALL_AMOUNT = {'type': 'customer', 'kind': 'statistic', 'path': ['order_customer'], 'english_name': 'all_amount', 'name': 'All amount', 'measure': {'column': 'amount'}, 'fn': 'sum'}
REVENUE = {'english_name': 'Revenue', 'name': 'Revenue', 'type': 'customer', 'agg': 'sum', 'column': 'all_amount'}
CUSTOMERS = {'english_name': 'CustomerCount', 'name': 'Customer count', 'type': 'customer', 'agg': 'count'}
PER_CUSTOMER = {'english_name': 'RevenuePerCustomer', 'name': 'Revenue per customer', 'type': 'customer', 'agg': 'ratio', 'ratio': {'numerator': 'Revenue', 'denominator': 'CustomerCount'}}
HIDDEN_ORDERS = 'O9001,C015,2026-05-02,77777,3\nO9002,C015,2026-06-03,88888,3\n'   # C2: rows kept from lena and vera (customer C015)


class DerivedPathTests(MeasureCase):
    """A measure over a derived statistic reads the types its path walks: the orders behind customer.all_amount. Its stored whole-data value is a fact of those
    rows, so a person a row rule limits on them reads the same bytes in a world that differs only in rows kept from them (C1, C2), and confirms nothing (D19)."""

    def statistic(self, team):
        must(team['ann'].post('/api/workspace/types/derived', ALL_AMOUNT), 'statistic')
        line = next(d for d in must(team['bob'].get('/api/workspace/types/customer/derived'), 'derived')['derived'] if d['id'] == 'all_amount')
        must(team['bob'].post('/api/workspace/types/derived/confirm', {'type': 'customer', 'english_name': 'all_amount', 'version': line['version'], 'seen': line['seen']}), 'confirm statistic')

    def hide_orders_from_ann(self, team):
        others = [team['ids'][n] for n in ('bob', 'lena', 'vera', 'hal')]
        must(team['admin'].post('/api/workspace/permissions', {'type': 'order', 'visible_to': others}), 'hide orders')

    def test_hidden_order_type_keeps_calculations_private(self):
        with self.service() as (base, _):
            team = self.world(base)
            self.statistic(team)
            ann = team['ann']
            for m in (REVENUE, CUSTOMERS, PER_CUSTOMER):
                self.put(ann, team['bob'], m)
            self.hide_orders_from_ann(team)
            with self.subTest('list'):
                shown = must(ann.get(MEASURES), 'measures')['measures']
                self.assertEqual([m['english_name'] for m in shown], ['CustomerCount'])
            for m in (REVENUE, PER_CUSTOMER):
                with self.subTest(m['english_name']):
                    self.assertEqual(ann.get(f"{MEASURES}/measure:{m['english_name']}")[0], 404)
            for column in ('all_amount', 'All amount'):
                with self.subTest(column):
                    status, body = ann.post(MEASURES, {**REVENUE, 'name': 'Indirect', 'english_name': 'Indirect', 'column': column})
                    self.assertEqual(status, 400, body)

    def test_old_evidence_does_not_follow_a_measure_to_another_type(self):
        with self.service() as (base, _):
            team = self.world(base)
            made = self.put(team['ann'], team['bob'], {'english_name': 'Items', 'name': 'Items', 'type': 'order', 'agg': 'count'})
            self.hide_orders_from_ann(team)
            path = f"{MEASURES}/{made['id']}"
            self.assertEqual(team['ann'].get(path)[0], 404)
            must(team['bob'].post(f'{MEASURES}/update', {'id': made['id'], 'version': made['version'], 'type': 'customer'}), 'change type')
            self.assertNotIn('confirmed', must(team['ann'].get(path), 'customer count'))

    def seen_by(self, measures: list, extra: str) -> dict:
        """{(who, what): the bytes} for lena and vera: each measure as they read it (but when it was confirmed, which no two worlds share), and its answer."""
        out = {}
        with self.service() as (base, _):
            team = self.world(base, extra)
            self.statistic(team)
            for m in measures:
                self.put(team['ann'], team['bob'], m)
            for who in ('lena', 'vera'):
                for m in measures:
                    body = must(team[who].get(f"{MEASURES}/measure:{m['english_name']}", headers=EN), m['english_name'])
                    body.get('confirmed', {}).pop('confirmed_at', None)
                    if m is not CUSTOMERS:   # a count of customers reads no order: its value is theirs to read, the same in both worlds
                        self.assertNotIn('value', body.get('confirmed', {}), (who, m['english_name']))
                    out[(who, m['english_name'])] = json.dumps(body, sort_keys=True)
                    answer = self.query(team[who], f"SELECT measure({m['english_name']}) FROM (c:customer)", headers=EN)
                    out[(who, 'answer', m['english_name'])] = json.dumps(answer.get('answer'), sort_keys=True)
        return out

    def test_a_measure_over_a_derived_statistic_tells_a_limited_reader_nothing_of_hidden_rows(self):
        self.assertEqual(self.seen_by([REVENUE], ''), self.seen_by([REVENUE], HIDDEN_ORDERS))

    def test_a_ratio_over_such_a_measure_tells_a_limited_reader_nothing_of_hidden_rows(self):   # the chain: ratio -> measure -> derived statistic -> orders
        both = [REVENUE, CUSTOMERS, PER_CUSTOMER]
        self.assertEqual(self.seen_by(both, ''), self.seen_by(both, HIDDEN_ORDERS))

    def test_a_builder_limited_on_the_statistics_path_does_not_confirm_it(self):
        with self.service() as (base, _):
            team = self.world(base)
            self.statistic(team)
            self.put(team['ann'], team['bob'], CUSTOMERS)
            for m in (REVENUE, PER_CUSTOMER):
                made = must(team['ann'].post(MEASURES, m), m['english_name'])
                self.assertEqual(team['lena'].post(f'{MEASURES}/confirm', {'id': made['id'], 'version': made['version']})[0], 403, m['english_name'])   # D19: she has not seen all the data
                self.assertFalse(must(team['lena'].get(f"{MEASURES}/{made['id']}"), 'shown').get('can_confirm'), m['english_name'])

    def test_the_types_a_measure_reads_follow_its_view_its_derived_properties_and_its_ratio_parts(self):
        """Through every chain the definitions allow, and any they may allow later: a view's derived condition, a derived property's path, a ratio's parts."""
        from ontology_poc_generator import object_types
        rows = {
            'measure:Top': {'type': 'customer', 'agg': 'ratio', 'ratio': {'numerator': 'measure:Part', 'denominator': 'measure:Other'}, 'by': []},
            'measure:Part': {'type': 'customer', 'agg': 'sum', 'column': 'X', 'derived': 'x', 'by': []},
            'measure:Other': {'type': 'customer', 'agg': 'count', 'view': 'V', 'by': []},
            'objview:V': {'type': 'customer', 'derived': [{'property': 'y'}]},
            'derived:customer:x': {'type': 'customer', 'types': ['customer', 'order']},
            'derived:customer:y': {'type': 'customer', 'types': ['customer', 'invoice']},
        }
        fake = lambda conn, e: {'element_id': e, 'content_json': json.dumps(rows[e]), 'state': 'confirmed'} if e in rows else None
        with mock.patch.object(object_types, 'element_row', fake):
            got = object_types._types_read(fake(None, 'measure:Top'), conn=object())
        self.assertEqual(set(got), {'objtype:customer', 'objtype:order', 'objtype:invoice'})


class RatioTests(MeasureCase):
    def test_a_ratio_divides_two_runs_with_the_same_slicing_and_keeps_the_numerators_unit(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            for m in (VALID_AMOUNT, VALID_COUNT):
                self.put(ann, bob, m)
            made = self.put(ann, bob, PER_ORDER)
            self.assertEqual(made['unit']['symbol'], 'kg')
            self.assertFalse(made['additive'])
            for who in ('bob', 'lena'):
                whole = self.query(team[who], 'SELECT measure(ValuePerOrder) FROM (o:order)')
                amount = self.query(team[who], 'SELECT measure(ValidAmount) FROM (o:order)')['answer']['measure']['value']
                count = self.query(team[who], 'SELECT measure(ValidCount) FROM (o:order)')['answer']['total']
                self.assertEqual(whole['answer']['ratio'], {'value': amount / count, 'numerator': amount, 'denominator': count})
                self.assertEqual(len(whole['queries']), 2)
                grouped = self.query(team[who], 'SELECT c.city, measure(ValuePerOrder) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city')
                amounts = {g[0]: g[1] for g in self.query(team[who], 'SELECT c.city, measure(ValidAmount) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city')['answer']['groups']}
                counts = {g[0]: g[1] for g in self.query(team[who], 'SELECT c.city, measure(ValidCount) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city')['answer']['groups']}
                self.assertEqual({g[0]: g[1] for g in grouped['answer']['groups']}, {c: amounts.get(c, 0) / counts[c] for c in counts})

    def test_a_zero_denominator_gives_no_value_never_zero(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            for m in (VALID_AMOUNT, VALID_COUNT, PER_ORDER):
                self.put(ann, bob, m)
            body = self.query(bob, "SELECT measure(ValuePerOrder) FROM (o:order) WHERE o.order_date > '2030-01-01'")
            self.assertIsNone(body['answer']['ratio']['value'])
            self.assertEqual(body['answer']['ratio']['denominator'], 0)


SUM_BY_ID = {'english_name': 'AmountById', 'name': 'Amount by id', 'type': 'order', 'agg': 'sum', 'column': 'amount', 'by': [{'column': 'order_id'}]}
COUNT_BY_ID = {'english_name': 'CountById', 'name': 'Orders by id', 'type': 'order', 'agg': 'count', 'by': [{'column': 'order_id'}]}
RATIO_BY_ID = {'english_name': 'RatioById', 'name': 'Amount per order by id', 'type': 'order', 'agg': 'ratio', 'ratio': {'numerator': 'AmountById', 'denominator': 'CountById'},
               'by': [{'column': 'order_id'}]}
MORE_ORDERS = ''.join(f'O8{i:03d},C015,2026-05-{1 + i % 28:02d},{20000 + i},3\n' for i in range(100))   # 250 orders: more groups than an answer shows


class RatioGroupTests(MeasureCase):
    def test_a_ratio_grouped_by_two_dimensions_matches_its_parts_group_by_group(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            for m in (VALID_AMOUNT, VALID_COUNT, PER_ORDER):
                self.put(ann, bob, m)
            grouped = lambda name: self.query(bob, f'SELECT c.city, month(o.order_date), measure({name}) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city, month(o.order_date)')
            ratio, top, bottom = grouped('ValuePerOrder')['answer'], grouped('ValidAmount')['answer'], grouped('ValidCount')['answer']
            tops, bottoms = {g[0]: g[1] for g in top['groups']}, {g[0]: g[1] for g in bottom['groups']}
            self.assertEqual(ratio['total_groups'], bottom['total_groups'])
            for g in ratio['groups']:
                self.assertEqual(g[1:], [tops[g[0]] / bottoms[g[0]], tops[g[0]], bottoms[g[0]]], g)

    def test_a_ratio_over_more_groups_than_an_answer_shows_matches_every_group_before_the_cut(self):
        amounts = {r['order_id']: float(r['amount']) for r in sample_rows('orders.csv')} | {f'O8{i:03d}': float(20000 + i) for i in range(100)}
        with self.service() as (base, _):
            team = self.world(base, MORE_ORDERS)
            ann, bob = team['ann'], team['bob']
            for m in (SUM_BY_ID, COUNT_BY_ID, RATIO_BY_ID):
                self.put(ann, bob, m)
            answer = self.query(bob, 'SELECT o.order_id, measure(RatioById) FROM (o:order) GROUP BY o.order_id')['answer']
            self.assertEqual((answer['total_groups'], len(answer['groups'])), (250, 200))   # the cut is on the joined result
            for key, value, top, bottom in answer['groups']:
                self.assertEqual((value, top, bottom), (amounts[key], amounts[key], 1), key)   # no numerator lost to its own part's cut
            self.assertEqual([g[1] for g in answer['groups']], sorted(amounts.values(), reverse=True)[:200])


class SaveCheckTests(MeasureCase):
    def test_confirming_a_ratio_checks_its_definition_again(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            for m in (VALID_AMOUNT, VALID_COUNT, PER_ORDER):
                self.put(ann, bob, m)
            shown = must(bob.get(f'{MEASURES}/measure:ValidCount'), 'count')
            edited = must(bob.post(f'{MEASURES}/update', {'id': 'measure:ValidCount', 'version': shown['version'], 'agg': 'avg', 'column': 'amount'}), 'to an average')
            must(ann.post(f'{MEASURES}/confirm', {'id': 'measure:ValidCount', 'version': edited['version']}), 'confirm the average')
            ratio = must(bob.get(f'{MEASURES}/measure:ValuePerOrder'), 'ratio')
            status, body = bob.post(f'{MEASURES}/confirm', {'id': ratio['id'], 'version': ratio['version']}, headers=EN)
            self.assertEqual(status, 409, body)
            self.assertIn('average', body['error'])
            self.assertEqual(must(bob.get(f'{MEASURES}/measure:ValuePerOrder'), 'ratio')['state'], 'needs_look')

    def test_a_name_is_never_another_measures_english_name_or_name(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann = team['ann']
            count = {'type': 'order', 'agg': 'count'}
            must(ann.post(MEASURES, {**count, 'english_name': 'Revenue', 'name': 'Net revenue'}), 'A')
            self.assertEqual(ann.post(MEASURES, {**count, 'english_name': 'Gross', 'name': 'Revenue'})[0], 409)   # B's name is A's English name
            self.assertEqual(ann.post(MEASURES, {**count, 'english_name': 'Net_revenue', 'name': 'Other'})[0], 200)   # Net_revenue is not "Net revenue"
            self.assertEqual(ann.post(MEASURES, {**count, 'english_name': 'Revenue2', 'name': 'net REVENUE'})[0], 409)   # A's name, in other case
            must(ann.post(MEASURES, {**count, 'english_name': 'Gross', 'name': 'Gross total'}), 'B')
            self.assertEqual(ann.post(MEASURES, {**count, 'english_name': 'Gross_total', 'name': 'x'})[0], 200)
            shown = must(ann.get(f'{MEASURES}/measure:Gross'), 'B')
            self.assertEqual(ann.post(f'{MEASURES}/update', {'id': 'measure:Gross', 'version': shown['version'], 'name': 'Revenue'})[0], 409)   # a rename too
            self.assertEqual(ann.post(f'{MEASURES}/update', {'id': 'measure:Gross', 'version': shown['version'], 'name': 'Net revenue'})[0], 409)
            self.assertEqual(ann.post(f'{MEASURES}/update', {'id': 'measure:Gross', 'version': shown['version'], 'name': 'Gross'})[0], 200)   # its own English name is its own

    def test_a_measure_deleted_and_put_forward_again_starts_unconfirmed(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            made = self.put(ann, bob, VALID_AMOUNT)
            must(ann.post(f'{MEASURES}/delete', {'id': made['id'], 'version': made['version']}), 'delete')
            again = must(ann.post(MEASURES, VALID_AMOUNT), 'again')
            for who in ('ann', 'bob'):
                shown = must(team[who].get(f'{MEASURES}/measure:ValidAmount'), who)
                self.assertNotIn('confirmed', shown, who)
                self.assertEqual(shown['state'], 'checked')
            self.assertNotIn('confirmed', again)
            self.assertEqual(must(team['vera'].get(MEASURES), 'vera')['measures'], [])
            self.assertEqual(self.query(team['vera'], 'SELECT measure(ValidAmount) FROM (o:order)', 400, headers=EN)['error'],
                             self.query(team['vera'], 'SELECT measure(Nothing) FROM (o:order)', 400, headers=EN)['error'].replace('Nothing', 'ValidAmount'))   # never waiting "again"


class AskTests(MeasureCase):
    def test_a_question_naming_an_unconfirmed_measure_is_refused_before_the_model(self):
        model = CountingModel()
        with self.service(gateway=model) as (base, _):
            team = self.world(base)
            self.put(team['ann'], team['bob'], CANCEL_SHARE, confirm=False)
            for writes in ('json', 'steps'):
                status, body = team['ann'].post('/api/workspace/ask', {'question': 'What is the Cancelled share by city?', 'writes': writes}, headers=EN)
                self.assertEqual(status, 200, body)
                self.assertEqual(body['status'], 'refused', body)
                self.assertEqual(body['refusal']['kind'], 'unsettled')
                self.assertIn('Cancelled share', body['reason'])
                self.assertIn('Bob', body['reason'])
            self.assertEqual(model.calls, 0)

    def test_a_json_question_naming_a_confirmed_measure_is_told_to_ask_in_steps(self):
        model = CountingModel()
        with self.service(gateway=model) as (base, _):
            team = self.world(base)
            self.put(team['ann'], team['bob'], CANCEL_SHARE)
            status, body = team['bob'].post('/api/workspace/ask', {'question': 'What is the Cancelled share by city?'}, headers=EN)
            self.assertEqual(status, 200, body)
            self.assertEqual(body['status'], 'refused')
            self.assertEqual(body['refusal']['kind'], 'measure_in_json')
            self.assertIn('steps', body['reason'])
            self.assertEqual(model.calls, 0)
            status, body = team['bob'].post('/api/workspace/ask', {'question': 'How many orders are there?'}, headers=EN)   # names no measure: as before
            self.assertEqual(body['status'], 'answered', body)
            self.assertEqual(model.calls, 1)


class RouteTableTests(unittest.TestCase):
    def test_the_routes_are_in_the_role_table_and_no_token_writes_or_confirms(self):
        for path in (MEASURES, f'{MEASURES}/measure:ValidAmount'):
            self.assertEqual(access.route_role('GET', path), 'viewer')
        for path in (MEASURES, f'{MEASURES}/update', f'{MEASURES}/confirm', f'{MEASURES}/delete'):
            self.assertEqual(access.route_role('POST', path), 'builder')
            self.assertFalse(access.token_allows('POST', path), path)
        self.assertEqual(access.route_cap('POST', MEASURES), 'edit_types')
        self.assertEqual(access.route_cap('POST', f'{MEASURES}/confirm'), 'confirm')
        self.assertIn(f'{MEASURES}/confirm', access.PERSON_ONLY_POSTS)


if __name__ == '__main__':
    unittest.main()
