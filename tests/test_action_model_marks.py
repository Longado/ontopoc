"""D-1 on a single approval: a column holding what a model wrote keeps its mark on the version an approved edit, delete or undo writes, as it does on the version
a chain step writes and on a person's upload (workspace_store.carry_model_marks). Invented data of test_row_rule_leaks: orders O1..O6."""
import unittest

from ontology_poc_generator.workspace_store import current_dataset, model_written_columns, open_workspace
from tests.test_row_rule_leaks_undo import DROP, SET_AMOUNT, UndoTests


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(MarkTests(name) for name in vars(MarkTests) if name.startswith('test_'))


class MarkTests(UndoTests):
    def marked(self, out) -> tuple:
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            orders = current_dataset(conn, 'orders')
            return orders['version'], sorted(model_written_columns(conn, orders['id']))
        finally:
            conn.close()

    def test_an_approved_edit_a_delete_and_an_undo_keep_the_mark_of_a_model_written_column(self):
        with self.service() as (base, out):
            team = self.ready(base)
            conn = open_workspace(out / 'workspace.sqlite')
            try:   # as a pipeline's model step would have marked it
                conn.execute("INSERT INTO column_mark(dataset_id, column_name, mark) VALUES (?, 'region', 'ai')", (current_dataset(conn, 'orders')['id'],))
            finally:
                conn.close()
            self.approved(team, 'admin', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O1'}, 'params': {'amount': '500'}, 'reason': 'repriced'})
            self.assertEqual(self.marked(out), (2, ['region']), 'edit')
            dropped = self.approved(team, 'admin', {'action': DROP['name'], 'key': {'order_id': 'O6'}, 'params': {}, 'reason': 'entered twice'})
            self.assertEqual(self.marked(out), (3, ['region']), 'delete')
            status, undo = team['admin'].post('/api/workspace/actions/undo', {'id': dropped, 'reason': 'not twice'})
            self.assertEqual(status, 200, undo)
            status, decided = team['ann'].post('/api/workspace/actions/decide', {'id': undo['record'], 'decision': 'approve'})
            self.assertEqual((status, decided.get('state')), (200, 'approved'), decided)
            self.assertEqual(self.marked(out), (4, ['region']), 'undo')


if __name__ == '__main__':
    unittest.main()
