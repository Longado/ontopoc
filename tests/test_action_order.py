"""Order between actions (card actions-on-sets 2.2, row 27): two condition operators on another confirmed action of the same type.

- {op: 'after', action: X}: an approved request of X on this object, not undone by an approved undo;
- {op: 'not_after', action: X}: none (e.g. "ship only if not shipped yet").
They count among an action's MAX_CONDITIONS. X must be a confirmed action on the same type that the definer may see, and no cycle may run along 'after'
edges. The action depends on X (element_dep): X going back sends it back, and a person who may not see X does not see the action. The order is checked at the
submit and again inside the approval's write (an undo of X, or another approval of it, may land in between): then the request goes to needs another look and
nothing is written. Invented data of test_row_rule_leaks: orders O1..O6, lim reads the north ones."""
import json
import unittest
from urllib.parse import quote

from ontology_poc_generator.workspace_store import current_dataset, now_text, open_workspace
from tests.test_row_rule_leaks import LeakCase
from tests.test_row_rule_leaks_undo import EN, SET_AMOUNT


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(OrderTests(name) for name in vars(OrderTests) if name.startswith('test_'))


SHIP = {'name': 'Ship', 'type': 'order', 'properties': ['status'], 'description': 'Shipped once priced', 'conditions': [{'op': 'after', 'action': SET_AMOUNT['name']}]}
SHIP_ONCE = {'name': 'Ship once', 'type': 'order', 'properties': ['status'], 'description': 'Ship only if not shipped yet', 'conditions': [{'op': 'not_after', 'action': SHIP['name']}]}
RENAME = {'name': 'Rename customer', 'type': 'customer', 'properties': ['name'], 'description': 'Another type'}


class OrderTests(LeakCase):
    def action(self, team, action):
        status, body = team['ann'].post('/api/workspace/actions', action)
        self.assertEqual(status, 200, body)
        shown = team['bob'].get('/api/workspace/actions/' + quote(action['name']))[1]
        status, body = team['bob'].post('/api/workspace/actions/confirm', {'id': action['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)

    def submit(self, client, action, key, **params):
        return client.post('/api/workspace/actions/submit', {'action': action['name'], 'key': {'order_id': key}, 'params': params, 'reason': 'test'}, **EN)

    def approve(self, client, record):
        status, body = client.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}, **EN)
        self.assertEqual((status, body.get('state')), (200, 'approved'), body)
        return body

    def ready(self, base):
        team = self.world(base)
        for action in (SET_AMOUNT, SHIP, SHIP_ONCE):
            self.action(team, action)
        return team

    # --- the definition -----------------------------------------------------------------------------------------------------------------------------------

    def test_the_definition_keeps_the_order_and_says_it(self):
        with self.service() as (base, out):
            team = self.ready(base)
            shown = team['ann'].get('/api/workspace/actions/' + quote(SHIP['name']), **EN)[1]
            self.assertEqual(shown['state'], 'confirmed')
            self.assertEqual(shown['conditions'], [])
            self.assertEqual([(o['op'], o['action']) for o in shown['order']], [('after', SET_AMOUNT['name'])])
            self.assertIn(SET_AMOUNT['name'], shown['says'])
            form = team['ann'].get('/api/workspace/actions?type=order', **EN)[1]['form']
            self.assertEqual([o['op'] for o in form['order_ops']], ['after', 'not_after'])
            self.assertIn(SET_AMOUNT['name'], [a['name'] for a in form['order_actions']])

    def test_an_order_on_another_type_an_unconfirmed_action_itself_or_a_cycle_is_refused_at_definition(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            self.action(team, RENAME)
            refused = {}
            refused['other type'] = ann.post('/api/workspace/actions', {**SHIP, 'name': 'X1', 'conditions': [{'op': 'after', 'action': RENAME['name']}]}, **EN)
            self.assertEqual(ann.post('/api/workspace/actions', {**SET_AMOUNT, 'name': 'Draft one'})[0], 200)   # put forward, not confirmed
            refused['unconfirmed'] = ann.post('/api/workspace/actions', {**SHIP, 'name': 'X2', 'conditions': [{'op': 'after', 'action': 'Draft one'}]}, **EN)
            refused['unknown'] = ann.post('/api/workspace/actions', {**SHIP, 'name': 'X3', 'conditions': [{'op': 'after', 'action': 'Nothing'}]}, **EN)
            refused['itself'] = ann.post('/api/workspace/actions', {**SHIP, 'name': 'X4', 'conditions': [{'op': 'after', 'action': 'X4'}]}, **EN)
            refused['six'] = ann.post('/api/workspace/actions', {**SHIP, 'name': 'X5', 'conditions': [*([{'column': 'amount', 'op': 'not_empty'}] * 5), {'op': 'after', 'action': SHIP['name']}]}, **EN)
            # a cycle: Set amount after Ship, while Ship is after Set amount
            shown = ann.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']))[1]
            refused['cycle'] = ann.post('/api/workspace/actions/update', {**SET_AMOUNT, 'id': SET_AMOUNT['name'], 'version': shown['version'],
                                                                         'conditions': [{'op': 'after', 'action': SHIP['name']}]}, **EN)
            for what, (status, body) in refused.items():
                self.assertEqual(status, 400 if what != 'cycle' else 409, (what, body))
            self.assertIn('same object type', refused['other type'][1]['error'])
            self.assertIn('cycle', refused['cycle'][1]['error'])
            self.assertEqual(bob.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']))[1]['state'], 'confirmed')

    def test_the_action_an_order_names_going_back_sends_it_back_and_one_the_person_cannot_see_hides_it(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, lim, admin = team['ann'], team['lim'], team['admin']
            shown = ann.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']))[1]
            status, body = ann.post('/api/workspace/actions/update', {**SET_AMOUNT, 'id': SET_AMOUNT['name'], 'version': shown['version'], 'properties': ['amount', 'placed']})
            self.assertEqual(status, 200, body)
            self.assertEqual(ann.get('/api/workspace/actions/' + quote(SHIP['name']))[1]['state'], 'needs_look')
            # Set amount writes a column kept from lim: lim sees neither it nor Ship, which is after it, nor Ship once (after Ship)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': 'placed', 'visible_to': [self.ids['ann'], self.ids['bob']]})[0], 200)
            listed = [a['name'] for a in lim.get('/api/workspace/actions?type=order')[1]['actions']]
            self.assertNotIn(SET_AMOUNT['name'], listed)
            self.assertNotIn(SHIP['name'], listed)
            self.assertNotIn(SHIP_ONCE['name'], listed)
            self.assertEqual(lim.get('/api/workspace/actions/' + quote(SHIP['name']))[0], 404)
            self.assertIn(SHIP['name'], [a['name'] for a in ann.get('/api/workspace/actions?type=order')[1]['actions']])

    # --- the submit and the approval ----------------------------------------------------------------------------------------------------------------------

    def test_after_and_not_after_are_checked_at_the_submit_and_an_undo_of_the_earlier_action_counts(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['admin']   # Bob reads no order (the rule names him nowhere): the admin approves
            status, body = self.submit(ann, SHIP, 'O1', status='2')
            self.assertEqual(status, 409, body)
            self.assertIn(SET_AMOUNT['name'], body['error'])
            status, first = self.submit(ann, SET_AMOUNT, 'O1', amount='111')
            self.assertEqual(status, 200, first)
            self.assertEqual(self.submit(ann, SHIP, 'O1', status='2')[0], 409)   # waiting is not approved
            self.approve(bob, first['record'])
            self.assertEqual(self.submit(ann, SHIP, 'O2', status='2')[0], 409)   # another object
            status, ship = self.submit(ann, SHIP, 'O1', status='2')
            self.assertEqual(status, 200, ship)
            self.approve(bob, ship['record'])
            status, body = self.submit(ann, SHIP_ONCE, 'O1', status='0')
            self.assertEqual(status, 409, body)
            self.assertIn(SHIP['name'], body['error'])
            self.assertEqual(self.submit(ann, SHIP_ONCE, 'O4', status='2')[0], 200)   # not shipped yet
            # the undo of Set amount, approved: Ship's order no longer holds on O1
            status, undo = ann.post('/api/workspace/actions/undo', {'id': first['record'], 'reason': 'wrong'})
            self.assertEqual(status, 200, undo)
            self.approve(bob, undo['record'])
            status, body = self.submit(ann, SHIP, 'O1', status='0')
            self.assertEqual(status, 409, body)
            self.assertIn(SET_AMOUNT['name'], body['error'])
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                lines = [json.loads(a) for (a,) in conn.execute("SELECT after_json FROM log WHERE element_id = 'objaction:Ship' AND change = 'action_refused'")]
            finally:
                conn.close()
            self.assertEqual(len(lines), 4)

    def test_a_notice_keeps_its_property_conditions_and_takes_no_order(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann = team['ann']
            notify = {'action': SET_AMOUNT['name'], 'recipients': [{'kind': 'people', 'user_ids': [1]}], 'channel': 'in_app'}
            status, body = ann.post('/api/workspace/actions/notify', {**notify, 'conditions': [{'column': 'region', 'op': 'eq', 'value': 'south'}]}, **EN)
            self.assertEqual(status, 200, body)
            said = ann.get('/api/workspace/actions/' + quote(SET_AMOUNT['name']), **EN)[1]['notify']['conditions']
            self.assertEqual(said, [{'column': 'region', 'op': 'eq', 'value': 'south'}])
            status, body = ann.post('/api/workspace/actions/notify', {**notify, 'conditions': [{'op': 'after', 'action': SHIP['name']}]}, **EN)
            self.assertEqual(status, 400, body)   # the order between actions is the action's, not its notice's

    def test_the_order_is_checked_again_inside_the_approval_write_and_a_moved_one_writes_nothing(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['admin']
            status, once = self.submit(ann, SHIP_ONCE, 'O1', status='2')
            self.assertEqual(status, 200, once)
            # an approval of Ship on O1 lands in between without moving the data (as an approval racing this one would, before its version lands)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                version = current_dataset(conn, 'orders')['version']
                conn.execute("INSERT INTO action_record(action_id, action_version, type_id, dataset, dataset_version, key_json, before_json, after_json, reason, state, submitted_by,"
                             " submitted_at, op) VALUES ('objaction:Ship', 1, 'objtype:order', 'orders', ?, ?, '{}', '{}', 'race', 'approved', 'ann', ?, 'edit')",
                             (version, json.dumps({'order_id': 'O1'}), now_text()))
            finally:
                conn.close()
            status, body = bob.post('/api/workspace/actions/decide', {'id': once['record'], 'decision': 'approve'}, **EN)
            self.assertEqual((status, body.get('state')), (200, 'needs_look'), body)
            self.assertIn(SHIP['name'], body['why'])
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                self.assertEqual(current_dataset(conn, 'orders')['version'], version)
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()
