"""G6.2 step 1: the workspace file is in write-ahead-log mode. A long read no longer holds up a commit (the load baseline saw commits wait 23-26 s of the
30 s timeout behind readers), the reader keeps the version it began on, every commit is still synced before it is answered, and a copy made the way the
service makes one holds every committed row, -wal and -shm being private like the file."""
import os
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path

from ontology_poc_generator.workspace_store import dataset_records, import_records, open_workspace


class WriteAheadLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'workspace.sqlite'

    def open(self):
        conn = open_workspace(self.path)
        self.addCleanup(conn.close)
        return conn

    def test_the_file_is_in_wal_mode_and_commits_stay_synced(self):
        conn = self.open()
        self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
        self.assertEqual(conn.execute('PRAGMA synchronous').fetchone()[0], 2)   # FULL: a commit is on disk before it is answered

    def test_a_long_read_does_not_hold_up_a_commit_and_keeps_its_version(self):
        writer, reader = self.open(), self.open()
        import_records(writer, 'orders', [{'id': str(i)} for i in range(5)], 'test', 'sha-1')
        reader.execute('BEGIN')
        self.assertEqual(reader.execute('SELECT COUNT(*) FROM dataset').fetchone()[0], 1)   # the read transaction holds its snapshot from here
        writer.execute('PRAGMA busy_timeout = 300')
        import_records(writer, 'orders', [{'id': str(i)} for i in range(6)], 'test', 'sha-2')   # BEGIN IMMEDIATE ... COMMIT while the read is open
        self.assertEqual(reader.execute('SELECT COUNT(*) FROM dataset').fetchone()[0], 1)
        reader.execute('COMMIT')
        self.assertEqual(reader.execute('SELECT COUNT(*) FROM dataset').fetchone()[0], 2)

    def test_writers_still_go_one_at_a_time(self):
        first, second = self.open(), self.open()
        first.execute('BEGIN IMMEDIATE')
        second.execute('PRAGMA busy_timeout = 100')
        with self.assertRaises(sqlite3.OperationalError):
            second.execute('BEGIN IMMEDIATE')
        first.execute('ROLLBACK')

    def test_a_copy_made_with_backup_holds_what_the_log_holds_and_the_log_is_private(self):
        conn = self.open()
        import_records(conn, 'orders', [{'id': str(i)} for i in range(7)], 'test', 'sha-1')
        for suffix in ('-wal', '-shm'):
            side = Path(str(self.path) + suffix)
            self.assertTrue(side.exists(), suffix)
            self.assertEqual(stat.S_IMODE(side.stat().st_mode), 0o600, suffix)
        copy = Path(self.tmp.name) / 'copy.sqlite'
        source, target = sqlite3.connect(str(self.path)), sqlite3.connect(str(copy))   # as upload_preview and dbt_import copy the file
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        copied = open_workspace(copy)
        try:
            self.assertEqual(copied.execute('SELECT rows_stored FROM dataset').fetchone()[0], 7)
        finally:
            copied.close()

    def test_a_file_made_in_rollback_mode_is_switched_when_it_is_opened(self):
        old = sqlite3.connect(str(self.path))
        old.execute('PRAGMA journal_mode = DELETE')
        old.execute('CREATE TABLE before_wal (x)')
        old.commit()
        old.close()
        self.assertEqual(self.open().execute('PRAGMA journal_mode').fetchone()[0], 'wal')
        self.assertFalse(os.path.exists(str(self.path) + '-journal'))



class RowsInFewSteps(unittest.TestCase):
    """dataset_records hands Python a dataset in a few large values, not one SQLite step per row: under the GIL every step lets go of it and takes it
    back, and 10 threads reading 100,000 rows each that way took 29 s against 2.4 s (G6.2). The rows are the ones a step per row reads."""

    class Counting:
        def __init__(self, conn):
            self.conn, self.fetched = conn, 0

        @property
        def in_transaction(self):
            return self.conn.in_transaction

        def execute(self, *args):
            cursor = self.conn.execute(*args)
            outer = self

            class Rows:
                description = cursor.description

                def __iter__(self):
                    for row in cursor:
                        outer.fetched += 1
                        yield row

                def fetchone(self):
                    outer.fetched += 1
                    return cursor.fetchone()

                def fetchall(self):
                    got = cursor.fetchall()
                    outer.fetched += len(got)
                    return got
            return Rows()

    def test_a_large_dataset_comes_back_in_few_steps_with_every_value_as_stored(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        conn = open_workspace(Path(tmp.name) / 'workspace.sqlite')
        self.addCleanup(conn.close)
        odd = ['', ' ', None, 'a"b', 'back\\slash', 'line\nbreak', 'tab\t', '\u0001', '日本', '1e3', '007', '-0', 'ﬀ', '\U0001f600', 'null', '[1]', 'x' * 3000]
        records = [{'id': str(i), 'v': odd[i % len(odd)], 'w': odd[(i * 7) % len(odd)], 'rowid': str(-i)} for i in range(12001)]
        import_records(conn, 'big', records, 'test', 'sha-1')
        dataset = dict(zip(('id', 'table_name'), conn.execute('SELECT id, table_name FROM dataset').fetchone()))
        name = '"' + dataset['table_name'].replace('"', '""') + '"'
        conn.execute(f'DELETE FROM {name} WHERE id IN (?, ?)', ('5', '9000'))   # rows taken out: the order is still the stored one
        counting = self.Counting(conn)
        got = dataset_records(counting, dataset)
        cursor = conn.execute(f'SELECT * FROM {name} ORDER BY _rowid_')
        names = [c[0] for c in cursor.description]
        self.assertEqual(got, [dict(zip(names, row)) for row in cursor])
        self.assertEqual(len(got), 11999)
        self.assertLess(counting.fetched, 20)



class NoCollectorWhileBuilding(unittest.TestCase):
    """Python's cycle collector, run again and again while a graph of 500,000 rows is built (every new tuple and set counts towards the next run), took
    60% of the build (3.5 s against 1.4 s with it held off, G6.2). Nothing the build makes is a cycle to collect: it is held off while a graph is built and
    while a dataset is read, and runs as before once no thread is doing either."""

    def test_the_collector_does_not_run_while_a_graph_is_built_and_is_back_after(self):
        import gc
        from ontology_poc_generator.public_ontology import build_graph
        records = [{'id': str(i), 'cust': str(i % 50), 'x': str(i * 3)} for i in range(60000)]
        ontology = {'object_types': [{'key': 'order', 'label': 'Order', 'populated_from': [{'source': 'orders', 'identity': {'id': 'id'}}], 'attributes': [{'source': 'orders', 'path': 'x'}]},
                                     {'key': 'customer', 'label': 'Customer', 'populated_from': [{'source': 'orders', 'identity': {'id': 'cust'}}], 'attributes': []}],
                    'relations': [{'key': 'oc', 'from': 'order', 'to': 'customer', 'source': 'orders', 'to_identity': {'id': 'cust'}}]}
        bundle = {'sources': {'orders': {'records': records, 'requests': []}}, 'exact_keys': True}
        runs = []
        collected = lambda phase, info: runs.append(1) if phase == 'start' else None
        gc.callbacks.append(collected)
        try:
            graph = build_graph(ontology, bundle)
        finally:
            gc.callbacks.remove(collected)
        self.assertEqual(len(graph['edges']['oc']), 60000)
        self.assertEqual(runs, [])
        self.assertTrue(gc.isenabled())


if __name__ == '__main__':
    unittest.main()
