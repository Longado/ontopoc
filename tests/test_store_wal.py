"""G6.2 step 1: the workspace file is in write-ahead-log mode. A long read no longer holds up a commit (the load baseline saw commits wait 23-26 s of the
30 s timeout behind readers), the reader keeps the version it began on, every commit is still synced before it is answered, and a copy made the way the
service makes one holds every committed row, -wal and -shm being private like the file."""
import os
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path

from ontology_poc_generator.workspace_store import import_records, open_workspace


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


if __name__ == '__main__':
    unittest.main()
