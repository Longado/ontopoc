"""G6.2: the explorer counts, filters, groups and pages in SQLite now. This test asks the explorer and its old self (tests/explorer_oracle.py, which loaded
every row into Python) the same questions and requires the same answers, byte for byte as the service would send them: any difference is a bug in the new
path.

  - Readings (ReadingsAgree): each SQL reading in row_sql against the Python one it stands for, on every key spelling of the D-4 table, on hand-picked
    numbers, spaces and letters whose case folds oddly, and on generated text.
  - Worlds (PlantedWorld, KeyWorld, MadeWorld): the planted tables with a view, a derived property and the confirmed relations; the D-4 key table (key
    spellings, twins, composite keys, a relation between spellings, a row rule); and a made table with every key spelling stored, values neither reading
    agrees on easily, a row missing from the middle of the table, per-row formulas and a view on one, two types on one dataset, value, attribute, all-rows
    and no-row rules, a kept column and a viewer. For every person (and the local no-sign-in one) each world is asked the explorer's questions: the field list, pages, every filter on every field
    with values from the data and from the key table, search words, row numbers, views, pivots over every relation from both ends, charts of every kind on
    every group, measure and statistic, the groups through a relation, and one object page each.

Each world prints how many questions it asked (ONTOPOC_DIFF_VERBOSE=1).

The worlds ask every question with ONTOPOC_DIFF_FULL=1 (the differential job of .github/workflows/tests.yml). The default suite asks a stratified sample
(Differential.taken): every shape of question once (type, field, operator, chart and the classes of its values: NULL, BLOB, NUL, control characters, wide
digits, case, spaces...), every kind of question for every person, and one in STRIDE of the rest (the full worlds took 262 s of 1,245 s of the suite on
2026-12-09)."""
from __future__ import annotations

import contextlib
import copy
import json
import os
import random
import sqlite3
import unittest
import zlib
from unittest import mock

from ontology_poc_generator import accounts, derived_properties, explorer, heavy_work, object_types, pipeline_regex, row_rules, row_sql
from ontology_poc_generator.object_types import TypeRefused
from ontology_poc_generator.workspace_store import _canonical, _quote, open_workspace
from tests import explorer_oracle as oracle
from tests.test_explorer import UseLayerCase
from tests.test_one_key_resolver import CASES, Matrix
from tests.test_two_person import SigningTestCase
from tests.test_which_ones import csv_part

SPELLINGS = sorted({str(v) for _, _, key in CASES for v in key.values()} | {'7', '007', 'RX-A', '1.50', 'R 7', '42', 'HID-9', '3', '3.00', 'A', '01', '1', '2.0', '10'})
NUMBERS = ['1.50\x00', '7.0\x00', '\uff11\uff12', '\r12\r', '2000', ' 2000.0', '2000.0000000001', '1999.9999999999', '1e3', '1E3', 'inf', '-inf', 'nan', 'Infinity', '1_000', '١٢', '１２', '', None, '-0', '+5', '.5',
           '5.', ' 12 ', 'abc', '3.14159', '1' + '0' * 20, '0.1', '-0.0', '0000123', '99999999999999999', '1.0000000000000002', '-2000', '7']
TEXTS = ['Kelvin K', 'straße', 'STRASSE', 'İstanbul', 'eﬀort', 'plain', ' Spaced ', '', None, 'MiXeD', '日本語', 'ǅ', 'a b', '　x　',
         '​zw', 'ǈ', 'σς', 'ΣΑΣ', 'tab\t', '\n', 'x,y', 'k\x00K', 'ss\x00', '\x00\u00e9', '\u00e9\r', '\x1fstra\x1f', '\u03c3\x7f']
WORDS = ['k', 'ss', 'i̇', 'ff', 'stra', '日本', 'x', 'SPACED', 'σ', 'zw', '7', '.5', 'west', 'Kelvin']
KIND_SPELLINGS = ['0', '1', '2', '01', '2.0', ' 1', '1 ', '-0', None, '', 'x', '1\x00', '1.0\x00', '\r1', '\uff11', '1\r\n']
# what SQLite's text functions read otherwise than Python: a NUL ends the text for GLOB, substr, unicode, trim and length; control characters, some of which
# str.strip() takes as whitespace (\x1c-\x1f, \x85) and some not (\x00, \x01, \x7f); full-width and Arabic-Indic digits, which float() reads and GLOB [0-9] does not
ODD = ['7.0\x00', '1.50\x00', '\x00', 'a\x00b', ' 7\x00', '\x007', '7\x00 ', '\x00 ', '\r7\r', '7\r\n', '\x1f7\x1e', '\x0b1\x0c', '\x857\x85', '\uff11\uff12', '\uff17',
       '\u0667', '1.5\x00x', '-0\x00', '2.0\x00', 'K\x00\u00df', '\x01', '\x7f', '7\x01', '\x1c', 'west\x00', '\x00west', '1e3\x00', '\uff11.5']
# a cell SQLite holds as a BLOB (a TEXT column keeps a BLOB as it is), read in Python as bytes; invalid UTF-8 among them
BLOBS = [b'\xff\xfe7', b'7', b'1.50', b'', b'\x00', b' 7 ', b'\xc3\xa9', b'west']


def outcome(fn, *args):
    """What a call answers, as the service would send it, or how it refuses."""
    try:
        return ('ok', json.dumps(fn(*args), ensure_ascii=False, sort_keys=False))
    except TypeRefused as exc:
        return ('refused', str(exc), exc.status)
    except (ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        return ('error', type(exc).__name__, str(exc))


def rows_seen(got: dict) -> str:
    """select()'s rows as the callers read them (published_functions, agent_access)."""
    return json.dumps(got['rows'], ensure_ascii=False) + json.dumps(got.get('pivot'), ensure_ascii=False) + json.dumps(got['used'])


class ReadingsAgree(unittest.TestCase):
    """row_sql against the Python readings, value by value."""

    def values(self) -> list:
        rnd = random.Random(20261208)
        alphabet = '0123456789.-+ \t\x00\r\x1f\x85\x01\uff11\u0667 　ab١eE_xKKß'
        made = [''.join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 9))) for _ in range(20000)]
        return [*ODD, *SPELLINGS, *NUMBERS, *TEXTS, *KIND_SPELLINGS, *made, *(s + o for s in SPELLINGS[:10] for o in ODD[:6]), *(f' {s}' for s in SPELLINGS), *(f'{s}　' for s in SPELLINGS)]

    def table(self, values):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        row_sql.register(conn)
        conn.execute('CREATE TABLE t (v TEXT)')
        conn.executemany('INSERT INTO t VALUES (?)', [(v,) for v in values])
        return conn

    def test_row_text_and_canonical_read_every_value_as_python_does(self):
        values = self.values()
        conn = self.table(values)
        got = conn.execute(f'SELECT v, {row_sql.row_text("v")}, {row_sql.canonical_sql("v")} FROM t ORDER BY rowid').fetchall()
        self.assertEqual(len(got), len(values))
        for v, text, form in got:
            self.assertEqual(text, explorer._row_text(v), repr(v))
            self.assertEqual(form, _canonical(v), repr(v))

    def test_a_cell_held_as_bytes_reads_as_python_reads_the_bytes(self):
        conn = self.table(BLOBS)
        self.assertEqual({t for (t,) in conn.execute('SELECT typeof(v) FROM t')}, {'blob'})
        got = conn.execute(f'SELECT v, {row_sql.row_text("v")}, {row_sql.canonical_sql("v")} FROM t ORDER BY rowid').fetchall()
        self.assertEqual([(text, form) for _, text, form in got], [(explorer._row_text(v), _canonical(v)) for v in BLOBS])
        for word in ('7', 'x', 'west', 'b'):
            sql, params = row_sql.contains('t', word)
            got = conn.execute(f'SELECT v, {sql} FROM (SELECT v, {row_sql.row_text("v")} AS t FROM t) WHERE t IS NOT NULL', params).fetchall()
            self.assertEqual([bool(h) for _, h in got], [word in explorer._row_text(v).casefold() for v in BLOBS if explorer._row_text(v) is not None])
        for op in ('gt', 'le'):
            sql, params = row_sql.number_cmp('t', op, 1.0)
            got = conn.execute(f'SELECT {sql} FROM (SELECT v, {row_sql.row_text("v")} AS t FROM t) WHERE t IS NOT NULL', params).fetchall()
            self.assertEqual([bool(h) for (h,) in got], [False] * len(got))   # str(bytes) is b'...', never a number

    def test_a_lone_surrogate_cannot_reach_a_table(self):
        """Not in the generator: sqlite3 refuses to store it, so no dataset holds one."""
        conn = self.table([])
        with self.assertRaises(UnicodeEncodeError):
            conn.execute('INSERT INTO t VALUES (?)', ('a\ud800',))

    def test_a_number_compared_with_a_bound_reads_as_python_float_reads_it(self):
        values = [*NUMBERS, *self.values()[:3000]]
        conn = self.table(values)
        bounds = ['2000', '0', '-0', '1e3', '12', '0.5', '3.14159', '1' + '0' * 20, '1999.9999999999', 'inf', '-inf', '١٢', '5']
        asked = 0
        for wanted in bounds:
            b = explorer._number(wanted)
            for op in ('gt', 'ge', 'lt', 'le'):
                sql, params = row_sql.number_cmp('t', op, b)
                got = conn.execute(f'SELECT v, {sql} FROM (SELECT v, {row_sql.row_text("v")} AS t FROM t) WHERE t IS NOT NULL', params).fetchall()
                for v, hit in got:
                    a = explorer._number(explorer._row_text(v))
                    want = a is not None and {'gt': a > b, 'ge': a >= b, 'lt': a < b, 'le': a <= b}[op]
                    self.assertEqual(bool(hit), want, (v, op, wanted))
                    asked += 1
        self.assertGreater(asked, 10000)

    def test_contains_folds_case_as_casefold_does(self):
        conn = self.table([*TEXTS, *self.values()[:2000]])
        for word in [*WORDS, 'É', 'ǆ', 'ß']:
            sql, params = row_sql.contains('t', word.strip())
            for v, hit in conn.execute(f'SELECT v, {sql} FROM (SELECT v, {row_sql.row_text("v")} AS t FROM t) WHERE t IS NOT NULL', params):
                self.assertEqual(bool(hit), word.strip().casefold() in explorer._row_text(v).casefold(), (v, word))

    def test_a_row_rule_keeps_the_rows_keeps_keeps(self):
        rnd = random.Random(7)
        records = [{'team': rnd.choice(['west', ' west', 'WEST', 'east', '', None, '7', '7.0', '007', *ODD]), 'k': rnd.choice(KIND_SPELLINGS)} for _ in range(600)]
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        row_sql.register(conn)   # a value SQLite would read otherwise goes to the Python reading
        conn.execute('CREATE TABLE t ("team" TEXT, "k" TEXT)')
        conn.executemany('INSERT INTO t VALUES (?, ?)', [(r['team'], r['k']) for r in records])
        limits = [None, [], [[]], [[('team', 'west')]], [[('team', ' west ')], [('k', '1')]], [[('team', '7'), ('team', 'east')]], [[('missing', 'x')]],
                  [[('missing', None)]], [[('k', '2.0'), ('team', 'WEST')], [('team', 'west'), ('team', 'east')]], [[('team', '7')]], [[('k', '1')]], [[('team', 'west\x00')]]]
        for limit in limits:
            sql, params = row_sql.rule_sql(limit, {'team', 'k'}, _quote)
            got = [bool(x) for (x,) in conn.execute(f'SELECT ({sql}) FROM t ORDER BY rowid', params)]
            self.assertEqual(got, [row_rules.keeps(r, limit) for r in records], limit)


FULL = os.environ.get('ONTOPOC_DIFF_FULL') == '1'
STRIDE = 1 if FULL else int(os.environ.get('ONTOPOC_DIFF_STRIDE', 20))
LEAST = 5000 if FULL else 5000 // STRIDE   # questions a world asks at least


def value_classes(v) -> tuple:
    """The classes of a value the two readings may part on: NULL, a BLOB, empty, blank, NUL, other control characters, spaces at an edge, digits that are not
    ASCII, letters that are not ASCII, a case that folds otherwise than it lowers (ß, the Kelvin sign), capitals, a long value, a number; a page or row number
    by its size."""
    if v is None:
        return ('null',)
    if isinstance(v, bytes):
        return ('blob',)
    if isinstance(v, bool):
        return (str(v),)
    if isinstance(v, (int, float)):
        return ('number<=0',) if v <= 0 else ('number',) if v < 100 else ('number_big',)
    s = str(v)
    if s == '':
        return ('empty',)
    found = set()
    if not s.strip():
        found.add('blank')
    if '\x00' in s:
        found.add('nul')
    if any((ord(c) < 32 or 0x7f <= ord(c) < 0xa0) and c != '\x00' for c in s):
        found.add('control')
    if s != s.strip():
        found.add('edge_space')
    if any(c.isdigit() and not c.isascii() for c in s):
        found.add('wide_digit')
    if any(c.isalpha() and not c.isascii() for c in s):
        found.add('non_ascii_letter')
    if s.casefold() != s.lower():
        found.add('folds_otherwise')
    if any(c.isupper() for c in s):
        found.add('capital')
    if len(s) > 100:
        found.add('long')
    try:
        float(s.strip())
        found.add('number')
    except ValueError:
        pass
    return tuple(sorted(found)) or ('text',)


NAMED = {'type', 'field', 'relation', 'group', 'measure', 'op', 'kind', 'fn', 'side', 'order', 'top', 'bins', 'id', 'other'}   # kept as they are in a shape


def shape(x):
    """A question's shape: its settings as they are (type, field, relation, group, measure, operator, chart), its values by class (value_classes), a list of
    rows by its length; two questions of one shape ask the same of the code, on values of the same classes."""
    if isinstance(x, dict):
        return tuple(sorted((k, v if k in NAMED and not isinstance(v, (dict, list)) else shape(v)) for k, v in x.items()))
    if isinstance(x, list):
        return ('list', min(len(x), 3), *sorted({shape(v) for v in x}, key=repr)[:3])
    return value_classes(x)


@contextlib.contextmanager
def formulas_read_once(conn, *also):
    """derived_properties.evaluate on the test's connection (and on the names in `also`, (module, name)), kept while nothing is written: every reading works
    every formula of a type out each time it reads the type's rows, the same values for every question asked of one world (a write or another connection's
    commit makes a new key). Both readings of a differential reach it through the same evaluate, so keeping its result changes nothing they are compared on."""
    real, kept = derived_properties.evaluate, {}

    def evaluate(c, content, user=None, *args, **kwargs):
        if c is not conn or args or kwargs:
            return real(c, content, user, *args, **kwargs)
        key = (json.dumps(content, sort_keys=True, default=str), json.dumps(user, sort_keys=True, default=str), conn.total_changes,
               conn.execute('PRAGMA data_version').fetchone()[0])
        if key not in kept:
            kept[key] = real(c, content, user)
        return copy.deepcopy(kept[key])
    with contextlib.ExitStack() as stack:
        for module, name in ((derived_properties, 'evaluate'), *also):
            stack.enter_context(mock.patch.object(module, name, evaluate))
        yield


class Differential:
    """Asks a world's explorer questions of the explorer and of the oracle, as every person of the world."""
    asked = 0

    def taken(self, what: str, args: tuple) -> bool:
        """Whether this question is asked: all of them with ONTOPOC_DIFF_FULL=1. Else, stratified: the first question of each shape in the world (its words
        without the person, and shape(): the type, field, operator, chart settings and the classes of its values), so every class of value, operator, chart
        and relation is asked of the world; the first of each kind for each person, so every person (row rules, hidden columns, a viewer, no sign-in) is
        asked every kind; and then one in STRIDE, starting at a place of its own for each kind and person. The same questions on every run."""
        if STRIDE == 1:
            return True
        kind = what.split(' {', 1)[0]
        stratum = (kind.split(' ', 1)[-1], *(a if isinstance(a, str) else shape(a) for a in args[2:]))   # a type's name as it is
        seen = self.__dict__.setdefault('_seen', {})
        strata = self.__dict__.setdefault('_strata', set())
        n = seen[kind] = seen.get(kind, -1) + 1
        first = stratum not in strata
        strata.add(stratum)
        return first or n == 0 or (n + zlib.crc32(kind.encode())) % STRIDE == 0

    def same(self, what, new_fn, old_fn, *args):
        if not self.taken(what, args):
            return
        new, old = outcome(new_fn, *args), outcome(old_fn, *args)
        self.asked += 1
        if new != old:
            self.fail(f'{what} {args[1:]!r}\nnew: {new}\nold: {old}')

    def askers(self, conn) -> list:
        return [None, *(accounts.get_user(conn, uid) for (uid,) in conn.execute('SELECT id FROM user ORDER BY id'))]

    def values_of(self, conn, user, english) -> dict:
        try:
            table = oracle._load(conn, user, english)
        except TypeRefused:
            return {}
        out = {}
        for f in table['fields']:
            seen = list(dict.fromkeys(str(oracle._value(r, f)) for r in table['rows'] if oracle._value(r, f) is not None))
            out[f['key']] = seen[:6]
        return out

    def ask_world(self, conn, types: list[str], every_filter: bool = True):
        for user in self.askers(conn):
            for english in types:
                self.ask_type(conn, user, english, every_filter)
        if os.environ.get('ONTOPOC_DIFF_VERBOSE'):
            print(f'{type(self).__name__}: {self.asked} questions, the same answer to each')
        return self.asked

    def ask_type(self, conn, user, english, every_filter):
        who = user and user['username']
        self.same('meta', explorer.explore_meta, oracle.explore_meta, conn, user, english)
        try:
            frame = oracle._load(conn, None, english)
        except TypeRefused:
            return
        fields = frame['fields']
        values = self.values_of(conn, user, english)
        q = lambda **more: {'type': english, **more}
        for page in (1, 2, 3, 99, 0, -1):
            self.same(f'{who} table page', explorer.explore_table, oracle.explore_table, conn, user, q(), page)
        self.same(f'{who} select', lambda *a: rows_seen(explorer.select(*a)), lambda *a: rows_seen(oracle.select(*a)), conn, user, explorer.normalize_query(q()))
        for f in fields:
            picked = values.get(f['key'], [])
            spellings = [*picked, *(SPELLINGS if every_filter and f['key'] not in self.EDGE else SPELLINGS[:8]), *NUMBERS[:12], 'zz', '  ']   # EDGE: every number, fewer texts
            for op in explorer.FILTER_OPS:
                for value in (spellings if op not in explorer.NO_VALUE else ['']):
                    if value is None:
                        continue
                    query = q(filters=[{'field': f['key'], 'op': op, 'value': value}])
                    self.same(f'{who} filter', explorer.explore_table, oracle.explore_table, conn, user, query, 1)
        for word in WORDS:
            self.same(f'{who} search', explorer.explore_table, oracle.explore_table, conn, user, q(search=word), 1)
        for rows in ([1], [2, 3, 5], [1, 10 ** 6], list(range(1, 60))):
            self.same(f'{who} rows', explorer.explore_table, oracle.explore_table, conn, user, q(rows=rows), 1)
        for view in [v['name'] for v in oracle.list_views(conn, english, None)] + ['no such view']:
            self.same(f'{who} view', explorer.explore_table, oracle.explore_table, conn, user, q(view=view), 1)
        relations = oracle._relations_of(conn, None, english)
        for rel in relations + [{'id': 'nothing', 'side': 'from', 'other': english}]:
            other_values = self.values_of(conn, user, rel['other'])
            sources = [{'type': english}, {'type': english, 'rows': [1]}, {'type': english, 'rows': [2, 3]}]
            for f in fields[:6]:
                for value in values.get(f['key'], [])[:2]:
                    sources.append({'type': english, 'filters': [{'field': f['key'], 'op': 'eq', 'value': value}]})
            for source in sources:
                query = {'type': rel['other'], 'pivot': {'relation': rel['id'], 'side': rel['side'], 'source': source}}
                self.same(f'{who} pivot', explorer.explore_table, oracle.explore_table, conn, user, query, 1)
                for key, seen in list(other_values.items())[:3]:
                    for value in seen[:2]:
                        self.same(f'{who} pivot filtered', explorer.explore_table, oracle.explore_table, conn, user, {**query, 'filters': [{'field': key, 'op': 'ne', 'value': value}]}, 1)
                self.same(f'{who} pivot chart', explorer.explore_chart, oracle.explore_chart, conn, user, query, {'kind': 'number', 'fn': 'count'})
        self.ask_charts(conn, user, english, fields, values)
        for n in [*range(1, 25), 0, 10 ** 6]:
            self.same(f'{who} object', explorer.explore_object, oracle.explore_object, conn, user, english, n)

    EDGE = ()   # field keys asked as a group and as a measure each on their own (ask_edge_charts), not in every pairing with the other fields

    def ask_charts(self, conn, user, english, fields, values):
        """Every kind, group, measure and statistic on all the rows; on a view and under a filter, the groups with a count and a sum."""
        who = user and user['username']
        via = [o['key'] for o in oracle.reach_options(conn, None, english)]
        edge = [f for f in fields if f['key'] in self.EDGE]
        fields = [f for f in fields if f['key'] not in self.EDGE]
        if edge:
            self.ask_edge_charts(conn, user, english, fields, edge, via)
        groups = [None, *(f['key'] for f in fields), *via, 'via:nothing:x']
        numeric = [f['key'] for f in fields if f['type'] in explorer.NUMBER_TYPES]
        others = [f['key'] for f in fields if f['type'] not in explorer.NUMBER_TYPES][:2]
        chart = lambda query, **c: self.same(f'{who} chart {c}', explorer.explore_chart, oracle.explore_chart, conn, user, query, c)
        whole = {'type': english}
        for group in groups:
            for kind in ('bar', 'pie', 'number'):
                chart(whole, kind=kind, group=group, fn='count')
                for measure in numeric:
                    for fn in explorer.AGGREGATIONS:
                        chart(whole, kind=kind, group=group, measure=measure, fn=fn)
                for measure in others:
                    for fn in ('count', 'count_distinct', 'min', 'sum'):
                        chart(whole, kind=kind, group=group, measure=measure, fn=fn)
            for measure in [*numeric, *others[:1]]:
                chart(whole, kind='table', group=group, measure=measure)
            for extra in ({'top': 2}, {'order': 'asc'}, {'order': 'desc', 'top': 3}):
                chart(whole, kind='bar', group=group, fn='count', **extra)
                for measure in numeric[:1]:
                    chart(whole, kind='bar', group=group, measure=measure, fn='sum', **extra)
        for measure in [None, *numeric, *others[:1]]:
            for bins in (2, 7):
                chart(whole, kind='histogram', measure=measure, bins=bins)
        views = [v['name'] for v in oracle.list_views(conn, english, None)]
        narrowed = [*({'type': english, 'view': v} for v in views), *({'type': english, 'filters': [{'field': f['key'], 'op': 'filled', 'value': ''}]} for f in fields[:2])]
        for query in narrowed:
            for group in groups:
                chart(query, kind='bar', group=group, fn='count')
                for measure in numeric[:2]:
                    chart(query, kind='bar', group=group, measure=measure, fn='sum')
                    chart(query, kind='table', group=group, measure=measure)
            for measure in numeric[:1]:
                chart(query, kind='histogram', measure=measure, bins=5)

    def ask_edge_charts(self, conn, user, english, fields, edge, via):
        """The EDGE fields in charts: each as a group of every kind, counted and under every statistic of one plain measure, topped and ordered, and on
        a view; each as a measure, by every statistic it takes, on all the rows, grouped by a plain field and through a relation, and as a histogram."""
        who = user and user['username']
        chart = lambda query, **c: self.same(f'{who} chart {c}', explorer.explore_chart, oracle.explore_chart, conn, user, query, c)
        whole = {'type': english}
        numeric = [f['key'] for f in fields if f['type'] in explorer.NUMBER_TYPES][:1]
        views = [{'type': english, 'view': v['name']} for v in oracle.list_views(conn, english, None)]
        for f in edge:
            for kind in ('bar', 'pie', 'number', 'table'):
                chart(whole, kind=kind, group=f['key'], fn='count')
            for measure in numeric:
                for fn in explorer.AGGREGATIONS:
                    chart(whole, kind='bar', group=f['key'], measure=measure, fn=fn)
            for extra in ({'top': 2}, {'order': 'asc'}, {'order': 'desc', 'top': 3}):
                chart(whole, kind='bar', group=f['key'], fn='count', **extra)
            for query in views:
                chart(query, kind='bar', group=f['key'], fn='count')
            fns = explorer.AGGREGATIONS if f['type'] in explorer.NUMBER_TYPES else ('count', 'count_distinct', 'min', 'sum')
            for group in [None, *(g['key'] for g in fields[:2]), *via[:1]]:
                for fn in fns:
                    chart(whole, kind='bar', group=group, measure=f['key'], fn=fn)
            for query in views:
                chart(query, kind='bar', group=None, measure=f['key'], fn='sum')
            for bins in (2, 7):
                chart(whole, kind='histogram', measure=f['key'], bins=bins)


class PlantedWorld(UseLayerCase, Differential):
    def test_the_explorer_answers_as_before_on_the_planted_tables(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            admin = team['admin']
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            for name in ('rita', 'hank', 'nora'):
                admin.post('/api/users', {'username': name, 'display_name': name.title(), 'role': 'builder', 'password': 'first password 1'})
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            rule = [{'column': '状态码', 'value': '1', 'user_ids': [ids['rita']]}, {'column': '客户编号', 'value': 'KH002', 'user_ids': [ids['rita']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rule})[0], 200)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                types = [e.partition(':')[2] for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id")]
                self.assertGreater(self.ask_world(conn, types, every_filter=False), LEAST)
            finally:
                conn.close()


class KeyWorld(Matrix, Differential):
    def test_every_explorer_request_reads_in_one_read_transaction(self):
        with self.service() as (base, out):
            self.world(base)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                dana = accounts.get_user(conn, conn.execute("SELECT id FROM user WHERE username = 'dana'").fetchone()[0])
                seen = []
                conn.set_trace_callback(lambda sql: seen.append((sql.lstrip()[:6].upper(), conn.in_transaction)))
                calls = [lambda: explorer.explore_meta(conn, dana, 'parts'), lambda: explorer.explore_table(conn, dana, {'type': 'parts', 'search': '7'}, 1),
                         lambda: explorer.explore_chart(conn, dana, {'type': 'readings'}, {'kind': 'number', 'group': None, 'fn': 'count'}),
                         lambda: explorer.explore_object(conn, dana, 'parts', 1),
                         lambda: explorer.explore_table(conn, dana, {'type': 'readings', 'pivot': {'relation': 'measures', 'side': 'to', 'source': {'type': 'parts'}}}, 1),
                         lambda: explorer.select(conn, dana, explorer.normalize_query({'type': 'parts'}))]
                for call in calls:
                    seen.clear()
                    call()
                    reads = [inside for kind, inside in seen if kind in ('SELECT', 'WITH')]
                    self.assertTrue(reads)
                    self.assertEqual(reads, [True] * len(reads), seen)
                    self.assertFalse(conn.in_transaction)
            finally:
                conn.set_trace_callback(None)
                conn.close()

    def test_the_explorer_answers_as_before_on_the_key_table(self):
        with self.service() as (base, out):
            self.world(base)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                self.assertGreater(self.ask_world(conn, ['parts', 'twins', 'lots', 'readings']), LEAST)
            finally:
                conn.close()


THINGS = [{'id': f't{i:02d}', 'team': 'west' if i % 3 else 'east', 'num': str(i * 100), 'txt': f'word{i}', 'day': f'2024-01-{i % 28 + 1:02d}', 'k': str(i % 3)} for i in range(40)]
LINKS = [{'id': f'l{i:02d}', 'thing': f't{i % 40:02d}', 'w': str(i)} for i in range(70)]


FORMULAS = {'doubled': 'num * 2', 'third': 'round(num / 3, 2)', 'tag': "concat(team, '-', k)", 'big': 'num > 500', 'hidden': "if(txt > 'm', 1, 0)"}   # concat(txt, ...) of the invalid UTF-8 BLOB fails in evaluate itself (pre-existing; outside this card)
# Slice D, on thing3 (the same table, under its own rules: thing's questions do not work them out too): a division by a number that can be 0, a power past
# the float range, a yes/no output, an output that can be empty text, and a regexp_extract (worked out in Python, counted). Asked in charts one field at
# a time (Differential.EDGE).
EDGE_FORMULAS = {'ratio': 'num / (num - 7)', 'huge': 'power(num, 60)', 'over7': 'num >= 7', 'blank': "concat(k, '')", 'letters': "regexp_extract(team, '[a-z]+')"}
DOUBLED_VIEW = {'name': 'BigDoubled', 'type': 'thing', 'filters': [], 'derived': [{'property': 'doubled', 'op': 'at_least', 'value': 1000}]}


class MadeWorld(SigningTestCase, Differential):
    """A made table holding what the readings must agree on, under every kind of rule."""
    EDGE = tuple(f'derived:{name}' for name in EDGE_FORMULAS)
    TYPES = ['thing', 'thing2', 'thing3', 'link']

    def confirm(self, client, name, enums=()):
        for column in (*enums, None):
            shown = client.get(f'/api/workspace/types/{name}')[1]
            shown = next(p for p in shown['properties'] if p['column'] == column)['meanings'] if column else shown
            status, body = client.post('/api/workspace/types/confirm', {'id': name, 'version': shown['version'], 'seen': shown['seen'], **({'column': column} if column else {})})
            self.assertEqual(status, 200, body)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enterClassContext(mock.patch.object(pipeline_regex, 'BUDGET_PREVIEW', 30.0))   # the regexp formula's worker: room to start on a loaded machine

    def test_the_explorer_answers_as_before_on_made_values_under_every_rule(self):
        with self.made() as (conn, ids):
            with formulas_read_once(conn):   # the made table's formulas, worked out once per person and state for both readings
                self.assertGreater(self.ask_world(conn, self.TYPES), LEAST)

    @contextlib.contextmanager
    def made(self):
        """The made world, its values made (made_values): (the connection, {username: id})."""
        with self.service() as (base, out):
            team = self.people(base, 'ann', 'bob', 'rita', 'esme', 'wes', 'nora', 'alba', 'hank', 'vic', roles={'vic': 'viewer'})
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('things.csv', THINGS), csv_part('links.csv', LINKS)]})[0], 200)
            thing = {'english_name': 'thing', 'name': '物件', 'dataset': 'things', 'key': ['id'], 'properties': [{'column': c, **({'enum': True} if c == 'k' else {})} for c in THINGS[0]],
                     'enums': {'k': [{'value': '0', 'label': 'zero'}, {'value': '1', 'label': 'one Kelvin'}, {'value': '2', 'label': 'straße'}]}}
            other = {'english_name': 'thing2', 'name': 'thing again', 'dataset': 'things', 'key': ['id'], 'properties': [{'column': c} for c in ('id', 'team', 'k')]}
            edges = {'english_name': 'thing3', 'name': 'thing edges', 'dataset': 'things', 'key': ['id'], 'properties': [{'column': c} for c in ('id', 'team', 'num', 'k')]}
            link = {'english_name': 'link', 'name': 'link', 'dataset': 'links', 'key': ['id'], 'properties': [{'column': c} for c in LINKS[0]]}
            for t in (thing, other, edges, link):
                self.assertEqual(ann.post('/api/workspace/types', t)[0], 200, t['english_name'])
            self.confirm(bob, 'thing', ('k',))
            self.confirm(bob, 'thing2')
            self.confirm(bob, 'thing3')
            self.confirm(bob, 'link')
            relation = {'english_name': 'link_thing', 'name': 'link of thing', 'from': 'link', 'to': 'thing', 'cardinality': 'many_to_one', 'from_column': 'thing', 'to_column': 'id'}
            self.assertEqual(ann.post('/api/workspace/relations', relation)[0], 200)
            detail = bob.get('/api/workspace/relations/link_thing')[1]
            self.assertEqual(bob.post('/api/workspace/queue/confirm', {'element': 'relation:link_thing', 'version': detail['version'], 'seen': detail['check']['signature']})[0], 200)
            self.formulas(ann, bob)
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            rules = [{'column': 'team', 'value': 'west', 'user_ids': [ids['rita']]}, {'column': 'team', 'user_attr': 'region'}, {'column': '', 'value': '', 'user_ids': [ids['alba']]},
                     {'column': 'id', 'value': '7', 'user_ids': [ids['hank']]}, {'column': 'num', 'value': '1.5', 'user_ids': [ids['vic']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'thing', 'rules': rules})[0], 200)
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'thing3', 'rules': rules})[0], 200)
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'thing2', 'rules': [{'column': 'k', 'value': '1', 'user_ids': [ids['rita'], ids['alba']]}]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'thing', 'column': 'txt', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'link', 'column': 'thing', 'visible_to': [ids['ann'], ids['bob'], ids['rita']]})[0], 200)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                root = accounts.get_user(conn, ids['root'])
                accounts.set_attrs(conn, root, ids['esme'], {'region': 'east'})
                accounts.set_attrs(conn, root, ids['wes'], {'region': ' west '})
                self.made_values(conn)
                yield conn, ids
            finally:
                conn.close()

    def formulas(self, ann, bob):
        """Per-row formulas on thing and on thing3 (EDGE_FORMULAS), confirmed, and a view on one of them: the explorer and the oracle read each row's value
        by its row number, and the made values (below) take a row out of the middle of the table, so a value read by place would be another row's. `hidden`
        reads txt, a column kept from most people: for them it is not a field at all."""
        for owner, formulas in (('thing', FORMULAS), ('thing3', EDGE_FORMULAS)):
            for name, expression in formulas.items():
                payload = {'type': owner, 'english_name': name, 'name': name.title(), 'kind': 'function', 'expression': expression}
                status, body = ann.post('/api/workspace/types/derived', payload)
                self.assertEqual(status, 200, (name, body))
                line = next(d for d in bob.get(f'/api/workspace/types/{owner}/derived')[1]['derived'] if d['id'] == name)
                status, body = bob.post('/api/workspace/types/derived/confirm', {'type': owner, 'english_name': name, 'version': line['version'], 'seen': line['seen']})
                self.assertEqual(status, 200, (name, body))
        status, body = ann.post('/api/workspace/types/views', DOUBLED_VIEW)
        self.assertEqual(status, 200, body)
        shown = next(v for v in bob.get('/api/workspace/types/thing/views')[1]['views'] if v['name'] == DOUBLED_VIEW['name'])
        status, body = bob.post('/api/workspace/types/views/confirm', {'id': DOUBLED_VIEW['name'], 'version': shown['version'], 'seen': shown['seen']})
        self.assertEqual(status, 200, body)

    def made_values(self, conn):
        """The stored rows replaced by values the readings must agree on, and a row taken out of the middle of each table (its row numbers are then not
        its places)."""
        rnd = random.Random(1208)
        tables = dict(conn.execute("SELECT d.name, d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id"))
        ids = [*ODD[:12], *SPELLINGS, ' 8 ', '-0', '0.0', '9.000', 'x　']
        conn.execute('BEGIN IMMEDIATE')
        for i in range(len(THINGS)):
            conn.execute(f'UPDATE {_quote(tables["things"])} SET id = ?, team = ?, num = ?, txt = ?, k = ?, day = ? WHERE rowid = ?',
                         (ids[i % len(ids)], rnd.choice(['west', ' west', 'WEST', 'east', '', None, 'west ']), NUMBERS[i % len(NUMBERS)], TEXTS[i % len(TEXTS)],
                          KIND_SPELLINGS[i % len(KIND_SPELLINGS)], rnd.choice(['2024-01-05', '2024-1-5', ' 2023-12-31', None, '2024-02-30', 'soon']), i + 1))
        for i in range(len(LINKS)):
            conn.execute(f'UPDATE {_quote(tables["links"])} SET thing = ?, w = ? WHERE rowid = ?', (rnd.choice([*ids, ' 7', '7.0', 'rx-a', '1.5', '', None, '42 ']), NUMBERS[i % len(NUMBERS)], i + 1))
        for rowid, column, blob in ((3, 'txt', BLOBS[0]), (4, 'num', b'1.50'), (6, 'id', b'7'), (7, 'team', b'west'), (8, 'k', b'1')):
            conn.execute(f'UPDATE {_quote(tables["things"])} SET {_quote(column)} = ? WHERE rowid = ?', (blob, rowid))
        conn.execute(f'UPDATE {_quote(tables["links"])} SET thing = ? WHERE rowid = 2', (b'7',))
        conn.execute(f'DELETE FROM {_quote(tables["things"])} WHERE rowid = 5')
        conn.execute(f'DELETE FROM {_quote(tables["links"])} WHERE rowid = 1')
        conn.execute('COMMIT')


BIG = [{'id': f'b{i:04d}', 'team': 'a' if i % 2 else 'b', 'num': str(i)} for i in range(2000)]


class TwoThousandRows(SigningTestCase):
    """2,000 things with the per-row formula third (round(num / 3, 2): most values a float with a fraction, which onto_derived_text writes), confirmed; a row
    rule gives lim the things of team a. Built once for the class: its tests only read."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enterClassContext(mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10))
        maker = cls()
        base, out = cls.enterClassContext(maker.service())
        team = maker.people(base, 'ann', 'bob', 'lim')
        ann, bob, admin = team['ann'], team['bob'], team['admin']
        maker.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('things.csv', BIG)]})[0], 200)
        maker.assertEqual(ann.post('/api/workspace/types', {'english_name': 'thing', 'name': 'thing', 'dataset': 'things', 'key': ['id'],
                                                            'properties': [{'column': c} for c in BIG[0]]})[0], 200)
        MadeWorld.confirm(maker, bob, 'thing')
        payload = {'type': 'thing', 'english_name': 'third', 'name': 'Third', 'kind': 'function', 'expression': 'round(num / 3, 2)'}
        maker.assertEqual(ann.post('/api/workspace/types/derived', payload)[0], 200)
        line = next(d for d in bob.get('/api/workspace/types/thing/derived')[1]['derived'] if d['id'] == 'third')
        maker.assertEqual(bob.post('/api/workspace/types/derived/confirm', {'type': 'thing', 'english_name': 'third', 'version': line['version'], 'seen': line['seen']})[0], 200)
        ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        maker.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'thing', 'rules': [{'column': 'team', 'value': 'a', 'user_ids': [ids['lim']]}]})[0], 200)
        cls.conn = open_workspace(out / 'workspace.sqlite')
        cls.addClassCleanup(cls.conn.close)
        cls.askers = [None, accounts.get_user(cls.conn, ids['lim'])]

    def pages(self):
        """Pages 1 and 3 of the explorer's table and of the objects page, for everyone and for lim: (what, the call)."""
        for user in self.askers:
            for page in (1, 3):
                yield (user and user['username'], 'explorer', page), lambda u=user, p=page: explorer.explore_table(self.conn, u, {'type': 'thing'}, p)
                yield (user and user['username'], 'objects', page), lambda u=user, p=page: object_types.type_objects(self.conn, 'thing', p, u)


class PageReadsOnlyItsRows(TwoThousandRows):
    def test_a_page_works_the_formula_out_on_its_own_rows_only(self):
        """Slice D test 1: a page of the explorer or of the objects page works a per-row formula out in the statement that reads the page's rows, never over
        the whole table (derived_properties.evaluate is not called), and onto_derived_text (the Python reading of a float's text) on at most a page of rows."""
        calls, real = [], derived_properties.register_text

        def counting(conn):
            real(conn)
            conn.create_function(derived_properties.DERIVED_TEXT, 2,
                                 lambda value, output: calls.append(1) or derived_properties.text_of(derived_properties._plain(value, output), output), deterministic=True)
        with mock.patch.object(derived_properties, 'register_text', counting), mock.patch.object(derived_properties, 'evaluate', side_effect=AssertionError('evaluate')):
            for what, call in self.pages():
                del calls[:]
                got = call()
                self.assertEqual(len(got['rows']), object_types.OBJECT_PAGE, what)
                self.assertTrue(calls, what)
                self.assertLessEqual(len(calls), object_types.OBJECT_PAGE, what)


class NoSlotForAPage(TwoThousandRows):
    def test_a_page_whose_formulas_are_all_worked_out_in_sqlite_takes_no_heavy_work_slot(self):
        """Slice D test 3: a page reads its own rows, so it never waits for a slot of heavy_work (need), which a read of every row takes. The objects page
        of a person a row rule limits still reads all their rows to page them (object_types.type_objects, unchanged by slice D): not asked here."""
        with mock.patch.object(heavy_work, 'need', side_effect=AssertionError('heavy_work.need')):
            for what, call in self.pages():
                if what[:2] != ('lim', 'objects'):
                    self.assertEqual(len(call()['rows']), object_types.OBJECT_PAGE, what)


def load_tests(loader, standard, pattern):
    suite = unittest.TestSuite()
    for cls in (ReadingsAgree, PlantedWorld, KeyWorld, MadeWorld, PageReadsOnlyItsRows, NoSlotForAPage):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    return suite


if __name__ == '__main__':
    unittest.main()
