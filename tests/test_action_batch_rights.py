"""A custom role that withdrew decide_actions approves and rejects no batch (action_batches), as it decides no single record: refused 403 `role`, and nothing of
the decision is written (no version, no state, no decider)."""
import unittest

from tests.test_action_batch import NORTH, BatchCase
from tests.test_row_rule_leaks_undo import EN


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(RoleTests(name) for name in vars(RoleTests) if name.startswith('test_'))


class RoleTests(BatchCase):
    def test_a_role_without_decide_actions_neither_approves_nor_rejects_a_batch(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, lim, admin = team['ann'], team['lim'], team['admin']
            caps = admin.get('/api/users/roles')[1]['caps']['builder']
            status, made = admin.post('/api/users/roles', {'name': 'Builder (no decide)', 'base': 'builder', 'caps': [c for c in caps if c != 'decide_actions']})
            self.assertEqual(status, 200, made)
            self.assertEqual(admin.post('/api/users/update', {'id': self.ids['lim'], 'custom_role': made['role']['id']})[0], 200)
            status, batch = self.batch(ann, NORTH)   # lim reads every north order
            self.assertEqual(status, 200, batch)
            before = self.orders(out)
            for decision in ('approve', 'reject'):
                status, body = self.decide(lim, batch['id'], decision)
                self.assertEqual((status, body.get('code')), (403, 'role'), (decision, body))
            self.assertEqual(self.orders(out), before)
            self.assertEqual(self.rows(out, 'SELECT state, decided_by FROM action_batch WHERE id = ?', batch['id']), [('pending', None)])
            self.assertEqual(self.rows(out, 'SELECT DISTINCT state, decided_by FROM action_record WHERE batch_id = ?', batch['id']), [('pending', None)])


if __name__ == '__main__':
    unittest.main()
