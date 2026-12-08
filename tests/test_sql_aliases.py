"""SQL whose own aliases (n, k0, __n) sit in a query beside columns a person named: SQLite reads a name in HAVING, GROUP BY and WHERE as the table's
column before the alias, so a column called n or k0 used to be counted instead of the count. Each check below runs with such columns."""
import sqlite3
import unittest

from ontology_poc_generator.object_relations import _pair_count
from ontology_poc_generator.pipeline_ops import new_context
from ontology_poc_generator.pipelines import _key_counts, run_pipeline
from ontology_poc_generator.relation_checks import _side_numbers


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
    """Distinct keys with their row counts, grouped by the key and not by a column that happens to be called like the alias (k0, k1, n). The relation check
    (relation_checks._side_numbers) has the same GROUP BY k0, but its SQL is stored in the check record, which golden/fan_sum_unmarked.json pins byte for
    byte: it is left as it is here."""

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
    """relation_checks._side_numbers builds `SELECT <key> AS k0, COUNT(*) AS n FROM t ... GROUP BY k0`. SQLite resolves a bare name in GROUP BY to a column
    of the table before an alias of the SELECT, so a dataset with its own columns called k0 or k1 is grouped by those, not by the key. The query's text is
    stored in the check record and pinned by golden/fan_sum_unmarked.json, so the fix (GROUP BY the key expressions) is scheduled apart, with the golden."""

    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute('CREATE TABLE s (id, k0, k1)')
        self.conn.execute('CREATE TABLE d (id, k0, k1)')
        self.conn.executemany('INSERT INTO s VALUES (?, ?, ?)', [('1', 'x', 'x'), ('2', 'x', 'x')])   # two keys, one k0 value
        self.conn.executemany('INSERT INTO d VALUES (?, ?, ?)', [('1', 'y', 'p'), ('2', 'y', 'q'), ('2', 'z', 'q')])   # key 2 twice on the described side

    @unittest.expectedFailure   # a real bug (SQLite 3.54.1): grouped by the user's k0, the two source keys collapse into one row of 2, so the rows on the
    # repeated key come out as 2 and the extra rows as 2, where 1 and 1 are right; with the key expressions in GROUP BY both expected failures pass
    def test_one_key_column_beside_user_columns_called_k0(self):
        got = _side_numbers(self.conn, 's', 'd', ['id'], ['id'], 2)
        self.assertEqual((got['unmatched'], got['unmatched_keys'], got['fan_keys'], got['extra_rows'], got['source_rows']), (0, 0, 1, 1, 1))

    @unittest.expectedFailure   # the same with two key columns: GROUP BY k0, k1 reads both user columns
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


if __name__ == '__main__':
    unittest.main()
