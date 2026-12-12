"""Findings of the full-diff review of #217 (parts 2 to 8), each checked with a failing test before its fix."""
import json
import unittest

from tests.test_action_batch import BATCH, EVERY, BatchCase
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


if __name__ == '__main__':
    unittest.main()
