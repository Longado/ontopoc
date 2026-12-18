"""The import limits are settings (import_limits, G6 step 4): unset, each is today's constant; set, the service uses the value; an unusable value is not used. An
admin reads the values with their settings on the readiness answer, anyone signed in the values only."""
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from ontology_poc_generator import company_sources, import_limits, readiness, source_connect, workspace_sources
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_sources import COLUMNS, FakeDb, orders

NAMES = ('ONTOPOC_UPLOAD_MAX_BYTES', 'ONTOPOC_UPLOAD_MAX_CELLS', 'ONTOPOC_PULL_MAX_ROWS', 'ONTOPOC_PULL_MAX_BYTES', 'ONTOPOC_STATEMENT_SECONDS', 'ONTOPOC_IMPORT_COPY_ROWS')


def environment(**given):
    """os.environ with none of the settings but `given`; the settings are read again at the next use, and once more after."""
    clean = {k: v for k, v in os.environ.items() if k not in NAMES}
    patcher = mock.patch.dict(os.environ, {**clean, **given}, clear=True)

    class Scope:
        def __enter__(self):
            patcher.start()
            import_limits.reset()

        def __exit__(self, *exc):
            patcher.stop()
            import_limits.reset()
    return Scope()


class PullFixture:
    """A workspace in a temporary directory with one PostgreSQL source whose connection is `self.db` (the fake of test_sources)."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conn = open_workspace(self.tmp / 'workspace.sqlite')
        self.addCleanup(self.conn.close)
        self.db = FakeDb({'orders': (COLUMNS, orders())})
        for patcher in (mock.patch.dict(source_connect.OPENERS, {'postgresql': lambda *a, **k: self.db}),
                        mock.patch.dict(source_connect.DRIVERS, {'postgresql': ('json', 'pg8000')})):
            patcher.start()
            self.addCleanup(patcher.stop)
        workspace_sources.create_source(self.conn, {'name': 'shop', 'kind': 'postgresql', 'host': 'localhost', 'port': 15432, 'database': 'd', 'username': 'u',
                                                    'password': 'pw'}, 'admin')
        self.lock = threading.Lock()

    def pull(self, table='orders', dataset='orders', mode='overwrite'):
        return workspace_sources.refresh_table(self.conn, workspace_sources._row(self.conn, 'shop'), table, dataset, mode, None, 'ann', 'manual', self.lock)


class DefaultsTests(unittest.TestCase):
    def test_unset_each_limit_is_today_s_constant(self):
        with environment():
            self.assertEqual(import_limits.upload_max_bytes(), company_sources.MAX_BYTES)
            self.assertEqual(import_limits.upload_max_cells(), company_sources.MAX_CELLS)
            self.assertEqual(import_limits.pull_max_rows(), source_connect.MAX_PULL_ROWS)
            self.assertEqual(import_limits.pull_max_bytes(), source_connect.MAX_PULL_BYTES)
            self.assertEqual(import_limits.statement_seconds(), source_connect.STATEMENT_SECONDS)
            self.assertEqual(import_limits.copy_rows(), 100_000)   # measured: a concurrent write waits less behind a large copy in pieces (g6-import RESULT)
        self.assertEqual((company_sources.MAX_BYTES, company_sources.MAX_CELLS, source_connect.MAX_PULL_ROWS, source_connect.MAX_PULL_BYTES, source_connect.STATEMENT_SECONDS),
                         (10 * 1024 * 1024, 1_000_000, 500_000, 200 * 1024 * 1024, 60))   # today's caps (D39 undecided: the defaults stay)

    def test_a_patched_constant_moves_the_default(self):
        with environment(), mock.patch.object(source_connect, 'MAX_PULL_ROWS', 7):
            self.assertEqual(import_limits.pull_max_rows(), 7)

    def test_a_set_value_is_used_and_an_unusable_one_is_not(self):
        with environment(ONTOPOC_PULL_MAX_ROWS='5_000_000', ONTOPOC_UPLOAD_MAX_CELLS='20000000', ONTOPOC_STATEMENT_SECONDS='600', ONTOPOC_IMPORT_COPY_ROWS='100000'):
            self.assertEqual((import_limits.pull_max_rows(), import_limits.upload_max_cells(), import_limits.statement_seconds(), import_limits.copy_rows()),
                             (5_000_000, 20_000_000, 600, 100_000))
        with environment(ONTOPOC_PULL_MAX_ROWS='lots', ONTOPOC_UPLOAD_MAX_BYTES='0', ONTOPOC_STATEMENT_SECONDS='-5', ONTOPOC_IMPORT_COPY_ROWS='1.5'):
            with self.assertLogs('ontology_poc_generator.import_limits', 'WARNING'):
                self.assertEqual(import_limits.pull_max_rows(), source_connect.MAX_PULL_ROWS)
            self.assertEqual((import_limits.upload_max_bytes(), import_limits.statement_seconds(), import_limits.copy_rows()),
                             (company_sources.MAX_BYTES, source_connect.STATEMENT_SECONDS, 100_000))


class ReadinessTests(unittest.TestCase):
    def test_an_admin_reads_each_limit_with_its_setting_and_others_read_the_values_only(self):
        with tempfile.TemporaryDirectory() as tmp, environment(ONTOPOC_PULL_MAX_ROWS='5000000'):
            conn = open_workspace(Path(tmp) / 'workspace.sqlite')
            try:
                admin = readiness.report(conn, {'id': 1, 'role': 'admin'}, None)['limits']
                builder = readiness.report(conn, {'id': 2, 'role': 'builder'}, None)['limits']
            finally:
                conn.close()
        self.assertEqual(admin['pull_max_rows'], {'value': 5_000_000, 'default': 500_000, 'setting': 'ONTOPOC_PULL_MAX_ROWS'})
        self.assertEqual(admin['upload_max_cells'], {'value': 1_000_000, 'default': 1_000_000, 'setting': 'ONTOPOC_UPLOAD_MAX_CELLS'})
        self.assertEqual(builder['pull_max_rows'], 5_000_000)
        self.assertEqual(builder['upload_max_bytes'], 10 * 1024 * 1024)
        self.assertNotIn('ONTOPOC', str(builder))


class PullSettingTests(PullFixture, unittest.TestCase):
    def test_a_pull_past_the_set_row_limit_is_refused_and_within_it_is_written(self):
        with environment(ONTOPOC_PULL_MAX_ROWS='11'):
            run = self.pull()
        self.assertEqual(run['status'], 'failed')
        self.assertIn('11', run['error'])
        with environment(ONTOPOC_PULL_MAX_ROWS='12'):
            self.assertEqual(self.pull()['status'], 'success')

    def test_the_statement_time_limit_setting_reaches_the_database(self):
        statements = []

        class Raw:
            autocommit = False

            def cursor(self, *a):
                class Cursor:
                    description = None

                    def execute(self, sql):
                        statements.append(sql)

                    def close(self):
                        pass
                return Cursor()
        with environment(ONTOPOC_STATEMENT_SECONDS='600'), mock.patch.object(source_connect, '_driver', return_value=mock.Mock(connect=lambda **k: Raw())), \
                mock.patch.object(source_connect, '_dial', return_value=object()):
            source_connect.Postgres.open('db.example.com', '10.0.0.5', 5432, 'd', 'u', 'p', 'none')
        self.assertIn('SET statement_timeout = 600000', statements)


if __name__ == '__main__':
    unittest.main()
