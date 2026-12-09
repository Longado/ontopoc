"""G6.2: the explorer counts, filters, groups and pages in SQLite now. This test asks the explorer and its old self (tests/explorer_oracle.py, which loaded
every row into Python) the same questions and requires the same answers, byte for byte as the service would send them: any difference is a bug in the new
path.

  - Readings (ReadingsAgree): each SQL reading in row_sql against the Python one it stands for, on every key spelling of the D-4 table, on hand-picked
    numbers, spaces and letters whose case folds oddly, and on generated text.
  - Worlds (PlantedWorld, KeyWorld, MadeWorld): the planted tables with a view, a derived property and the confirmed relations; the D-4 key table (key
    spellings, twins, composite keys, a relation between spellings, a row rule); and a made table with every key spelling stored, values neither reading
    agrees on easily, a row missing from the middle of the table, two types on one dataset, value, attribute, all-rows and no-row rules, a kept column and a
    viewer. For every person (and the local no-sign-in one) each world is asked the explorer's questions: the field list, pages, every filter on every field
    with values from the data and from the key table, search words, row numbers, views, pivots over every relation from both ends, charts of every kind on
    every group, measure and statistic, the groups through a relation, and one object page each.

Each world prints how many questions it asked (ONTOPOC_DIFF_VERBOSE=1)."""
from __future__ import annotations

import json
import os
import random
import sqlite3
import unittest

from ontology_poc_generator import accounts, explorer, row_rules, row_sql
from ontology_poc_generator.object_types import TypeRefused
from ontology_poc_generator.workspace_store import _canonical, _quote, open_workspace
from tests import explorer_oracle as oracle
from tests.test_explorer import UseLayerCase
from tests.test_one_key_resolver import CASES, Matrix
from tests.test_two_person import SigningTestCase
from tests.test_which_ones import csv_part

SPELLINGS = sorted({str(v) for _, _, key in CASES for v in key.values()} | {'7', '007', 'RX-A', '1.50', 'R 7', '42', 'HID-9', '3', '3.00', 'A', '01', '1', '2.0', '10'})
NUMBERS = ['2000', ' 2000.0', '2000.0000000001', '1999.9999999999', '1e3', '1E3', 'inf', '-inf', 'nan', 'Infinity', '1_000', '١٢', '１２', '', None, '-0', '+5', '.5',
           '5.', ' 12 ', 'abc', '3.14159', '1' + '0' * 20, '0.1', '-0.0', '0000123', '99999999999999999', '1.0000000000000002', '-2000', '7']
TEXTS = ['Kelvin K', 'straße', 'STRASSE', 'İstanbul', 'eﬀort', 'plain', ' Spaced ', '', None, 'MiXeD', '日本語', 'ǅ', 'a b', '　x　',
         '​zw', 'ǈ', 'σς', 'ΣΑΣ', 'tab\t', '\n', 'x,y']
WORDS = ['k', 'ss', 'i̇', 'ff', 'stra', '日本', 'x', 'SPACED', 'σ', 'zw', '7', '.5', 'west', 'Kelvin']
KIND_SPELLINGS = ['0', '1', '2', '01', '2.0', ' 1', '1 ', '-0', None, '', 'x']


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
    return json.dumps([{**r, 'outside': sorted(r['outside'])} for r in got['rows']], ensure_ascii=False) + json.dumps(got.get('pivot'), ensure_ascii=False) + json.dumps(got['used'])


class ReadingsAgree(unittest.TestCase):
    """row_sql against the Python readings, value by value."""

    def values(self) -> list:
        rnd = random.Random(20261208)
        alphabet = '0123456789.-+ \t 　ab١eE_xKKß'
        made = [''.join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 9))) for _ in range(20000)]
        return [*SPELLINGS, *NUMBERS, *TEXTS, *KIND_SPELLINGS, *made, *(f' {s}' for s in SPELLINGS), *(f'{s}　' for s in SPELLINGS)]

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
        got = conn.execute(f'SELECT v, {row_sql.row_text("v")}, {row_sql.canonical("v")} FROM t ORDER BY rowid').fetchall()
        self.assertEqual(len(got), len(values))
        for v, text, form in got:
            self.assertEqual(text, explorer._row_text(v), repr(v))
            self.assertEqual(form, _canonical(v), repr(v))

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
        records = [{'team': rnd.choice(['west', ' west', 'WEST', 'east', '', None, '7', '7.0', '007']), 'k': rnd.choice(KIND_SPELLINGS)} for _ in range(400)]
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.execute('CREATE TABLE t ("team" TEXT, "k" TEXT)')
        conn.executemany('INSERT INTO t VALUES (?, ?)', [(r['team'], r['k']) for r in records])
        limits = [None, [], [[]], [[('team', 'west')]], [[('team', ' west ')], [('k', '1')]], [[('team', '7'), ('team', 'east')]], [[('missing', 'x')]],
                  [[('missing', None)]], [[('k', '2.0'), ('team', 'WEST')], [('team', 'west'), ('team', 'east')]]]
        for limit in limits:
            sql, params = row_sql.rule_sql(limit, {'team', 'k'}, _quote)
            got = [bool(x) for (x,) in conn.execute(f'SELECT ({sql}) FROM t ORDER BY rowid', params)]
            self.assertEqual(got, [row_rules.keeps(r, limit) for r in records], limit)


class Differential:
    """Asks a world's explorer questions of the explorer and of the oracle, as every person of the world."""
    asked = 0

    def same(self, what, new_fn, old_fn, *args):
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
            spellings = [*picked, *(SPELLINGS if every_filter else SPELLINGS[:8]), *NUMBERS[:12], 'zz', '  ']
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

    def ask_charts(self, conn, user, english, fields, values):
        """Every kind, group, measure and statistic on all the rows; on a view and under a filter, the groups with a count and a sum."""
        who = user and user['username']
        via = [o['key'] for o in oracle.reach_options(conn, None, english)]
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
                self.assertGreater(self.ask_world(conn, types, every_filter=False), 5000)
            finally:
                conn.close()


class KeyWorld(Matrix, Differential):
    def test_the_explorer_answers_as_before_on_the_key_table(self):
        with self.service() as (base, out):
            self.world(base)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                self.assertGreater(self.ask_world(conn, ['parts', 'twins', 'lots', 'readings']), 5000)
            finally:
                conn.close()


THINGS = [{'id': f't{i:02d}', 'team': 'west' if i % 3 else 'east', 'num': str(i * 100), 'txt': f'word{i}', 'day': f'2024-01-{i % 28 + 1:02d}', 'k': str(i % 3)} for i in range(40)]
LINKS = [{'id': f'l{i:02d}', 'thing': f't{i % 40:02d}', 'w': str(i)} for i in range(70)]


class MadeWorld(SigningTestCase, Differential):
    """A made table holding what the readings must agree on, under every kind of rule."""

    def confirm(self, client, name, enums=()):
        for column in (*enums, None):
            shown = client.get(f'/api/workspace/types/{name}')[1]
            shown = next(p for p in shown['properties'] if p['column'] == column)['meanings'] if column else shown
            status, body = client.post('/api/workspace/types/confirm', {'id': name, 'version': shown['version'], 'seen': shown['seen'], **({'column': column} if column else {})})
            self.assertEqual(status, 200, body)

    def test_the_explorer_answers_as_before_on_made_values_under_every_rule(self):
        with self.service() as (base, out):
            team = self.people(base, 'ann', 'bob', 'rita', 'esme', 'wes', 'nora', 'alba', 'hank', 'vic', roles={'vic': 'viewer'})
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('things.csv', THINGS), csv_part('links.csv', LINKS)]})[0], 200)
            thing = {'english_name': 'thing', 'name': '物件', 'dataset': 'things', 'key': ['id'], 'properties': [{'column': c, **({'enum': True} if c == 'k' else {})} for c in THINGS[0]],
                     'enums': {'k': [{'value': '0', 'label': 'zero'}, {'value': '1', 'label': 'one Kelvin'}, {'value': '2', 'label': 'straße'}]}}
            other = {'english_name': 'thing2', 'name': 'thing again', 'dataset': 'things', 'key': ['id'], 'properties': [{'column': c} for c in ('id', 'team', 'k')]}
            link = {'english_name': 'link', 'name': 'link', 'dataset': 'links', 'key': ['id'], 'properties': [{'column': c} for c in LINKS[0]]}
            for t in (thing, other, link):
                self.assertEqual(ann.post('/api/workspace/types', t)[0], 200, t['english_name'])
            self.confirm(bob, 'thing', ('k',))
            self.confirm(bob, 'thing2')
            self.confirm(bob, 'link')
            relation = {'english_name': 'link_thing', 'name': 'link of thing', 'from': 'link', 'to': 'thing', 'cardinality': 'many_to_one', 'from_column': 'thing', 'to_column': 'id'}
            self.assertEqual(ann.post('/api/workspace/relations', relation)[0], 200)
            detail = bob.get('/api/workspace/relations/link_thing')[1]
            self.assertEqual(bob.post('/api/workspace/queue/confirm', {'element': 'relation:link_thing', 'version': detail['version'], 'seen': detail['check']['signature']})[0], 200)
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            rules = [{'column': 'team', 'value': 'west', 'user_ids': [ids['rita']]}, {'column': 'team', 'user_attr': 'region'}, {'column': '', 'value': '', 'user_ids': [ids['alba']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'thing', 'rules': rules})[0], 200)
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'thing2', 'rules': [{'column': 'k', 'value': '1', 'user_ids': [ids['rita'], ids['alba']]}]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'thing', 'column': 'txt', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'link', 'column': 'thing', 'visible_to': [ids['ann'], ids['bob'], ids['rita']]})[0], 200)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                root = accounts.get_user(conn, ids['root'])
                accounts.set_attrs(conn, root, ids['esme'], {'region': 'east'})
                accounts.set_attrs(conn, root, ids['wes'], {'region': ' west '})
                self.made_values(conn)
                self.assertGreater(self.ask_world(conn, ['thing', 'thing2', 'link']), 5000)
            finally:
                conn.close()

    def made_values(self, conn):
        """The stored rows replaced by values the readings must agree on, and a row taken out of the middle of each table (its row numbers are then not
        its places)."""
        rnd = random.Random(1208)
        tables = dict(conn.execute("SELECT d.name, d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id"))
        ids = [*SPELLINGS, ' 8 ', '-0', '0.0', '9.000', 'x　']
        conn.execute('BEGIN IMMEDIATE')
        for i in range(len(THINGS)):
            conn.execute(f'UPDATE {_quote(tables["things"])} SET id = ?, team = ?, num = ?, txt = ?, k = ?, day = ? WHERE rowid = ?',
                         (ids[i % len(ids)], rnd.choice(['west', ' west', 'WEST', 'east', '', None, 'west ']), NUMBERS[i % len(NUMBERS)], TEXTS[i % len(TEXTS)],
                          KIND_SPELLINGS[i % len(KIND_SPELLINGS)], rnd.choice(['2024-01-05', '2024-1-5', ' 2023-12-31', None, '2024-02-30', 'soon']), i + 1))
        for i in range(len(LINKS)):
            conn.execute(f'UPDATE {_quote(tables["links"])} SET thing = ?, w = ? WHERE rowid = ?', (rnd.choice([*ids, ' 7', '7.0', 'rx-a', '1.5', '', None, '42 ']), NUMBERS[i % len(NUMBERS)], i + 1))
        conn.execute(f'DELETE FROM {_quote(tables["things"])} WHERE rowid = 5')
        conn.execute(f'DELETE FROM {_quote(tables["links"])} WHERE rowid = 1')
        conn.execute('COMMIT')


def load_tests(loader, standard, pattern):
    suite = unittest.TestSuite()
    for cls in (ReadingsAgree, PlantedWorld, KeyWorld, MadeWorld):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    return suite


if __name__ == '__main__':
    unittest.main()
