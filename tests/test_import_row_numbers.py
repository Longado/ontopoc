"""Every dataset table an import makes numbers its rows 1..n with no gap (G6 step 4, from the security review of the row-number fix): a streamed pull, a staged
upload above the old caps, each with the copy made whole or in pieces, and the import after one that failed part way through its copy. Readers on main still
take a row's number for its place, so a gap would move rows under them. An aborted import leaves no dataset table at all, and the tables already there keep
their numbers."""
import io
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import company_sources, import_staging, workspace_datasets, workspace_sources, workspace_store
from ontology_poc_generator.source_connect import FETCH_ROWS
from tests.test_import_limits import environment
from tests.test_streaming_pull import MIXED, Fixture, Rows, mixed


def numbers(conn) -> dict:
    """{table: (rows, lowest number, highest number)} for every dataset table of the workspace."""
    found = {}
    for (table,) in conn.execute('SELECT table_name FROM dataset ORDER BY id'):
        quoted = workspace_store._quote(table)
        found[table] = conn.execute(f'SELECT COUNT(*), MIN({workspace_store.table_row(conn, quoted)}), MAX({workspace_store.table_row(conn, quoted)}) '
                                    f'FROM {quoted}').fetchone()
    return found


class GaplessTests(Fixture):
    BASE: dict = {}   # settings every import of the class runs with

    def settings(self, copy_rows):
        return environment(**self.BASE, ONTOPOC_IMPORT_COPY_ROWS=copy_rows)

    def assertGapless(self, rows_of_current=None):
        tables = numbers(self.conn)
        self.assertTrue(tables)
        for table, (count, low, high) in tables.items():
            self.assertEqual((low, high), (1, count) if count else (None, None), table)
        if rows_of_current is not None:
            current = workspace_store.current_dataset(self.conn, 't')['table_name']
            self.assertEqual(tables[current][0], rows_of_current)
        return tables

    def fail_on_piece(self, piece):
        """The copy's INSERT of this piece (counted from 1) fails inside its write, as a full disk would."""
        made = import_staging.Staged._select
        calls = []

        def select(staged, after=None, step=0):
            if step:
                calls.append(after)
                if len(calls) == piece:
                    return 'SELECT no_such_column FROM ontopoc_staged.rows'
            return made(staged, after, step)
        return mock.patch.object(import_staging.Staged, '_select', select)

    def test_a_pull_whole_or_in_pieces_numbers_its_rows_from_one_without_a_gap(self):
        for copy_rows in ('0', '700', '1'):
            with self.subTest(copy_rows=copy_rows), self.settings(copy_rows):
                n = FETCH_ROWS + 50 if copy_rows != '1' else 40
                self.assertEqual(self.pull(Rows(MIXED, list(mixed(n))))['status'], 'success')
                self.assertGapless(n)

    def test_a_copy_that_fails_part_way_leaves_no_table_and_the_next_import_has_no_gap(self):
        self.assertEqual(self.pull(Rows(MIXED, list(mixed(30))))['status'], 'success')
        before = self.assertGapless(30)
        with self.settings('100'):
            with self.fail_on_piece(3):
                self.assertEqual(self.pull(Rows(MIXED, list(mixed(500))))['status'], 'failed')
            self.assertEqual(numbers(self.conn), before)
            self.assertEqual([n for (n,) in self.conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ontopoc_staged%'")], [])
            with mock.patch.object(workspace_sources, 'apply_upload', side_effect=sqlite3.OperationalError('disk I/O error')):   # copied whole, then the write fails
                self.assertEqual(self.pull(Rows(MIXED, list(mixed(500))))['status'], 'failed')
            self.assertEqual(numbers(self.conn), before)
            self.assertEqual(self.pull(Rows(MIXED, list(mixed(500))))['status'], 'success')
        self.assertGapless(500)


class GaplessUploadTests(GaplessTests):
    """The same for a staged CSV above the old caps (written from the staging file)."""

    BASE = {'ONTOPOC_UPLOAD_MAX_CELLS': '10000000'}

    def setUp(self):
        super().setUp()
        for patcher in (mock.patch.object(company_sources, 'MAX_CELLS', 100), environment(**self.BASE)):
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)

    def upload(self, n, mode=None):
        data = ('k,a,b\n' + ''.join(f'K{i},{i % 7},v{i}\n' for i in range(n))).encode()
        staged = workspace_datasets.stage_file(self.conn, io.BytesIO(data), len(data), 't.csv', None)['staged']
        part = {'staged': staged, **({'target': 't', 'mode': mode} if mode else {})}
        return workspace_datasets.upload(self.conn, [part], 'ann', None)

    def test_a_pull_whole_or_in_pieces_numbers_its_rows_from_one_without_a_gap(self):
        for copy_rows in ('0', '70', '1'):
            with self.subTest(copy_rows=copy_rows), self.settings(copy_rows):
                n = 300 if copy_rows != '1' else 40
                self.upload(n, 'overwrite' if numbers(self.conn) and copy_rows != '0' else None)
                self.assertGapless(n)

    def test_a_copy_that_fails_part_way_leaves_no_table_and_the_next_import_has_no_gap(self):
        with self.settings('0'):
            self.upload(300)
        before = self.assertGapless(300)
        with self.settings('100'):
            with self.fail_on_piece(2), self.assertRaises(sqlite3.OperationalError):
                self.upload(500, 'overwrite')
            self.assertEqual(numbers(self.conn), before)
            self.assertEqual([n for (n,) in self.conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ontopoc_staged%'")], [])
            self.upload(500, 'overwrite')
        self.assertGapless(500)


if __name__ == '__main__':
    unittest.main()
