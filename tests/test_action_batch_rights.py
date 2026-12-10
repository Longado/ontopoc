"""A custom role that withdrew decide_actions approves and rejects no batch (action_batches), as it decides no single record: refused 403 `role`, and nothing of
the decision is written (no version, no state, no decider)."""
import unittest
from unittest import mock

from ontology_poc_generator import auth_http

from tests.test_action_batch import NORTH, BatchCase
from tests.test_row_rule_leaks_undo import EN, SET_AMOUNT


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

    def test_past_the_gate_the_batch_writers_refuse_the_role_themselves_and_leave_the_batch_as_it_was(self):
        """With the route's capability not asked at the gate (as a route that names none would be), the approval and the rejection still refuse inside their
        write, and a refusal of the person is not a failed write: the batch is not sent to needs another look."""
        with self.service() as (base, out):
            team = self.ready(base)
            ann, lim, admin = team['ann'], team['lim'], team['admin']
            caps = admin.get('/api/users/roles')[1]['caps']['builder']
            status, made = admin.post('/api/users/roles', {'name': 'Builder (no decide)', 'base': 'builder', 'caps': [c for c in caps if c != 'decide_actions']})
            self.assertEqual(status, 200, made)
            self.assertEqual(admin.post('/api/users/update', {'id': self.ids['lim'], 'custom_role': made['role']['id']})[0], 200)
            status, batch = self.batch(ann, NORTH)
            self.assertEqual(status, 200, batch)
            before = self.orders(out)
            with mock.patch.object(auth_http, 'route_cap', lambda method, path: None):
                for decision in ('approve', 'reject'):
                    status, body = self.decide(lim, batch['id'], decision)
                    self.assertEqual((status, body.get('code')), (403, 'role'), (decision, body))
            self.assertEqual(self.orders(out), before)
            self.assertEqual(self.rows(out, 'SELECT state, decided_by FROM action_batch WHERE id = ?', batch['id']), [('pending', None)])
            self.assertEqual(self.rows(out, 'SELECT DISTINCT state, decided_by FROM action_record WHERE batch_id = ?', batch['id']), [('pending', None)])

    def test_past_the_gate_a_single_approval_and_rejection_refuse_the_role_and_leave_the_record_pending(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, lim, admin = team['ann'], team['lim'], team['admin']
            caps = admin.get('/api/users/roles')[1]['caps']['builder']
            status, made = admin.post('/api/users/roles', {'name': 'Builder (no decide)', 'base': 'builder', 'caps': [c for c in caps if c != 'decide_actions']})
            self.assertEqual(status, 200, made)
            self.assertEqual(admin.post('/api/users/update', {'id': self.ids['lim'], 'custom_role': made['role']['id']})[0], 200)
            status, record = ann.post('/api/workspace/actions/submit', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O1'}, 'params': {'amount': '500'}, 'reason': 'repriced'}, **EN)
            self.assertEqual(status, 200, record)
            before = self.orders(out)
            with mock.patch.object(auth_http, 'route_cap', lambda method, path: None):
                for decision in ('approve', 'reject'):
                    status, body = lim.post('/api/workspace/actions/decide', {'id': record['record'], 'decision': decision}, **EN)
                    self.assertEqual((status, body.get('code')), (403, 'role'), (decision, body))
            self.assertEqual(self.orders(out), before)
            self.assertEqual(self.rows(out, 'SELECT state, decided_by FROM action_record WHERE id = ?', record['record']), [('pending', None)])


if __name__ == '__main__':
    unittest.main()
