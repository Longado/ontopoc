"""More operators of a transform step, each reporting its own counts and failures: the latest row per group (latest), expression functions (ceil, floor, mod,
power, trim, lpad, regexp_extract, split_index, dayofweek, quarter, date_format), a text split into columns (split_columns), choosing, renaming and ordering
columns inside a step (select_columns), a JSON path into a column (json_extract), a JSON array into rows (json_explode) and a constant (constant: the run's
time or a row number). Expected values are worked out here, by hand or with plain Python and a hand-written SQL statement, not by the code under test.
Invented fixtures only."""
import json
import multiprocessing
import os
import signal
import subprocess
import sys
import time
import unittest
import unittest.mock
from urllib.parse import quote

from ontology_poc_generator.pipeline_expr import check_pattern, compile_expression
from ontology_poc_generator.pipeline_funcs import regexp_extract
from ontology_poc_generator import pipeline_regex
from ontology_poc_generator.pipeline_regex import PatternFailed, PatternTooSlow, pattern_scope
from ontology_poc_generator.pipelines import PipelineRunError, check_pipeline, run_pipeline
from ontology_poc_generator.pipeline_ops import new_context
from tests.test_object_relations import table_csv
from tests.test_pipeline_ops import Workspace, store
from tests.test_two_person import SigningTestCase

# The budget for the tests that use regexp_extract without being about its budget: its worker's start-up counts inside the budget, and a busy
# machine can start it slowly. The tests about the budget keep its real values (2 s for a preview, 1 s, 0.5 s, 0.01 s where set).
INCIDENTAL_PATTERN_BUDGET = 30.0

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

    @unittest.mock.patch.object(pipeline_regex, 'BUDGET_PREVIEW', INCIDENTAL_PATTERN_BUDGET)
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


    def test_a_run_whose_pattern_is_too_slow_fails_and_writes_nothing(self):
        from unittest import mock
        spec = {'steps': [{'id': 'in', 'type': 'input', 'dataset': 'cells'}, {'id': 't', 'type': 'transform', 'from': 'in', 'operators': [
            {'op': 'calc', 'name': 'v', 'expression': "regexp_extract(s, '.*.*.*x')"}]}, {'id': 'out', 'type': 'output', 'from': 't', 'name': 'slow_cells'}]}
        with self.service() as (base, out):
            ann = self.people(base, 'ann', 'bob')['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table_csv('cells.csv', [{'s': 'ab'}, {'s': 'y' * 999}])]})[0], 200)
            self.assertEqual(ann.post(PIPELINES, {'name': '慢规则', 'description': '一条在数据上很慢的规则', 'spec': spec})[0], 200)
            preview = ann.post(f'{PIPELINES}/preview', {'id': '慢规则', 'node': 't'})
            self.assertEqual(preview[0], 409, preview)   # the preview budget, 2 s
            self.assertIn('每步限 2 秒', preview[1]['error'])
            with mock.patch.object(pipeline_regex, 'BUDGET_RUN', 1.0):
                status, run = ann.post(f'{PIPELINES}/run', {'id': '慢规则'})
            self.assertEqual((status, run['status']), (200, 'failed'), run)
            self.assertIn('每步限 1 秒', run['error'])
            self.assertIn('第 2 行', run['error'])
            self.assertEqual(ann.get(f'/api/workspace/datasets/{quote("slow_cells")}')[0], 404)
            self.assertEqual(workers(), [])


# --- the review of 2a98c2bd -------------------------------------------------------------------------------------------------------------------------------

COMMON_PATTERNS = {r'[A-Z]+-[0-9]+': ('id AB-12 x', 'AB-12'), r'\w+@\w+': ('mail ann@example', 'ann@example'), r'(\d+)\.(\d+)': ('v 3.14', '3.14'),
                   r'\s*(\w+)\s*': ('  word  ', '  word  '), r'^[^-]+-(.*)$': ('left-right-end', 'left-right-end'), r'.*-(\d+)$': ('a-b-42', 'a-b-42')}
REFUSED_AT_SAVE = [r'(a+)+$', r'(a|ab)*', r'(a)\1', r'(?=a)b', r'(?<=a)b', r'(\w+\s?)+$', r'(?i)abc', r'(?i:a)+A+(?i:a)+A+!', 'a' * 201, r'a{0,101}']
# the patterns the recheck of e8892bba found slow (each over 10 s on its cell), with a 1000-character cell that makes them slow
REVIEWER_SLOW = [(r'\w+α+\w+!', 'α' * 999), (r'α+α+α+α+!', 'α' * 999), (r'[α-ω]+[α-ω]+[α-ω]+[α-ω]+!', 'α' * 999), (r'.*α.*α.*α.*x', 'α' * 999),
                 (r'[中伀-俿]+[文伀-俿]+[中伀-俿]+!', '伀' * 999), (r'(?i:a)+A+(?i:a)+A+!', 'A' * 999)]


def workers() -> list:
    return [p for p in multiprocessing.active_children() if p.name == 'ontopoc-pattern-worker']


class RegexCheckTests(unittest.TestCase):
    def test_the_common_patterns_are_accepted_and_the_cheap_bans_refuse_at_save(self):
        for pattern in COMMON_PATTERNS:
            with self.subTest(pattern=pattern):
                check_pattern(pattern)
        for pattern in REFUSED_AT_SAVE:
            with self.subTest(pattern=pattern):
                with self.assertRaises(ValueError):
                    check_pattern(pattern)

    def test_the_worker_is_started_with_spawn(self):
        self.assertEqual(pipeline_regex._SPAWN.get_start_method(), 'spawn')

    def test_each_slow_pattern_the_recheck_found_is_stopped_within_its_budget_plus_1_s(self):
        with pattern_scope(1.0) as scope:
            for pattern, cell in REVIEWER_SLOW:
                with self.subTest(pattern=pattern):
                    scope.begin_step()
                    scope.run([('x', 0, ['x'])])   # the worker started: its start is not the pattern's time
                    started = time.monotonic()
                    with self.assertRaises(PatternTooSlow) as caught:
                        scope.run([('[0-9]+', 0, ['12', '7']), (pattern, 0, ['short', cell])], [1, 2, 3, 4])
                    self.assertLess(time.monotonic() - started, 2.0)
                    self.assertEqual(caught.exception.row, 4)
                    self.assertEqual(workers(), [])   # killed, not left running
        self.assertEqual(workers(), [])

    def test_a_cell_longer_than_the_cap_is_counted_not_cut(self):
        self.assertIsNone(regexp_extract('7' * 1001, '[0-9]+'))
        self.assertEqual(regexp_extract('7' * 1000, '[0-9]+'), '7' * 1000)


# a server stand-in: it starts a worker on a slow pattern and waits on it in the main thread or in a thread of its own (as a request does). It prints the worker's
# pid once the worker is inside the slow cell (the worker marks the cell it is on), so a signal sent after that line always finds the server waiting on the worker.
# Ctrl-C is a KeyboardInterrupt here as in a server started from a terminal: a test run started as a background job of a shell inherits SIGINT ignored.
DRIVER = """
import os, signal, sys, threading, time
from ontology_poc_generator.pipeline_regex import pattern_scope
signal.signal(signal.SIGINT, signal.default_int_handler)
where, budget = sys.argv[1], float(sys.argv[2])

def work():
    with pattern_scope(budget) as scope:
        scope.run([('x', 0, ['x'])])

        def inside(at=scope.at, pid=scope.process.pid):
            while at.value != 0:   # -1 between jobs; 0 once the worker is on the slow job's only cell
                time.sleep(0.01)
            os.write(1, b'%d\\n' % pid)   # not print: a daemon thread inside sys.stdout's lock at exit aborts Python (a macOS crash report)
        threading.Thread(target=inside, daemon=True).start()
        scope.run([(r'\\w+α+\\w+!', 0, ['α' * 999])])

if where == 'main':
    work()
else:
    threading.Thread(target=work, daemon=(where == 'daemon')).start()
    try:
        while True:
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
"""


def alive(pid: int) -> bool:
    """Running: a process that has ended but whose parent has not yet collected it (a zombie, state Z) is not."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    state = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith('Z')


class WorkerEndsTests(unittest.TestCase):
    """The worker does not outlive the server, whatever happens to the server: killed, interrupted, or frozen."""

    def start(self, where='main', budget=10.0):
        env = {**os.environ, 'PYTHONPATH': os.pathsep.join([os.path.abspath('src'), os.path.abspath('.')])}
        server = subprocess.Popen([sys.executable, '-c', DRIVER, where, str(budget)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
        self.addCleanup(lambda: (server.poll() is None and server.kill(), server.wait(), server.stdout.close()))
        worker = int(server.stdout.readline())   # written once the worker is inside the slow cell
        self.assertTrue(alive(worker))
        return server, worker

    def gone_within(self, pid: int, seconds: float) -> float:
        started = time.monotonic()
        while alive(pid) and time.monotonic() - started < seconds:
            time.sleep(0.05)
        self.assertFalse(alive(pid), f'the worker {pid} is still running after {seconds} s')
        return time.monotonic() - started

    def test_a_server_killed_with_sigkill_or_sigterm_leaves_no_worker(self):
        for signum in (signal.SIGKILL, signal.SIGTERM):
            with self.subTest(signal=signum):
                server, worker = self.start(budget=10.0)
                os.kill(server.pid, signum)
                self.assertLess(self.gone_within(worker, 10.0 + 2.0), 2.0)   # well inside budget + 2 s: it saw its parent go

    def test_ctrl_c_stops_the_server_and_its_worker_promptly(self):
        for where in ('main', 'daemon', 'thread'):
            for group in (False, True):   # to the server alone, and to the whole group as a terminal sends it
                with self.subTest(where=where, group=group):
                    server, worker = self.start(where, budget=10.0)
                    (os.killpg if group else os.kill)(server.pid, signal.SIGINT)
                    self.assertLess(self.gone_within(worker, 10.0 + 2.0), 2.0)
                    server.wait(timeout=5)

    def test_a_frozen_server_does_not_keep_the_worker_past_its_budget(self):
        server, worker = self.start(budget=1.0)
        os.kill(server.pid, signal.SIGSTOP)   # alive but never kills it: the worker's own clock and CPU limit do
        self.addCleanup(lambda: os.kill(server.pid, signal.SIGCONT) if server.poll() is None else None)
        self.gone_within(worker, 1.0 + 2.0)


class WorkerAnswerTests(unittest.TestCase):
    def test_the_start_up_counts_inside_the_budget(self):
        with pattern_scope(0.01) as scope:
            with self.assertRaises(PatternTooSlow) as caught:
                scope.run([('[0-9]+', 0, ['12'])])
        self.assertIn('启动也算在内', str(caught.exception))
        self.assertEqual(workers(), [])

    def test_a_worker_that_dies_after_the_budget_is_a_slow_pattern_naming_the_last_row_sent(self):
        class DiesLate:   # under load the worker's own clock or CPU limit can end it before the server's wait does: the server then reads an end of file, late
            def __init__(self, scope):
                self.scope = scope

            def send(self, _):
                pass

            def poll(self, timeout):
                time.sleep(timeout + 0.05)
                return True

            def recv(self):
                raise EOFError

            def close(self):
                pass

        with pattern_scope(30.0) as scope:   # a roomy budget for the worker to start in: its start-up counts in the budget, and a loaded machine spawns slowly
            scope.run([('x', 0, ['x'])])
            scope.budget = scope.left = 0.5   # the step's budget from here on: what the worker that dies late is measured against
            scope.pipe.close()
            scope.pipe = DiesLate(scope)
            with self.assertRaises(PatternTooSlow) as caught:
                scope.run([('[0-9]+', 0, ['12', 'ab', 'cd'])], [4, 7, 9])
        self.assertEqual(caught.exception.row, 9)
        self.assertIn('每步限 0.5 秒', str(caught.exception))
        self.assertIn('第 9 行', str(caught.exception))
        self.assertEqual(workers(), [])

    def test_a_worker_that_dies_before_the_budget_has_a_reason_of_its_own(self):
        with pattern_scope(10.0) as scope:
            scope.run([('x', 0, ['x'])])
            os.kill(scope.process.pid, signal.SIGKILL)
            scope.process.join(5)
            with self.assertRaises(PatternFailed) as caught:
                scope.run([('[0-9]+', 0, ['12'])], [1])
        self.assertNotIsInstance(caught.exception, PatternTooSlow)
        self.assertIn('时限之前就停了', str(caught.exception))
        self.assertEqual(workers(), [])

    def test_an_answer_that_is_not_one_text_or_none_per_cell_fails_the_step(self):
        class Lying:
            def __init__(self, answer):
                self.answer = answer

            def send(self, _):
                pass

            def poll(self, _):
                return True

            def recv(self):
                return self.answer

            def close(self):
                pass

        for answer in ([[1, None]], [['a']], [['a', None], ['b']], 'a', [('a', None)]):
            with self.subTest(answer=answer):
                with pattern_scope(INCIDENTAL_PATTERN_BUDGET) as scope:
                    scope.run([('x', 0, ['x'])])
                    scope.pipe.close()
                    scope.pipe = Lying(answer)
                    with self.assertRaises(PatternFailed) as caught:
                        scope.run([('[0-9]+', 0, ['12', 'ab'])])
                    self.assertNotIsInstance(caught.exception, PatternTooSlow)
                    self.assertIn('结果不对', str(caught.exception))
                self.assertEqual(workers(), [])


class PatternWorkerTests(Workspace):
    @unittest.mock.patch.object(pipeline_regex, 'BUDGET_PREVIEW', INCIDENTAL_PATTERN_BUDGET)
    def test_the_common_patterns_give_their_results_through_a_run_and_leave_no_worker(self):
        cells = [cell for cell, _ in COMMON_PATTERNS.values()]
        tables = store(self.conn, {'cells': [{'s': c} for c in cells]})
        for pattern, (cell, wanted) in COMMON_PATTERNS.items():
            with self.subTest(pattern=pattern):
                values = [r[-1] for r in self.rows([{'op': 'calc', 'name': 'v', 'expression': f"regexp_extract(s, '{pattern}')"}], 'cells', tables)]
                self.assertEqual(values, [regexp_extract(c, pattern) for c in cells])   # the worker gives what re gives here
                self.assertEqual(values[cells.index(cell)], wanted)
        group = [r[-1] for r in self.rows([{'op': 'calc', 'name': 'v', 'expression': r"regexp_extract(regexp_extract(s, '(\d+)\.(\d+)', 2), '[0-9]')"}], 'cells', tables)]
        self.assertEqual(group, [None, None, '1', None, None, None])
        self.assertEqual(workers(), [])

    def test_a_slow_pattern_fails_the_step_naming_its_budget_and_row_and_leaves_no_worker(self):
        tables = store(self.conn, {'hostile': [{'s': 'a-1'}, {'s': 'α' * 999}, {'s': 'b-2'}]})
        started = time.monotonic()
        with self.assertRaises(PipelineRunError) as caught:
            self.run_ops([{'op': 'calc', 'name': 'v', 'expression': r"regexp_extract(s, '\w+α+\w+!')"}], 'hostile', tables=tables, ctx={**new_context(), 'pattern_budget': 1.0})
        self.assertLess(time.monotonic() - started, 1.0 + 1.0 + 3.0)   # the budget, a second, and the worker's start
        self.assertIn('步骤 t', str(caught.exception))
        self.assertIn('每步限 1 秒', str(caught.exception))
        self.assertIn('第 2 行', str(caught.exception))
        self.assertEqual(workers(), [])
        report = self.run_ops([{'op': 'calc', 'name': 'v', 'expression': r"regexp_extract(s, '[a-z]-(\d)')"}], 'hostile', tables=tables)['t']['operators'][0]
        self.assertEqual((report['errors'], report['error_rows']), (1, [2]))   # the same data with a quick pattern: row 2 has no match, counted
        self.assertEqual(workers(), [])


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
