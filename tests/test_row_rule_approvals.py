"""Approvals and writes on a row-limited type, on the invented data of test_row_rule_leaks: lim reads only the north-region orders, Ann (an all-rows rule) and
admin read every order, and Bob, whom the rule does not name, reads none.

O6. An approval reads every row (is the key free, which objects does the chain reach): a builder a rule limits on a type who approves a create, a chain or an
    undo that creates on it would learn, at once and with no second person, whether a hidden row holds a key. So approving one of those on a type limited for
    the approver (for a chain: any type it reaches) is refused with 403 before anything is read, with two-person confirmation on or off, their own request
    included, and alike whether the key is held or free. Approving an edit or a delete, which stands on a row the approver reads, is unchanged.
O5. An approval that finds the key of a create held by a row the submitter cannot read (or a chain reaching rows the submitter's request did not show) used to
    move the request to needs another look, with "exists now", which the submitter reads. Now the request does not move: the approver gets a 409 with the truth,
    an admin-only log line is written, and the request waits until the approver rejects it. The submitter then reads a plain rejection with the note, byte for
    byte like any other.
O1. The passivity invariant: no route lets a row-limited person write a row they cannot read.
Each "alike" is compared, byte for byte, between two worlds that differ only in a row kept from lim."""
import json
import re
import unittest
from urllib.parse import quote

from tests.test_object_relations import table_csv
from tests.test_row_rule_leaks import ORDERS, LeakCase
from tests.test_row_rule_leaks_2 import CLOSE
from tests.test_row_rule_leaks_undo import DROP, EN, NEW_ORDER, REQUESTS, SET_AMOUNT, text, timeless


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(cls(name) for cls in (ApprovalTests,) for name in vars(cls) if name.startswith('test_'))


TAKE = {'name': 'Take order', 'type': 'customer', 'kind': 'chain', 'description': 'An order taken for the customer',
        'steps': [{'op': 'create', 'relation': 'order_customer', 'properties': ['order_id', 'region', 'amount', 'status', 'placed']}]}
NORTH = {'customer_id': 'C4', 'region': 'north', 'amount': '10', 'status': '0', 'placed': '2026-02-01'}
NOTE = 'Not this one'
HELD = 'action_held'   # the admin-only line an approval held for the submitter writes


def south(order_id, customer):
    return {'order_id': order_id, 'customer_id': customer, 'region': 'south', 'amount': '70', 'status': '0', 'placed': '2026-02-02'}


class ApprovalTests(LeakCase):
    def action(self, team, action):
        status, body = team['ann'].post('/api/workspace/actions', action)
        self.assertEqual(status, 200, body)
        shown = team['bob'].get('/api/workspace/actions/' + quote(action['name']))[1]
        status, body = team['bob'].post('/api/workspace/actions/confirm', {'id': action['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)

    def orders(self, team, rows):
        status, body = team['admin'].post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', rows, target='orders', mode='overwrite')]})
        self.assertEqual(status, 200, body)

    def submit(self, client, action, key, **payload):
        status, body = client.post('/api/workspace/actions/submit', {'action': action['name'], 'key': key, **payload})
        self.assertEqual(status, 200, body)
        return body['record']

    def decide(self, client, record, decision='approve', **more):
        return client.post('/api/workspace/actions/decide', {'id': record, 'decision': decision, **({'note': more.pop('note')} if 'note' in more else {})}, **more)

    def lims_view(self, team, *actions):
        """Everything lim reads of these actions' requests: each action's page (its requests and log), the queue, the agent requests' log at the page, the order
        and customer types' logs, and lim's notices."""
        lim = team['lim']
        return {'actions': [timeless(lim.get('/api/workspace/actions/' + quote(a['name']))) for a in actions],
                'queue': timeless([i for i in lim.get('/api/workspace/queue')[1]['items'] if i['kind'] == 'approval']),
                'requests': timeless(lim.get(REQUESTS)), 'types': [timeless(lim.get(f'/api/workspace/types/{t}/log')) for t in ('order', 'customer')],
                'notices': timeless(lim.get('/api/workspace/notices'))}

    def held_lines(self, client):
        """The held lines this person reads on the logs of the orders and the customers (a chain's lines are on the type it starts from)."""
        lines = []
        for t in ('order', 'customer'):
            status, body = client.get(f'/api/workspace/types/{t}/log')
            self.assertEqual(status, 200, body)
            lines += [e for e in body['log'] if e['change'] == HELD]
        return lines

    def state(self, team, action, record):
        return next(r['state'] for r in team['admin'].get('/api/workspace/actions/' + quote(action['name']))[1]['records'] if r['id'] == record)

    # --- O6 -------------------------------------------------------------------------------------------------------------------------------------------

    def limited_approvals(self, held: bool):
        """With two-person confirmation off, lim submits a create on O7 (held by a hidden row, or free) and a chain from C4 (reaching a hidden order of C4's, or
        not), and lim tries to approve each, then Ann's create; with it on, lim tries Ann's create again. What lim is told, and the states after."""
        said = {}
        with self.service() as (base, out):
            team = self.world(base)
            lim, ann, admin = team['lim'], team['ann'], team['admin']
            for action in (NEW_ORDER, CLOSE, SET_AMOUNT, DROP):
                self.action(team, action)
            self.orders(team, ORDERS + ([south('O7', 'C2'), south('O8', 'C4')] if held else [south('O10', 'C2'), south('O11', 'C2')]))
            self.assertEqual(admin.post('/api/settings', {'two_person': False})[0], 200)
            create = self.submit(lim, NEW_ORDER, {'order_id': 'O7'}, params={c: NORTH[c] for c in NEW_ORDER['properties']})
            chain = self.submit(lim, CLOSE, {'customer_id': 'C4'}, params={'1:name': 'Closed', '2:status': '2'}, reason='closing')
            anns = self.submit(ann, NEW_ORDER, {'order_id': 'O12'}, params={c: NORTH[c] for c in NEW_ORDER['properties']})
            said['own create'] = self.decide(lim, create, **EN)
            said['own create zh'] = self.decide(lim, create)
            said['own chain'] = self.decide(lim, chain, **EN)
            said['anns create'] = self.decide(lim, anns, **EN)
            self.assertEqual(admin.post('/api/settings', {'two_person': True})[0], 200)
            said['anns create, two-person on'] = self.decide(lim, anns, **EN)
            said['states'] = [self.state(team, a, r) for a, r in ((NEW_ORDER, create), (CLOSE, chain), (NEW_ORDER, anns))]
            said['view'] = self.lims_view(team, NEW_ORDER, CLOSE)
            # an edit and a delete stand on a row lim reads: lim approves them as before
            self.assertEqual(admin.post('/api/settings', {'two_person': False})[0], 200)
            edit = self.submit(lim, SET_AMOUNT, {'order_id': 'O4'}, params={'amount': '222'})
            drop = self.submit(ann, DROP, {'order_id': 'O2'}, reason='entered twice')
            said['edit'] = self.decide(lim, edit, **EN)
            said['delete'] = self.decide(lim, drop, **EN)
            # Ann reads every order: she approves the create and the chain as before (the held ones are held: O5)
            said['ann'] = self.decide(ann, anns, **EN)
        return said

    def test_a_limited_builder_may_not_approve_a_create_or_chain_on_a_type_limited_for_them_even_their_own_with_two_person_off_and_is_refused_alike_for_a_held_and_a_free_key(self):
        held, free = self.limited_approvals(True), self.limited_approvals(False)
        for step in ('own create', 'own create zh', 'own chain', 'anns create', 'anns create, two-person on', 'states', 'view'):
            self.assertEqual(text(held[step]), text(free[step]), step)
        for step in ('own create', 'own chain', 'anns create', 'anns create, two-person on'):
            self.assertEqual(held[step][0], 403, (step, held[step]))
        self.assertIn('row rule', held['own create'][1]['error'])
        self.assertIn('行规则', held['own create zh'][1]['error'])
        self.assertEqual(held['own create'], held['own chain'])   # the same words for a create and a chain: nothing about either is read
        self.assertEqual(held['states'], ['pending', 'pending', 'pending'])
        for said in (held, free):
            self.assertEqual((said['edit'][0], said['edit'][1].get('state')), (200, 'approved'), said['edit'])
            self.assertEqual((said['delete'][0], said['delete'][1].get('state')), (200, 'approved'), said['delete'])
            self.assertEqual((said['ann'][0], said['ann'][1].get('state')), (200, 'approved'), said['ann'])

    # --- O5 -------------------------------------------------------------------------------------------------------------------------------------------

    def held_then_rejected(self, held: bool, chain: bool):
        """lim submits a create on O7 (or, `chain`, the chain CLOSE from C4 and the chain TAKE creating O7 for C4). Where a row lim cannot read holds O7 and C4
        has a hidden order (`held`), Ann approves and is told; where not, she does nothing. Then Ann rejects with a note. What lim reads at each point; what
        Ann and admin are told."""
        said = {}
        with self.service() as (base, out):
            team = self.world(base)
            lim, ann, admin = team['lim'], team['ann'], team['admin']
            actions = (CLOSE, TAKE) if chain else (NEW_ORDER,)
            for action in actions:
                self.action(team, action)
            self.orders(team, ORDERS + ([south('O7', 'C2'), south('O8', 'C4')] if held else [south('O10', 'C2'), south('O11', 'C2')]))
            if chain:
                records = [self.submit(lim, CLOSE, {'customer_id': 'C4'}, params={'1:name': 'Closed', '2:status': '2'}, reason='closing'),
                           self.submit(lim, TAKE, {'customer_id': 'C4'}, params={f'1:{c}': v for c, v in {'order_id': 'O7', **NORTH}.items() if c != 'customer_id'})]
            else:
                records = [self.submit(lim, NEW_ORDER, {'order_id': 'O7'}, params={c: NORTH[c] for c in NEW_ORDER['properties']})]
            said['submitted'] = self.lims_view(team, *actions)
            if held:
                said['approve'] = [self.decide(ann, r, **EN) for r in records]
                said['approve zh'] = [self.decide(ann, r) for r in records]
            said['pending'] = [self.state(team, actions[i], r) for i, r in enumerate(records)]
            said['held'] = self.lims_view(team, *actions)
            said['lines'] = {who: self.held_lines(team[who]) for who in ('admin', 'ann', 'lim')}
            said['reject'] = [self.decide(ann, r, 'reject', note=NOTE, **EN) for r in records]
            said['rejected'] = self.lims_view(team, *actions)
            said['states'] = [self.state(team, actions[i], r) for i, r in enumerate(records)]
        return said

    def check_held(self, chain: bool):
        held, free = self.held_then_rejected(True, chain), self.held_then_rejected(False, chain)
        # the approver is told the truth, in both languages; nothing moves
        for (status, body), (_, zh) in zip(held['approve'], held['approve zh']):
            self.assertEqual(status, 409, body)
            self.assertIn('the submitter cannot read', body['error'])
            self.assertIn('Reject it', body['error'])
            self.assertIn('提交人看不到', zh['error'])
        self.assertEqual(held['pending'], ['pending'] * len(held['pending']))
        # an admin-only line: admin reads it, Ann (who approved) and lim do not
        self.assertEqual(len(held['lines']['admin']), 2 * len(held['approve']), held['lines'])
        self.assertEqual((held['lines']['ann'], held['lines']['lim'], free['lines']['admin']), ([], [], []))
        # lim reads the same before the approval, while it is held, and after the rejection, as in a world where Ann just rejected it
        for step in ('submitted', 'held', 'reject', 'rejected', 'states'):
            self.assertEqual(text(held[step]), text(free[step]), step)
        self.assertEqual(text(held['held']), text(held['submitted']))
        self.assertEqual(held['states'], ['rejected'] * len(held['states']))
        self.assertIn(NOTE, text(held['rejected']))

    def test_an_approval_finding_a_create_key_held_by_a_row_the_submitter_cannot_read_stays_pending_tells_only_the_approver_and_the_rejection_reads_like_any_other(self):
        self.check_held(chain=False)

    def test_an_approval_finding_a_chain_reaching_rows_the_submitter_cannot_read_stays_pending_tells_only_the_approver_and_the_rejection_reads_like_any_other(self):
        self.check_held(chain=True)

    def test_an_approval_finding_a_create_key_taken_since_the_submission_by_a_row_the_submitter_reads_keeps_its_words(self):
        """Unchanged by O5: a row the submitter reads took the key after the submission, so needs another look, saying so, is what they are told."""
        with self.service() as (base, out):
            team = self.world(base)
            lim, ann = team['lim'], team['ann']
            self.action(team, NEW_ORDER)
            record = self.submit(lim, NEW_ORDER, {'order_id': 'O7'}, params={c: NORTH[c] for c in NEW_ORDER['properties']})
            self.orders(team, ORDERS + [{**NORTH, 'order_id': 'O7'}])
            self.assertEqual(self.decide(ann, record, **EN), (200, {'state': 'needs_look', 'why': 'The data changed after the submission: Order O7 exists now, since the submission: create does not overwrite it'}))

    # --- a key a hidden row repeats (Leader's ruling: the write-back preview, and a submit, read only the reader's rows) -----------------------------

    def repeated_key(self, held: bool):
        """Ann saves a write-back on Set amount; lim submits Set amount on O4 (north, lim's), Ann submits it on O4 too. Then admin's refresh adds a south row
        (hidden from lim) that repeats a key: O4, lim's (`held`), or O5, itself a hidden south order. Either way the key check no longer holds, so the order
        type waits for another look in both worlds. lim asks for the write-back preview of O4 and the view; lim tries to approve Ann's request; Ann tries to
        approve lim's and then rejects it with a note. What lim reads, what Ann is told."""
        import os
        from unittest import mock
        from tests.test_writeback import ENV as HOOK_ENV, Receiver
        said = {}
        with Receiver() as hook, mock.patch.dict(os.environ, {HOOK_ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.world(base)
            lim, ann = team['lim'], team['ann']
            self.action(team, SET_AMOUNT)
            shown = ann.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']))[1]
            wb = {'method': 'POST', 'url': hook.url + '/hooks/orders', 'headers': [], 'query': [], 'tries': 1, 'backoff_seconds': 0, 'timeout_seconds': 2,
                  'deadline_seconds': 20, 'body': json.dumps({'order': '${row.order_id}', 'amount': '${row.amount}'})}
            status, body = ann.post('/api/workspace/writeback', {'action': SET_AMOUNT['name'], 'version': shown['version'], 'writeback': wb})
            self.assertEqual(status, 200, body)
            shown = team['bob'].get('/api/workspace/actions/' + quote(SET_AMOUNT['name']))[1]   # a changed write-back is confirmed again by a second person
            self.assertEqual(team['bob'].post('/api/workspace/actions/confirm', {'id': SET_AMOUNT['name'], 'version': shown['version']})[0], 200)
            lims = self.submit(lim, SET_AMOUNT, {'order_id': 'O4'}, params={'amount': '222'})
            anns = self.submit(ann, SET_AMOUNT, {'order_id': 'O4'}, params={'amount': '333'})
            repeated = next(r for r in ORDERS if r['order_id'] == ('O4' if held else 'O5'))
            self.orders(team, ORDERS + [{**repeated, 'customer_id': 'C2', 'region': 'south', 'amount': '70'}])
            port = lambda body: json.loads(json.dumps(body).replace(hook.url, 'HOOK'))
            status, preview = lim.post('/api/workspace/writeback/preview', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O4'}}, **EN)
            said['preview'] = (status, port({k: v for k, v in preview.items() if k != 'digest'}))
            said['view'] = self.lims_view(team, SET_AMOUNT)
            said['lim approves'] = self.decide(lim, anns, **EN)
            said['ann approves'] = self.decide(ann, lims, **EN)
            said['held'] = self.lims_view(team, SET_AMOUNT)
            said['reject'] = self.decide(ann, lims, 'reject', note=NOTE, **EN)
            said['rejected'] = self.lims_view(team, SET_AMOUNT)
            said['states'] = [self.state(team, SET_AMOUNT, r) for r in (lims, anns)]
        return said

    def test_a_key_a_hidden_row_repeats_reads_to_a_limited_reader_as_a_key_no_hidden_row_holds_and_an_unlimited_approver_still_rejects(self):
        held, free = self.repeated_key(True), self.repeated_key(False)
        for step in ('preview', 'view', 'lim approves', 'held', 'reject', 'rejected', 'states'):
            self.assertEqual(text(held[step]), text(free[step]), step)
        self.assertEqual(held['preview'][0], 200, held['preview'])   # lim's row, as lim reads it
        self.assertIn('"order": "O4", "amount": "200"', held['preview'][1]['body'])
        self.assertEqual(held['reject'], (200, {'state': 'rejected'}))   # the approver can still say no
        self.assertNotEqual(held['ann approves'][0], 200, held['ann approves'])   # nothing is written over a key two rows hold
        self.assertEqual(held['states'], ['rejected', 'pending'])
        self.assertIn(NOTE, text(held['rejected']))

    def key_choices(self, held: bool):
        """With a south row hidden from lim repeating O4 (lim's, `held`) or O5 (itself hidden), lim checks order_id as a key on the orders (the wizard's key
        check) and puts forward a second type over the orders keyed on it; Ann, who reads every order, does the same. What each is told."""
        said = {}
        second = {'english_name': 'order_copy', 'name': 'Order copy', 'dataset': 'orders', 'key': ['order_id'], 'properties': [{'column': 'order_id'}, {'column': 'amount'}]}
        with self.service() as (base, out):
            team = self.world(base)
            repeated = next(r for r in ORDERS if r['order_id'] == ('O4' if held else 'O5'))
            self.orders(team, ORDERS + [{**repeated, 'customer_id': 'C2', 'region': 'south', 'amount': '70'}])
            for who in ('lim', 'ann'):
                said[who, 'preview'] = team[who].post('/api/workspace/types/key-check', {'dataset': 'orders', 'key': ['order_id']}, **EN)
                said[who, 'preview zh'] = team[who].post('/api/workspace/types/key-check', {'dataset': 'orders', 'key': ['order_id']})
                said[who, 'put forward'] = team[who].post('/api/workspace/types', second, **EN)
        return said

    def test_a_limited_builder_never_checks_a_key_over_rows_they_cannot_read(self):
        """Leader's ruling: a builder a rule limits checks a key over their rows only, as the write-back preview reads them. On a dataset a row-ruled type reads,
        the dataset itself is not there for them (type_access.dataset_hidden: it holds the rows a rule keeps from them), so the wizard's key check and a type put
        forward over it are refused as for a dataset that does not exist, alike whatever the hidden rows hold. Ann, who reads every order, is told the truth."""
        held, free = self.key_choices(True), self.key_choices(False)
        for step in ('preview', 'preview zh', 'put forward'):
            self.assertEqual(text(held['lim', step]), text(free['lim', step]), step)
            self.assertEqual(held['lim', step][0], 404, held['lim', step])
        self.assertEqual(held['lim', 'preview'][1], {'error': 'There is no dataset named "orders"'})
        for said, key in ((held, 'O4'), (free, 'O5')):
            status, body = said['ann', 'preview']
            self.assertEqual((status, [r['key'] for r in body['key_check']['repeated']]), (400, [[key]]), body)

    # --- a notice found through a relation (security review of be66b118) --------------------------------------------------------------------------------

    def test_a_limited_approver_is_not_told_how_many_were_reached_through_rows_they_cannot_read(self):
        """root (the admin) has region=south and an e-mail address. lim sets Rename customer to tell, through order_customer, the people whose region is an order's
        region, by e-mail, then renames C1 to C4 and approves each alone (two-person confirmation off). C2 and C3 have south orders lim cannot read, C1 and C4
        none: how many e-mails were queued, in the approval's answer and on the action's runs, and whether a run reached anyone (its outcome), read alike to lim for all four. Ann, who reads every order, is
        told the counts."""
        from tests.test_notify_more import Sink
        from tests.test_outside_mcp import SECRET
        rename = {'name': 'Rename customer', 'type': 'customer', 'properties': ['name'], 'description': 'A customer renamed'}
        with Sink(), self.service() as (base, out):
            team = self.world(base)
            lim, ann, admin = team['lim'], team['ann'], team['admin']
            root = next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['role'] == 'admin')
            self.assertEqual(admin.post('/api/users/update', {'id': root, 'attrs': {'region': 'south', 'email': 'root@example.test'}})[0], 200)
            status, body = admin.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': 9, 'from_address': 'ontopoc@example.test', 'tls': 'none',
                                                                 'username': 'mailer', 'password': SECRET}, 'two_person': False})
            self.assertEqual(status, 200, body)
            self.action(team, rename)
            via = [{'kind': 'via', 'relation': 'order_customer', 'column': 'region', 'user_attr': 'region'}]
            status, body = lim.post('/api/workspace/actions/notify', {'action': rename['name'], 'recipients': via, 'channel': 'email'})
            self.assertEqual(status, 200, body)
            said = {}
            for customer in ('C1', 'C2', 'C3', 'C4'):
                record = self.submit(lim, rename, {'customer_id': customer}, params={'name': f'Renamed {customer}'})
                status, body = self.decide(lim, record, **EN)
                self.assertEqual((status, body.get('state')), (200, 'approved'), body)
                said[customer] = body.get('email_queued')
            runs = lambda client: [{k: v for k, v in r.items() if k not in ('id', 'at', 'record')} for r in client.get('/api/workspace/actions/' + quote(rename['name']))[1]['notify']['runs']]
            lims_runs, anns_runs = runs(lim), runs(ann)
            page = lim.get('/api/workspace/actions/' + quote(rename['name']), **EN)[1]
            lims_lines = [re.sub(r'\d+', 'N', json.dumps(e, sort_keys=True)) for e in page['log'] if e['change'] == 'action_notified']   # the run's line in the action's log
            lims_notices = lim.get('/api/workspace/notices')[1]
        self.assertEqual(len(set(map(json.dumps, said.values()))), 1, said)   # alike, whatever lim's hidden orders are
        self.assertEqual(len(set(map(json.dumps, lims_runs))), 1, lims_runs)   # each run's outcome, reason and counts: whether anyone was reached says it too
        self.assertEqual((len(lims_lines), len(set(lims_lines))), (4, 1), lims_lines)   # the log says a run was worked out, alike for all four
        self.assertEqual(lims_notices['notices'], [])   # lim, the approver, is told nothing
        mails = lambda c: c['email_queued'] + c['email_sent'] + c['email_failed']   # the sender may have tried it by now
        self.assertEqual(sorted(mails(r['counts']) for r in anns_runs), [0, 0, 1, 1])   # the truth, to Ann
        self.assertEqual(sorted(r['outcome'] for r in anns_runs), ['nobody', 'nobody', 'sent', 'sent'])

    def test_an_aggregate_notice_condition_is_worked_out_on_the_teams_data_when_a_limited_approver_approves(self):
        """The 25th listed site (reader_probe.WHOLE_DATA_SITES: notices._aggregate): Set amount tells Ann when the order's customer count is above 0. lim, whom a
        rule limits on the orders, approves an amount change alone; the condition is worked out over every order, by row number, and the reader probe allows
        that read only because the site is listed. Ann is told."""
        with self.service() as (base, out):
            team = self.world(base)
            lim, ann, admin = team['lim'], team['ann'], team['admin']
            self.assertEqual(admin.post('/api/settings', {'two_person': False})[0], 200)
            self.action(team, SET_AMOUNT)
            condition = {'aggregate': {'relation': 'order_customer', 'fn': 'count', 'column': None}, 'op': 'gt', 'value': 0}
            status, body = ann.post('/api/workspace/actions/notify', {'action': SET_AMOUNT['name'], 'recipients': [{'kind': 'people', 'user_ids': [self.ids['ann']]}],
                                                                    'conditions': [condition]})
            self.assertEqual(status, 200, body)
            record = self.submit(lim, SET_AMOUNT, {'order_id': 'O4'}, params={'amount': '222'})
            status, body = self.decide(lim, record, **EN)
            self.assertEqual((status, body.get('state')), (200, 'approved'), body)
            self.assertEqual(ann.get('/api/workspace/notices')[1]['unread'], 1)

    # --- O1 -------------------------------------------------------------------------------------------------------------------------------------------

    def test_no_route_lets_a_row_limited_person_write_a_row_they_cannot_read(self):
        """lim, at the page and with a token, tries every way a row is written (an action's submit of each kind, a chain, an undo, an approval, an upload, a
        dataset delete) on the orders lim cannot read; Ann, who reads every order, approves whatever lim's requests are waiting. The orders lim cannot read,
        as admin reads them, are the same afterwards, and no new one is there."""
        hidden = lambda rows: sorted((r for r in rows if r['region'] != 'north'), key=lambda r: r['order_id'])
        with self.service() as (base, out):
            team = self.world(base)
            lim, ann, admin = team['lim'], team['ann'], team['admin']
            for action in (NEW_ORDER, CLOSE, TAKE, SET_AMOUNT, DROP):
                self.action(team, action)
            status, made = lim.post('/api/auth/tokens', {'label': 'lim agent', 'scope': 'all'})
            self.assertEqual(status, 200, made)
            from tests.test_access import Client
            from tests.test_row_rule_leaks_undo import bearer
            agent, token = Client(base), made['token']

            def rows():
                status, body = admin.get('/api/workspace/types/order/objects')
                self.assertEqual(status, 200, body)
                columns = [c['column'] for c in body['columns']]
                return [{c: None if v is None else str(v) for c, v in zip(columns, r)} for r in body['rows']]
            before = hidden(rows())
            self.assertEqual([r['order_id'] for r in before], ['O3', 'O5', 'O6'])
            params = {c: NORTH[c] for c in NEW_ORDER['properties']}
            tries = [
                ('submit', {'action': NEW_ORDER['name'], 'key': {'order_id': 'O3'}, 'params': params}),   # a key only a hidden row holds
                ('submit', {'action': NEW_ORDER['name'], 'key': {'order_id': 'O20'}, 'params': {**params, 'region': 'south'}}),   # a new row out of lim's view
                ('submit', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O3'}, 'params': {'amount': '1'}}),
                ('submit', {'action': DROP['name'], 'key': {'order_id': 'O5'}, 'reason': 'gone'}),
                ('submit', {'action': CLOSE['name'], 'key': {'customer_id': 'C2'}, 'params': {'1:name': 'Closed', '2:status': '2'}, 'reason': 'closing'}),   # all of C2's orders are hidden
                ('submit', {'action': CLOSE['name'], 'key': {'customer_id': 'C3'}, 'params': {'1:name': 'Closed', '2:status': '2'}, 'reason': 'closing'}),   # one of C3's is
                ('submit', {'action': TAKE['name'], 'key': {'customer_id': 'C2'}, 'params': {f'1:{c}': v for c, v in {'order_id': 'O6', **NORTH}.items() if c != 'customer_id'}}),
                ('submit', {'action': TAKE['name'], 'key': {'customer_id': 'C2'}, 'params': {f'1:{c}': v for c, v in {'order_id': 'O21', **NORTH, 'region': 'south'}.items() if c != 'customer_id'}}),
            ]
            mine = []
            for route, payload in tries:
                for client, more in ((lim, {}), (agent, bearer(token))):
                    status, body = client.post(f'/api/workspace/actions/{route}', payload, **more)
                    if status == 200:
                        mine.append(body['record'])
            # an approved delete of O1, an admin's O1 back in the south: lim's undo goes on as one on a free key
            drop = self.submit(lim, DROP, {'order_id': 'O1'}, reason='entered twice')
            self.assertEqual(self.decide(ann, drop)[0], 200)
            self.orders(team, [r for r in ORDERS if r['order_id'] != 'O1'] + [{**ORDERS[0], 'region': 'south'}])
            before = hidden(rows())
            for client, more in ((lim, {}), (agent, bearer(token))):
                status, body = client.post('/api/workspace/actions/undo', {'id': drop}, **more)
                if status == 200:
                    mine.append(body['record'])
            # Ann's edit of a hidden order, and lim approving it and lim's own (two-person off)
            self.assertEqual(admin.post('/api/settings', {'two_person': False})[0], 200)
            anns = self.submit(ann, SET_AMOUNT, {'order_id': 'O5'}, params={'amount': '7'})
            for record in [anns, *mine]:
                self.decide(lim, record)
            # the dataset itself: an upload and a delete, as lim
            for mode in ('overwrite', 'append', 'update_by_key'):
                lim.post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', [south('O3', 'C2')], target='orders', mode=mode, **({'key_columns': ['order_id']} if mode == 'update_by_key' else {}))]})
            lim.post('/api/workspace/datasets/delete', {'name': 'orders'})
            # every request of lim's still waiting, approved by someone who reads every order
            for record in mine:
                self.decide(ann, record)
            self.assertEqual(hidden(rows()), before)


if __name__ == '__main__':
    unittest.main()
