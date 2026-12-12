"""Findings of the full-diff review of #217 (parts 2 to 8), each checked with a failing test before its fix."""
import json
import unittest

import json

from ontology_poc_generator.workspace_store import open_workspace
from tests.test_action_batch import BATCH, EVERY, BatchCase
from tests.test_row_rule_leaks import ORDERS
from tests.test_agent_action_requests import PROFILE, bearer
from tests.test_row_rule_leaks_undo import SET_AMOUNT


class ProfileScopeTests(BatchCase):
    def test_2_2_a_batch_through_a_profile_may_not_read_through_a_type_outside_its_scope(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            made = ann.post('/api/workspace/profiles', PROFILE)[1]
            self.assertEqual(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            token = ann.post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]['token']
            agent = ann.__class__(base)
            through = {'type': 'order', 'filters': [], 'pivot': {'relation': 'order_customer', 'side': 'to', 'source': {'type': 'customer', 'filters': []}}}
            status, body = agent.post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': through, 'params': {'amount': '500'}, 'reason': 'agent', 'profile': 'desk'}, **bearer(token))
            self.assertEqual((status, body.get('code')), (403, 'profile_scope'), body)
            wide = {**PROFILE, 'english_name': 'wide', 'scope': {'types': ['order', 'customer'], 'relations': ['order_customer']}}
            made = ann.post('/api/workspace/profiles', wide)[1]
            self.assertEqual(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            status, body = agent.post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': through, 'params': {'amount': '500'}, 'reason': 'agent', 'profile': 'wide'}, **bearer(token))
            self.assertEqual(status, 200, body)
            status, body = agent.post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': EVERY, 'params': {'amount': '500'}, 'reason': 'agent', 'profile': 'desk'}, **bearer(token))
            self.assertEqual(status, 200, body)


class HeldTests(BatchCase):
    def confirmed_again(self, out):
        """A duplicate key sends the model to another look; these tests are about what the approval says, so put it back as it was confirmed."""
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            conn.execute("UPDATE element_state SET state = 'confirmed' WHERE state = 'needs_look'")
        finally:
            conn.close()

    def test_2_5_a_held_batch_is_logged_against_the_object_that_held_it(self):
        rows = [*ORDERS, {'order_id': 'O2', 'customer_id': 'C5', 'region': 'south', 'amount': '77', 'status': '0', 'placed': '2026-01-02'}]
        with self.service() as (base, out):
            team = self.ready(base, rows)
            self.assertEqual(team['admin'].post('/api/settings', {'two_person': False})[0], 200)
            self.confirmed_again(out)
            status, made = self.batch(team['lim'], {'type': 'order', 'filters': []})   # her north orders: O1, O2 and O4
            self.assertEqual(status, 200, made)
            second = next(o['record'] for o in made['objects'] if o['key'] == {'order_id': 'O2'})
            status, body = self.decide(team['admin'], made['id'])
            self.assertEqual(status, 409, body)
            held = [json.loads(a) for c, a in self.rows(out, "SELECT change, after_json FROM log WHERE change = 'action_held'")]
            self.assertEqual([h['record'] for h in held], [second])


if __name__ == '__main__':
    unittest.main()
