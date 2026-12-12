"""A pull is streamed into a staging file and copied into the workspace (G6 step 4): it stores what the in-memory path stores, byte for byte; it is refused on a
capped count before a row is read; it never holds the table in Python; a refusal or an error leaves the workspace as it was; a disk without room is a refusal in
words; above the old cap its write waits for a heavy-work slot; the copy may be made in pieces. The in-memory path (records_of, then plan_upload and apply_upload
with a list) is the oracle: it is what every pull did before."""
import os
import re
import sqlite3
import tempfile
import threading
import tracemalloc
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

from ontology_poc_generator import heavy_work, import_staging, object_actions, source_connect, workspace_sources, workspace_store
from ontology_poc_generator.lang import use
from ontology_poc_generator.source_connect import FETCH_ROWS, SourceError, records_of
from ontology_poc_generator.workspace_store import apply_upload, open_workspace, plan_upload
from tests.test_import_limits import environment


class Rows(source_connect._Sql):
    """A database of one table `t` that hands rows over as a driver does: counted with the capped COUNT, streamed FETCH_ROWS at a time up to the LIMIT the
    SELECT says. `fail_at`: the batch whose turn raises (a dropped connection)."""

    def __init__(self, columns, rows, fail_at=None):
        super().__init__(None, '')
        self.columns, self.rows, self.fail_at = list(columns), list(rows), fail_at
        self.counted, self.selects, self.yielded, self.closed = [], 0, 0, 0

    def _listed(self):
        return [{'name': 't', 'parts': ('t',), 'kind': 'TABLE', 'rows': None}]

    def _quoted(self, parts):
        return parts[0]

    def _within(self, seconds):
        pass

    def _query(self, sql):
        found = re.fullmatch(r'SELECT COUNT\(\*\) FROM \(SELECT 1 FROM t LIMIT (\d+)\) AS counted', sql)
        assert found, sql
        self.counted.append(int(found.group(1)))
        return ['count'], [(min(len(self.rows), int(found.group(1))),)]

    def _batches(self, sql):
        limit = int(re.fullmatch(r'SELECT \* FROM t LIMIT (\d+)', sql).group(1))
        self.selects += 1
        rows = self.rows[:limit]

        def batches():
            try:
                for k, at in enumerate(range(0, len(rows), FETCH_ROWS)):
                    if k == self.fail_at:
                        raise SourceError('the connection dropped')
                    batch = rows[at:at + FETCH_ROWS]
                    self.yielded += len(batch)
                    yield batch
            finally:
                self.closed += 1
        return list(self.columns), batches()

    def close(self):
        pass


class Unsized(Rows):
    """The same database without the capped COUNT (the base class says it cannot count): the stream itself stops at the cap."""

    def count(self, table, cap):
        return None


def mixed(n):
    """`n` rows of every kind of cell a driver hands over: NULL, '', a NUL, decimals, dates and times, booleans, codes with a leading zero, a few repeated values
    (value counts with ties), a month, text with spaces kept."""
    for i in range(n):
        yield (f'K{i:05d}', None if i % 7 == 0 else ('' if i % 11 == 0 else f'v\x00{i % 3}'), Decimal(f'{i}.50'), date(2026, 1, 1) + timedelta(days=i % 40),
               datetime(2026, 3, 1, 8, i % 60, tzinfo=timezone(timedelta(hours=8))), i % 2 == 0, f'{i % 4:03d}', i % 5, f'2026-{i % 12 + 1:02d}', f' x{i % 2} ',
               i * 3)


MIXED = ['key', 'text', 'money', 'day', 'at', 'flag', 'code', 'small', 'month', 'spaced', 'number']


class Fixture(unittest.TestCase):
    def setUp(self):
        super().setUp()
        use('zh')
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in sorted(self.tmp.rglob('*'), reverse=True) if p.is_file()])
        self.conn = open_workspace(self.tmp / 'workspace.sqlite')
        self.addCleanup(self.conn.close)
        self.db = None
        for patcher in (mock.patch.dict(source_connect.OPENERS, {'postgresql': lambda *a, **k: self.db}),
                        mock.patch.dict(source_connect.DRIVERS, {'postgresql': ('json', 'pg8000')})):
            patcher.start()
            self.addCleanup(patcher.stop)
        workspace_sources.create_source(self.conn, {'name': 'shop', 'kind': 'postgresql', 'host': 'localhost', 'port': 15432, 'database': 'd', 'username': 'u',
                                                    'password': 'pw'}, 'admin')
        self.lock = heavy_work.Serial()

    def pull(self, db, dataset='t', mode='overwrite', keys=None):
        self.db = db
        return workspace_sources.refresh_table(self.conn, workspace_sources._row(self.conn, 'shop'), 't', dataset, mode, keys, 'ann', 'manual', self.lock)

    def stored(self, conn, name):
        """Everything a version is, apart from its id and time: the cells by type and bytes in row order, its columns' descriptions and its dataset row."""
        found = workspace_store.current_dataset(conn, name)
        table = workspace_store._quote(found['table_name'])
        names = [c[1] for c in conn.execute(f'PRAGMA table_info({table})')]
        cells = conn.execute(f'SELECT {", ".join(f"typeof({workspace_store._quote(n)}), CAST({workspace_store._quote(n)} AS BLOB)" for n in names)} FROM {table} '
                             f'ORDER BY {workspace_store.table_row(conn, table)}').fetchall()
        columns = conn.execute('SELECT name, position, inferred_type, distinct_count, missing_count, value_counts_json FROM "column" WHERE dataset_id = ? ORDER BY position',
                               (found['id'],)).fetchall()
        row = {k: v for k, v in found.items() if k not in ('id', 'imported_at', 'table_name', 'reused')}
        return names, cells, columns, row

    def oracle(self, columns, rows, name='t'):
        """What the in-memory path stores for these rows, in a workspace of its own."""
        conn = open_workspace(self.tmp / f'oracle-{len(list(self.tmp.iterdir()))}.sqlite')
        try:
            records, left_out = records_of(columns, rows)
            plan = plan_upload(conn, name, records, rows_in=len(records))
            plan['changes'] = {**plan['changes'], 'source': {'name': 'shop', 'table': 't', 'left_out': left_out}}
            apply_upload(conn, plan, 'ann', origin='source:shop/t')
            return self.stored(conn, name)
        finally:
            conn.close()

    def staging_left(self):
        return [p.name for p in (self.tmp / 'staged').glob('*')] if (self.tmp / 'staged').exists() else []

    def schema(self):
        return self.conn.execute('SELECT type, name, sql FROM sqlite_master ORDER BY name').fetchall()


class SameAnswersTests(Fixture):
    def test_a_streamed_pull_stores_what_the_in_memory_path_stores(self):
        cases = {
            'mixed rows over two batches': (MIXED, list(mixed(FETCH_ROWS + 1))),
            'a batch exactly': (MIXED, list(mixed(FETCH_ROWS))),
            'a batch less one': (MIXED, list(mixed(FETCH_ROWS - 1))),
            'one row': (['a', 'b'], [('1', None)]),
            'a column of NULLs and a boolean pair': (['a', 'b', 'c'], [(None, 'Y', '1'), (None, 'n', '2'), (None, 'y', '2')]),
            'the same name twice': (['a', 'A', 'a'], [(1, 2, 3), (4, 5, 6)]),
            'rowid among the names': (['rowid', 'oid', '_rowid_', 'x'], [(1, 2, 3, 4)]),
            'bytes only in the last batch': (['a', 'blob'], [(i, None) for i in range(FETCH_ROWS + 3)] + [(9, b'\x00\x01')]),
            'more than twenty values and digits that are text': (['a', 'b'], [(f'{i}', '١٢٣' if i % 2 else '１２') for i in range(50)]),
        }
        for label, (columns, rows) in cases.items():
            with self.subTest(label):
                self.setUp()
                run = self.pull(Rows(columns, rows))
                self.assertEqual(run['status'], 'success', run)
                self.assertEqual(self.stored(self.conn, 't'), self.oracle(columns, rows), label)
                self.assertEqual(self.staging_left(), [])

    def test_the_left_out_columns_and_the_row_count_are_said_as_before(self):
        run = self.pull(Rows(['a', 'blob'], [(i, None) for i in range(5)] + [(9, b'\x00')]))
        self.assertEqual((run['rows'], run['detail']['left_out']), (6, ['blob']))

    def test_the_streamed_fingerprint_is_the_one_of_the_whole_table(self):
        records = [{'b': None, 'a': '1'}, {'b': '中\x00文', 'a': '"2"'}]
        self.assertEqual(import_staging.fingerprint([records[:1], records[1:]]), workspace_store.records_sha256(records))
        self.assertEqual(import_staging.fingerprint([]), workspace_store.records_sha256([]))

    def test_a_pull_of_content_already_stored_writes_no_version(self):
        db = Rows(MIXED, list(mixed(30)))
        self.assertTrue(self.pull(db)['changed'])
        self.assertFalse(self.pull(db)['changed'])

    def test_the_copy_in_pieces_stores_the_same_and_leaves_no_staging_table(self):
        rows = list(mixed(FETCH_ROWS + 50))
        with environment(ONTOPOC_IMPORT_COPY_ROWS='700'):
            self.assertEqual(self.pull(Rows(MIXED, rows))['status'], 'success')
        self.assertEqual(self.stored(self.conn, 't'), self.oracle(MIXED, rows))
        self.assertEqual([n for (n,) in self.conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ontopoc_staged%'")], [])


class RefusalTests(Fixture):
    def test_a_table_over_the_cap_is_refused_on_the_count_before_a_row_is_read(self):
        db = Rows(['a'], [(i,) for i in range(12)])
        with environment(ONTOPOC_PULL_MAX_ROWS='11'):
            run = self.pull(db)
        self.assertEqual(run['status'], 'failed')
        self.assertIn('11', run['error'])
        self.assertEqual((db.counted, db.selects, db.yielded), ([12], 0, 0))
        self.assertIsNone(workspace_store.current_dataset(self.conn, 't'))

    def test_exactly_the_cap_is_written(self):
        with environment(ONTOPOC_PULL_MAX_ROWS='12'):
            self.assertEqual(self.pull(Rows(['a'], [(i,) for i in range(12)]))['status'], 'success')

    def test_without_a_count_the_stream_stops_at_the_cap_and_never_asks_for_more(self):
        db = Unsized(['a'], [(i,) for i in range(5 * FETCH_ROWS)])
        with environment(ONTOPOC_PULL_MAX_ROWS=str(FETCH_ROWS + 10)):
            run = self.pull(db)
        self.assertEqual(run['status'], 'failed')
        self.assertLessEqual(db.yielded, FETCH_ROWS + 11)
        self.assertEqual(db.closed, 1)
        self.assertEqual(self.staging_left(), [])

    def test_the_byte_cap_crossed_mid_pull_is_a_refusal(self):
        db = Rows(['a'], [('x' * 1000,) for _ in range(3 * FETCH_ROWS)])
        with environment(ONTOPOC_PULL_MAX_BYTES=str(2 * FETCH_ROWS * 1000)):
            run = self.pull(db)
        self.assertEqual(run['status'], 'failed')
        self.assertIn('MB', run['error'])
        self.assertEqual(db.closed, 1)

    def test_update_by_key_above_the_old_cap_is_refused_in_words(self):
        rows = [(f'K{i}', i) for i in range(12)]
        self.assertEqual(self.pull(Rows(['k', 'n'], rows[:3]))['status'], 'success')
        with environment(ONTOPOC_PULL_MAX_ROWS='100'), mock.patch.object(source_connect, 'MAX_PULL_ROWS', 10):
            run = self.pull(Rows(['k', 'n'], rows), mode='update_by_key', keys=['k'])
        self.assertEqual(run['status'], 'failed')
        self.assertIn('10', run['error'])

    def test_a_disk_without_room_is_a_refusal_in_each_language(self):
        for language, words in (('zh', '磁盘'), ('en', 'disk')):
            use(language)
            with mock.patch.object(import_staging, 'free_bytes', return_value=1024):
                run = self.pull(Rows(['a'], [(1,)]))
            self.assertEqual(run['status'], 'failed')
            self.assertIn(words, run['error'])
        self.assertIsNone(workspace_store.current_dataset(self.conn, 't'))


class CountStatementTests(unittest.TestCase):
    def test_each_database_counts_no_further_than_the_cap_and_sql_server_s_count_passes_its_gate(self):
        sql = source_connect.SqlServer(None, '')._counted('[dbo].[t]', 11)
        self.assertEqual(source_connect.one_select(sql), sql)
        self.assertIn('TOP (11)', sql)
        self.assertIn('LIMIT 11', source_connect.Postgres(None, '')._counted('"s"."t"', 11))
        self.assertIn('LIMIT 11', source_connect.MySql(None, '')._counted('`t`', 11))


class IntactTests(Fixture):
    def test_refresh_in_pieces_leaves_a_stale_view_alone(self):
        with environment(ONTOPOC_IMPORT_COPY_ROWS='1'):
            self.assertEqual(self.pull(Rows(['k'], [('old',)]))['status'], 'success')
            self.conn.execute('CREATE VIEW old_run AS SELECT * FROM deleted_data')
            run = self.pull(Rows(['k'], [('new',), ('more',)]))
        self.assertEqual((run['status'], run['version'], run['rows']), ('success', 2, 2), run)
        self.assertEqual(self.conn.execute("SELECT name FROM sqlite_master WHERE type='view' AND name='old_run'").fetchone(), ('old_run',))
        self.assertEqual(self.conn.execute('PRAGMA legacy_alter_table').fetchone(), (0,))

    def test_binding_rollback_removes_only_the_failed_copy_and_allows_retry(self):
        self.conn.execute('CREATE TABLE ontopoc_staged_other AS SELECT 42 AS k')
        self.conn.execute("""CREATE TRIGGER refuse_binding BEFORE INSERT ON source_table
                             BEGIN SELECT RAISE(ABORT, 'binding failed'); END""")
        before = self.schema()
        rows = [('one',), ('two',)]
        with environment(ONTOPOC_IMPORT_COPY_ROWS='1'):
            self.assertEqual(self.pull(Rows(['k'], rows))['status'], 'failed')
            self.assertEqual(self.conn.execute('SELECT * FROM dataset').fetchall(), [])
            self.assertEqual(self.conn.execute('SELECT * FROM source_table').fetchall(), [])
            self.assertEqual(self.staging_left(), [])
            self.assertEqual(self.schema(), before)
            self.conn.execute('DROP TRIGGER refuse_binding')
            run = self.pull(Rows(['k'], rows))
        self.assertEqual((run['status'], run['version']), ('success', 1), run)
        self.assertEqual(self.stored(self.conn, 't'), self.oracle(['k'], rows))
        self.assertEqual(self.conn.execute('SELECT dataset FROM source_table').fetchall(), [('t',)])
        self.assertEqual(self.conn.execute('SELECT k FROM ontopoc_staged_other').fetchall(), [(42,)])

    def test_a_copy_cannot_drop_a_table_it_failed_to_create(self):
        self.conn.execute('CREATE TABLE ontopoc_staged_abababababababab AS SELECT 42 AS k')
        before = self.schema()
        with environment(ONTOPOC_IMPORT_COPY_ROWS='1'), mock.patch.object(import_staging, 'secrets') as tokens:
            tokens.token_hex.side_effect = lambda size: 'ab' * size
            self.assertEqual(self.pull(Rows(['k'], [('new',)]))['status'], 'failed')
        self.assertEqual(self.schema(), before)
        self.assertEqual(self.conn.execute('SELECT k FROM ontopoc_staged_abababababababab').fetchall(), [(42,)])
        self.assertEqual(self.staging_left(), [])

    def test_an_error_mid_pull_or_a_refusal_leaves_the_version_the_schema_and_the_staging_as_they_were(self):
        self.assertEqual(self.pull(Rows(MIXED, list(mixed(10))))['status'], 'success')
        before = (workspace_store.current_dataset(self.conn, 't'), self.schema(), self.conn.execute('SELECT * FROM dataset').fetchall())
        for db, setting in ((Rows(MIXED, list(mixed(3 * FETCH_ROWS)), fail_at=2), {}), (Unsized(MIXED, list(mixed(3 * FETCH_ROWS))), {'ONTOPOC_PULL_MAX_ROWS': '2500'})):
            with environment(**setting):
                run = self.pull(db)
            self.assertEqual(run['status'], 'failed')
            self.assertEqual((workspace_store.current_dataset(self.conn, 't'), self.schema(), self.conn.execute('SELECT * FROM dataset').fetchall()), before)
            self.assertEqual(self.staging_left(), [])

    def test_an_error_while_copying_in_pieces_drops_what_was_copied(self):
        with environment(ONTOPOC_IMPORT_COPY_ROWS='100'), mock.patch.object(workspace_sources, 'apply_upload', side_effect=sqlite3.OperationalError('disk I/O error')):
            self.assertEqual(self.pull(Rows(MIXED, list(mixed(500))))['status'], 'failed')
        self.assertEqual([n for (n,) in self.conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ontopoc_staged%'")], [])
        self.assertEqual(self.staging_left(), [])

    def test_an_overwrite_with_no_approved_action_reads_no_row_of_either_version(self):
        self.assertEqual(self.pull(Rows(MIXED, list(mixed(10))))['status'], 'success')
        from ontology_poc_generator import reader_rows
        with mock.patch.object(workspace_sources, 'dataset_records', side_effect=AssertionError('read')), \
                mock.patch.object(workspace_store, 'each_record', side_effect=AssertionError('read')), \
                mock.patch.object(reader_rows, 'rows', side_effect=AssertionError('read')):
            self.assertEqual(self.pull(Rows(MIXED, list(mixed(11))))['status'], 'success')

    def test_overwritten_by_upload_reads_neither_version_when_no_action_wrote_the_dataset(self):
        def read():
            raise AssertionError('read')
        self.assertEqual(object_actions.overwritten_by_upload(self.conn, 't', read, read), [])


class BoundedTests(Fixture):
    def test_the_rows_are_never_held_in_python_whole(self):
        rows = 40_000
        columns = [f'c{i}' for i in range(10)]

        def table():
            for i in range(rows):
                yield tuple(f'value {i} {j}' for j in range(10))

        class Lazy(Unsized):
            def _batches(self, sql):
                def batches():
                    batch = []
                    for row in table():
                        batch.append(row)
                        if len(batch) == FETCH_ROWS:
                            yield batch
                            batch = []
                    if batch:
                        yield batch
                return columns, batches()
        tracemalloc.start()
        try:
            run = self.pull(Lazy(columns, []))
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual((run['status'], run['rows']), ('success', rows), run)
        self.assertLess(peak, 16 * 1024 * 1024, f'{peak / 1024 / 1024:.1f} MB')   # the table as Python dicts is about 60 MB


class HeavySlotTests(Fixture):
    def test_a_pull_above_the_old_cap_waits_for_a_heavy_work_slot_and_one_below_it_does_not(self):
        gate = heavy_work.Gate(slots=1, queue=0, wait=0, per_person=1)
        gate.enter(('user:other',))   # someone's answer holds the only slot
        with mock.patch.object(heavy_work, 'GATE', gate), environment(ONTOPOC_PULL_MAX_ROWS='100'), mock.patch.object(source_connect, 'MAX_PULL_ROWS', 10):
            small = self.pull(Rows(['a'], [(i,) for i in range(10)]), dataset='small')
            big = self.pull(Rows(['a'], [(i,) for i in range(11)]), dataset='big')
        self.assertEqual(small['status'], 'success')
        self.assertEqual(big['status'], 'failed')
        self.assertIn(heavy_work.busy_text(1, False)[:6], big['error'])
        self.assertIsNone(workspace_store.current_dataset(self.conn, 'big'))


if __name__ == '__main__':
    unittest.main()
