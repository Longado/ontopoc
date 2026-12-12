"""One edit or delete action over an object set (card actions-on-sets 2.3 to 2.5, gap P8): a batch.

A builder picks objects in the explorer (an explorer query), presses an action and submits a batch: the set is read at the submit as the submitter's rows
(reader_rows), frozen into one ordinary child record per object, every object checked as a single submit checks it. Mode 'all' refuses the submit when any
object fails a check (listing up to 20 objects with their codes); mode 'each' puts in the ones that pass and lists the rest. Another builder approves it once:
one new dataset version in one write, all or nothing, a state, a log line and a notice per child (as its own approval would tell it). A moved version (or definition, or order) sends the whole
batch and every child to needs another look, and nothing is written. Withdraw and expiry act on the whole batch; a child is decided only through its batch.
An undo batch reverses every child. A batch of one gives the single submit's record, lines and version.

Row rules (C1/C2 style): what a row-limited submitter reads of their own batch is byte for byte the same in a world without the rows kept from them; an
approver who cannot read every object is refused in words that name no row and no count; batch-level facts (the batch line, its queue item) are for
those who read every object. Invented data of test_row_rule_leaks: orders O1..O6, lim reads the north ones (O1, O2, O4)."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock
from urllib.parse import quote

from ontology_poc_generator import action_batches, explorer
from ontology_poc_generator.workspace_store import current_dataset, dataset_records, open_workspace
from tests.test_agent_action_requests import bearer
from tests.test_object_relations import table_csv
from tests.test_row_rule_leaks import ORDERS, LeakCase
from tests.test_row_rule_leaks_undo import DROP, EN, SET_AMOUNT, text, timeless


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(cls(name) for cls in (BatchTests, BatchNoticeTests, BatchRowRuleTests) for name in vars(cls) if name.startswith('test_'))


BATCH = '/api/workspace/actions/batch'
NORTH = {'type': 'order', 'filters': [{'field': 'region', 'op': 'eq', 'value': 'north'}]}
EVERY = {'type': 'order', 'filters': []}


def one(order_id):
    return {'type': 'order', 'filters': [{'field': 'order_id', 'op': 'eq', 'value': order_id}]}


class BatchCase(LeakCase):
    def action(self, team, action):
        status, body = team['ann'].post('/api/workspace/actions', action)
        self.assertEqual(status, 200, body)
        shown = team['bob'].get('/api/workspace/actions/' + quote(action['name']))[1]
        status, body = team['bob'].post('/api/workspace/actions/confirm', {'id': action['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)

    def ready(self, base, rows=None):
        team = self.world(base)
        for action in (SET_AMOUNT, DROP):
            self.action(team, action)
        if rows is not None:
            status, body = team['admin'].post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', rows, target='orders', mode='overwrite')]})
            self.assertEqual(status, 200, body)
        return team

    def batch(self, client, object_set, action=SET_AMOUNT, mode='all', **more):
        payload = {'action': action['name'], 'object_set': object_set, 'params': {'amount': '500'} if action is SET_AMOUNT else {}, 'reason': 'repriced', 'mode': mode, **more}
        return client.post(BATCH, payload, **EN)

    def decide(self, client, batch, decision='approve', **more):
        return client.post(BATCH + '/decide', {'id': batch, 'decision': decision, **more}, **EN)

    def orders(self, out):
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            dataset = current_dataset(conn, 'orders')
            return dataset['version'], {r['order_id']: r for r in dataset_records(conn, dataset)}
        finally:
            conn.close()

    def rows(self, out, sql, *args):
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    def lines(self, out, *changes):
        return [(c, json.loads(a)) for c, a in self.rows(out, f"SELECT change, after_json FROM log WHERE element_id LIKE 'objaction:%' AND change IN ({','.join('?' * len(changes))}) ORDER BY rowid", *changes)]


class BatchTests(BatchCase):
    # --- a batch of one is a single submit ------------------------------------------------------------------------------------------------------------------

    def single_or_batch(self, batch: bool):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            if batch:
                status, made = self.batch(ann, one('O1'))
                self.assertEqual((status, made.get('count')), (200, 1), made)
                record = made['objects'][0]['record']
                status, decided = self.decide(admin, made['id'])
                self.assertEqual((status, decided['state']), (200, 'approved'), decided)
            else:
                status, made = ann.post('/api/workspace/actions/submit', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O1'}, 'params': {'amount': '500'}, 'reason': 'repriced'}, **EN)
                self.assertEqual(status, 200, made)
                record = made['record']
                status, decided = admin.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}, **EN)
                self.assertEqual((status, decided['state']), (200, 'approved'), decided)
            view = next(r for r in ann.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']), **EN)[1]['records'] if r['id'] == record)
            view.pop('batch', None)
            lines = [(c, {k: v for k, v in a.items() if k != 'batch'}) for c, a in self.lines(out, 'action_submitted', 'action_approved')]
            version, rows = self.orders(out)
            changes = json.loads(self.rows(out, "SELECT changes_json FROM dataset WHERE name = 'orders' ORDER BY version DESC LIMIT 1")[0][0])
            return timeless(view), lines, version, rows, changes['action']

    def test_a_batch_of_one_gives_the_record_the_lines_and_the_version_of_a_single_submit(self):
        single, batch = self.single_or_batch(False), self.single_or_batch(True)
        for i, what in enumerate(('record', 'lines', 'version', 'rows')):
            self.assertEqual(batch[i], single[i], what)
        self.assertEqual({k: v for k, v in batch[4].items() if k not in ('batch', 'records')}, single[4])
        self.assertEqual(batch[4]['records'], 1)

    def test_one_object_is_said_in_the_singular(self):
        rows = [{**r, 'amount': '500'} if r['order_id'] == 'O1' else r for r in ORDERS]
        with self.service() as (base, out):
            team = self.ready(base, rows)
            ann, admin = team['ann'], team['admin']
            status, body = self.batch(ann, one('O1'))   # O1 already holds the amount
            self.assertEqual((status, body['error']), (409, '1 of 1 object did not pass the checks, so nothing was submitted'))
            status, made = self.batch(ann, one('O2'))
            self.assertEqual(status, 200, made)
            item = next(i for i in ann.get('/api/workspace/queue', **EN)[1]['items'] if i.get('batch') == made['id'])
            self.assertEqual(item['title'], f'{SET_AMOUNT["name"]}: 1 object')
            self.assertIn('on 1 object (', item['lines'][0]['text'])
            self.assertEqual(self.decide(admin, made['id'])[1]['state'], 'approved')
            said = [a['text'] for _, a in self.lines(out, 'action_refused', 'action_batch_submitted', 'action_batch_approved')]
            self.assertIn('1 object did not pass the checks', said[0])
            self.assertTrue(said[1].endswith(': 1 object (repriced)'), said[1])
            self.assertIn(': 1 object; ', said[2])
            self.assertFalse([t for t in said if '1 objects' in t], said)

    # --- the two modes, the caps -----------------------------------------------------------------------------------------------------------------------

    def test_all_refuses_listing_the_objects_and_their_codes_and_each_skips_them(self):
        rows = [{**r, 'amount': '500'} if r['order_id'] == 'O2' else r for r in ORDERS]   # O2 has the value already: nothing to change
        with self.service() as (base, out):
            team = self.ready(base, rows)
            ann = team['ann']
            status, refused = self.batch(ann, NORTH)
            self.assertEqual(status, 409, refused)
            self.assertEqual(refused['code'], 'checks')
            self.assertEqual(refused['failed'], [{'key': {'order_id': 'O2'}, 'code': 'nothing_to_change'}])
            self.assertEqual(self.rows(out, 'SELECT COUNT(*) FROM action_record')[0][0], 0)
            self.assertEqual(len(self.lines(out, 'action_refused')), 1)
            status, made = self.batch(ann, NORTH, mode='each')
            self.assertEqual(status, 200, made)
            self.assertEqual((made['state'], made['count'], made['mode']), ('pending', 2, 'each'))
            self.assertEqual(sorted(o['key']['order_id'] for o in made['objects']), ['O1', 'O4'])
            self.assertEqual(made['skipped'], [{'key': {'order_id': 'O2'}, 'code': 'nothing_to_change'}])
            batch_lines = self.lines(out, 'action_batch_submitted')
            self.assertEqual(len(batch_lines), 1)
            self.assertEqual((batch_lines[0][1]['batch'], batch_lines[0][1]['count'], batch_lines[0][1]['skipped']), (made['id'], 2, {'nothing_to_change': 1}))
            children = self.lines(out, 'action_submitted')
            self.assertEqual([a['batch'] for _, a in children], [made['id'], made['id']])

    def test_past_the_cap_is_413_naming_the_cap_and_the_sixth_pending_batch_is_refused(self):
        self.assertEqual((action_batches.MAX_BATCH, action_batches.MAX_TOKEN_BATCH, action_batches.MAX_PENDING), (1000, 100, 5))
        with self.service() as (base, out), mock.patch.object(action_batches, 'MAX_BATCH', 2):
            team = self.ready(base)
            ann = team['ann']
            status, body = self.batch(ann, NORTH)
            self.assertEqual((status, body.get('code')), (413, 'too_many'), body)
            self.assertIn('more than 2', body['error'])   # the set is read up to one object past the cap: its full count is not known
            for order_id in ('O1', 'O2', 'O3', 'O4', 'O5'):
                self.assertEqual(self.batch(ann, one(order_id))[0], 200, order_id)
            status, body = self.batch(ann, one('O6'))
            self.assertEqual((status, body.get('code')), (409, 'pending_batches'), body)

    def test_a_create_or_a_chain_is_not_run_over_a_set_and_the_set_must_be_of_the_actions_type(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann = team['ann']
            self.action(team, {'name': 'New order', 'type': 'order', 'kind': 'create', 'properties': ['amount'], 'description': 'x'})
            status, body = ann.post(BATCH, {'action': 'New order', 'object_set': NORTH, 'params': {'amount': '1'}, 'mode': 'all'}, **EN)
            self.assertEqual((status, body.get('code')), (400, 'batch_kind'), body)
            status, body = self.batch(ann, {'type': 'customer', 'filters': []})
            self.assertEqual(status, 400, body)
            status, body = self.batch(ann, NORTH, mode='some')
            self.assertEqual(status, 400, body)

    # --- one approval, one version -------------------------------------------------------------------------------------------------------------------

    def test_one_approval_writes_one_version_and_a_state_and_a_line_per_child(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            status, made = self.batch(ann, NORTH)
            self.assertEqual(status, 200, made)
            version, _ = self.orders(out)
            status, decided = self.decide(admin, made['id'])
            self.assertEqual((status, decided['state'], decided['new_version']), (200, 'approved', version + 1), decided)
            after, rows = self.orders(out)
            self.assertEqual(after, version + 1)
            self.assertEqual({k: r['amount'] for k, r in rows.items()}, {'O1': '500', 'O2': '500', 'O3': '900', 'O4': '500', 'O5': '300', 'O6': '200'})
            self.assertEqual(sorted(s for (s,) in self.rows(out, 'SELECT state FROM action_record WHERE batch_id = ?', made['id'])), ['approved'] * 3)
            self.assertEqual([v for (v,) in self.rows(out, 'SELECT new_version FROM action_record WHERE batch_id = ?', made['id'])], [version + 1] * 3)
            self.assertEqual(len(self.lines(out, 'action_approved')), 3)
            self.assertEqual(len(self.lines(out, 'action_batch_approved')), 1)
            changes = json.loads(self.rows(out, "SELECT changes_json FROM dataset WHERE name = 'orders' AND version = ?", after)[0][0])['action']
            self.assertEqual((changes['batch'], changes['records']), (made['id'], 3))
            status, again = self.decide(admin, made['id'])
            self.assertEqual(status, 409, again)

    def test_a_moved_version_sends_the_whole_batch_to_needs_look_and_writes_nothing(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            status, made = self.batch(ann, NORTH)
            self.assertEqual(status, 200, made)
            status, single = ann.post('/api/workspace/actions/submit', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O3'}, 'params': {'amount': '1'}})
            self.assertEqual(admin.post('/api/workspace/actions/decide', {'id': single['record'], 'decision': 'approve'})[1]['state'], 'approved')
            version, rows = self.orders(out)
            status, decided = self.decide(admin, made['id'])
            self.assertEqual((status, decided['state']), (200, 'needs_look'), decided)
            self.assertIn(str(version), decided['why'])
            self.assertEqual(self.orders(out), (version, rows))
            self.assertEqual(sorted(s for (s,) in self.rows(out, 'SELECT state FROM action_record WHERE batch_id = ?', made['id'])), ['needs_look'] * 3)
            self.assertEqual(len(self.lines(out, 'action_batch_needs_look')), 1)
            # submitted again in each mode: the objects already changed are skipped (none here), the rest get records
            status, again = self.batch(ann, NORTH, mode='each')
            self.assertEqual((status, again['count']), (200, 3), again)

    def test_a_set_past_the_cap_is_refused_after_reading_at_most_one_object_past_it(self):
        with self.service() as (base, out), mock.patch.object(action_batches, 'MAX_BATCH', 2), mock.patch.object(explorer, '_row', wraps=explorer._row) as made:
            team = self.ready(base)
            made.reset_mock()
            status, body = self.batch(team['ann'], EVERY)   # six orders
            self.assertEqual((status, body.get('code')), (413, 'too_many'), body)
            self.assertLessEqual(made.call_count, 3)

    def test_a_child_is_decided_and_withdrawn_only_through_its_batch_and_withdraw_and_expiry_act_on_the_whole_batch(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            status, made = self.batch(ann, NORTH)
            child = made['objects'][0]['record']
            status, body = admin.post('/api/workspace/actions/decide', {'id': child, 'decision': 'approve'}, **EN)
            self.assertEqual(status, 409, body)
            self.assertIn('batch', body['error'])
            self.assertEqual(ann.post('/api/workspace/actions/withdraw', {'id': child}, **EN)[0], 409)
            self.assertEqual(admin.post(BATCH + '/withdraw', {'id': made['id']}, **EN)[0], 403)   # only the submitter
            status, withdrawn = ann.post(BATCH + '/withdraw', {'id': made['id']}, **EN)
            self.assertEqual((status, withdrawn['state']), (200, 'withdrawn'), withdrawn)
            self.assertEqual(sorted(s for (s,) in self.rows(out, 'SELECT state FROM action_record WHERE batch_id = ?', made['id'])), ['withdrawn'] * 3)
            # expiry: a batch nobody decided in 14 days expires as a unit, its children with it, and no child expires on its own
            status, late = self.batch(ann, NORTH)
            old = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat(timespec='seconds')
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                conn.execute('UPDATE action_batch SET submitted_at = ? WHERE id = ?', (old, late['id']))
                conn.execute('UPDATE action_record SET submitted_at = ? WHERE batch_id = ?', (old, late['id']))
            finally:
                conn.close()
            shown = ann.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']), **EN)[1]
            self.assertEqual(next(b for b in shown['batches'] if b['id'] == late['id'])['state'], 'expired')
            self.assertEqual(sorted(s for (s,) in self.rows(out, 'SELECT state FROM action_record WHERE batch_id = ?', late['id'])), ['expired'] * 3)
            self.assertEqual(len(self.lines(out, 'action_batch_expired')), 1)
            self.assertEqual(len(self.lines(out, 'action_expired')), 3)

    def test_a_rejection_rejects_every_child_and_the_queue_shows_the_batch_with_its_children(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            status, made = self.batch(ann, NORTH)
            items = [i for i in admin.get('/api/workspace/queue', **EN)[1]['items'] if i['kind'] in ('approval', 'batch_approval')]
            self.assertEqual([(i['kind'], i['batch']) for i in items], [('batch_approval', made['id'])])
            self.assertEqual(sorted(c['key']['order_id'] for c in items[0]['objects']), ['O1', 'O2', 'O4'])
            status, rejected = self.decide(admin, made['id'], 'reject', note='not now')
            self.assertEqual((status, rejected['state']), (200, 'rejected'), rejected)
            self.assertEqual(sorted(s for (s,) in self.rows(out, 'SELECT state FROM action_record WHERE batch_id = ?', made['id'])), ['rejected'] * 3)

    def test_an_undo_batch_reverses_every_child_under_one_approval_and_a_delete_batch_comes_back(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            version, before = self.orders(out)
            status, made = self.batch(ann, NORTH)
            self.assertEqual(self.decide(admin, made['id'])[1]['state'], 'approved')
            status, undo = ann.post(BATCH + '/undo', {'id': made['id'], 'reason': 'wrong price'}, **EN)
            self.assertEqual((status, undo['state'], undo['undo_of'], undo['count']), (200, 'pending', made['id'], 3), undo)
            self.assertEqual(self.decide(admin, undo['id'])[1]['state'], 'approved')
            self.assertEqual(self.orders(out), (version + 2, before))
            # two orders whose status others hold too (dropping every order of one status sends its meanings back, as one delete at a time would)
            status, dropped = self.batch(ann, {'type': 'order', 'filters': [{'field': 'amount', 'op': 'le', 'value': '150'}]}, action=DROP)
            self.assertEqual((status, dropped['count']), (200, 2), dropped)
            self.assertEqual(self.decide(admin, dropped['id'])[1]['state'], 'approved')
            self.assertEqual(sorted(self.orders(out)[1]), ['O3', 'O4', 'O5', 'O6'])
            status, back = ann.post(BATCH + '/undo', {'id': dropped['id'], 'reason': 'not twice after all'}, **EN)
            self.assertEqual(status, 200, back)
            self.assertEqual(self.decide(admin, back['id'])[1]['state'], 'approved')
            self.assertEqual(self.orders(out)[1], before)


class BatchNoticeTests(BatchCase):
    def told(self, batch: bool, condition: dict) -> list:
        """Ann, lim and bob are told of an approved Set amount when `condition` holds; ann submits it over every order (one batch, or one record per order) and
        admin approves. What each of them is told, as (person, action, text)."""
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            status, body = ann.post('/api/workspace/actions/notify', {'action': SET_AMOUNT['name'], 'recipients': [{'kind': 'people', 'user_ids': [ids[n] for n in ('ann', 'lim', 'bob')]}],
                                                                       'channel': 'in_app', 'conditions': [condition]}, **EN)
            self.assertEqual(status, 200, body)
            if batch:
                status, made = self.batch(ann, EVERY)
                self.assertEqual(self.decide(admin, made['id'])[1]['state'], 'approved')
            else:
                for o in ORDERS:
                    status, made = ann.post('/api/workspace/actions/submit', {'action': SET_AMOUNT['name'], 'key': {'order_id': o['order_id']}, 'params': {'amount': '500'}, 'reason': 'repriced'}, **EN)
                    self.assertEqual(status, 200, made)
                    self.assertEqual(admin.post('/api/workspace/actions/decide', {'id': made['record'], 'decision': 'approve'}, **EN)[1]['state'], 'approved')
            return sorted((name, n['action'], n['text']) for name in ('ann', 'lim', 'bob') for n in team[name].get('/api/workspace/notices', **EN)[1]['notices'])

    def test_each_object_of_a_batch_is_told_as_its_own_approval_would_tell_it_its_condition_read_on_its_own_row(self):
        for condition, expected in (({'column': 'region', 'op': 'eq', 'value': 'south'}, {'ann': 3}),   # the first object (O1) is north: the others still count
                                    ({'column': 'region', 'op': 'eq', 'value': 'north'}, {'ann': 3, 'lim': 3})):   # lim is told of the north ones she reads
            with self.subTest(condition=condition['value']):
                told = self.told(True, condition)
                self.assertEqual(told, self.told(False, condition))
                self.assertEqual({n: sum(1 for who, _, _ in told if who == n) for n in expected}, expected)
                self.assertNotIn('bob', {who for who, _, _ in told})   # he reads no order


class BatchRowRuleTests(BatchCase):
    def lims_batch(self, hidden: bool):
        """lim submits a batch over every order she reads (all: three north orders), admin approves it; what lim reads, in a world with the south orders and in
        one without them."""
        # a second version in both, O2 cancelled in both (so every status keeps an order without the south ones, and its meanings stand)
        rows = [{**r, 'status': '2'} if r['order_id'] == 'O2' else {**r, 'amount': '901'} if r['order_id'] == 'O3' else r for r in ORDERS]
        rows = rows if hidden else [r for r in rows if r['region'] == 'north']
        with self.service() as (base, out):
            team = self.ready(base, rows)
            lim, admin = team['lim'], team['admin']
            said = {}
            said['submit'] = self.batch(lim, EVERY)
            said['submit again'] = self.batch(lim, {'type': 'order', 'filters': [{'field': 'amount', 'op': 'ge', 'value': '100'}]}, idempotency_key='k1')
            said['page'] = lim.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']), **EN)
            said['decide'] = self.decide(admin, said['submit'][1]['id'])
            said['after'] = [lim.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']), **EN), lim.get('/api/workspace/notices', **EN),
                             [i for i in lim.get('/api/workspace/queue', **EN)[1]['items'] if 'batch' in i]]
            return text(said)

    def test_a_limited_submitter_reads_of_her_batch_byte_for_byte_what_she_reads_without_the_rows_kept_from_her(self):
        self.assertEqual(self.lims_batch(True), self.lims_batch(False))

    def test_an_approver_who_cannot_read_every_object_is_refused_without_rows_or_counts_and_reads_no_batch_level_fact(self):
        said = {}
        for south in ('O3', 'O5'):   # one hidden object, or another: the same words
            with self.service() as (base, out):
                team = self.ready(base)
                ann, lim, admin = team['ann'], team['lim'], team['admin']
                self.assertEqual(admin.post('/api/settings', {'two_person': False})[0], 200)
                status, made = self.batch(ann, {'type': 'order', 'filters': [], 'rows': [1, 2, 4, int(south[1:])]})   # Ann reads every order: row n is On
                self.assertEqual(status, 200, made)
                status, body = self.decide(lim, made['id'])
                self.assertEqual(status, 403, body)
                said[south] = body
                self.assertNotIn(south, body['error'])
                self.assertEqual(self.rows(out, 'SELECT state FROM action_batch WHERE id = ?', made['id'])[0][0], 'pending')
                shown = lim.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']), **EN)[1]
                self.assertEqual(shown['batches'], [])
                self.assertNotIn('action_batch_submitted', [e['change'] for e in shown['log']])
                self.assertEqual([i for i in lim.get('/api/workspace/queue', **EN)[1]['items'] if i['kind'] == 'batch_approval'], [])
                self.assertEqual([i['kind'] for i in admin.get('/api/workspace/queue', **EN)[1]['items'] if i['kind'] == 'batch_approval'], ['batch_approval'])
        self.assertEqual(said['O3'], said['O5'])

    def set_seen(self, filters: list) -> str:
        """Admin keeps `placed` from lim, and lim is told of each approved Set amount. Ann, in person and through her token, submits a batch over the orders
        `filters` picks (a filter on `placed`: O2, a north order lim reads, in both worlds); lim rejects the token's and admin approves Ann's. What lim reads."""
        with self.service() as (base, out):
            team = self.ready(base)
            ann, lim, admin = team['ann'], team['lim'], team['admin']
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': 'placed', 'visible_to': [self.ids['ann'], self.ids['bob']]})[0], 200)
            status, body = ann.post('/api/workspace/actions/notify', {'action': SET_AMOUNT['name'], 'recipients': [{'kind': 'people', 'user_ids': [self.ids['lim']]}], 'channel': 'in_app'}, **EN)
            self.assertEqual(status, 200, body)
            token = ann.post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]['token']
            object_set = {'type': 'order', 'filters': filters}
            status, mine = self.batch(ann, object_set)
            self.assertEqual((status, [o['key'] for o in mine['objects']]), (200, [{'order_id': 'O2'}]), mine)
            self.assertEqual(mine['set']['filters'], filters)   # the submitter reads her own set
            status, agents = ann.__class__(base).post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': object_set, 'params': {'amount': '700'}, 'reason': 'agent'}, **bearer(token))
            self.assertEqual(status, 200, agents)
            said = {'page before': lim.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']), **EN), 'queue': lim.get('/api/workspace/queue', **EN),
                    'reject': self.decide(lim, agents['id'], 'reject')}
            self.assertEqual(self.decide(admin, mine['id'])[1]['state'], 'approved')
            said.update({'page after': lim.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']), **EN), 'notices': lim.get('/api/workspace/notices', **EN),
                         'audit': lim.get('/api/workspace/audit', **EN), 'agent requests': lim.get('/api/workspace/agent-requests', **EN)})
            self.assertEqual(said['reject'][1]['state'], 'rejected')
            return text(said)

    def test_a_set_that_names_a_column_kept_from_a_reader_is_shown_to_them_nowhere(self):
        self.assertEqual(self.set_seen([{'field': 'placed', 'op': 'eq', 'value': '2026-01-02'}]),
                         self.set_seen([{'field': 'placed', 'op': 'ge', 'value': '2026-01-02'}, {'field': 'placed', 'op': 'le', 'value': '2026-01-02'}]))

    def test_a_replay_and_a_withdraw_after_a_narrowed_row_rule_show_nothing_of_the_objects_now_kept_from_the_submitter(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            status, made = self.batch(ann, EVERY, idempotency_key='k')
            self.assertEqual(status, 200, made)
            rules = [{'column': 'region', 'value': 'north', 'user_ids': [self.ids['lim'], self.ids['ann']]}]   # Ann now reads the north orders only
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)
            status, again = self.batch(ann, EVERY, idempotency_key='k')
            self.assertEqual((status, again), (200, {'id': made['id'], 'state': 'pending', 'replayed': True}))
            status, gone = ann.post(BATCH + '/withdraw', {'id': made['id']}, **EN)
            self.assertEqual((status, gone), (200, {'id': made['id'], 'state': 'withdrawn'}))

    def refused_seen(self, hidden: bool) -> str:
        """Ann's 'all' batch over every order, refused because one north order (O1) already holds the amount; what lim reads of it, in a world with the south
        orders and in one without them."""
        rows = [{**r, 'status': '2'} if r['order_id'] == 'O2' else {**r, 'amount': '500'} if r['order_id'] == 'O1' else r for r in ORDERS]
        rows = rows if hidden else [r for r in rows if r['region'] == 'north']
        with self.service() as (base, out):
            team = self.ready(base, rows)
            status, body = self.batch(team['ann'], EVERY)
            self.assertEqual((status, body.get('code'), [f['key'] for f in body['failed']]), (409, 'checks', [{'order_id': 'O1'}]), body)
            lim = team['lim']
            return text({'page': lim.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']), **EN), 'audit': lim.get('/api/workspace/audit', **EN)})

    def test_a_refused_batch_line_tells_a_limited_reader_no_count_of_the_rows_kept_from_her(self):
        self.assertEqual(self.refused_seen(True), self.refused_seen(False))

    def test_a_set_never_holds_a_row_kept_from_the_submitter(self):
        with self.service() as (base, out):
            team = self.ready(base)
            status, made = self.batch(team['lim'], EVERY)
            self.assertEqual(status, 200, made)
            self.assertEqual(sorted(o['key']['order_id'] for o in made['objects']), ['O1', 'O2', 'O4'])
            self.assertEqual(sorted(json.loads(k)['order_id'] for (k,) in self.rows(out, 'SELECT key_json FROM action_record WHERE batch_id = ?', made['id'])), ['O1', 'O2', 'O4'])


if __name__ == '__main__':
    unittest.main()
