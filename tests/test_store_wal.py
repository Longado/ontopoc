"""G6.2 step 1: the workspace file is in write-ahead-log mode. A long read no longer holds up a commit (the load baseline saw commits wait 23-26 s of the
30 s timeout behind readers), the reader keeps the version it began on, every commit is still synced before it is answered, and a copy made the way the
service makes one holds every committed row, -wal and -shm being private like the file."""
import json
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



class SQLiteItNeeds(unittest.TestCase):
    """What the store's SQL needs of SQLite: window functions (3.25), row values (3.15) and the JSON functions (built in from 3.38; Debian's builds have them
    earlier). `->` and `->>` (3.38) are not used, so an older SQLite with JSON still reads every page; this fails, naming the version, where one is missing."""

    def test_the_sqlite_here_has_what_the_store_uses(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        version = sqlite3.sqlite_version
        self.assertGreaterEqual(sqlite3.sqlite_version_info, (3, 25, 0), f'SQLite {version} is older than 3.25: no window functions')
        for sql in ("SELECT ROW_NUMBER() OVER (ORDER BY 1)", "SELECT (1, 2) IN (VALUES (1, 2))", "SELECT json_extract(value, '$[0]') FROM json_each('[[1]]')",
                    "SELECT json_group_array(json(json_array(1, 'a', NULL)))", "SELECT instr(CAST('a' AS BLOB), x'00')"):
            try:
                conn.execute(sql).fetchall()
            except sqlite3.Error as exc:
                self.fail(f'SQLite {version} cannot run {sql}: {exc}')
        self.assertEqual(conn.execute("SELECT instr(?, char(0)), instr(?, char(0))", ('ab\x00c', 'abc')).fetchone(), (3, 0), f'SQLite {version} does not find a NUL inside a text')
        # a NUL inside a text goes through JSON both ways whole (dataset_records, the explorer's key lists)
        both = conn.execute("SELECT json_extract(value, '$[0]'), json_group_array(json(json_array(?))) FROM json_each(?)", ('a\x00b', '[["a\\u0000b"]]')).fetchone()
        self.assertEqual((both[0], json.loads(both[1])), ('a\x00b', [['a\x00b']]), f'SQLite {version} cuts a text at a NUL in JSON')

    def test_no_sql_in_the_package_uses_the_json_arrows(self):
        import ontology_poc_generator
        package = Path(ontology_poc_generator.__file__).parent
        found = [f'{p.name}:{n}' for p in sorted(package.glob('*.py')) for n, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1) if ' ->> ' in line or " -> '$" in line]
        self.assertEqual(found, [], 'SQLite before 3.38 has no -> or ->>: use json_extract')


if __name__ == '__main__':
    unittest.main()
