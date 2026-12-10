"""Idempotency of a batch submit (card actions-on-sets 2.4): an idempotency_key (at most 64 characters) is unique per submitter and token. The same key with
the same request replays: the batch made the first time comes back with replayed: true and nothing new is written. The same key with another request is a
409 idempotency_conflict. A key is the submitter's own: another person's same key makes their own batch. A re-run after needs another look, in mode 'each',
skips the objects already changed (nothing_to_change)."""
import unittest

from tests.test_action_batch import BATCH, NORTH, BatchCase, one
from tests.test_row_rule_leaks_undo import EN, SET_AMOUNT


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(IdempotencyTests(name) for name in vars(IdempotencyTests) if name.startswith('test_'))


class IdempotencyTests(BatchCase):
    def counts(self, out):
        return [self.rows(out, f'SELECT COUNT(*) FROM {table}')[0][0] for table in ('action_batch', 'action_record', 'log')]

    def test_the_same_key_and_request_replays_and_writes_nothing_and_another_request_is_a_conflict(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            status, made = self.batch(ann, NORTH, idempotency_key='reprice-north')
            self.assertEqual(status, 200, made)
            self.assertNotIn('replayed', made)
            before = self.counts(out)
            status, again = self.batch(ann, NORTH, idempotency_key='reprice-north')
            self.assertEqual(status, 200, again)
            self.assertEqual((again['id'], again['replayed']), (made['id'], True))
            self.assertEqual(self.counts(out), before)
            status, other = ann.post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': NORTH, 'params': {'amount': '600'}, 'reason': 'repriced', 'mode': 'all',
                                             'idempotency_key': 'reprice-north'}, **EN)
            self.assertEqual((status, other.get('code')), (409, 'idempotency_conflict'), other)
            self.assertEqual(self.counts(out)[:2], before[:2])
            status, mine = self.batch(team['lim'], one('O1'), idempotency_key='reprice-north')   # another person's key is their own
            self.assertEqual(status, 200, mine)
            self.assertNotEqual(mine['id'], made['id'])
            self.assertEqual(self.batch(ann, NORTH, idempotency_key='x' * 65)[0], 400)
            # a replay after the batch was decided gives it back as it is now
            self.assertEqual(self.decide(admin, made['id'])[1]['state'], 'approved')
            status, late = self.batch(ann, NORTH, idempotency_key='reprice-north')
            self.assertEqual((status, late['state'], late['replayed']), (200, 'approved', True), late)

    def test_a_rerun_in_each_mode_skips_the_objects_already_changed(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            status, first = self.batch(ann, one('O1'))
            self.assertEqual(self.decide(admin, first['id'])[1]['state'], 'approved')
            status, rerun = self.batch(ann, NORTH, mode='each')
            self.assertEqual(status, 200, rerun)
            self.assertEqual(sorted(o['key']['order_id'] for o in rerun['objects']), ['O2', 'O4'])
            self.assertEqual(rerun['skipped'], [{'key': {'order_id': 'O1'}, 'code': 'nothing_to_change'}])


if __name__ == '__main__':
    unittest.main()
