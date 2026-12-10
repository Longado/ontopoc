"""SQL whose own aliases (n, k0, __n) sit in a query beside columns a person named: SQLite reads a name in HAVING, GROUP BY and WHERE as the table's
column before the alias, so a column called n or k0 used to be counted instead of the count. Each check below runs with such columns."""
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import derived_properties, reader_rows, sql_names, value_rules
from ontology_poc_generator.object_relations import _pair_count
from ontology_poc_generator.pipeline_ops import new_context
from ontology_poc_generator.pipelines import _key_counts, run_pipeline
from ontology_poc_generator.relation_checks import _side_numbers
from ontology_poc_generator.named_views import compile_views, read_views
from ontology_poc_generator.workspace_datasets import upload
from ontology_poc_generator.workspace_store import apply_upload, current_dataset, dataset_records, import_records, key_form, open_workspace, plan_upload, records_sha256


def engine(rows, columns=('who', 'n', 'id')):
    conn = sqlite3.connect(':memory:')
    conn.execute(f'CREATE TABLE t ({", ".join(chr(34) + c + chr(34) for c in columns)})')
    conn.executemany(f'INSERT INTO t VALUES ({", ".join("?" * len(columns))})', rows)
    datasets = {'t': {'table': 't', 'rows': len(rows), 'columns': [{'name': c, 'type': 'integer' if c in ('n', 'id', '__n') else 'text'} for c in columns]}}
    return conn, datasets


def node(rows, steps, columns=('who', 'n', 'id')):
    conn, datasets = engine(rows, columns)
    spec = {'steps': [{'id': 'i', 'type': 'input', 'dataset': 't'}, *steps]}
    return {n['id']: n for n in run_pipeline(conn, spec, datasets, ctx=new_context())['nodes']}


def output(key):
    return {'id': 'out', 'type': 'output', 'from': 'i', 'name': 'o', 'key': {'columns': key}}


class OutputKeyTests(unittest.TestCase):
    def test_a_column_called_n_does_not_make_a_single_row_a_repeat(self):
        report = node([('a', 6, 1)], [output(['who'])])['out']['output']
        self.assertIsNone(report['duplicate_keys'])

    def test_real_repeats_are_found_whatever_a_column_called_n_holds(self):
        for n in (0, 1, None):
            with self.subTest(n=n):
                report = node([('b', n, 1), ('b', n, 2), ('c', n, 3)], [output(['who'])])['out']['output']
                self.assertEqual((report['duplicate_keys']['count'], report['duplicate_keys']['extra_rows']), (1, 1))
                self.assertEqual(report['duplicate_keys']['examples'], [{'key': ['b'], 'rows': 2}])

    def test_a_key_column_called_n_is_counted_too(self):
        report = node([('a', 5, 1), ('b', 5, 2), ('c', 7, 3)], [output(['n'])])['out']['output']
        self.assertEqual((report['duplicate_keys']['count'], report['duplicate_keys']['extra_rows']), (1, 1))
        self.assertEqual(report['duplicate_keys']['examples'], [{'key': [5], 'rows': 2}])


class OperatorTests(unittest.TestCase):
    def test_dedupe_lists_the_repeated_keys_beside_a_column_called_n(self):
        step = {'id': 't1', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'dedupe', 'keys': ['who'], 'order_by': 'id', 'keep': 'first'}]}
        for n in (0, 6):
            with self.subTest(n=n):
                op = node([('b', n, 1), ('b', n, 2), ('c', n, 3)], [step])['t1']['operators'][0]
                self.assertEqual(op['examples'], [{'key': {'who': 'b'}, 'rows': 2}])

    def test_latest_counts_ties_beside_a_column_called___n(self):
        step = {'id': 't1', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'latest', 'keys': ['who'], 'order_by': 'id'}]}
        op = node([('b', 1, 0), ('b', 1, 0), ('c', 1, 0)], [step], columns=('who', 'id', '__n'))['t1']['operators'][0]
        self.assertEqual((op['tie_groups'], op['tied_rows']), (1, 1))
        op = node([('b', 1, 9), ('b', 2, 9), ('c', 1, 9)], [step], columns=('who', 'id', '__n'))['t1']['operators'][0]
        self.assertEqual(op['tie_groups'], 0)


class KeyCountTests(unittest.TestCase):
    """Distinct keys with their row counts, grouped by the key and not by a column that happens to be called like the alias (k0, k1, n)."""

    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        for name in ('a', 'b'):
            self.conn.execute(f'CREATE TABLE {name} (id, k0, n)')
        self.conn.executemany('INSERT INTO a VALUES (?, ?, ?)', [('1', 'x', 9), ('2', 'x', 9)])
        self.conn.executemany('INSERT INTO b VALUES (?, ?, ?)', [('1', 'y', 9), ('2', 'y', 9)])

    def test_a_join_counts_keys_not_a_column_called_k0(self):
        _key_counts(self.conn, 'a', ['id'], 'kc')
        self.assertEqual(sorted(self.conn.execute('SELECT k0, n FROM kc').fetchall()), [('1', 1), ('2', 1)])
        _key_counts(self.conn, 'a', ['id'], 'kc_eq', equal=True)
        self.assertEqual(sorted(self.conn.execute('SELECT k0, n FROM kc_eq').fetchall()), [('1', 1), ('2', 1)])

    def test_the_pair_count_of_a_relation_counts_keys_not_a_column_called_k0(self):
        self.assertEqual(_pair_count(self.conn, {'from': 'a', 'to': 'b'}, {'from': ['id'], 'to': ['id']}, 'TRIM'), 2)



class RelationCheckAliasTests(unittest.TestCase):
    """relation_checks._side_numbers used to build `SELECT <key> AS k0, COUNT(*) AS n FROM t ... GROUP BY k0`. SQLite resolves a bare name in GROUP BY to a
    column of the table before an alias of the SELECT, so a dataset with its own columns called k0 or k1 was grouped by those, not by the key: the rows on a
    repeated key came out as 2 and the extra rows as 2, where 1 and 1 are right."""

    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute('CREATE TABLE s (id, k0, k1)')
        self.conn.execute('CREATE TABLE d (id, k0, k1)')
        self.conn.executemany('INSERT INTO s VALUES (?, ?, ?)', [('1', 'x', 'x'), ('2', 'x', 'x')])   # two keys, one k0 value
        self.conn.executemany('INSERT INTO d VALUES (?, ?, ?)', [('1', 'y', 'p'), ('2', 'y', 'q'), ('2', 'z', 'q')])   # key 2 twice on the described side

    def test_one_key_column_beside_user_columns_called_k0(self):
        got = _side_numbers(self.conn, 's', 'd', ['id'], ['id'], 2)
        self.assertEqual((got['unmatched'], got['unmatched_keys'], got['fan_keys'], got['extra_rows'], got['source_rows']), (0, 0, 1, 1, 1))

    def test_two_key_columns_beside_user_columns_called_k0_and_k1(self):
        for name in ('s', 'd'):
            self.conn.execute(f'ALTER TABLE {name} ADD COLUMN part')
            self.conn.execute(f"UPDATE {name} SET part = 'a'")
        got = _side_numbers(self.conn, 's', 'd', ['id', 'part'], ['id', 'part'], 2)
        self.assertEqual((got['unmatched'], got['unmatched_keys'], got['fan_keys'], got['extra_rows'], got['source_rows']), (0, 0, 1, 1, 1))

    def test_without_such_columns_the_same_data_counts_right(self):
        for name in ('s', 'd'):
            self.conn.execute(f'ALTER TABLE {name} RENAME COLUMN k0 TO other0')
            self.conn.execute(f'ALTER TABLE {name} RENAME COLUMN k1 TO other1')
        got = _side_numbers(self.conn, 's', 'd', ['id'], ['id'], 2)
        self.assertEqual((got['unmatched'], got['unmatched_keys'], got['fan_keys'], got['extra_rows'], got['source_rows']), (0, 0, 1, 1, 1))


def rows_of(rows, columns, steps):
    """What every step of a pipeline over table t left in its table, in order, by step id."""
    conn, datasets = engine(rows, columns)
    got = {}
    run_pipeline(conn, {'steps': [{'id': 'i', 'type': 'input', 'dataset': 't'}, *steps]}, datasets, ctx=new_context(),
                 after=lambda c, n, compiled: got.__setitem__(n['id'], c.execute(f'SELECT * FROM {compiled["table"]}').fetchall()))
    return got


class LatestAliasTests(unittest.TestCase):
    """latest: the tie count used HAVING __n and WHERE __r beside the key columns, and its rows came through WHERE __latest_rn = 1 beside every column."""

    def test_ties_are_counted_when_the_key_column_is_called___n(self):
        step = {'id': 't1', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'latest', 'keys': ['__n'], 'order_by': 'id'}]}
        op = node([('a', 1, 0), ('b', 1, 0), ('c', 1, 5)], [step], columns=('who', 'id', '__n'))['t1']['operators'][0]
        self.assertEqual((op['tie_groups'], op['tied_rows']), (1, 1))
        self.assertEqual(op['tie_examples'], [{'key': {'__n': 0}, 'rows': 2}])   # was [{'__n': 5}, 1]: the key read where the count should be

    def test_ties_are_counted_when_the_key_column_is_called___r(self):
        step = {'id': 't1', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'latest', 'keys': ['__r'], 'order_by': 'id'}]}
        op = node([('a', 1, 0), ('b', 1, 0), ('c', 1, 5)], [step], columns=('who', 'id', '__r'))['t1']['operators'][0]
        self.assertEqual((op['tie_groups'], op['tied_rows']), (1, 1))

    def test_the_latest_rows_come_through_beside_columns_called_like_its_row_number(self):
        for name in ('__latest_rn', '__latest_at', '__LATEST_RN'):
            with self.subTest(name=name):
                got = rows_of([('b', 1, 9), ('b', 2, 9), ('c', 1, 9)], ('who', 'id', name), [{'id': 't1', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'latest', 'keys': ['who'], 'order_by': 'id'}]}])
                self.assertEqual(got['t1'], [('b', 2, 9), ('c', 1, 9)])


class DedupeAliasTests(unittest.TestCase):
    def test_dedupe_by_key_keeps_its_rows_beside_columns_called_like_its_row_number(self):
        step = {'id': 't1', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'dedupe', 'keys': ['who'], 'order_by': 'id', 'keep': 'first'}]}
        for name in ('__rn', '__blank', '__RN'):
            with self.subTest(name=name):
                self.assertEqual(rows_of([('b', 1, 9), ('b', 2, 9), ('c', 1, 9)], ('who', 'id', name), [step])['t1'], [('b', 1, 9), ('c', 1, 9)])


class SplitAliasTests(unittest.TestCase):
    def test_a_column_called___BRANCH_does_not_take_the_place_of_the_marker(self):
        # SQLite names ignore case: a column __BRANCH beside the marker __branch was the one WHERE "__branch" read
        split = {'id': 's', 'type': 'split', 'from': 'i', 'branches': [{'id': 'a', 'where': {'all': [{'column': 'id', 'cmp': 'le', 'value': '1'}]}}, {'id': 'r', 'rest': True}]}
        got = node([('b', 1, 7), ('b', 2, 7), ('c', 1, 7)], [split], columns=('who', 'id', '__BRANCH'))
        self.assertEqual([(b['id'], b['rows']) for b in got['s']['split']['branches']], [('a', 2), ('r', 1)])


class RowCopyAliasTests(unittest.TestCase):
    """derived_properties._tables: for a reader a row rule limits, a copy of the rows they may read, with each row's number in the original table beside every
    column of the table. The copy's own column was _src, and a column of the table called _src (in any case) was then read as the row number, or the other
    way round."""

    def test_the_row_number_and_a_column_called__src_are_each_read_as_themselves(self):
        for name in ('_src', '_SRC'):
            with self.subTest(name=name):
                conn = sqlite3.connect(':memory:')
                conn.execute(f'CREATE TABLE ds_1 (who, "{name}")')
                conn.executemany('INSERT INTO ds_1 VALUES (?, ?)', [('a', 'x'), ('b', 'y'), ('c', 'z')])
                chain = {'types': {'thing': {'dataset': {'table_name': 'ds_1', 'name': 'things'}}}, 'hops': []}
                with mock.patch.object(reader_rows, 'own_limit', return_value=([[('who', 'a'), ('who', 'c')]], frozenset())):   # rows 1 and 3
                    with derived_properties._tables(conn, chain, {'id': 1, 'role': 'viewer'}) as tables:
                        table, row = tables['thing']
                        got = conn.execute(f'SELECT t0.{row}, t0."{name}", t0.who FROM {table} t0 ORDER BY 1').fetchall()
                self.assertEqual(got, [(1, 'x', 'a'), (3, 'z', 'c')])

    def test_a_copy_across_a_gap_in_the_row_numbers_keeps_the_readers_rows_whatever_the_columns_are_called(self):
        """The copy picks rows by their number, not by their place: with row 1 taken out, the reader of who = 'a' gets rows 2 and 4, beside columns named
        after every name that SQL uses (_src, value, rowid) in either case."""
        for name in ('_src', '_SRC', 'value', 'VALUE', 'rowid', 'ROWID'):
            with self.subTest(name=name):
                conn = sqlite3.connect(':memory:', isolation_level=None)
                conn.execute(f'CREATE TABLE ds_1 (who TEXT, "{name}" TEXT)')
                conn.executemany('INSERT INTO ds_1 VALUES (?, ?)', [('c', 'w'), ('a', 'x'), ('b', 'y'), ('a', 'z')])
                conn.execute('DELETE FROM ds_1 WHERE _rowid_ = 1')   # _rowid_: with a column called rowid, "rowid" would name the column and delete nothing
                self.assertEqual(conn.execute('SELECT MIN(_rowid_), COUNT(*) FROM ds_1').fetchone(), (2, 3))   # the gap is made
                chain = {'types': {'thing': {'dataset': {'table_name': 'ds_1', 'name': 'things'}}}, 'hops': []}
                with mock.patch.object(reader_rows, 'own_limit', return_value=([[('who', 'a')]], frozenset())):
                    with derived_properties._tables(conn, chain, {'id': 1, 'role': 'viewer'}) as tables:
                        table, row = tables['thing']
                        got = conn.execute(f'SELECT t0.{row}, t0."{name}", t0.who FROM {table} t0 ORDER BY 1').fetchall()
                self.assertEqual(got, [(2, 'x', 'a'), (4, 'z', 'a')])


class RowNameTests(unittest.TestCase):
    """A column called rowid, _rowid_ or oid (any case) takes that name from the row's number. Each query that orders or picks rows by their number reads it under
    the first of the three no column of its table has; a table with all three has none left, which an upload never makes (the third is stored as oid_2 and so on)
    and an older one is refused in words, not read wrong."""

    def test_the_row_number_is_read_under_a_name_no_column_has(self):
        for taken, expected in (((), 'rowid'), (('ROWID',), '_rowid_'), (('rowid', '_rowid_'), 'oid'), (('_rowid_', 'oid'), 'rowid')):
            with self.subTest(taken=taken):
                self.assertEqual(sql_names.row_name(['who', *taken]), expected)

    def test_a_table_with_all_three_is_refused_in_words(self):
        with self.assertRaises(ValueError) as caught:
            sql_names.row_name(['rowid', '_ROWID_', 'oid'])
        self.assertIn('rowid', str(caught.exception))

    def test_an_upload_with_all_three_keeps_a_name_for_the_row_number(self):
        conn = open_workspace(':memory:')
        rows = [{'rowid': '9', '_rowid_': '8', 'oid': '7', 'who': 'a'}, {'rowid': '1', '_rowid_': '2', 'oid': '3', 'who': 'b'}]
        made = import_records(conn, 'odd', rows, 'test', records_sha256(rows))
        names = [r[0] for r in conn.execute('SELECT name FROM "column" WHERE dataset_id = ? ORDER BY position', (made['id'],))]
        self.assertEqual(names, ['rowid', '_rowid_', 'oid_2', 'who'])
        self.assertEqual(dataset_records(conn, current_dataset(conn, 'odd')), [{'rowid': '9', '_rowid_': '8', 'oid_2': '7', 'who': 'a'}, {'rowid': '1', '_rowid_': '2', 'oid_2': '3', 'who': 'b'}])

    def test_dedupe_and_latest_keep_the_row_order_beside_a_column_called_rowid(self):
        for name in ROW_NAMES:
            with self.subTest(name=name):
                got = rows_of([('b', 1, 9), ('b', 1, 1), ('c', 1, 5)], ('who', 'id', name),
                              [{'id': 'first', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'dedupe', 'keys': ['who'], 'order_by': 'id', 'keep': 'first'}]},
                               {'id': 'last', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'latest', 'keys': ['who'], 'order_by': 'id'}]}])
                self.assertEqual(got['first'], [('b', 1, 9), ('c', 1, 5)])   # a tie is broken by the order of the rows, not by the column
                self.assertEqual(got['last'], [('b', 1, 1), ('c', 1, 5)])


class UpdateByKeyNameTests(unittest.TestCase):
    """An update by key reads the file's headers as the upload stored them: the third of rowid, _rowid_ and oid became oid_2, a header equal to another apart from
    case became name_2. The update writes into those columns, not into new ones beside them (oid_3, name_3), and a key may be named as the file writes it."""

    def setUp(self):
        self.conn = open_workspace(':memory:')
        self.addCleanup(self.conn.close)

    def stored(self, name, rows, **update):
        plan = plan_upload(self.conn, name, rows, **({'mode': 'update_by_key', **update} if update else {}))
        apply_upload(self.conn, plan, 'test')
        dataset = current_dataset(self.conn, name)
        return [r[0] for r in self.conn.execute('SELECT name FROM "column" WHERE dataset_id = ? ORDER BY position', (dataset['id'],))], dataset_records(self.conn, dataset)

    def test_an_update_writes_into_oid_2(self):
        self.stored('odd', [{'id': '1', 'rowid': 'a', '_rowid_': 'b', 'oid': 'c'}])
        names, rows = self.stored('odd', [{'id': '1', 'rowid': 'a', '_rowid_': 'b', 'oid': 'NEW'}], key_columns=['id'])
        self.assertEqual(names, ['id', 'rowid', '_rowid_', 'oid_2'])
        self.assertEqual(rows, [{'id': '1', 'rowid': 'a', '_rowid_': 'b', 'oid_2': 'NEW'}])

    def test_a_file_with_only_oid_updates_oid_2(self):
        self.stored('odd', [{'id': '1', 'rowid': 'a', '_rowid_': 'b', 'oid': 'c'}])
        names, rows = self.stored('odd', [{'id': '1', 'oid': 'NEW'}], key_columns=['id'])
        self.assertEqual((names, rows), (['id', 'rowid', '_rowid_', 'oid_2'], [{'id': '1', 'rowid': 'a', '_rowid_': 'b', 'oid_2': 'NEW'}]))

    def test_the_key_may_be_named_as_the_file_writes_it(self):
        self.stored('odd', [{'id': '1', 'rowid': 'a', '_rowid_': 'b', 'oid': 'c'}])
        names, rows = self.stored('odd', [{'id': '9', 'rowid': 'a', '_rowid_': 'b', 'oid': 'c'}, {'id': '2', 'rowid': 'd', '_rowid_': 'e', 'oid': 'f'}], key_columns=['oid'])
        self.assertEqual(names, ['id', 'rowid', '_rowid_', 'oid_2'])
        self.assertEqual(rows, [{'id': '9', 'rowid': 'a', '_rowid_': 'b', 'oid_2': 'c'}, {'id': '2', 'rowid': 'd', '_rowid_': 'e', 'oid_2': 'f'}])

    def test_an_update_writes_into_name_2(self):
        names, _ = self.stored('people', [{'id': '1', 'Name': 'A', 'name': 'b'}])
        self.assertEqual(names, ['id', 'Name', 'name_2'])
        names, rows = self.stored('people', [{'id': '1', 'Name': 'A', 'name': 'B2'}], key_columns=['id'])
        self.assertEqual((names, rows), (['id', 'Name', 'name_2'], [{'id': '1', 'Name': 'A', 'name_2': 'B2'}]))

    def test_an_uploaded_file_says_oid_is_stored_as_oid_2_and_updates_it(self):
        from tests.test_workspace_datasets import part
        [made] = upload(self.conn, [part('odd.csv', b'id,rowid,_rowid_,oid\n1,a,b,c\n')], 'test')
        self.assertEqual(made['read_changes'], {'renamed_headers': [{'written': 'oid', 'stored': 'oid_2'}]})
        [updated] = upload(self.conn, [part('odd.csv', b'id,rowid,_rowid_,oid\n2,a,b,c\n', target='odd', mode='update_by_key', key_columns=['oid'])], 'test')
        self.assertEqual((updated['changes']['changed'], updated['changes']['added']), (1, 0))
        self.assertEqual(dataset_records(self.conn, current_dataset(self.conn, 'odd')), [{'id': '2', 'rowid': 'a', '_rowid_': 'b', 'oid_2': 'c'}])


class NamedViewNameTests(unittest.TestCase):
    """The labels view adds {column}_含义 beside a confirmed code column and carries the row's number as _行号. A column of the table may already have either name,
    in another case too (SQLite reads Status_含义 and status_含义 as one name): the view's names are then other ones, and a filter reads the view's own."""
    CODES = {'values': [{'value': '0', 'label': 'open'}, {'value': '2', 'label': 'cancelled'}], 'confirmed_by': 'a', 'confirmed_at': '2026-12-01'}
    FILTER = {'kind': 'filter', 'base': 't', 'column': 'Status', 'op': 'is_not', 'label': 'cancelled', 'confirmed_by': 'a', 'confirmed_at': '2026-12-01'}

    def views(self, beside):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.execute(f'CREATE TABLE tbl (id, Status, "{beside}")')
        conn.executemany('INSERT INTO tbl VALUES (?, ?, ?)', [(1, '0', 'x'), (2, '2', 'y'), (3, '0', 'z')])
        tables = {'t': {'table': 'tbl', 'columns': [{'name': 'id', 'type': 'integer'}, {'name': 'Status', 'type': 'text'}, {'name': beside, 'type': 'text'}]}}
        views = compile_views('run00001', {'object_types': [], 'relations': []}, tables, {'t.Status': self.CODES}, {}, {'live': self.FILTER})
        read_views(conn, 'run00001', views)
        return conn, {v['name']: v for v in views}

    def test_a_filter_reads_the_meaning_beside_a_column_of_that_name_in_any_case(self):
        for beside in ('status_含义', 'Status_含义', 'STATUS_含义'):
            with self.subTest(beside=beside):
                conn, views = self.views(beside)
                self.assertEqual((views['t']['state'], views['live']['state']), ('confirmed', 'confirmed'))
                live = views['live']
                self.assertEqual(conn.execute(f'SELECT id, "{beside}", "{live["row_alias"]}" FROM "{live["sql_name"]}" ORDER BY id').fetchall(), [(1, 'x', 1), (3, 'z', 3)])

    def test_the_row_number_beside_a_column_called__行号_is_the_row_number(self):
        conn, views = self.views('_行号')
        row = views['live']['row_alias']
        self.assertNotEqual(row, '_行号')
        self.assertEqual(conn.execute(f'SELECT id, "_行号", "{row}" FROM "{views["live"]["sql_name"]}" ORDER BY id').fetchall(), [(1, 'x', 1), (3, 'z', 3)])


class PipelineRowNameTests(unittest.TestCase):
    def test_a_step_that_makes_the_third_row_name_is_refused_with_its_own_fix(self):
        with self.assertRaises(ValueError) as caught:
            rows_of([('a', 1, 2), ('b', 3, 4)], ('who', 'rowid', '_rowid_'),
                    [{'id': 't1', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'calc', 'name': 'oid', 'expression': '1'}]},
                     {'id': 't2', 'type': 'transform', 'from': 't1', 'operators': [{'op': 'dedupe', 'keys': ['who'], 'order_by': 'rowid', 'keep': 'first'}]}])
        said = str(caught.exception)
        self.assertIn('t1', said)   # the step that made it, not the one that read it
        self.assertIn('oid', said)
        self.assertNotIn('上传', said)   # nothing to upload again: the pipeline names the column


# --- the sweep ----------------------------------------------------------------------------------------------------------------------------------------

# Every name generated SQL in src/ gives a value of its own (a count, a key, a row number, a rank, a marker) in a query that also reads a person's columns:
# relation_checks (k0.., n, nk, c), object_relations (k0.., p0.., n), pipelines (k0.., n, rows_here, __branch), pipeline_ops (g0.., v, x, d, k, __rn, __blank,
# __latest_at, __latest_rn, __r, __n), derived_properties (_src, r, k0.., f0.., owner, v, rn, __v, o, m), value_rules (r, k0.., c0.., v0..),
# workspace_datasets (n, hit), workspace_store (n); and the three names SQLite reads as a row's number (rowid, _rowid_, oid), which a column of that name takes
# over. An upload may name a column any of them. The three row names sit apart, so that no world has all three: with all three taken a table's row number has no
# name left (see RowNameTests).
class ModelMarkRowNameTests(unittest.TestCase):
    """The carry of a model-written mark to a re-upload reads two versions' columns row by row (a column renamed in its place keeps the mark when half its cells
    are unchanged, workspace_store._in_place). Beside a column called rowid, _rowid_ or oid whose numbers run one way in the old version and the other way in
    the new, both are read in their rows' own order (sql_names.table_row), not by that column."""

    def carried(self, name):
        from tests.test_workspace_datasets import part
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        values = ['Standby', 'Off', 'Priming', 'Dry']   # one word each: no cell says where it came from, so only the place and the row order carry the mark
        rows = [{name: str(9 - i), 'purpose': f'A sentence the model wrote for case number {i} of this set', 'expected': v} for i, v in enumerate(values)]
        import_records(conn, 'cases', rows, 'case_drafter:v1:test-model', records_sha256(rows))
        # expected renamed in place, no cell changed; the person's own numbering column now runs the other way
        text = f'{name},purpose,outcome\n' + ''.join(f'{i + 1},{r["purpose"]},{r["expected"]}\n' for i, r in enumerate(rows))
        upload(conn, [part('cases.csv', text.encode(), target='cases', mode='overwrite')], 'Ann')
        dataset = current_dataset(conn, 'cases')
        return [r[0] for r in conn.execute("SELECT column_name FROM column_mark WHERE dataset_id = ? AND mark = 'ai' ORDER BY column_name", (dataset['id'],))]

    def test_a_column_renamed_in_place_keeps_the_mark_beside_a_column_called_like_the_row_number(self):
        for name in ROW_NAMES:
            with self.subTest(name=name):
                self.assertEqual(self.carried(name), ['outcome', 'purpose'])


ALIASES = ('n', 'rowid', 'k0', 'k1', 'k', 'nk', 'c', 'c0', 'v', 'v0', 'x', 'd', 'g0', 'r', '_rowid_', 'f0', 'p0', 'rn', 'o', 'm', 'owner', 'hit', 'rows_here',
           '__n', '__r', '__rn', '__blank', 'oid', '__latest_at', '__latest_rn', '__branch', '__v', '_src')
ROW_NAMES = ('rowid', '_rowid_', 'oid')
ROLES = ('key', 'ord', 'val', 'label')
ROWS = [('A1', 1, 10), ('A1', 2, 20), ('B2', 3, 5), ('B2', 3, 7), ('C3', 1, 1), ('', 4, 3), (None, 2, 2), ('D4', None, 4)]
LOOKUP = [('A1', 'L-1'), ('B2', 'L-2'), ('B2', 'L-3'), ('E5', 'L-4')]
FILLER = 5   # what every other column holds, less the row's place (8 on the first row down to 1): read in place of a count, a rank, a row number or a key, it
# changes the answers below; read in place of the row number it turns the order round
DROPPED = {'sql', 'text', 'params', 'missing_sql', 'repeated_sql'}   # the SQL and the sentences name the columns; their numbers are compared


def naming(offset: int | None) -> dict:
    """The column names of one world: None gives neutral names; else the roles and the fillers are the aliases, the roles starting at `offset`."""
    if offset is None:
        return {**{r: r for r in ROLES}, 'fillers': [f'filler_{i}' for i in range(len(ALIASES) - len(ROLES))]}
    picked = [ALIASES[(offset + i) % len(ALIASES)] for i in range(len(ROLES))]
    spare = next(ROW_NAMES[(offset + i) % 3] for i in range(3) if ROW_NAMES[(offset + i) % 3] not in picked)   # one row name left out, a neutral column in its place
    return {**dict(zip(ROLES, picked)), 'fillers': ['spare' if a == spare else a for a in ALIASES if a not in picked]}


def answers(names: dict) -> dict:
    """What every operation whose SQL has aliases of its own answers on the same data under these column names, with the names taken out."""
    back = {names[r]: r for r in ROLES} | {f: f'filler_{i}' for i, f in enumerate(names['fillers'])}
    K, O, V, L, fill = names['key'], names['ord'], names['val'], names['label'], names['fillers']
    conn = sqlite3.connect(':memory:')
    form = key_form(conn)
    quoted = lambda cols: ', '.join(f'"{c}"' for c in cols)
    conn.execute(f'CREATE TABLE t ({quoted([K, O, V, *fill])})')
    conn.executemany(f'INSERT INTO t VALUES ({", ".join("?" * (3 + len(fill)))})', [(*r, *[FILLER + len(ROWS) - i] * len(fill)) for i, r in enumerate(ROWS)])
    conn.execute(f'CREATE TABLE l ({quoted([K, L, *fill])})')
    conn.executemany(f'INSERT INTO l VALUES ({", ".join("?" * (2 + len(fill)))})', [(*r, *[FILLER + len(LOOKUP) - i] * len(fill)) for i, r in enumerate(LOOKUP)])
    types = {K: 'text', O: 'integer', V: 'integer', L: 'text', **{f: 'integer' for f in fill}}
    datasets = {name: {'table': name, 'rows': len(rows), 'columns': [{'name': c, 'type': types[c]} for c in cols]}
                for name, rows, cols in (('t', ROWS, [K, O, V, *fill]), ('l', LOOKUP, [K, L, *fill]))}

    def plain(value):
        if isinstance(value, dict):
            return {back.get(k, k): plain(v) for k, v in value.items() if k not in DROPPED}
        if isinstance(value, (list, tuple)):
            return [plain(v) for v in value]
        if isinstance(value, str):
            table, dot, column = value.partition('.')
            return back.get(value) or (f'{table}.{back[column]}' if dot and column in back else value)   # a column, or one with its table (an origin: t.key)
        return value

    transform = lambda *ops: {'id': 'op', 'type': 'transform', 'from': 'i', 'operators': list(ops)}
    pipelines = {
        'output key': [{'id': 'out', 'type': 'output', 'from': 'i', 'name': 'o', 'key': {'columns': [K]}}],
        'dedupe first': [transform({'op': 'dedupe', 'keys': [K], 'order_by': O, 'keep': 'first'})],
        'dedupe last': [transform({'op': 'dedupe', 'keys': [K], 'order_by': O, 'keep': 'last'})],
        'dedupe rows': [transform({'op': 'dedupe'})],
        'latest': [transform({'op': 'latest', 'keys': [K], 'order_by': O})],
        'by row order': [transform({'op': 'constant', 'value': 'row_number', 'as': 'num'},
                                   {'op': 'extract', 'column': K, 'separator': '1', 'part': 2, 'as': 'after_one'},
                                   {'op': 'split_columns', 'column': K, 'separator': '1', 'into': ['part_a', 'part_b']},
                                   {'op': 'json_extract', 'column': K, 'path': '$.a', 'as': 'from_json'},
                                   {'op': 'calc', 'name': 'per_ord', 'expression': f'{V} / {O}'}, {'op': 'cast', 'column': K, 'to': 'integer', 'as': 'as_number'})],
        'split rows': [transform({'op': 'split_rows', 'column': K, 'separator': '1'})],
        'explode': [transform({'op': 'json_explode', 'column': K})],
        'split': [{'id': 's', 'type': 'split', 'from': 'i', 'branches': [{'id': 'big', 'where': {'all': [{'column': V, 'cmp': 'ge', 'value': '5'}]}}, {'id': 'rest', 'rest': True}]},
                  {'id': 'u', 'type': 'union', 'inputs': ['big', 'rest']}],
        'join and sum': [{'id': 'b', 'type': 'input', 'dataset': 'l'},
                         {'id': 'j', 'type': 'join', 'left': 'i', 'right': 'b', 'how': 'left', 'on': [{'left': K, 'right': K}], 'right_columns': [L]},
                         {'id': 'g', 'type': 'transform', 'from': 'j', 'operators': [{'op': 'aggregate', 'group_by': [K], 'aggregations': [{'fn': 'sum', 'column': V, 'as': 'total'}]}]}],
        'join keys equal': [{'id': 'b', 'type': 'input', 'dataset': 'l'},
                            {'id': 'j', 'type': 'join', 'left': 'i', 'right': 'b', 'how': 'inner', 'null_keys': 'equal', 'on': [{'left': K, 'right': K}], 'right_columns': [L]}],
    }
    out = {}
    for what, steps in pipelines.items():
        tables = {}
        nodes = run_pipeline(conn, {'steps': [{'id': 'i', 'type': 'input', 'dataset': 't'}, *steps]}, datasets, ctx=new_context(),
                             after=lambda c, n, compiled: tables.__setitem__(n['id'], c.execute(f'SELECT * FROM {compiled["table"]}').fetchall()))['nodes']
        out[what] = plain({'nodes': nodes, 'tables': tables})
    for f in (None, form):
        out[f'relation {f}'] = plain(_side_numbers(conn, 't', 'l', [K], [K], len(ROWS), f))
        out[f'relation on two columns {f}'] = plain(_side_numbers(conn, 't', 't', [K, O], [K, O], len(ROWS), f))
    out['pairs'] = _pair_count(conn, {'from': 't', 'to': 'l'}, {'from': [K], 'to': [K]}, form)
    out['records'] = plain(dataset_records(conn, {'table_name': 't'}))
    out['value rules'] = value_rules.run(conn, 't', [{'column': V, 'check': 'gt', 'value': 4}, {'column': O, 'check': 'not_empty'}], {V: 'integer', O: 'integer'}, {}, [K])
    out['value rules'].pop('query')
    _key_counts(conn, 't', [K, O], 'kc')
    out['key counts'] = conn.execute('SELECT * FROM kc ORDER BY 1, 2').fetchall()
    chain = {'types': {'thing': {'dataset': {'table_name': 't', 'name': 'things'}}}, 'hops': []}
    with mock.patch.object(reader_rows, 'own_limit', return_value=([[(K, 'A1'), (K, 'C3'), (K, 'D4')]], frozenset())):   # rows 1, 2, 5 and 8
        with derived_properties._tables(conn, chain, {'id': 1, 'role': 'viewer'}) as tables:
            table, row = tables['thing']
            out['rows a reader may read'] = conn.execute(f'SELECT t0.{row}, {", ".join(f"t0.{q}" for q in quoted([K, O, V, *fill]).split(", "))} FROM {table} t0 ORDER BY 1').fetchall()
    return out


class AliasSweepTests(unittest.TestCase):
    """Columns named after every alias the generated SQL uses, each alias once as the key, the order column, the value and the looked-up label, the rest beside
    them: every operation answers what it answers with neutral names."""

    def test_every_operation_answers_the_same_whatever_the_columns_are_called(self):
        expected = answers(naming(None))
        self.assertEqual(expected['latest']['nodes'][1]['operators'][0]['tie_groups'], 1)   # the data has what the operations count: a tie, a repeat, a miss
        self.assertEqual(expected['relation None']['fan_keys'], 1)
        for offset in range(len(ALIASES)):
            names = naming(offset)
            with self.subTest(**{r: names[r] for r in ROLES}):
                got = answers(names)
                for what in expected:
                    self.assertEqual(got[what], expected[what], what)


if __name__ == '__main__':
    unittest.main()
