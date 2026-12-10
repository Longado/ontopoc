"""More row-rule leaks, on the invented data of test_row_rule_leaks: five customers C1 to C5 and six orders; the builder lim reads only the north-region orders
(O1, O2, O4). C1 has no order, both of C2's orders (O3, O6) are in the south. For lim a hidden row must read as one that is not there on every surface: C2 as C1,
the key O3 as the key O9 no order holds. Admin (or Ann, who reads every order) sees what they saw before.

1. A checked number on a shared board: a card over customers that reads a statistic of the orders is a card over rows a rule limits for lim, so lim's card
   carries no check (the trusted value is a whole-data number), and lim cannot record one.
2. Outside MCP: a value only hidden rows hold was refused (kept_value) for lim while a value no row holds went out; now both are refused alike (O4: an input
   goes out only when the asker reads it or wrote it in the question). A value of a column marked "don't send values" in rows lim reads is still refused,
   whoever asks.
3. Rule items: the vocabulary a term is checked against, and its near matches, are the terms lim's rows hold.
4. Writes: a create on a hidden key goes to review as one on a free key does; a chain from C2 plans over lim's rows as one from C1 does (and its approval stops
   when it would reach rows the request did not show); an upload preview lists what moves for lim only from what lim reads.
5. The question tally's checked answers count only answers lim could have read all of; a column's enum candidacy is worked out over lim's rows."""
import csv
import io
import json
import re
import unittest
from unittest import mock
from urllib.parse import quote

from tests.test_ask_in_steps import PlanModel
from tests.test_object_relations import table_csv
from tests.test_outside_mcp import ENV, FakeMcp, SECRET, calling
from tests.test_row_rule_leaks import CUSTOMERS, ORDERS, LeakCase, as_c1
from tests.test_rule_items import FIXTURE, SPEC, SPEC_NAME, STATE_MAP, part, passage_of
from tests.test_workspace_questions import AskModel


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(cls(name) for cls in (CheckedNumberTests, OutsideToolTests, RuleItemTests, WriteTests, TallyTests, ColumnProfileTests) for name in vars(cls)
                              if name.startswith('test_'))


def without(body: dict, *keys) -> dict:
    return {k: v for k, v in body.items() if k not in keys}


class CheckedNumberTests(LeakCase):
    def test_a_checked_card_over_a_statistic_of_rows_a_rule_limits_carries_no_check_for_lim(self):
        def card(c):
            return {'id': c, 'title': 'Orders', 'query': {'type': 'customer', 'filters': [{'field': 'customer_id', 'op': 'eq', 'value': c}]},
                    'chart': {'kind': 'number', 'measure': 'derived:order_count', 'fn': 'max'}}
        with self.service() as (base, out):
            team = self.world(base)
            lim, admin = team['lim'], team['admin']
            status, made = admin.post('/api/workspace/dashboards', {'name': 'Customers', 'spec': {'components': [card('C1'), card('C2')], 'filters': []}, 'scope': 'everyone'})
            self.assertEqual(status, 200, made)
            for c in ('C1', 'C2'):
                status, body = admin.post('/api/workspace/checked', {'board': made['id'], 'component': c, 'note': 'finance report'})
                self.assertEqual(status, 200, body)
            data = lambda who: {c['id']: c for c in team[who].post('/api/workspace/dashboards/data', {'id': made['id']})[1]['components']}
            shown = data('lim')
            self.assertEqual(as_c1(without(shown['C2'], 'id')), as_c1(without(shown['C1'], 'id')))
            self.assertNotIn('check', shown['C2'])
            self.assertEqual(team['lim'].post('/api/workspace/dashboards/data', {'id': made['id']})[1]['headline']['checked']['total'], 0)
            said = [lim.post('/api/workspace/checked', {'board': made['id'], 'component': c, 'note': 'mine'}) for c in ('C1', 'C2')]
            self.assertEqual([s for s, _ in said], [400, 400], said)
            self.assertEqual(as_c1(said[1][1]), as_c1(said[0][1]))
            # admin reads every order: C2's check holds the whole-data number
            truth = data('admin')
            self.assertEqual((truth['C1']['check']['trusted'], truth['C2']['check']['trusted'], truth['C2']['check']['status']), (0, 2, 'same'))


class OutsideToolTests(LeakCase):
    def setUp(self):
        super().setUp()
        self.mcp = FakeMcp()
        self.addCleanup(self.mcp.close)
        env = mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{self.mcp.port}'})
        env.start()
        self.addCleanup(env.stop)

    def tooled(self, team):
        """The server registered and tested by the admin, a profile over customers and orders with its tool, put forward by Ann and confirmed by Bob."""
        admin = team['admin']
        status, body = admin.post('/api/workspace/mcp-servers', {'name': 'depot', 'url': self.mcp.base + '/mcp', 'transport': 'streamable', 'auth': 'bearer', 'secret': SECRET,
                                                                 'timeout_seconds': 2, 'deadline_seconds': 5, 'max_bytes': 20000, 'read_only': ['depot_note']})
        self.assertEqual(status, 200, body)
        self.assertEqual(admin.post('/api/workspace/mcp-servers/test', {'name': 'depot'})[1].get('status'), 'ok')
        status, made = team['ann'].post('/api/workspace/profiles', {'english_name': 'desk', 'name': 'Desk', 'instructions': 'Answer about orders.', 'skills': ['ask_steps'],
                                                                    'tools': ['depot:depot_note'], 'style': {'language': 'en', 'brevity': 'short', 'units': 'CNY'},
                                                                    'scope': {'types': ['order', 'customer'], 'relations': ['order_customer'], 'views': [], 'measures': []}})
        self.assertEqual(status, 200, made)
        status, done = team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})
        self.assertEqual(status, 200, done)
        return done['id']

    def test_a_value_only_hidden_rows_hold_goes_to_an_outside_tool_as_a_value_no_row_holds_does(self):
        orders = {'reasoning': 'count the orders', 'steps': [{'purpose': 'orders', 'query': 'SELECT count(o) FROM (o:Order)'}]}
        said = {}
        for who, value in (('lim', 'O3'), ('lim', 'O9'), ('lim', 'Customer C2'), ('admin', 'Customer C2')):
            model = PlanModel(calling(('depot:depot_note', {'line': value})), orders)
            with self.service(gateway=model) as (base, out):
                team = self.world(base)
                profile = self.tooled(team)
                if value.startswith('Customer'):   # the customers' names may not be sent, whoever asks
                    self.assertEqual(team['admin'].post('/api/workspace/types/privacy', {'id': 'customer', 'column': 'name', 'hide_values': True})[0], 200)
                status, body = team[who].post('/api/workspace/ask', {'question': 'How many orders?', 'profile': profile})
                self.assertEqual(status, 200, body)
                said[who, value] = body
        call = lambda who, value: {k: v for k, v in said[who, value]['outside']['calls'][0].items() if k not in ('call', 'ms', 'bytes', 'text')}
        self.assertEqual(json.dumps(call('lim', 'O3')), json.dumps(call('lim', 'O9')))
        self.assertEqual(call('lim', 'O9')['code'], 'not_sendable')   # neither is in lim's rows or words (O4: a row rule limits lim, the strict rule)
        timeless = lambda body: re.sub(r'"ms": \d+', '"ms": 0', re.sub(r'\d{4}-\d\d-\d\dT[\d:]+\+00:00', 'T', json.dumps(without(body, 'id', 'asked_at', 'outside'))))   # two services: their uploads' times differ, and how long a step took
        self.assertEqual(timeless(said['lim', 'O3']), timeless(said['lim', 'O9']))
        self.assertEqual((call('lim', 'Customer C2')['code'], call('admin', 'Customer C2')['code']), ('not_sendable', 'kept_value'))   # lim: the strict rule; admin: as on main


VOCABULARY = list(csv.DictReader(io.StringIO((FIXTURE / 'vocabulary.csv').read_text(encoding='utf-8'))))


def vocabulary_csv(rows) -> dict:
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=list(VOCABULARY[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return part('vocabulary.csv', text.getvalue())


class RuleItemTests(LeakCase):
    def dosing(self, base, rows):
        """Ann's vocabulary of `rows` and state map, confirmed by Bob, the specification Ann uploaded and Bob confirmed; lim reads the input terms only, Ann every term."""
        team = self.people(base, 'ann', 'bob', 'lim')
        ann, bob, admin = team['ann'], team['bob'], team['admin']
        self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [vocabulary_csv(rows), part('pump-states.csv', (FIXTURE / 'pump-states.csv').read_text(encoding='utf-8'))]})[0], 200)
        self.assertEqual(ann.post('/api/workspace/types', {'english_name': 'term', 'name': 'Term', 'dataset': 'vocabulary', 'key': ['term'],
                                                           'properties': [{'column': c} for c in ('term', 'kind', 'values', 'unit', 'description')]})[0], 200)
        self.assertEqual(ann.post('/api/workspace/types', {'english_name': 'pump_state_map', 'name': 'Pump state', 'dataset': 'pump-states', 'key': ['state_id'],
                                                           'properties': [{'column': 'state_id'}, {'column': 'pump_state', 'enum': True}, {'column': 'description'}],
                                                           'enums': {'pump_state': STATE_MAP}})[0], 200)
        for name, column in (('term', None), ('pump_state_map', 'pump_state'), ('pump_state_map', None)):
            shown = bob.get(f'/api/workspace/types/{name}')[1]
            node = next(p for p in shown['properties'] if p['column'] == column)['meanings'] if column else shown
            self.assertEqual(bob.post('/api/workspace/types/confirm', {'id': name, 'version': node['version'], 'seen': node['seen'], **({'column': column} if column else {})})[0], 200)
        doc = ann.post('/api/workspace/documents/upload', part(SPEC_NAME, SPEC))[1]
        doc = bob.post('/api/workspace/documents/confirm', {'id': doc['id'], 'version': doc['version']})[1]
        ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        rules = [{'column': 'kind', 'value': 'input', 'user_ids': [ids['lim']]}, {'column': '', 'value': '', 'user_ids': [ids['ann']]}]   # Ann reads every term
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'term', 'rules': rules})[0], 200)
        return team, doc

    def test_a_term_only_hidden_rows_hold_is_refused_as_one_no_row_holds_and_never_named_as_a_near_match(self):
        quote_ = 'When start_cmd changes from 0 to 1 while the pump is in Standby, the controller shall enter Priming'

        def proposal(doc, team, term):
            return {'document': doc['id'], 'passage': passage_of(team['ann'], doc, quote_), 'quote': quote_, 'suffix': 'a', 'vocabulary': 'term',
                    'states': {'type': 'pump_state_map', 'column': 'pump_state'}, 'kind': 'event',
                    'when': {'all': [{'form': 'edge', 'term': 'start_cmd', 'from': '0', 'to': '1'}]}, 'then': [{'form': 'set', 'term': term, 'to': '0'}]}
        said = {}
        for world, rows in (('hidden', VOCABULARY), ('absent', [r for r in VOCABULARY if r['kind'] == 'input'])):   # the output terms are in hidden rows, or nowhere
            with self.service() as (base, out):
                team, doc = self.dosing(base, rows)
                for term in ('pump_run_cmd', 'pump_run_cmx', 'leak_alarmz'):   # a hidden term; one character from it; one character from two of them
                    said[world, term] = team['lim'].post('/api/workspace/rule-items', proposal(doc, team, term))
                if world == 'hidden':
                    truth = team['ann'].post('/api/workspace/rule-items', proposal(doc, team, 'pump_run_cmx'))
        for term in ('pump_run_cmd', 'pump_run_cmx', 'leak_alarmz'):
            self.assertEqual(said['hidden', term][0], 400, said['hidden', term])
            self.assertEqual(json.dumps(said['hidden', term], ensure_ascii=False), json.dumps(said['absent', term], ensure_ascii=False), term)
            self.assertNotIn('pump_run_cmd', said['hidden', term][1]['error'].replace('“pump_run_cmd”不在', '').replace('"pump_run_cmd" is not', ''))
        self.assertEqual(truth[0], 400)
        self.assertIn('pump_run_cmd', truth[1]['error'])   # Ann reads every term: the near match is named


NEW_ORDER = {'name': 'New order', 'type': 'order', 'kind': 'create', 'properties': ['customer_id', 'region', 'amount', 'status', 'placed'], 'description': 'An order taken by phone'}
CLOSE = {'name': 'Close customer', 'type': 'customer', 'kind': 'chain', 'description': 'Rename the customer and cancel its orders',
         'steps': [{'op': 'set', 'properties': ['name']}, {'op': 'edit', 'relation': 'order_customer', 'properties': ['status']}]}


class WriteTests(LeakCase):
    def action(self, team, action):
        status, body = team['ann'].post('/api/workspace/actions', action)
        self.assertEqual(status, 200, body)
        shown = team['bob'].get('/api/workspace/actions/' + quote(action['name']))[1]
        status, body = team['bob'].post('/api/workspace/actions/confirm', {'id': action['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)

    def test_a_create_on_a_key_only_hidden_rows_hold_goes_to_review_as_one_on_a_free_key(self):
        params = {'customer_id': 'C4', 'region': 'north', 'amount': '10', 'status': '0', 'placed': '2026-02-01'}
        with self.service() as (base, out):
            team = self.world(base)
            lim, admin = team['lim'], team['admin']
            self.action(team, NEW_ORDER)
            said = {k: lim.post('/api/workspace/actions/submit', {'action': NEW_ORDER['name'], 'key': {'order_id': k}, 'params': params}) for k in ('O3', 'O9')}
            self.assertEqual([said[k][0] for k in ('O3', 'O9')], [200, 200], said)
            self.assertEqual(without(said['O3'][1], 'record'), without(said['O9'][1], 'record'))
            # a key lim reads is taken, as before; one admin reads is taken for admin
            self.assertEqual(lim.post('/api/workspace/actions/submit', {'action': NEW_ORDER['name'], 'key': {'order_id': 'O1'}, 'params': params})[0], 409)
            self.assertEqual(admin.post('/api/workspace/actions/submit', {'action': NEW_ORDER['name'], 'key': {'order_id': 'O3'}, 'params': params})[0], 409)
            # the review: the free key is written; the taken one is not, and it waits, told to the reviewer only (O5)
            decided = {k: team['ann'].post('/api/workspace/actions/decide', {'id': said[k][1]['record'], 'decision': 'approve'}) for k in ('O3', 'O9')}
            self.assertEqual((decided['O3'][0], decided['O9'][1].get('state')), (409, 'approved'), decided)
            self.assertIn('提交人看不到', decided['O3'][1]['error'])

    def test_lims_own_requests_on_a_hidden_key_and_a_free_key_read_the_same_in_the_record_view_the_queue_and_withdraw(self):
        params = {'customer_id': 'C4', 'region': 'north', 'amount': '10', 'status': '0', 'placed': '2026-02-01'}
        as_o9 = lambda body, ids: json.dumps(body, ensure_ascii=False, sort_keys=True).replace('O3', 'O9').replace(f'#{ids[0]}', '#R').replace(f'#{ids[1]}', '#R')
        with self.service() as (base, out):
            team = self.world(base)
            lim = team['lim']
            self.action(team, NEW_ORDER)
            said = {k: lim.post('/api/workspace/actions/submit', {'action': NEW_ORDER['name'], 'key': {'order_id': k}, 'params': params}) for k in ('O3', 'O9')}
            self.assertEqual([said[k][0] for k in ('O3', 'O9')], [200, 200], said)
            ids = [said[k][1]['record'] for k in ('O3', 'O9')]
            records = {r['id']: r for r in lim.get('/api/workspace/actions/' + quote(NEW_ORDER['name']))[1]['records']}
            self.assertEqual(sorted(records), sorted(ids))
            self.assertEqual(as_o9(without(records[ids[0]], 'id', 'submitted_at'), ids), as_o9(without(records[ids[1]], 'id', 'submitted_at'), ids))
            queue = {i['record']: i for i in lim.get('/api/workspace/queue')[1]['items'] if i['kind'] == 'approval'}
            self.assertEqual(sorted(queue), sorted(ids))
            self.assertEqual(as_o9(without(queue[ids[0]], 'element', 'record', 'written_at'), ids), as_o9(without(queue[ids[1]], 'element', 'record', 'written_at'), ids))
            withdrawn = [lim.post('/api/workspace/actions/withdraw', {'id': i}) for i in ids]
            self.assertEqual(withdrawn[0], withdrawn[1])
            self.assertEqual(withdrawn[0][0], 200, withdrawn)
            # the reviewer who reads every order sees the collision: approving lim's O3 request tells them, and it waits for their rejection (O5)
            again = lim.post('/api/workspace/actions/submit', {'action': NEW_ORDER['name'], 'key': {'order_id': 'O3'}, 'params': params})[1]['record']
            seen = {r['id']: r for r in team['ann'].get('/api/workspace/actions/' + quote(NEW_ORDER['name']))[1]['records']}
            self.assertIn(again, seen)
            decided = team['ann'].post('/api/workspace/actions/decide', {'id': again, 'decision': 'approve'})
            self.assertEqual(decided[0], 409, decided)
            self.assertIn('O3', decided[1]['error'])

    def test_an_approval_that_finds_a_create_key_taken_keeps_its_words_unless_the_row_is_kept_from_the_submitter(self):
        params = {'customer_id': 'C4', 'region': 'north', 'amount': '10', 'status': '0', 'placed': '2026-02-01'}
        with self.service() as (base, out):
            team = self.world(base)
            lim, ann, admin = team['lim'], team['ann'], team['admin']   # Ann and admin read every order (Bob, whom the rule does not name, reads none)
            self.action(team, NEW_ORDER)
            submit = lambda who, key: who.post('/api/workspace/actions/submit', {'action': NEW_ORDER['name'], 'key': {'order_id': key}, 'params': params})[1]['record']
            # no rule keeps the row from admin: taken since the submission, in the words it always had
            first, second = submit(ann, 'X1'), submit(admin, 'X1')
            self.assertEqual(admin.post('/api/workspace/actions/decide', {'id': first, 'decision': 'approve'})[1].get('state'), 'approved')
            decided = ann.post('/api/workspace/actions/decide', {'id': second, 'decision': 'approve'})[1]
            self.assertEqual(decided, {'state': 'needs_look', 'why': '数据在提交后变了：Order X1 提交后已经有了：新建不会改写它'})
            # the row holding the key is kept from lim: the approver is told, and the request waits for their rejection (O5)
            decided = ann.post('/api/workspace/actions/decide', {'id': submit(lim, 'O3'), 'decision': 'approve'})
            self.assertEqual(decided, (409, {'error': 'Order O3 的主键被一行提交人看不到的数据占着：没有写入，这条提交仍在等待。请驳回它，提交人读到的只有你写的说明'}))

    def test_a_chain_from_an_owner_whose_related_rows_are_all_hidden_plans_as_one_with_none(self):
        params = {'1:name': 'Closed', '2:status': '2'}
        with self.service() as (base, out):
            team = self.world(base)
            lim, admin = team['lim'], team['admin']
            self.action(team, CLOSE)
            said = {c: lim.post('/api/workspace/actions/submit', {'action': CLOSE['name'], 'key': {'customer_id': c}, 'params': params, 'reason': 'closing'}) for c in ('C1', 'C2')}
            self.assertEqual([said[c][0] for c in ('C1', 'C2')], [200, 200], said)
            self.assertEqual(as_c1(without(said['C2'][1], 'record')), as_c1(without(said['C1'][1], 'record')))
            # admin reads every order: C2's chain reaches its two orders
            status, own = admin.post('/api/workspace/actions/submit', {'action': CLOSE['name'], 'key': {'customer_id': 'C2'}, 'params': params, 'reason': 'closing'})
            self.assertEqual(status, 200, own)
            # approving lim's request does not write orders lim's request never showed: the approver is told, and it waits for their rejection (O5)
            decided = team['ann'].post('/api/workspace/actions/decide', {'id': said['C2'][1]['record'], 'decision': 'approve'})
            self.assertEqual(decided[0], 409, decided)
            self.assertEqual(team['ann'].post('/api/workspace/actions/decide', {'id': said['C1'][1]['record'], 'decision': 'approve'})[1].get('state'), 'approved')

    def test_an_upload_preview_lists_for_lim_what_moves_only_from_rows_lim_reads(self):
        card = {'id': 'orders', 'title': 'Orders', 'query': {'type': 'customer'}, 'chart': {'kind': 'number', 'measure': 'derived:order_count', 'fn': 'sum'}}
        with self.service() as (base, out):
            team = self.world(base)
            self.assertEqual(team['admin'].post('/api/workspace/dashboards', {'name': 'Customers', 'spec': {'components': [card], 'filters': []}, 'scope': 'everyone'})[0], 200)
            said = {}
            for who in ('lim', 'admin'):
                for c in ('C1', 'C2'):
                    rows = [r for r in CUSTOMERS if r['customer_id'] != c]
                    status, body = team[who].post('/api/workspace/datasets/upload/preview', {'files': [table_csv('customers.csv', rows, target='customers', mode='overwrite')]})
                    self.assertEqual(status, 200, body)
                    said[who, c] = body
            self.assertEqual(as_c1(said["lim", "C2"]), as_c1(said["lim", "C1"]))
            self.assertEqual(said['admin', 'C1']['moved'], [])
            self.assertIn('relation:order_customer', [m['element'] for m in said['admin', 'C2']['moved']])   # admin reads every order: dropping C2 leaves two without a customer


class TallyTests(LeakCase):
    def test_the_question_tally_counts_checked_answers_lim_could_read_all_of(self):
        model = AskModel({})
        said = {}
        for world in ('moved', 'still'):
            with self.service(gateway=model) as (base, out):
                team = self.world(base, model)
                ann, admin = team['ann'], team['admin']
                model.item = {'reasoning': 'orders', 'query': {'start': 'order', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}, 'definitions_used': []}
                status, asked = ann.post('/api/workspace/ask', {'question': 'How many orders?'})
                self.assertEqual((status, asked.get('status')), (200, 'answered'), asked)
                status, made = ann.post('/api/workspace/checked', {'question': asked['id'], 'note': 'ops weekly'})
                self.assertEqual(status, 200, made)
                more = [*ORDERS, {'order_id': 'O7', 'customer_id': 'C2', 'region': 'south', 'amount': '50', 'status': '0', 'placed': '2026-01-07'}] if world == 'moved' else ORDERS
                self.assertEqual(admin.post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', more, target='orders', mode='overwrite')]})[0], 200)
                said[world] = {who: team[who].get('/api/workspace/ask/tally')[1]['checked'] for who in ('lim', 'admin')}
        self.assertEqual(said['moved']['lim'], said['still']['lim'])
        self.assertEqual((said['moved']['admin']['moved'], said['still']['admin']['same']), (1, 1))   # a hidden order more: Ann's count moved

    def test_whether_a_column_reads_as_a_code_column_is_worked_out_over_lims_rows(self):
        many = [*ORDERS, *({'order_id': f'S{i}', 'customer_id': 'C2', 'region': 'south', 'amount': str(1000 + i), 'status': '0', 'placed': '2026-02-01'} for i in range(30))]
        said = {}
        for world, rows in (('hidden', many), ('absent', ORDERS)):   # thirty more amounts in hidden rows, or none
            with self.service() as (base, out):
                team = self.world(base)
                self.assertEqual(team['admin'].post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', rows, target='orders', mode='overwrite')]})[0], 200)
                said[world] = {who: {c['name']: c for c in team[who].get('/api/workspace/types/order')[1]['columns']} for who in ('lim', 'admin')}
        self.assertEqual(said['hidden']['lim'], said['absent']['lim'])
        self.assertEqual((said['hidden']['admin']['amount']['enum_candidate'], said['absent']['admin']['amount']['enum_candidate']), (False, True))


if __name__ == '__main__':
    unittest.main()


class ColumnProfileTests(LeakCase):
    """The stored column profile ("column": distinct_count, missing_count, value_counts_json) is counted over every row (reader_probe.ALL_ROW_FACTS,
    object_types.dataset_columns). It may choose a path; no figure of it is shown to lim. Only hidden orders hold the region south, the amounts 900 and 300
    and the status 2; over every row the amounts have 5 values and the regions 2, over lim's rows 3 and 1."""
    READS = ('/api/workspace/types', '/api/workspace/types/order', '/api/workspace/types/order/objects', '/api/workspace/datasets', '/api/workspace/datasets/orders',
             '/api/workspace/explore/order', '/api/workspace/ask', '/api/workspace/shared', '/api/workspace/relations/order_customer', '/api/workspace/queue')

    def test_no_read_of_lims_carries_a_figure_or_a_value_of_the_whole_profile(self):
        def figures(node, out):
            if isinstance(node, dict):
                out += [(k, node[k], node.get('name') or node.get('column')) for k in ('distinct', 'missing', 'fill_rate', 'possible_key', 'counts') if k in node]
                for v in node.values():
                    figures(v, out)
            elif isinstance(node, list):
                for v in node:
                    figures(v, out)
            return out
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            for path in self.READS:
                status, body = team['lim'].get(path)
                self.assertIn(status, (200, 404), (path, body))
                text = json.dumps(body, ensure_ascii=False)
                for hidden in ('south', '900', '300'):
                    self.assertNotIn(hidden, text, (path, hidden))
                self.assertEqual(figures(body, []), [], path)
            self.assertEqual(team['lim'].get('/api/workspace/datasets/orders')[0], 404)   # the profile's own page: admins' only on a row-ruled dataset (dataset_hidden)
            status, body = team['ann'].get('/api/workspace/datasets/orders')   # ann reads every order: the whole profile is hers (the test reads it)
            self.assertEqual(status, 200, body)
            self.assertEqual({c['name']: c['distinct'] for c in body['columns'] if c['name'] in ('amount', 'region')}, {'amount': 5, 'region': 2})
            # the code column's values on the type page: ann reads their rows over every order, lim the meanings on file and no count
            meanings = lambda who: next(p['meanings'] for p in team[who].get('/api/workspace/types/order')[1]['properties'] if p['column'] == 'status')['values']
            self.assertEqual({v['value']: v['rows'] for v in meanings('ann')}, {'0': 4, '2': 2})
            self.assertEqual({v['value']: v['rows'] for v in meanings('lim')}, {'0': None, '2': None})
