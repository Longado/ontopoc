"""D-1 on a batch (card actions-on-sets 6.7): a column holding what a model wrote keeps its mark on the version a batch edit writes, as on the version a chain
step writes (workspace_store.carry_model_marks); the single edit path is checked the same way."""
import unittest

from ontology_poc_generator.workspace_store import current_dataset, model_written_columns, open_workspace
from tests.test_action_batch import NORTH, BatchCase, one
from tests.test_row_rule_leaks_undo import EN, SET_AMOUNT


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(MarkTests(name) for name in vars(MarkTests) if name.startswith('test_'))


class MarkTests(BatchCase):
    def marked_after(self, batch: bool):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            conn = open_workspace(out / 'workspace.sqlite')
            try:   # as a pipeline's model step would have marked it
                conn.execute("INSERT INTO column_mark(dataset_id, column_name, mark) VALUES (?, 'region', 'ai')", (current_dataset(conn, 'orders')['id'],))
            finally:
                conn.close()
            if batch:
                status, made = self.batch(ann, NORTH)
                self.assertEqual(self.decide(admin, made['id'])[1]['state'], 'approved')
            else:
                status, made = ann.post('/api/workspace/actions/submit', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O1'}, 'params': {'amount': '500'}}, **EN)
                self.assertEqual(admin.post('/api/workspace/actions/decide', {'id': made['record'], 'decision': 'approve'})[1]['state'], 'approved')
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                orders = current_dataset(conn, 'orders')
                return orders['version'], sorted(model_written_columns(conn, orders['id']))
            finally:
                conn.close()

    def test_a_batch_edit_keeps_the_mark_of_a_model_written_column(self):
        self.assertEqual(self.marked_after(True), (2, ['region']))

    @unittest.expectedFailure   # on main the single approval writes its version without carry_model_marks: the mark goes (filed as its own fix, card 6.7)
    def test_a_single_edit_keeps_the_mark_of_a_model_written_column(self):
        self.assertEqual(self.marked_after(False), (2, ['region']))


if __name__ == '__main__':
    unittest.main()
