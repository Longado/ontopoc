"""The undo of an approved request, for a person a row rule limits, on the invented data of test_row_rule_leaks: lim reads only the north-region orders.

An undo looked the key up over every row and answered 404 when the row it found was one lim may not read. So after lim deleted the north orders O1 and O2
(both approved) and an admin put an O1 back in the south (hidden from lim; the same customer, so no relation moves), lim's undo of O1 answered 404 and the undo of O2 200: any key lim once deleted
could be tested against rows lim may not read, with no reviewer involved. For lim a row they may not read is not there, at the undo as at the submit:
  - the undo of a delete whose key only a hidden row holds goes on as one on a free key does: it waits for review (the approval finds the key taken);
  - the undo of an edit or a create whose row is now hidden answers as one whose row is gone.
Each is compared, byte for byte, with a world where the hidden row is a different one (O9) or the row is gone: the reply, the record view, the queue and
withdraw, by lim at the page and by lim's token (an agent's request, and its log line). Admin, whom no rule limits, sees what is there, as before.

The review of an undo that creates is a create's (test_row_rule_approvals): a reviewer who finds the key held by a row lim cannot read is told, and the
request waits for their rejection, which lim reads as any other (O5); lim, whom a rule limits on the orders, may not approve one, their own included (O6).

The record view read the same row: lim's approved delete of O1 dropped out of lim's list once a hidden row held O1. And the agent's log (GET
/api/workspace/agent-requests, which MCP action_request_status reads) hid the inputs of lim's own create on a key only a hidden row holds and showed them on a
free key; both now read a hidden row as absent."""
import json
import unittest
from urllib.parse import quote

from tests.test_access import Client
from tests.test_object_relations import table_csv
from tests.test_row_rule_leaks import ORDERS, LeakCase


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(cls(name) for cls in (UndoTests,) for name in vars(cls) if name.startswith('test_'))


NEW_ORDER = {'name': 'New order', 'type': 'order', 'kind': 'create', 'properties': ['customer_id', 'region', 'amount', 'status', 'placed'], 'description': 'An order taken by phone'}
DROP = {'name': 'Drop order', 'type': 'order', 'kind': 'delete', 'properties': [], 'description': 'An order entered twice'}
SET_AMOUNT = {'name': 'Set amount', 'type': 'order', 'properties': ['amount'], 'description': 'A price corrected'}
O7 = {'order_id': 'O7', 'customer_id': 'C4', 'region': 'north', 'amount': '10', 'status': '0', 'placed': '2026-02-01'}
REQUESTS = '/api/workspace/agent-requests'
EN = {'headers': {'Accept-Language': 'en'}}


def bearer(token):
    return {'headers': {'Authorization': f'Bearer {token}'}, 'origin': None}


def timeless(body):
    """A response without the times it was made at: the rest must be the same in both worlds, byte for byte."""
    if isinstance(body, dict):
        return {k: timeless(v) for k, v in body.items() if k != 'at' and not k.endswith('_at')}
    if isinstance(body, (list, tuple)):
        return [timeless(v) for v in body]
    return body


def text(body) -> str:
    return json.dumps(timeless(body), ensure_ascii=False, sort_keys=True)


class UndoTests(LeakCase):
    def action(self, team, action):
        status, body = team['ann'].post('/api/workspace/actions', action)
        self.assertEqual(status, 200, body)
        shown = team['bob'].get('/api/workspace/actions/' + quote(action['name']))[1]
        status, body = team['bob'].post('/api/workspace/actions/confirm', {'id': action['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)

    def approved(self, team, who, payload):
        status, body = team[who].post('/api/workspace/actions/submit', payload)
        self.assertEqual(status, 200, body)
        status, decided = team['ann'].post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})
        self.assertEqual((status, decided.get('state')), (200, 'approved'), decided)
        return body['record']

    def orders(self, team, rows):
        """Admin overwrites the orders with `rows`: the one way a row moves out of what lim reads (an action may not write the column the rule reads)."""
        status, body = team['admin'].post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', rows, target='orders', mode='overwrite')]})
        self.assertEqual(status, 200, body)

    def ready(self, base):
        team = self.world(base)
        for action in (NEW_ORDER, DROP, SET_AMOUNT):
            self.action(team, action)
        status, made = team['lim'].post('/api/auth/tokens', {'label': 'lim agent', 'scope': 'all'})
        self.assertEqual(status, 200, made)
        team['token'], team['agent'] = made['token'], Client(base)
        return team

    def lims_view(self, team, name):
        """What lim reads of an action's requests at the page and in the queue, and of their agent's log (with its token and at the page)."""
        lim, agent = team['lim'], team['agent']
        records = lim.get('/api/workspace/actions/' + quote(name))[1]['records']
        queue = [i for i in lim.get('/api/workspace/queue')[1]['items'] if i['kind'] == 'approval']
        log = [agent.get(REQUESTS, **bearer(team['token']))[1], lim.get(REQUESTS)[1]]
        return {'records': records, 'queue': queue, 'log': log}

    def deleted_then(self, regained: bool):
        """lim deletes O1 and O2 (both approved); admin then puts back an order in the south, hidden from lim: O1 (regained) or O9. What lim is told, step
        by step, as lim at the page and as lim's token; and what admin and the reviewer are told."""
        said = {}
        with self.service() as (base, out):
            team = self.ready(base)
            lim, admin, agent = team['lim'], team['admin'], team['agent']
            deleted = {k: self.approved(team, 'lim', {'action': DROP['name'], 'key': {'order_id': k}, 'reason': 'entered twice'}) for k in ('O1', 'O2')}
            south = {**ORDERS[2], 'customer_id': 'C4'}
            self.approved(team, 'admin', {'action': NEW_ORDER['name'], 'key': {'order_id': 'O1' if regained else 'O9'}, 'params': {c: south[c] for c in NEW_ORDER['properties']}})
            # lim at the page: the undo, how its request reads, and withdraw
            said['undo'] = lim.post('/api/workspace/actions/undo', {'id': deleted['O1']})
            said['view'] = self.lims_view(team, DROP['name'])
            if said['undo'][0] == 200:
                said['withdraw'] = lim.post('/api/workspace/actions/withdraw', {'id': said['undo'][1]['record']})
            # lim's token: the same undo as an agent's request, its log line, and withdraw
            said['agent undo'] = agent.post('/api/workspace/actions/undo', {'id': deleted['O1']}, **bearer(team['token']))
            said['agent view'] = self.lims_view(team, DROP['name'])
            if said['agent undo'][0] == 200:
                said['agent withdraw'] = agent.post('/api/workspace/actions/withdraw', {'id': said['agent undo'][1]['record']}, **bearer(team['token']))
            said['after'] = self.lims_view(team, DROP['name'])
            # the other key lim deleted: no row holds it in either world
            said['O2'] = lim.post('/api/workspace/actions/undo', {'id': deleted['O2']})
            # admin reads every row: O1 back in the south is there for them, as before
            said['admin'] = admin.post('/api/workspace/actions/undo', {'id': deleted['O1']}, **EN)
            if said['admin'][0] == 200:
                self.assertEqual(admin.post('/api/workspace/actions/withdraw', {'id': said['admin'][1]['record']})[0], 200)
            # the review: lim's undo again, and the reviewer, who reads every order, approves it
            again = lim.post('/api/workspace/actions/undo', {'id': deleted['O1']})
            said['review'] = again[0], again[0] == 200 and team['ann'].post('/api/workspace/actions/decide', {'id': again[1]['record'], 'decision': 'approve'}, **EN)
        return said

    def test_lims_undo_of_a_delete_whose_key_a_hidden_row_holds_again_answers_as_one_on_a_free_key_and_goes_to_review(self):
        regained, base = self.deleted_then(True), self.deleted_then(False)
        # the review's repro: the undo of O1 and of O2 both wait for review
        self.assertEqual((regained['undo'][0], regained['O2'][0]), (200, 200), (regained['undo'], regained['O2']))
        self.assertEqual(regained['undo'][1]['state'], 'pending')
        for step in ('undo', 'view', 'withdraw', 'agent undo', 'agent view', 'agent withdraw', 'after', 'O2'):
            self.assertEqual(text(regained[step]), text(base[step]), step)
        self.assertEqual(regained['agent undo'][0], 200, regained['agent undo'])
        # admin is told the truth, in the words it had
        self.assertEqual(base['admin'][0], 200, base['admin'])
        self.assertEqual(regained['admin'][0], 409, regained['admin'])
        self.assertIn('O1 exists again since it was deleted', regained['admin'][1]['error'])
        # the reviewer finds the key held by a row lim cannot read: they are told, and it waits for their rejection (O5); the free one is put back
        self.assertEqual((base['review'][0], base['review'][1][1]['state']), (200, 'approved'), base['review'])
        self.assertEqual(regained['review'], (200, (409, {'error': 'Order O1: its key is held by a row the submitter cannot read: nothing was written and the request still waits. Reject it; your note is all the submitter reads'})))

    def changed_then(self, hidden: bool):
        """lim creates O7 and sets O4's amount (both approved, both north); admin then moves the two to the south (hidden) or drops them (gone). What lim and
        lim's token are told of their undos, and admin of theirs."""
        said = {}
        with self.service() as (base, out):
            team = self.ready(base)
            lim, admin, agent = team['lim'], team['admin'], team['agent']
            created = self.approved(team, 'lim', {'action': NEW_ORDER['name'], 'key': {'order_id': 'O7'}, 'params': {c: O7[c] for c in NEW_ORDER['properties']}})
            edited = self.approved(team, 'lim', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O4'}, 'params': {'amount': '222'}})
            now = [{**r, 'amount': '222'} if r['order_id'] == 'O4' else r for r in ORDERS] + [O7]
            self.orders(team, [{**r, 'region': 'south'} if r['order_id'] in ('O4', 'O7') else r for r in now] if hidden else [r for r in now if r['order_id'] not in ('O4', 'O7')])
            for what, record in (('create', created), ('edit', edited)):
                said[what] = lim.post('/api/workspace/actions/undo', {'id': record}, **EN)
                said[f'agent {what}'] = agent.post('/api/workspace/actions/undo', {'id': record}, **bearer(team['token']))
                said[f'admin {what}'] = admin.post('/api/workspace/actions/undo', {'id': record}, **EN)
            said['view'] = self.lims_view(team, NEW_ORDER['name']), self.lims_view(team, SET_AMOUNT['name'])
        return said

    def test_an_undo_of_an_edit_or_a_create_whose_row_is_now_hidden_answers_as_one_whose_row_is_gone(self):
        hidden, gone = self.changed_then(True), self.changed_then(False)
        for step in ('create', 'edit', 'agent create', 'agent edit', 'view'):
            self.assertEqual(text(hidden[step]), text(gone[step]), step)
        self.assertEqual(gone['create'][0], 409, gone['create'])
        self.assertIn('O7 is no longer in the data', gone['create'][1]['error'])
        # admin is told what is there: O7 moved since it was written, O4 still holds what lim wrote; or they are gone
        self.assertEqual(hidden['admin create'][0], 409)
        self.assertIn('O7 was changed again after approval', hidden['admin create'][1]['error'])
        self.assertIn('O7 is no longer in the data', gone['admin create'][1]['error'])
        self.assertEqual((hidden['admin edit'][0], hidden['admin edit'][1].get('state')), (200, 'pending'), hidden['admin edit'])   # O4 still holds what lim wrote
        self.assertIn('O4 is no longer in the data', gone['admin edit'][1]['error'])

    def test_lims_agent_requests_to_create_on_a_hidden_key_and_a_free_key_read_the_same_in_the_reply_the_log_the_record_view_the_queue_and_withdraw(self):
        """The submit an agent asks for (POST /api/workspace/agent-requests, which MCP request_action calls, and a token's POST /api/workspace/actions/submit)
        goes through check_submit, where a key only hidden rows hold is free since #206; its log line (GET /api/workspace/agent-requests, MCP
        action_request_status) is cut by the same rows: O3 (held by a hidden order) and O9 (held by none) must read the same to lim."""
        params = {c: O7[c] for c in NEW_ORDER['properties']}
        with self.service() as (base, out):
            team = self.ready(base)
            lim, agent = team['lim'], team['agent']
            said = {}
            for k in ('O3', 'O9'):
                said[k, 'request'] = agent.post(REQUESTS, {'action': NEW_ORDER['name'], 'key': {'order_id': k}, 'params': params}, **bearer(team['token']))
                said[k, 'submit'] = agent.post('/api/workspace/actions/submit', {'action': NEW_ORDER['name'], 'key': {'order_id': k}, 'params': params}, **bearer(team['token']))
            ids = {k: [said[k, 'request'][1].get('record'), said[k, 'submit'][1].get('record')] for k in ('O3', 'O9')}
            requests = {k: [said[k, 'request'][1].get('request'), said[k, 'submit'][1].get('request')] for k in ('O3', 'O9')}
            self.assertEqual([said[k, w][0] for k in ('O3', 'O9') for w in ('request', 'submit')], [200] * 4, said)

            def as_o9(k, body):
                """`body` with the key and the numbers of the records and requests made for O3 written as O9's: the rest must be the same, byte for byte."""
                body = timeless(body)
                if k == 'O3':
                    swap = dict(zip(ids['O3'], ids['O9']))
                    walk = lambda v, name=None: ({n: walk(x, n) for n, x in v.items()} if isinstance(v, dict) else [walk(x) for x in v] if isinstance(v, list)
                                                 else swap.get(v, v) if name == 'record' else v)
                    body = walk(body)
                return json.dumps(body, ensure_ascii=False, sort_keys=True).replace('O3', 'O9')
            listed = {line['record']: line for line in agent.get(REQUESTS, **bearer(team['token']))[1]['requests']}
            at_page = {line['record']: line for line in lim.get(REQUESTS)[1]['requests']}
            records = {r['id']: r for r in lim.get('/api/workspace/actions/' + quote(NEW_ORDER['name']))[1]['records']}
            queue = {i['record']: i for i in lim.get('/api/workspace/queue')[1]['items'] if i['kind'] == 'approval'}
            for i in range(2):
                o3, o9 = ids['O3'][i], ids['O9'][i]
                for name, seen in (('token log', listed), ('page log', at_page), ('record view', records), ('queue', queue)):
                    self.assertIn(o3, seen, name)
                    one, other = ({k: v for k, v in seen[r].items() if k not in ('id', 'element')} for r in (o3, o9))   # the line's and the record's own numbers
                    self.assertEqual(as_o9('O3', one), as_o9('O9', other), name)
                one = [agent.get(f'{REQUESTS}/{requests[k][i]}', **bearer(team['token']))[1] for k in ('O3', 'O9')]
                self.assertEqual(as_o9('O3', {**one[0], 'id': None}), as_o9('O9', {**one[1], 'id': None}), 'one line')
            withdrawn = [agent.post('/api/workspace/actions/withdraw', {'id': ids[k][0]}, **bearer(team['token'])) for k in ('O3', 'O9')]
            self.assertEqual(withdrawn[0], withdrawn[1])
            self.assertEqual(withdrawn[0][0], 200, withdrawn)

    def undo_reviewed(self, regained: bool):
        """lim deletes O1 and O2 (both approved); admin then puts back O1 (regained) or O9 in the south, hidden from lim; lim undoes the delete of O1. Bob, given
        every order here, approves it where O1 is held (he is told, and it waits), and then rejects it with a note; where it is free he only rejects it. What
        lim reads at each point, and who reads the admin-only line."""
        said = {}
        with self.service() as (base, out):
            team = self.ready(base)
            lim, bob, admin = team['lim'], team['bob'], team['admin']
            rules = [{'column': 'region', 'value': 'north', 'user_ids': [self.ids['lim']]}, {'column': '', 'value': '', 'user_ids': [self.ids['ann'], self.ids['bob']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)
            deleted = {k: self.approved(team, 'lim', {'action': DROP['name'], 'key': {'order_id': k}, 'reason': 'entered twice'}) for k in ('O1', 'O2')}
            south = {**ORDERS[2], 'customer_id': 'C4'}
            self.approved(team, 'admin', {'action': NEW_ORDER['name'], 'key': {'order_id': 'O1' if regained else 'O9'}, 'params': {c: south[c] for c in NEW_ORDER['properties']}})
            status, made = lim.post('/api/workspace/actions/undo', {'id': deleted['O1']})
            self.assertEqual(status, 200, made)
            said['submitted'] = self.lims_view(team, DROP['name'])
            if regained:
                said['approve'] = bob.post('/api/workspace/actions/decide', {'id': made['record'], 'decision': 'approve'}, **EN)
                said['approve zh'] = bob.post('/api/workspace/actions/decide', {'id': made['record'], 'decision': 'approve'})
            said['held'] = self.lims_view(team, DROP['name'])
            said['state'] = next(r['state'] for r in admin.get('/api/workspace/actions/' + quote(DROP['name']))[1]['records'] if r['id'] == made['record'])
            said['lines'] = {who: [e for e in team[who].get('/api/workspace/types/order/log')[1]['log'] if e['change'] == 'action_held'] for who in ('admin', 'bob', 'lim')}
            said['reject'] = bob.post('/api/workspace/actions/decide', {'id': made['record'], 'decision': 'reject', 'note': 'Not this one'}, **EN)
            said['rejected'] = self.lims_view(team, DROP['name'])
        return said

    def test_bob_approving_an_undo_that_creates_on_a_hidden_key_is_told_and_rejects_and_lim_reads_a_plain_rejection(self):
        regained, base = self.undo_reviewed(True), self.undo_reviewed(False)
        self.assertEqual(regained['approve'][0], 409, regained['approve'])
        self.assertIn('Order O1', regained['approve'][1]['error'])
        self.assertIn('the submitter cannot read', regained['approve'][1]['error'])
        self.assertIn('提交人看不到', regained['approve zh'][1]['error'])
        self.assertEqual(regained['state'], 'pending')
        self.assertEqual((len(regained['lines']['admin']), regained['lines']['bob'], regained['lines']['lim'], base['lines']['admin']), (2, [], [], []))
        self.assertEqual(regained['reject'], (200, {'state': 'rejected'}))
        for step in ('submitted', 'held', 'state', 'reject', 'rejected'):
            self.assertEqual(text(regained[step]), text(base[step]), step)
        self.assertEqual(text(regained['held']), text(regained['submitted']))
        self.assertIn('Not this one', text(regained['rejected']))

    def own_undo_approved(self, regained: bool):
        """With two-person confirmation off: lim deletes O1 and O2 and edits O4 (each approved by Ann); admin puts back O1 (regained) or O9 in the south and
        deletes O5 (approved by Ann). lim undoes the delete of O1 and the edit, admin the delete of O5; lim tries to approve each undo."""
        said = {}
        with self.service() as (base, out):
            team = self.ready(base)
            lim, admin = team['lim'], team['admin']
            deleted = {k: self.approved(team, 'lim', {'action': DROP['name'], 'key': {'order_id': k}, 'reason': 'entered twice'}) for k in ('O1', 'O2')}
            edited = self.approved(team, 'lim', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O4'}, 'params': {'amount': '222'}})
            south = {**ORDERS[2], 'customer_id': 'C4'}
            self.approved(team, 'admin', {'action': NEW_ORDER['name'], 'key': {'order_id': 'O1' if regained else 'O9'}, 'params': {c: south[c] for c in NEW_ORDER['properties']}})
            admins = self.approved(team, 'admin', {'action': DROP['name'], 'key': {'order_id': 'O5'}, 'reason': 'entered twice'})
            self.assertEqual(admin.post('/api/settings', {'two_person': False})[0], 200)
            undos = {'own': lim.post('/api/workspace/actions/undo', {'id': deleted['O1']})[1]['record'],
                     'admin': admin.post('/api/workspace/actions/undo', {'id': admins})[1]['record'],
                     'edit': lim.post('/api/workspace/actions/undo', {'id': edited})[1]['record']}
            for what in ('own', 'admin'):
                said[what] = lim.post('/api/workspace/actions/decide', {'id': undos[what], 'decision': 'approve'}, **EN)
                said[what + ' zh'] = lim.post('/api/workspace/actions/decide', {'id': undos[what], 'decision': 'approve'})
            said['view'] = self.lims_view(team, DROP['name'])
            said['edit'] = lim.post('/api/workspace/actions/decide', {'id': undos['edit'], 'decision': 'approve'}, **EN)   # an undo of an edit stands on a row lim reads
        return said

    def test_lim_may_not_approve_an_undo_that_creates_on_a_type_limited_for_lim_even_their_own(self):
        regained, base = self.own_undo_approved(True), self.own_undo_approved(False)
        for step in ('own', 'own zh', 'admin', 'admin zh', 'view', 'edit'):
            self.assertEqual(text(regained[step]), text(base[step]), step)
        for what in ('own', 'admin'):
            self.assertEqual(regained[what][0], 403, (what, regained[what]))
            self.assertIn('row rule', regained[what][1]['error'])
            self.assertIn('行规则', regained[what + ' zh'][1]['error'])
        self.assertEqual(regained['own'], regained['admin'])
        self.assertEqual((regained['edit'][0], regained['edit'][1].get('state')), (200, 'approved'), regained['edit'])
