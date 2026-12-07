"""More operators of a transform step, each reporting its own counts and failures: the latest row per group (latest), expression functions (ceil, floor, mod,
power, trim, lpad, regexp_extract, split_index, dayofweek, quarter, date_format), a text split into columns (split_columns), choosing, renaming and ordering
columns inside a step (select_columns), a JSON path into a column (json_extract), a JSON array into rows (json_explode) and a constant (constant: the run's
time or a row number). Expected values are worked out here, by hand or with plain Python and a hand-written SQL statement, not by the code under test.
Invented fixtures only."""
import json
import time
import unittest
from urllib.parse import quote

from ontology_poc_generator.pipeline_expr import check_pattern, compile_expression
from ontology_poc_generator.pipeline_funcs import regexp_extract
from ontology_poc_generator.pipelines import check_pipeline, run_pipeline
from ontology_poc_generator.pipeline_ops import new_context
from tests.test_object_relations import table_csv
from tests.test_pipeline_ops import Workspace, store
from tests.test_two_person import SigningTestCase

PIPELINES = '/api/workspace/pipelines'
ENGLISH = {'headers': {'Accept-Language': 'en'}}

# readings of invented weather stations: a station, when, a sequence number that is the row's place in the table, and a reading
READINGS = [
    {'station': 'S1', 'at': '2026-01-03', 'seq': '1', 'reading': '10'},
    {'station': 'S1', 'at': '2026-01-05', 'seq': '2', 'reading': '11'},
    {'station': 'S1', 'at': '2026-01-05', 'seq': '3', 'reading': '12'},   # ties with seq 2 on the latest day
    {'station': 'S2', 'at': '2026-01-02', 'seq': '4', 'reading': '20'},
    {'station': 'S2', 'at': '2026-01-09', 'seq': '5', 'reading': '21'},
    {'station': 'S3', 'at': '2026-01-04', 'seq': '6', 'reading': '30'},
    {'station': 'S3', 'at': '2026-01-04', 'seq': '7', 'reading': '31'},
    {'station': 'S3', 'at': '2026-01-04', 'seq': '8', 'reading': '32'},   # three rows on one day
    {'station': 'S4', 'at': '2026-01-01', 'seq': '9', 'reading': '40'},
    {'station': 'S4', 'at': None, 'seq': '10', 'reading': '41'},           # an empty date is never the latest
]


class LatestRowPerGroupTests(Workspace):
    def setUp(self):
        self.tables = store(self.conn, {'readings': READINGS})

    def test_latest_per_group_equals_row_number_over_partition_order_by_desc_with_ties_counted(self):
        table = self.tables['readings']['table']
        by_hand = sorted(tuple(r) for r in self.conn.execute(
            f'SELECT station, at, seq, reading FROM (SELECT station, at, seq, reading, ROW_NUMBER() OVER (PARTITION BY station ORDER BY at DESC, CAST(seq AS INTEGER) DESC) AS rn '
            f'FROM "{table}") WHERE rn = 1'))
        self.assertEqual([r[2] for r in by_hand], ['3', '5', '8', '9'])   # the hand-written check: a tie goes to the row later in the table
        op = {'op': 'latest', 'keys': ['station'], 'order_by': 'at'}
        found = sorted(tuple(r[:4]) for r in self.rows([op], 'readings', self.tables))
        self.assertEqual(found, by_hand)
        report = self.run_ops([op], 'readings', tables=self.tables)['t']['operators'][0]
        self.assertEqual((report['rows_in'], report['rows_out'], report['dropped']), (10, 4, 6))
        self.assertEqual((report['tie_groups'], report['tied_rows']), (2, 3))   # S1: two rows on the 5th (one dropped by order); S3: three rows on the 4th (two)
        self.assertEqual(report['empty_order_rows'], 1)
        self.assertIn('后面的一行', report['text'])   # the tie-break is said: the row later in the table


class ExpressionFunctionTests(Workspace):
    ROWS = [{'id': 'A', 'n': '7', 'm': '2', 's': '  ab-12-x  ', 'd': '2026-05-06'},
            {'id': 'B', 'n': '9', 'm': '0', 's': 'cd-345-y', 'd': '2026-11-30'},
            {'id': 'C', 'n': '-7', 'm': '3', 's': 'no digits', 'd': '2026-02-01'}]

    def setUp(self):
        self.tables = store(self.conn, {'nums': self.ROWS})

    def calc(self, expression, name='v'):
        return {'op': 'calc', 'name': name, 'expression': expression}

    def test_mod_by_zero_is_counted_and_listed(self):
        report = self.run_ops([self.calc('mod(n, m)')], 'nums', tables=self.tables)['t']['operators'][0]
        self.assertEqual(report['errors'], 1)   # B: 9 mod 0
        self.assertEqual(report['error_rows'], [2])
        values = [r[-1] for r in self.rows([self.calc('mod(n, m)')], 'nums', self.tables)]
        self.assertEqual(values, [1, None, -1])   # the sign of the dividend, as SQL's MOD; B is the counted row

    def test_each_function_gives_what_was_worked_out_by_hand(self):
        cases = {'ceil(n / 2)': [4, 5, -3], 'floor(n / 2)': [3, 4, -4], 'power(n, 2)': [49, 81, 49], "trim(s)": ['ab-12-x', 'cd-345-y', 'no digits'],
                 "lpad(id, 3, '0')": ['00A', '00B', '00C'], "regexp_extract(s, '[0-9]+')": ['12', '345', None],
                 "split_index(s, '-', 2)": ['12', '345', None], 'dayofweek(d)': [3, 1, 7], 'quarter(d)': [2, 4, 1],
                 "date_format(d, 'DD/MM/YYYY')": ['06/05/2026', '30/11/2026', '01/02/2026']}
        for expression, want in cases.items():
            with self.subTest(expression=expression):
                self.assertEqual([r[-1] for r in self.rows([self.calc(expression)], 'nums', self.tables)], want)
        report = self.run_ops([self.calc("regexp_extract(s, '[0-9]+')")], 'nums', tables=self.tables)['t']['operators'][0]
        self.assertEqual((report['errors'], report['error_rows']), (1, [3]))   # no match: counted, not passed over

    def test_each_function_is_type_checked_before_anything_runs(self):
        columns = [{'name': 'n', 'type': 'integer'}, {'name': 's', 'type': 'text'}, {'name': 'd', 'type': 'date'}]
        bad = ['mod(s, 2)', 'ceil(d)', 'lpad(s, s)', "regexp_extract(s, n)", "regexp_extract(s, '(a+)+$')", "split_index(s, '-', s)", 'quarter(s)',
               "date_format(n, 'YYYY')", "date_format(d, 'nonsense')", "date_format(d, s)", 'dayofweek(n)']
        for expression in bad:
            with self.subTest(expression=expression):
                self.assertFalse(compile_expression(expression, columns)['ok'])


class SplitColumnsTests(Workspace):
    ROWS = [{'id': '1', 'code': 'AB-12-X'}, {'id': '2', 'code': 'CD-34'}, {'id': '3', 'code': 'EF-56-Y-9'}, {'id': '4', 'code': None}, {'id': '5', 'code': 'GH-78-Z'}]

    def setUp(self):
        self.tables = store(self.conn, {'codes': self.ROWS})

    def test_by_separator_the_rows_with_too_few_or_too_many_parts_are_counted_and_listed(self):
        op = {'op': 'split_columns', 'column': 'code', 'separator': '-', 'into': ['region', 'number', 'mark']}
        rows = [tuple(r[2:]) for r in self.rows([op], 'codes', self.tables)]
        self.assertEqual(rows, [('AB', '12', 'X'), ('CD', '34', None), ('EF', '56', 'Y'), (None, None, None), ('GH', '78', 'Z')])
        report = self.run_ops([op], 'codes', tables=self.tables)['t']['operators'][0]
        self.assertEqual((report['too_few'], report['too_many'], report['empty_source']), (1, 1, 1))
        self.assertEqual([e['row'] for e in report['too_few_examples']], [2])
        self.assertEqual([e['row'] for e in report['too_many_examples']], [3])

    def test_by_fixed_width(self):
        op = {'op': 'split_columns', 'column': 'code', 'widths': [2, 1, 2], 'into': ['a', 'b', 'c']}
        rows = [tuple(r[2:]) for r in self.rows([op], 'codes', self.tables)]
        self.assertEqual(rows[0], ('AB', '-', '12'))
        report = self.run_ops([op], 'codes', tables=self.tables)['t']['operators'][0]
        self.assertEqual((report['too_many'], report['too_few']), (3, 0))   # AB-12-X, EF-56-Y-9 and GH-78-Z are longer than 5; CD-34 is exactly 5


class SelectColumnsTests(Workspace):
    ROWS = [{'id': '1', 'amount': '5', 'note': 'x'}, {'id': '2', 'amount': '7', 'note': 'y'}]

    def setUp(self):
        self.tables = store(self.conn, {'small': self.ROWS})

    def spec(self, *more):
        return {'steps': [{'id': 'in', 'type': 'input', 'dataset': 'small'},
                          {'id': 't', 'type': 'transform', 'from': 'in', 'operators': [{'op': 'select_columns', 'columns': [{'column': 'note', 'as': 'remark'}, {'column': 'id'}]}]},
                          *more]}

    def test_a_dropped_column_is_absent_downstream_and_a_later_step_reading_it_is_refused_at_save(self):
        found = {}
        run_pipeline(self.conn, self.spec(), self.tables, after=lambda conn, node, compiled: found.update({node['id']: node}))
        self.assertEqual(found['t']['columns'], ['remark', 'id'])   # renamed, reordered, amount dropped
        report = found['t']['operators'][0]
        self.assertEqual((report['dropped_columns'], report['renamed']), (['amount'], {'note': 'remark'}))
        later = {'id': 'g', 'type': 'transform', 'from': 't', 'operators': [{'op': 'aggregate', 'group_by': ['id'], 'aggregations': [{'fn': 'sum', 'column': 'amount'}]}]}
        with self.assertRaises(ValueError) as caught:
            check_pipeline(self.spec(later), self.tables)
        self.assertIn('amount', str(caught.exception))
        with self.assertRaises(ValueError):   # the old name is gone too
            check_pipeline(self.spec({'id': 'out', 'type': 'output', 'from': 't', 'name': 'o', 'columns': ['note']}), self.tables)


class JsonTests(Workspace):
    ROWS = [{'id': '1', 'doc': '{"a": {"b": 5}, "tags": ["x", "y"]}'}, {'id': '2', 'doc': '{bad json'}, {'id': '3', 'doc': None},
            {'id': '4', 'doc': '{"a": {}, "tags": []}'}, {'id': '5', 'doc': '{"a": {"b": "t"}, "tags": "solo"}'}]

    def setUp(self):
        self.tables = store(self.conn, {'docs': self.ROWS})

    def test_a_bad_json_cell_is_counted_and_listed_not_nulled(self):
        op = {'op': 'json_extract', 'column': 'doc', 'path': '$.a.b', 'as': 'b'}
        rows = self.rows([op], 'docs', self.tables)
        self.assertEqual([r[1] for r in rows], [r['doc'] for r in self.ROWS])   # the source cell is kept as it was
        self.assertEqual([r[2] for r in rows], ['5', None, None, None, 't'])
        report = self.run_ops([op], 'docs', tables=self.tables)['t']['operators'][0]
        self.assertEqual(report['bad_json'], 1)
        self.assertEqual(report['bad_json_examples'], [{'row': 2, 'value': '{bad json'}])
        self.assertEqual(report['path_missing'], 1)   # row 4 has no a.b
        self.assertEqual(self.run_ops([op], 'docs', tables=self.tables)['t']['failures'].get('bad_json'), 1)
        explode = self.run_ops([{'op': 'json_explode', 'column': 'doc', 'path': '$.tags'}], 'docs', tables=self.tables)['t']['operators'][0]
        self.assertEqual((explode['bad_json'], explode['bad_json_examples']), (1, [{'row': 2, 'value': '{bad json'}]))

    def test_explode_reports_the_rows_added_and_keeps_every_row(self):
        op = {'op': 'json_explode', 'column': 'doc', 'path': '$.tags'}
        rows = [(r[0], r[1]) for r in self.rows([op], 'docs', self.tables)]
        self.assertEqual(rows, [('1', 'x'), ('1', 'y'), ('2', None), ('3', None), ('4', None), ('5', 'solo')])
        report = self.run_ops([op], 'docs', tables=self.tables)['t']['operators'][0]
        self.assertEqual((report['rows_in'], report['rows_out'], report['rows_added']), (5, 6, 1))
        self.assertEqual((report['empty_arrays'], report['not_array']), (1, 1))

    def test_explode_beyond_the_row_cap_is_refused(self):
        tables = store(self.conn, {'wide': [{'id': str(i), 'doc': json.dumps(list(range(500)))} for i in range(2001)]})
        with self.assertRaises(ValueError) as caught:
            self.run_ops([{'op': 'json_explode', 'column': 'doc'}], 'wide', tables=tables)
        self.assertIn('1,000,500', str(caught.exception))
        self.assertIn('1,000,000', str(caught.exception))
        self.assertIn('没有运行', str(caught.exception))


class ConstantTests(Workspace):
    def setUp(self):
        self.tables = store(self.conn, {'few': [{'id': str(i)} for i in range(1, 6)]})

    def test_the_run_time_is_the_same_on_every_row_of_one_run_and_the_run_is_named(self):
        ops = [{'op': 'constant', 'value': 'run_time', 'as': 'loaded_at'}, {'op': 'constant', 'value': 'row_number', 'as': 'n'},
               {'op': 'constant', 'value': 'run_time', 'as': 'again'}]
        found = []
        spec = {'steps': [{'id': 'in', 'type': 'input', 'dataset': 'few'}, {'id': 't', 'type': 'transform', 'from': 'in', 'operators': ops}]}
        ctx = new_context()
        ctx['run'] = {'id': 41, 'at': '2026-12-07T08:09:10+00:00'}
        result = run_pipeline(self.conn, spec, self.tables, ctx=ctx,
                              after=lambda conn, node, compiled: found.extend(conn.execute(f'SELECT * FROM {compiled["table"]} ORDER BY rowid')) if node['id'] == 't' else None)
        self.assertEqual({r[1] for r in found} | {r[3] for r in found}, {'2026-12-07 08:09:10'})
        self.assertEqual([r[2] for r in found], [1, 2, 3, 4, 5])
        report = result['nodes'][1]['operators'][0]
        self.assertEqual((report['run'], report['run_time']), (41, '2026-12-07 08:09:10'))
        self.assertIn('41', report['text'])
        preview = run_pipeline(self.conn, spec, self.tables)['nodes'][1]['operators']
        self.assertIsNone(preview[0]['run'])   # no run: a preview says so, and both constants of it hold one time
        self.assertEqual(preview[0]['run_time'], preview[2]['run_time'])


READING_CSV = [{'station': r['station'], 'at': r['at'] or '', 'seq': r['seq'], 'reading': r['reading'], 'meta': json.dumps({'unit': 'C', 'tags': ['a', 'b']})}
               for r in READINGS]


class ThroughTheServiceTests(SigningTestCase):
    SPEC = {'steps': [{'id': 'in', 'type': 'input', 'dataset': 'readings'}, {'id': 't', 'type': 'transform', 'from': 'in', 'operators': [
        {'op': 'latest', 'keys': ['station'], 'order_by': 'at'},
        {'op': 'json_extract', 'column': 'meta', 'path': '$.unit', 'as': 'unit'},
        {'op': 'constant', 'value': 'run_time', 'as': 'loaded_at'},
        {'op': 'select_columns', 'columns': [{'column': 'station'}, {'column': 'reading', 'as': 'value'}, {'column': 'unit'}, {'column': 'loaded_at'}]}]},
        {'id': 'out', 'type': 'output', 'from': 't', 'name': 'latest_readings', 'key': {'columns': ['station']}}]}

    def test_save_preview_run_and_the_run_record_name_the_run_whose_time_was_written(self):
        with self.service() as (base, out):
            team = self.people(base, 'ann', 'bob')
            ann, bob = team['ann'], team['bob']
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [table_csv('readings.csv', READING_CSV)]})
            self.assertEqual(status, 200, body)
            status, body = ann.post(PIPELINES, {'name': '最新读数', 'description': '每站最新一行', 'spec': self.SPEC})
            self.assertEqual(status, 200, body)
            self.assertEqual(ann.get(f'{PIPELINES}/{quote("最新读数")}')[1]['spec'], self.SPEC)
            status, preview = ann.post(f'{PIPELINES}/preview', {'id': '最新读数', 'node': 't'})
            self.assertEqual(status, 200, preview)
            self.assertEqual([c['name'] for c in preview['columns']], ['station', 'value', 'unit', 'loaded_at'])
            shown = bob.get(f'{PIPELINES}/{quote("最新读数")}')[1]
            self.assertEqual(bob.post(f'{PIPELINES}/confirm', {'id': '最新读数', 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}})[0], 200)
            status, run = ann.post(f'{PIPELINES}/run', {'id': '最新读数'})
            self.assertEqual((status, run['status']), (200, 'success'), run)
            constant = next(n for n in run['nodes'] if n['id'] == 't')['operators'][2]
            self.assertEqual(constant['run'], run['id'])
            self.assertEqual(constant['run_time'], run['started_at'][:19].replace('T', ' '))
            kept = ann.get(f'{PIPELINES}/{quote("最新读数")}/runs/{run["id"]}')[1]   # the record keeps the words of the run, in the language it ran in
            self.assertIn(f'第 {run["id"]} 次运行', next(n for n in kept['nodes'] if n['id'] == 't')['operators'][2]['text'])
            trial = next(n for n in ann.post(f'{PIPELINES}/summary', {'id': '最新读数'}, **ENGLISH)[1]['nodes'] if n['id'] == 't')['operators'][2]
            self.assertIsNone(trial['run'])
            self.assertIn('this is not a run', trial['text'])
            zh = {o['op']: o['name'] for o in ann.get(f'{PIPELINES}/options')[1]['operators']}
            en = {o['op']: o['name'] for o in ann.get(f'{PIPELINES}/options', **ENGLISH)[1]['operators']}
            for op in ('latest', 'split_columns', 'select_columns', 'json_extract', 'json_explode', 'constant'):
                self.assertIn(op, zh)
                self.assertIn(op, en)


# --- the review of 2a98c2bd -------------------------------------------------------------------------------------------------------------------------------

COMMON_PATTERNS = [r'[A-Z]+-[0-9]+', r'\w+@\w+', r'(\d+)\.(\d+)', r'\s*(\w+)\s*', r'^[^-]+-(.*)$']
ACCEPTED_PATTERNS = COMMON_PATTERNS + [r'[0-9]+', r'\d{4}-\d{2}', r'(\w+)@(\w+)\.com', r'[A-Z]{2}\d+', r'\d+\.?\d*', r'(.*)=(.*)', r'a{1,30}a{1,30}b',
                                       r'.{0,30}.{0,30}x', r'\w{1,30}\w{1,30}@', r'[a-z]+[0-9]*[a-z]+', r'\d+\s+\d+', r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}', r'^(\d+)$', r'(?i)abc', r'.*-(\d+)']
SLOW_PATTERNS = [r'a{0,99}a{0,99}a+$', r'.*.*x', r'(.*)=(.*)x', r'.*x.*y', r'\w{1,100}\w+@', r'.{1,100}.{1,100}.*x', r'(a+)+$', r'(a|ab)*', r'(a)\1', r'(?=a)b',
                 r'(\w+\s?)+$', r'\w{1,100}\w{1,100}@', r'.{0,100}.{0,100}x']
HOSTILE = ['a' * 999 + 'b', 'a' * 1000, '1' * 999 + 'x', ' ' * 999 + '!', '-' * 999 + 'x', '=' * 999 + 'x', 'A' * 999 + '-', '1.' * 500, 'ab' * 500, 'x' * 1000,
           'a\n' * 500, '@' * 1000, 'aaaa@' * 200]


class RegexCheckTests(unittest.TestCase):
    def test_the_common_patterns_are_accepted(self):
        for pattern in COMMON_PATTERNS:
            with self.subTest(pattern=pattern):
                check_pattern(pattern)

    def test_a_slow_pattern_is_refused(self):
        for pattern in SLOW_PATTERNS:
            with self.subTest(pattern=pattern):
                with self.assertRaises(ValueError):
                    check_pattern(pattern)

    def test_every_accepted_pattern_takes_under_50_ms_on_hostile_cells(self):
        for pattern in ACCEPTED_PATTERNS:
            check_pattern(pattern)
            for text in HOSTILE:
                with self.subTest(pattern=pattern, text=text[:6]):
                    started = time.perf_counter()
                    regexp_extract(text, pattern)
                    self.assertLess(time.perf_counter() - started, 0.05)

    def test_a_cell_longer_than_the_cap_is_counted_not_cut(self):
        self.assertIsNone(regexp_extract('7' * 1001, '[0-9]+'))
        self.assertEqual(regexp_extract('7' * 1000, '[0-9]+'), '7' * 1000)


class ReviewFixTests(Workspace):
    def test_json_null_is_counted_apart_and_nan_and_infinity_are_bad_json(self):
        rows = [{'id': '1', 'doc': '{"a": null}'}, {'id': '2', 'doc': '{"a": NaN}'}, {'id': '3', 'doc': '{"a": 1e400}'}, {'id': '4', 'doc': '{"a": Infinity}'},
                {'id': '5', 'doc': '{"a": 2}'}]
        tables = store(self.conn, {'nulls': rows})
        report = self.run_ops([{'op': 'json_extract', 'column': 'doc', 'path': '$.a', 'as': 'a'}], 'nulls', tables=tables)['t']['operators'][0]
        self.assertEqual((report['affected'], report['null_in_source'], report['bad_json']), (1, 1, 3))
        self.assertEqual([e['row'] for e in report['bad_json_examples']], [2, 3, 4])
        explode = self.run_ops([{'op': 'json_explode', 'column': 'doc', 'path': '$.a'}], 'nulls', tables=tables)['t']['operators'][0]
        self.assertEqual((explode['not_array'], explode['null_in_source'], explode['bad_json']), (1, 1, 3))   # only "2" is kept as one row holding it

    def test_ceil_and_floor_of_a_big_number_do_not_crash_and_an_infinite_one_is_counted(self):
        tables = store(self.conn, {'big': [{'n': '1000000000000'}, {'n': '3'}]})
        for fn in ('ceil', 'floor'):
            with self.subTest(fn=fn):
                values = [r[-1] for r in self.rows([{'op': 'calc', 'name': 'v', 'expression': f'{fn}(n * n)'}], 'big', tables)]
                self.assertEqual(values, [1e24, 9])
                report = self.run_ops([{'op': 'calc', 'name': 'v', 'expression': f'{fn}(n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n * n)'}],
                                      'big', tables=tables)['t']['operators'][0]
                self.assertEqual((report['errors'], report['error_rows']), (1, [1]))   # 1e312 is past what a number can hold: counted, not a crash

    def test_latest_counts_the_groups_rows_with_an_empty_key_make(self):
        rows = [{'k1': '', 'k2': 'x', 'o': '1'}, {'k1': None, 'k2': 'x', 'o': '2'}, {'k1': None, 'k2': 'x', 'o': '3'}, {'k1': 'a', 'k2': None, 'o': '4'},
                {'k1': 'a', 'k2': 'x', 'o': '5'}]
        tables = store(self.conn, {'keys': rows})
        report = self.run_ops([{'op': 'latest', 'keys': ['k1', 'k2'], 'order_by': 'o'}], 'keys', tables=tables)['t']['operators'][0]
        self.assertEqual((report['rows_out'], report['blank_key_rows'], report['blank_key_groups']), (4, 4, 3))   # '' and empty are two groups; (a, empty) a third
        self.assertIn('3 组', report['text'])
        self.assertNotIn('算作一组', report['text'])

    def test_lpad_keeps_a_longer_text_whole_and_counts_it(self):
        tables = store(self.conn, {'codes2': [{'s': '7'}, {'s': '123456'}, {'s': '42'}]})
        op = {'op': 'calc', 'name': 'v', 'expression': "lpad(s, 4, '0')"}
        self.assertEqual([r[-1] for r in self.rows([op], 'codes2', tables)], ['0007', '123456', '0042'])
        report = self.run_ops([op], 'codes2', tables=tables)['t']['operators'][0]
        [notice] = report['notices']
        self.assertEqual((notice['kind'], notice['rows']), ('lpad_longer', 1))
        self.assertIn('没有截短', notice['text'])
