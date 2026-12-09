"""Two row-rule leaks, on invented data: five customers C1 to C5 and six orders; the builder lim has a row rule that reads only the north-region orders (3 of the 6).

1. A relation check counted over every row: POST /api/workspace/relations, run by lim, answered how many orders matched a guessed value, hidden orders included,
   so lim could test a guess (900, the amount of a hidden order) against rows they may not read. Every count, match and warning a relation route answers lim
   is now worked out over lim's rows.
2. A statistic marked hidden rows: an owner whose related rows are all hidden from the asker (C2: its two orders are in the south) read blank, with an
   `outside` marker, while an owner with no related rows at all (C1) read 0. So lim learned, per customer, that hidden orders exist. The two are now the same
   for lim on every surface (the explorer's table and object page, a download, OntoPoc Query's WHERE and GROUP BY, a read with a token, a Q&A plan): a count
   is 0 and a sum, an average and the latest are blank, as PostgreSQL row-level security reads them; admin sees the true values. The note that the values
   cover only lim's rows (limited_reads) stays."""
import io
import json
import unittest

import openpyxl

from ontology_poc_generator import accounts, published_functions
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_ai_property import AI, AiPropertyCase
from tests.test_board_drafter import Drafter, board, part
from tests.test_derived_properties import DerivedTestCase
from tests.test_downloads import fetch, sheet_rows
from tests.test_object_relations import table_csv
from tests.test_pipeline_llm import TICKETS, RowModel
from tests.test_workspace_questions import AskModel

CUSTOMERS = [{'customer_id': f'C{i}', 'name': f'Customer C{i}'} for i in range(1, 6)]
ORDERS = [   # C1 has no order; both of C2's orders are in the south (hidden from lim); C3 has one north and one south
    {'order_id': 'O1', 'customer_id': 'C4', 'region': 'north', 'amount': '100', 'status': '0', 'placed': '2026-01-01'},
    {'order_id': 'O2', 'customer_id': 'C5', 'region': 'north', 'amount': '150', 'status': '0', 'placed': '2026-01-02'},
    {'order_id': 'O3', 'customer_id': 'C2', 'region': 'south', 'amount': '900', 'status': '2', 'placed': '2026-01-03'},
    {'order_id': 'O4', 'customer_id': 'C3', 'region': 'north', 'amount': '200', 'status': '0', 'placed': '2026-01-04'},
    {'order_id': 'O5', 'customer_id': 'C3', 'region': 'south', 'amount': '300', 'status': '2', 'placed': '2026-01-05'},
    {'order_id': 'O6', 'customer_id': 'C2', 'region': 'south', 'amount': '200', 'status': '0', 'placed': '2026-01-06'},   # 200 again: the amounts repeat over every row, not over lim's
]
STATES = [{'value': '0', 'label': 'delivered'}, {'value': '2', 'label': 'cancelled'}]
CUSTOMER = {'english_name': 'customer', 'name': 'Customer', 'dataset': 'customers', 'key': ['customer_id'], 'properties': [{'column': 'customer_id'}, {'column': 'name'}]}
ORDER = {'english_name': 'order', 'name': 'Order', 'dataset': 'orders', 'key': ['order_id'],
         'properties': [{'column': 'order_id'}, {'column': 'customer_id'}, {'column': 'region'}, {'column': 'amount'}, {'column': 'status', 'enum': True}, {'column': 'placed'}],
         'enums': {'status': STATES}}
ORDER_CUSTOMER = {'english_name': 'order_customer', 'name': 'Order of customer', 'from': 'order', 'to': 'customer', 'cardinality': 'many_to_one',
                  'from_column': 'customer_id', 'to_column': 'customer_id'}
STAT = {'type': 'customer', 'kind': 'statistic', 'path': ['order_customer']}
STATISTICS = [
    {**STAT, 'english_name': 'order_count', 'name': 'OrderCount', 'measure': {'column': None}, 'fn': 'count'},
    {**STAT, 'english_name': 'cancelled_count', 'name': 'CancelledCount', 'measure': {'column': None}, 'fn': 'count', 'conditions': [{'column': 'status', 'op': 'is', 'label': 'cancelled'}]},
    {**STAT, 'english_name': 'total_amount', 'name': 'TotalAmount', 'measure': {'column': 'amount'}, 'fn': 'sum'},
    {**STAT, 'english_name': 'average_amount', 'name': 'AverageAmount', 'measure': {'column': 'amount'}, 'fn': 'avg'},
    {**STAT, 'english_name': 'latest_amount', 'name': 'LatestAmount', 'measure': {'column': 'amount'}, 'fn': 'latest', 'latest': {'order': 'placed'}},
]
NAMES = [s['name'] for s in STATISTICS]
# what each customer reads, in the order of NAMES: admin every order, lim the north ones (C2 then reads as C1 does)
TRUE = {'C1': ['0', '0', None, None, None], 'C2': ['2', '1', '1100', '550', '200'], 'C3': ['2', '1', '500', '250', '300'], 'C4': ['1', '0', '100', '100', '100'], 'C5': ['1', '0', '150', '150', '150']}
LIMS = {**TRUE, 'C2': TRUE['C1'], 'C3': ['1', '0', '200', '200', '200']}


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(cls(name) for cls in (RelationCheckTests, StatisticTests, BuilderToolTests, AiValueTests) for name in vars(cls) if name.startswith('test_'))


def as_c1(body) -> str:
    """A response as text with C2 written as C1: C1's and C2's responses must then be the same, byte for byte."""
    return json.dumps(body, ensure_ascii=False, sort_keys=True).replace('C2', 'C1')



def unplaced(page: dict) -> dict:
    """An object's page without its row number (`n`, and the row its related objects' query starts from): C1 is row 1 and C2 row 2."""
    page = json.loads(json.dumps(page))
    page.pop('n')
    for r in page['related']:
        r['query']['pivot']['source']['rows'] = None
    return page

class LeakCase(DerivedTestCase):
    def world(self, base, model=None):
        """The customers and orders, their types, the relation and the five statistics (Ann puts forward, Bob confirms), then the rule that gives lim the
        north orders only and Ann every order (a token cannot act as an admin: Ann's reads with one are the true values)."""
        team = self.people(base, 'ann', 'bob', 'lim')
        files = [table_csv('customers.csv', CUSTOMERS), table_csv('orders.csv', ORDERS)]
        self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': files})[0], 200)
        self.foundation(team, types=(ORDER, CUSTOMER), relations=[ORDER_CUSTOMER])
        for s in STATISTICS:
            status, body = team['ann'].post('/api/workspace/types/derived', s)
            self.assertEqual(status, 200, (s['name'], body))
            self.assertEqual(self.confirm(team['bob'], s)[0], 200, s['name'])
        admin = team['admin']
        self.ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        rules = [{'column': 'region', 'value': 'north', 'user_ids': [self.ids['lim']]}, {'column': '', 'value': '', 'user_ids': [self.ids['ann']]}]   # Ann reads every order
        status, body = admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})
        self.assertEqual(status, 200, body)
        return team

    def confirm_type(self, bob, name, enums=()):
        super().confirm_type(bob, name, ('status',) if name == 'order' else ())


class RelationCheckTests(LeakCase):
    def guess(self, client, english, value):
        """lim's own one-row table with a guessed value, as a type: what a relation from the orders' amount can be checked against."""
        dataset = f'guess_{english}'
        self.assertEqual(client.post('/api/workspace/datasets/upload', {'files': [table_csv(f'{dataset}.csv', [{'guess_id': 'G1', 'value': value}])]})[0], 200)
        status, body = client.post('/api/workspace/types', {'english_name': english, 'name': english.title(), 'dataset': dataset, 'key': ['guess_id'],
                                                             'properties': [{'column': 'guess_id'}, {'column': 'value'}]})
        self.assertEqual(status, 200, body)

    def probe(self, english, to, **more):
        return {'english_name': english, 'name': english.title(), 'from': 'order', 'to': to, 'cardinality': 'many_to_one', 'from_column': 'amount', 'to_column': 'value', **more}

    def test_a_relation_put_forward_by_a_row_limited_builder_counts_over_their_rows_so_a_guessed_hidden_value_reads_as_one_that_is_not_there(self):
        with self.service() as (base, out):
            team = self.world(base)
            lim, admin = team['lim'], team['admin']
            self.guess(lim, 'hidden_guess', '900')   # the amount of O3, a south order
            self.guess(lim, 'absent_guess', '901')   # no order has it
            status, hidden = lim.post('/api/workspace/relations', self.probe('probe_hidden', 'hidden_guess'))
            self.assertEqual(status, 200, hidden)
            status, absent = lim.post('/api/workspace/relations', self.probe('probe_absent', 'absent_guess'))
            self.assertEqual(status, 200, absent)
            self.assertEqual(json.dumps({k: v for k, v in hidden.items() if k != 'id'}).replace('Hidden_Guess', 'Absent_Guess'), json.dumps({k: v for k, v in absent.items() if k != 'id'}))   # the same but for the type's name
            self.assertEqual((hidden['numbers']['rows'], hidden['numbers']['matched']), (3, 0))   # lim's three orders, none of 900
            previews = [lim.post('/api/workspace/relations/preview', self.probe('x', to)) for to in ('hidden_guess', 'absent_guess')]
            self.assertEqual([s for s, _ in previews], [200, 200])
            self.assertEqual(previews[0][1]['matched'], 0)
            self.assertEqual(json.dumps(previews[0][1]).replace('Hidden_Guess', 'Absent_Guess'), json.dumps(previews[1][1]))
            # admin reads every order: the guess matches one
            status, whole = admin.post('/api/workspace/relations', self.probe('probe_admin', 'hidden_guess'))
            self.assertEqual(status, 200, whole)
            self.assertEqual((whole['numbers']['rows'], whole['numbers']['matched']), (6, 1))
            # what lim reads of the relation afterwards is over their rows too
            self.assertEqual(lim.get('/api/workspace/relations/probe_hidden')[1]['check']['numbers']['matched'], 0)
            self.assertEqual(next(r for r in lim.get('/api/workspace/relations')[1]['relations'] if r['id'] == 'probe_hidden')['numbers']['matched'], 0)

    def test_the_warning_of_a_relation_put_forward_or_changed_by_a_row_limited_builder_says_whether_keys_repeat_in_their_rows_only(self):
        # toward the orders' amount: over every row 200 repeats (O4, O6); over lim's rows (100, 150, 200) nothing does
        reverse = {'english_name': 'probe_back', 'name': 'Probe back', 'from': 'hidden_guess', 'to': 'order', 'cardinality': 'many_to_one', 'from_column': 'value', 'to_column': 'amount'}
        with self.service() as (base, out):
            team = self.world(base)
            lim, admin = team['lim'], team['admin']
            self.guess(lim, 'hidden_guess', '900')
            status, made = lim.post('/api/workspace/relations', reverse)
            self.assertEqual(status, 200, made)
            said = json.dumps(made['warnings'], ensure_ascii=False)
            self.assertIn('没有重复', said)
            self.assertEqual((made['numbers']['fan_keys'], made['numbers']['matched']), (0, 0))
            shown = lim.get('/api/workspace/relations/probe_back')[1]
            status, changed = lim.post('/api/workspace/relations/update', {'id': 'probe_back', 'version': shown['version'], 'cardinality': 'one_to_one'})
            self.assertEqual(status, 200, changed)
            self.assertIn('没有重复', json.dumps(changed['warnings'], ensure_ascii=False))
            status, whole = admin.post('/api/workspace/relations', {**reverse, 'english_name': 'probe_back_admin', 'name': 'Probe back admin'})
            self.assertEqual(status, 200, whole)
            self.assertEqual(whole['numbers']['fan_keys'], 1)
            self.assertIn('有重复', json.dumps(whole['warnings'], ensure_ascii=False))
            self.assertNotIn('没有重复', json.dumps(whole['warnings'], ensure_ascii=False))


    def test_the_log_of_a_relation_does_not_quote_whole_data_counts_to_a_row_limited_reader(self):
        with self.service() as (base, out):
            team = self.world(base)
            lim, admin = team['lim'], team['admin']
            more = [*ORDERS, {'order_id': 'O7', 'customer_id': 'C9', 'region': 'south', 'amount': '50', 'status': '0', 'placed': '2026-01-07'}]   # a hidden order of no customer
            self.assertEqual(admin.post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', more, target='orders', mode='overwrite')]})[0], 200)
            reasons = lambda who: [e['reason'] for e in team[who].get('/api/workspace/relations/order_customer/log')[1]['log'] if e['change'] == 'needs_look']
            self.assertTrue(any('确认时' in r for r in reasons('admin')), reasons('admin'))
            self.assertTrue(reasons('lim'))
            self.assertFalse(any('确认时' in r for r in reasons('lim')), reasons('lim'))
            self.assertTrue(all('行规则' in r for r in reasons('lim')), reasons('lim'))


class StatisticTests(LeakCase):
    def values(self, client):
        """{customer: [the five statistics]} over the objects tab."""
        shown = self.objects(client, 'customer')
        names = [c['name'] for c in shown['columns']]
        return {row[names.index('customer_id')]: [row[names.index(n)] for n in NAMES] for row in shown['rows']}

    def test_the_explorer_shows_an_owner_whose_related_rows_are_all_hidden_as_one_with_none(self):
        with self.service() as (base, out):
            team = self.world(base)
            lim, admin = team['lim'], team['admin']
            self.assertEqual(self.values(admin), TRUE)
            self.assertEqual(self.values(lim), LIMS)
            for who, expected in ((lim, LIMS), (admin, TRUE)):
                table = who.post('/api/workspace/explore/table', {'query': {'type': 'customer'}})[1]
                self.assertNotIn('outside', table)
                columns = [c['name'] for c in table['columns']]
                rows = {r[columns.index('customer_id')]: r for r in table['rows']}
                self.assertEqual({k: [r[columns.index(n)] for n in NAMES] for k, r in rows.items()}, expected)
            table = lim.post('/api/workspace/explore/table', {'query': {'type': 'customer'}})[1]
            columns = [c['name'] for c in table['columns']]
            rows = {r[columns.index('customer_id')]: r for r in table['rows']}
            self.assertEqual(as_c1(rows['C2']), as_c1(rows['C1']))
            # one customer's table and page: C2's is C1's
            filtered = [lim.post('/api/workspace/explore/table', {'query': {'type': 'customer', 'filters': [{'field': 'customer_id', 'op': 'eq', 'value': c}]}}) for c in ('C1', 'C2')]
            self.assertEqual([s for s, _ in filtered], [200, 200])
            self.assertEqual(as_c1({k: v for k, v in filtered[1][1].items() if k != 'numbers'}), as_c1({k: v for k, v in filtered[0][1].items() if k != 'numbers'}))   # but for the row's own number
            pages = {c: lim.get(f'/api/workspace/explore/customer/object/{n}') for c, n in (('C1', 1), ('C2', 2))}
            self.assertEqual([s for s, _ in pages.values()], [200, 200])
            self.assertNotIn('outside', pages['C2'][1])
            self.assertEqual(as_c1(unplaced(pages['C2'][1])), as_c1(unplaced(pages['C1'][1])))
            # the note that the values are over lim's rows stays
            self.assertEqual(sorted((r['name'], r['types']) for r in lim.get('/api/workspace/types/customer')[1]['limited_reads']), sorted((n, [{'name': 'Order', 'rows': 3}]) for n in NAMES))
            line = self.line(lim, 'customer', 'order_count')
            self.assertNotIn('outside', json.dumps(line, ensure_ascii=False))
            self.assertNotIn('不在你能看的行里', json.dumps(line, ensure_ascii=False))

    def test_a_download_shows_an_owner_whose_related_rows_are_all_hidden_as_one_with_none(self):
        with self.service() as (base, out):
            team = self.world(base)
            for who, expected in ((team['lim'], LIMS), (team['admin'], TRUE)):
                status, headers, data = fetch(who, '/api/workspace/types/customer/download')
                self.assertEqual(status, 200, data[:200])
                book = openpyxl.load_workbook(io.BytesIO(data))
                rows = sheet_rows(book)
                head = rows[0]
                got = {r[head.index('customer_id')]: [r[head.index(n)] or None for n in NAMES] for r in rows[1:] if r[head.index('customer_id')]}
                self.assertEqual(got, expected)
                if who is team['lim']:
                    by = {r[head.index('customer_id')]: r for r in rows[1:]}
                    self.assertEqual(as_c1(by['C2']), as_c1(by['C1']))

    def test_query_where_and_group_by_read_an_owner_whose_related_rows_are_all_hidden_as_one_with_none(self):
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            lim, admin = team['lim'], team['admin']
            for name in NAMES:
                text = f'SELECT count(c) FROM (c:Customer) WHERE c.customer_id = $id AND c.{name} >= 0'
                answers = [lim.post('/api/workspace/query', {'text': text, 'params': {'id': c}}) for c in ('C1', 'C2')]
                self.assertEqual([s for s, _ in answers], [200, 200], answers)
                self.assertEqual(as_c1(answers[1][1]), as_c1(answers[0][1]), name)
            status, kept = lim.post('/api/workspace/query', {'text': 'SELECT count(c) FROM (c:Customer) WHERE c.OrderCount >= 0'})
            self.assertEqual((status, kept.get('status'), kept.get('answer', {}).get('total')), (200, 'answered', 5), kept)   # C2 is not dropped
            text = 'SELECT c.OrderCount, count(c) FROM (c:Customer) GROUP BY c.OrderCount'
            status, grouped = lim.post('/api/workspace/query', {'text': text})
            self.assertEqual(status, 200, grouped)
            self.assertEqual((grouped['answer']['without_value'], sorted(map(tuple, grouped['answer']['groups']))), (0, [('0', 2), ('1', 3)]))
            status, grouped = admin.post('/api/workspace/query', {'text': text})
            self.assertEqual(status, 200, grouped)
            self.assertEqual((grouped['answer']['without_value'], sorted(map(tuple, grouped['answer']['groups']))), (0, [('0', 1), ('1', 2), ('2', 2)]))
            status, whole = admin.post('/api/workspace/query', {'text': "SELECT count(c) FROM (c:Customer) WHERE c.customer_id = 'C2' AND c.TotalAmount >= 1000"})
            self.assertEqual((status, whole.get('answer', {}).get('total')), (200, 1), whole)

    def test_a_read_with_a_token_gives_an_owner_whose_related_rows_are_all_hidden_the_value_of_one_with_none(self):
        with self.service() as (base, out):
            team = self.world(base)
            admin = team['admin']
            for who, expected in (('lim', LIMS), ('ann', TRUE)):
                status, made = admin.post('/api/users/tokens', {'user_id': self.ids[who], 'label': 'reader'})
                self.assertEqual(status, 200, made)
                bearer = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
                for s in STATISTICS:
                    status, body = team['admin'].post('/api/workspace/agent/derived', {'type': 'customer', 'name': s['english_name']}, **bearer)
                    self.assertEqual(status, 200, body)
                    got = {o['key']['customer_id']: None if o['value'] is None else str(o['value']) for o in body['objects']}
                    self.assertEqual(got, {c: v[NAMES.index(s['name'])] for c, v in expected.items()}, (who, s['name']))
                    self.assertNotIn('outside', json.dumps(body.get('no_value')))
                    if who == 'lim':
                        one = [team['admin'].post('/api/workspace/agent/derived', {'type': 'customer', 'name': s['english_name'], 'key': {'customer_id': c}}, **bearer) for c in ('C1', 'C2')]
                        self.assertEqual(as_c1(one[1][1]), as_c1(one[0][1]), s['name'])

    def test_a_read_with_a_token_of_a_property_that_needs_another_look_does_not_quote_whole_data_counts_to_a_row_limited_reader(self):
        with self.service() as (base, out):
            team = self.world(base)
            admin = team['admin']
            blank = [{**o, 'amount': ''} if o['order_id'] == 'O6' else o for o in ORDERS]   # C2's latest order, a south one, loses its amount
            self.assertEqual(admin.post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', blank, target='orders', mode='overwrite')]})[0], 200)
            self.assertIn('确认时 0 个，现在 1 个', self.line(admin, 'customer', 'latest_amount')['reason'])
            said = {}
            for who in ('lim', 'ann'):
                status, made = admin.post('/api/users/tokens', {'user_id': self.ids[who], 'label': 'reader'})
                self.assertEqual(status, 200, made)
                status, body = admin.post('/api/workspace/agent/derived', {'type': 'customer', 'name': 'latest_amount'}, headers={'Authorization': f'Bearer {made["token"]}'}, origin=None)
                self.assertEqual(status, 409, body)
                said[who] = body['error']
            self.assertIn('确认时 0 个，现在 1 个', said['ann'])
            self.assertNotIn('确认时', said['lim'])
            self.assertIn('行规则', said['lim'])

    def test_the_standing_of_an_explorer_read_or_a_board_card_does_not_quote_whole_data_counts_to_a_row_limited_reader(self):
        query = {'type': 'customer', 'filters': [{'field': 'derived:latest_amount', 'op': 'eq', 'value': '100'}]}
        chart = {'kind': 'number', 'measure': 'derived:latest_amount', 'fn': 'max'}
        with self.service() as (base, out):
            team = self.world(base)
            admin = team['admin']
            blank = [{**o, 'amount': ''} if o['order_id'] == 'O6' else o for o in ORDERS]   # C2's latest order, a south one, loses its amount
            self.assertEqual(admin.post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', blank, target='orders', mode='overwrite')]})[0], 200)
            for who in ('lim', 'ann'):
                reads = [team[who].post('/api/workspace/explore/table', {'query': query}), team[who].post('/api/workspace/explore/chart', {'query': {'type': 'customer'}, 'chart': chart}),
                         team[who].post('/api/workspace/dashboards/preview', {'spec': {'components': [{'id': 'n', 'title': 'Latest', 'query': {'type': 'customer'}, 'chart': chart}], 'filters': []}})]
                self.assertEqual([s for s, _ in reads], [200, 200, 200], reads)
                standings = [reads[0][1]['standing'], reads[1][1]['standing'], reads[2][1]['components'][0]['result']['standing']]
                said = json.dumps(standings, ensure_ascii=False)
                self.assertTrue(all(not s['confirmed'] for s in standings), said)   # still drawn grey, with a reason
                if who == 'ann':
                    self.assertIn('确认时 0 个，现在 1 个', said)
                else:
                    self.assertNotIn('确认时', said)
                    self.assertIn('行规则', said)

    def test_a_qa_plan_reads_an_owner_whose_related_rows_are_all_hidden_as_one_with_none(self):
        model = AskModel({})
        with self.service(gateway=model) as (base, out):
            team = self.world(base, model)
            lim, admin = team['lim'], team['admin']

            def ask(client, where, group_by=None):
                model.item = {'reasoning': 'customers by their orders', 'query': {'start': 'customer', 'where': where, 'via': [], 'group_by': group_by, 'share': None, 'measure': None},
                              'definitions_used': []}
                status, answer = client.post('/api/workspace/ask', {'question': 'How many customers?'})
                self.assertEqual(status, 200, answer)
                return {k: v for k, v in answer.items() if k not in ('id', 'asked_at')}   # the saved answer's number and time

            for name in NAMES:
                one = [ask(lim, [{'field': 'customer_id', 'equals': c}, {'field': name, 'at_least': 0}]) for c in ('C1', 'C2')]
                self.assertEqual(as_c1(one[1]), as_c1(one[0]), name)
            self.assertEqual(ask(lim, [{'field': 'OrderCount', 'at_least': 0}])['answer']['total'], 5)   # C2 is not dropped
            grouped = ask(lim, [], 'Customer.OrderCount')
            self.assertEqual((grouped['answer']['without_value'], sorted(map(tuple, grouped['answer']['groups']))), (0, [('0', 2), ('1', 3)]), grouped)
            grouped = ask(admin, [], 'Customer.OrderCount')
            self.assertEqual((grouped['answer']['without_value'], sorted(map(tuple, grouped['answer']['groups']))), (0, [('0', 1), ('1', 2), ('2', 2)]), grouped)
            self.assertEqual(ask(admin, [{'field': 'customer_id', 'equals': 'C2'}, {'field': 'TotalAmount', 'at_least': 1000}])['answer']['total'], 1)

class BuilderToolTests(LeakCase):
    def test_writing_a_meaning_does_not_tell_a_row_limited_builder_whether_a_value_is_in_hidden_rows(self):
        with self.service() as (base, out):
            team = self.world(base)
            lim, admin = team['lim'], team['admin']
            five = [{**o, 'status': '5'} if o['order_id'] == 'O6' else o for o in ORDERS]   # 5: a new code, on a south order only
            self.assertEqual(admin.post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', five, target='orders', mode='overwrite')]})[0], 200)
            said = {v: lim.post('/api/workspace/types/meanings', {'id': 'order', 'column': 'status', 'values': [{'value': v, 'label': 'returned'}]}) for v in ('5', '7')}
            self.assertEqual(said['5'][0], said['7'][0], said)
            self.assertEqual(json.dumps(said['5'][1], ensure_ascii=False), json.dumps(said['7'][1], ensure_ascii=False))
            # Ann reads every order: 5 is in the data, 7 is not
            self.assertEqual(team['ann'].post('/api/workspace/types/meanings', {'id': 'order', 'column': 'status', 'values': [{'value': '5', 'label': 'returned'}]})[0], 200)
            self.assertEqual(team['ann'].post('/api/workspace/types/meanings', {'id': 'order', 'column': 'status', 'values': [{'value': '7', 'label': 'returned'}]})[0], 400)

    def test_a_board_card_shows_an_owner_whose_related_rows_are_all_hidden_as_one_with_none(self):
        def cards(c):
            pick = [{'field': 'customer_id', 'op': 'eq', 'value': c}]
            return [{'id': f'{c}_total', 'title': 'Total', 'query': {'type': 'customer', 'filters': pick}, 'chart': {'kind': 'number', 'measure': 'derived:total_amount', 'fn': 'max'}},
                    {'id': f'{c}_none', 'title': 'No orders', 'query': {'type': 'customer', 'filters': [*pick, {'field': 'derived:order_count', 'op': 'eq', 'value': '0'}]}, 'chart': {'kind': 'number'}}]
        spec = {'components': [*cards('C1'), *cards('C2')], 'filters': []}
        with self.service() as (base, out):
            team = self.world(base)
            shown = {}
            for who in ('lim', 'admin'):
                status, made = team[who].post('/api/workspace/dashboards', {'name': f'Customers {who}', 'spec': spec})
                self.assertEqual(status, 200, made)
                status, data = team[who].post('/api/workspace/dashboards/data', {'id': made['id']})
                self.assertEqual(status, 200, data)
                shown[who] = {c['id']: c for c in data['components']}
            for card in ('total', 'none'):
                c1, c2 = ({k: v for k, v in shown['lim'][f'{c}_{card}'].items() if k != 'id'} for c in ('C1', 'C2'))
                self.assertEqual(as_c1(c2), as_c1(c1), card)
            self.assertEqual([shown['admin'][k]['result']['value'] for k in ('C1_total', 'C2_total', 'C1_none', 'C2_none')], [None, 1100, 1, 0])
            self.assertEqual([shown['lim'][k]['result']['value'] for k in ('C1_total', 'C2_total', 'C1_none', 'C2_none')], [None, None, 1, 1])

    def test_a_board_draft_shows_an_owner_whose_related_rows_are_all_hidden_as_one_with_none(self):
        asked = lambda c: part('number', f"SELECT count(c) FROM (c:Customer) WHERE c.customer_id = '{c}' AND c.OrderCount = 0", f'No orders {c}')
        model = Drafter(board(asked('C1'), asked('C2'), title='Customers'))
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            drafted = {}
            for who in ('lim', 'admin'):
                status, body = team[who].post('/api/workspace/dashboards/draft', {'sentence': 'Customers with no orders'})
                self.assertEqual(status, 200, body)
                drafted[who] = [{k: v for k, v in c.items() if k not in ('id', 'title')} for c in body['preview']['components']]
            self.assertEqual(len(drafted['lim']), 2, drafted)
            self.assertEqual(as_c1(drafted['lim'][1]), as_c1(drafted['lim'][0]))
            self.assertEqual([c['result']['value'] for c in drafted['admin']], [1, 0])

    def test_a_published_function_reads_only_the_callers_rows(self):
        with self.service() as (base, out):
            self.world(base)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                for who, expected in (('lim', ['O1', 'O2', 'O4']), ('ann', [o['order_id'] for o in ORDERS])):
                    rows, said = published_functions.read_input(conn, accounts.get_user(conn, self.ids[who]), {'name': 'orders', 'type': 'order'})
                    self.assertEqual(([r['order_id'] for r in rows], said['rows']), (expected, len(expected)), who)
            finally:
                conn.close()


class AiValueTests(AiPropertyCase):
    def test_the_ai_property_card_counts_values_over_the_readers_rows_only(self):
        state = TICKETS[0]['处理状态']
        seen = {r['问题描述'] for r in TICKETS if r['处理状态'] == state}
        hidden = next(r['问题描述'] for r in TICKETS if r['处理状态'] != state and r['问题描述'] not in seen)   # a ticket lim does not read
        mine = sum(r['处理状态'] == state for r in TICKETS)
        shown = {}
        for fail in ((hidden,), ()):   # the model fails on that hidden ticket, or on none
            model = RowModel()
            with self.service(gateway=model) as (base, _):
                team = self.team(base, 'lim')
                self.create(team['ann'])
                self.assertTrue(self.review(team['ann'])['passed'])
                model.fail = set(fail)
                self.assertEqual(self.act(team['ann'], 'recompute')[0], 200)
                admin = team['admin']
                ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
                self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'ticket', 'rules': [{'column': '处理状态', 'value': state, 'user_ids': [ids['lim']]}]})[0], 200)
                drop = lambda v: {k: x for k, x in v.items() if k != 'at'}
                shown[fail] = {who: drop(self.line(team[who])['ai']['values']) for who in ('lim', 'admin')}
        failed = sum(r['问题描述'] == hidden for r in TICKETS)
        self.assertEqual(shown[(hidden,)]['admin']['counts'], {'answered': len(TICKETS) - failed, 'failed': failed})
        self.assertEqual(shown[()]['admin']['counts'], {'answered': len(TICKETS)})
        self.assertEqual(shown[(hidden,)]['lim'], shown[()]['lim'])
        self.assertEqual(shown[()]['lim']['counts'], {'answered': mine})


if __name__ == '__main__':
    unittest.main()
