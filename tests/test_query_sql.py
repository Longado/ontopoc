"""G6.2b: OntoPoc Query and the queries of a Q&A plan are worked out in SQLite now (query_sql) wherever that gives the same answer, by the Python engine
otherwise. This test asks both the same generated questions over generated data and requires the same answer, byte for byte as the service would send it:
with query_sql.ON False every answer is worked out in Python, as before (the oracle). Any difference is a bug in query_sql, or a construct it must leave to
the Python engine.

  - The world: places, things (two types on one dataset), links; a relation from link to thing and from thing to place, so a walk is one or two steps long
    and may also go from the one end to the many; a meaning on a code column; row rules on values, on a person's attribute, on every row and on no row; hidden
    columns (one a relation's key column, one a measure); a viewer and the local no-sign-in person.
  - The values: NULL, '', spaces, NUL inside a value, control characters, '\\r', full-width and Arabic-Indic digits, numeric strings in every spelling
    (7, 007, 7.0, 1e3, -0, 1_000, inf, nan, 20 digits), letters whose case folds oddly, unicode, values that tie, a row taken out of the middle of a table.
  - Keys of two columns (a cell is named by a link's tag and w), blank keys, a value 3,000 characters long, values that differ only in case or spacing.
  - Per-row formulas on thing (FORMULAS): conditions, groups and measures over them (G6 step 2: worked out in SQLite now, a regexp_extract in Python).
  - Views on thing (VIEWS), one or two chosen for a question on thing or thing2: code filters, derived conditions, both, and latest per key (Python).
  - The questions: a generated structured query (start, where with equals, not equals, meanings and ranges, via, group_by over the type's fields and over
    walks, share, sum and average, top and order), asked as a Q&A question (a scripted model writes it) and as OntoPoc Query text (to_text of it), by
    every person. Then the same again as SQLite before 3.44 is asked (no ORDER BY inside an aggregate: query_sql.ORDERED), on tables that are empty, and on
    keys that repeat (each object then reads several rows: Python's work).

Besides each answer, the run counts what query_sql worked out and what it left to Python; no statement may fail in SQLite (ONTOPOC_DIFF_VERBOSE=1 prints
the counts).

With ONTOPOC_DIFF_FULL=1 (the differential job of .github/workflows/tests.yml, on every change) the world asks every question; the default suite asks a
third of them, each part of the world still asked (the full world took 37 s of 1,245 s of the suite on 2026-12-09)."""
from __future__ import annotations

import json
import os
import random
import re
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import accounts, derived_properties, pipeline_regex, query_sql, workspace_questions as wq
from ontology_poc_generator.recognition import ModelCompletion

FULL = os.environ.get('ONTOPOC_DIFF_FULL') == '1'


def how_many(name: str, full: int, default: int) -> tuple[int, int]:
    """(questions generated, questions asked) of a part of the world: its own setting (ONTOPOC_DIFF_<name>) for both; else with ONTOPOC_DIFF_FULL=1 all of
    them, and in the default suite a stratified `default` of the `full` (QueryWorld.pick)."""
    if os.environ.get(f'ONTOPOC_DIFF_{name}'):
        n = int(os.environ[f'ONTOPOC_DIFF_{name}'])
        return n, n
    return full, full if FULL else default


from ontology_poc_generator.workspace_store import _quote, open_workspace
from tests import test_row_rule_leaks as leaks   # the module, not its classes: their tests run in their own module
from tests.test_store_queries import BLOBS, ODD, formulas_read_once as read_once, value_classes   # G6.2a's values SQLite reads otherwise than Python: NUL, control characters, wide digits; BLOBs
from tests.test_two_person import SigningTestCase
from tests.test_which_ones import csv_part

HUGE = 'K' * 3000   # a value far longer than any other: a key, a group, a condition
KEYS = ['t01', 't02', 'T03', ' t04', 't05 ', '7', '8', '9.000', '6.0\x00', '5\x00', '4\x00x', '010', 'x　', 'Kelvin K', '１２', 'a\x00b', 'straße', 'İd', '日本', 'ǅ1', '-0', '1e3', '2000', 'x|7|north', 'q|T01',
        HUGE, '', ' ', 'Ｔ01', 'STRASSE']
EDGE = [None, '', ' ', '7', '007', '7.0', ' 7 ', '7\x00', '7.0\x00', 'a\x00b', '\x01ctl', '\r', 'x\r\n', '１２', '١٢', 'İstanbul', 'straße', 'STRASSE', 'Kelvin K',
        '日本語', 'ǅ', '1e3', 'inf', 'nan', '-0', '1_000', '2000', '2000.0', '1999.9999999999', '0.1', '1' + '0' * 20, '99999999999999999', 'west', 'WEST', ' west',
        'west ', 'east', 'a  b', '\t7', '12', '3.14159', '-2000', '.5', '5.', '+5', '1,000', '١٢.5', HUGE, HUGE.lower(), '\t', 'WeSt', *ODD]
NUMBERS = ['12', '7', '0.1', '0.2', '0.3', '1999.9999999999', '2000', '2000.0', '-0', '1e3', '3.14159', '.5', '1' + '0' * 20, '99999999999999999', '1,000', '１２', '7\x00',
           None, '', 'x', ' 12 ', '-2000', '5.', '1.0000000000000002', '0.1', '1' + '0' * 400, '-' + '9' * 40, '0x10', ' ', *ODD[:16]]
TEAMS = ['west', 'West', ' west', 'east', 'EAST', 'north', '', None, '7', '7.0', 'a\x00b', 'straße', 'STRASSE', 'İstanbul', 'x\r', 'west\x00', '\x00west', '7\r\n', '\uff17', 'WEST', HUGE, '\t']
PLACES = [{'name': n, 'size': s} for n, s in [('west', '10'), ('east', '20.5'), ('north', '1e3'), ('7', '7'), ('straße', ''), ('İstanbul', 'x'), ('south', '-0')]]
THINGS = [{'id': f't{i:02d}', 'team': 'west', 'num': str(i), 'txt': f'w{i}', 'k': str(i % 3), 'day': '2024-01-05'} for i in range(60)]
LINKS = [{'id': f'l{i:03d}', 'thing': f't{i % 60:02d}', 'w': str(i), 'tag': 'a'} for i in range(150)]
CELLS = [{'tag': 'a', 'w': str(i), 'label': f'c{i}', 'size': str(i * 2)} for i in range(40)]   # keyed on two columns, which links name both of
TAGS = ['a', 'A', 'b', ' a', 'a ', '', None, 'B', HUGE]
BOUNDS = ['2000', '0', '-0', '1e3', '12', '0.5', '7', '1999.9999999999', '-2000', '3.14159', '20.5']
# per-row formulas on thing (G6 step 2): every form of the card's table, an unrounded division and a value 6-place rounding changes (24000 * 1.13), a result
# that is not a number (÷0, power past the float range), yes/no, text and a regexp_extract, which stays on Python. num and txt are kept from some people: for
# them a formula on either is no property at all
FORMULAS = {'doubled': 'num * 2', 'flag': 'if(num > 7, 1, 0)', 'third': 'round(num / 3, 2)', 'raw_third': 'num / 3', 'ratio': 'num / (num - 7)', 'huge': 'power(num, 60)',
            'over5': 'num > 5', 'taxed': 'num * 1.13', 'tag': "concat(team, '-', k)", 'days': "date_diff('day', day, day)", 'digits': "regexp_extract(txt, '[0-9]+')"}
NUMERIC_FORMULAS = ['doubled', 'flag', 'third', 'raw_third', 'ratio', 'huge', 'taxed', 'days']
# views on thing (G6 step 2: row conditions in SQLite now, latest per key in Python): a code is / is not, derived conditions (a bound, yes/no, an unrounded value
# equal to a rounded number), two derived conditions and a filter, and latest per key
VIEWS = [{'name': 'KOne', 'type': 'thing', 'filters': [{'column': 'k', 'op': 'is', 'label': 'one Kelvin'}]},
         {'name': 'KNotZero', 'type': 'thing', 'filters': [{'column': 'k', 'op': 'is_not', 'label': 'zero'}]},
         {'name': 'BigDoubled', 'type': 'thing', 'filters': [], 'derived': [{'property': 'doubled', 'op': 'at_least', 'value': 20}]},
         {'name': 'Over5', 'type': 'thing', 'filters': [], 'derived': [{'property': 'over5', 'op': 'equals', 'value': 1}]},
         {'name': 'Third', 'type': 'thing', 'filters': [], 'derived': [{'property': 'raw_third', 'op': 'equals', 'value': 0.333333}]},
         {'name': 'Mixed', 'type': 'thing', 'filters': [{'column': 'k', 'op': 'is_not', 'label': 'straße'}],
          'derived': [{'property': 'taxed', 'op': 'less_than', 'value': 30}, {'property': 'flag', 'op': 'at_most', 'value': 0}]},
         {'name': 'LatestByTeam', 'type': 'thing', 'filters': [], 'latest': {'key': ['team'], 'order': 'num'}}]


class ScriptedModel:
    """Writes the structured query it was handed for the question being asked (the question is the query's JSON)."""

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        asked = json.loads(user_prompt)['asked']
        item = json.loads(asked)
        return ModelCompletion('test', 'test-model', json.dumps({'questions': [{'question': asked, 'reasoning': 'r', **item}]}, ensure_ascii=False))


def formulas_read_once(conn):
    """formulas_read_once of test_store_queries, on workspace_questions' own name for evaluate too. Only the Python engine reads them here: query_sql works
    the formulas out in SQLite, so the comparison is still between the two engines."""
    return read_once(conn, (wq, 'evaluate_derived'))


def outcome(fn, *args):
    try:
        got = fn(*args)
        if isinstance(got, dict):
            got = {k: v for k, v in got.items() if k not in ('asked_at', 'id', 'took_ms')}
        return ('ok', json.dumps(got, ensure_ascii=False, sort_keys=False))
    except wq.QaRefused as exc:
        return ('refused', str(exc), getattr(exc, 'status', None))
    except (ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        if os.environ.get('ONTOPOC_DIFF_TRACE'):
            import traceback
            traceback.print_exc()
        said = str(exc)
        if said.startswith('Could not decode to UTF-8'):   # which undecodable cell is met first depends on which table is read first: the refusal is the same
            said = 'Could not decode to UTF-8'
        return ('error', type(exc).__name__, said)


FIELDS = {'place': ['name', 'size'], 'thing': ['id', 'team', 'num', 'txt', 'k', 'day'], 'thing2': ['id', 'team', 'k'], 'link': ['id', 'thing', 'w', 'tag'], 'cell': ['tag', 'w', 'label', 'size']}
NUMERIC = {'place': ['size'], 'thing': ['num'], 'thing2': [], 'link': ['w'], 'cell': ['size']}
WALKS = {'link': [['link_thing'], ['link_thing', 'thing_place'], ['link_cell']], 'thing': [['thing_place'], ['link_thing']], 'place': [['thing_place'], ['thing_place', 'link_thing']], 'thing2': [],
         'cell': [['link_cell'], ['link_cell', 'link_thing']]}
TO = {'link_thing': {'link': 'thing', 'thing': 'link'}, 'thing_place': {'thing': 'place', 'place': 'thing'}, 'link_cell': {'link': 'cell', 'cell': 'link'},
      'thing_cell': {'thing': 'cell', 'cell': 'thing'}}


def fields_of(t: str) -> list[str]:
    """A type's fields a question may name: its columns, and on thing its formulas (each as likely as all the columns together)."""
    return FIELDS[t] + (list(FORMULAS) if t == 'thing' else [])


def numeric_of(t: str) -> list[str]:
    return NUMERIC[t] + (NUMERIC_FORMULAS if t == 'thing' else [])


THING_CELL = {'english_name': 'thing_cell', 'name': 'thing sized as cell', 'from': 'thing', 'to': 'cell', 'cardinality': 'many_to_many', 'from_column': 'num', 'to_column': 'w'}


def walked_type(start: str, via: list[str]) -> str:
    at = start
    for rel in via:
        at = TO[rel][at]
    return at


class Questions:
    """Generated structured queries over the world, with the values the data holds."""

    def __init__(self, conn, seed: int):
        self.rnd = random.Random(seed)
        self.values = {}
        tables = dict(conn.execute('SELECT d.name, d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id'))
        for t, ds in (('place', 'places'), ('thing', 'things'), ('thing2', 'things'), ('link', 'links'), ('cell', 'cells')):
            for f in FIELDS[t]:
                stored = [v for (v,) in conn.execute(f'SELECT DISTINCT CAST({_quote(f)} AS BLOB) FROM {_quote(tables[ds])}') if v is not None]
                self.values[(t, f)] = [v for v in map(self.text, stored) if v is not None]
        for f in FORMULAS:   # a formula's values as everyone with every column reads them
            content = json.loads(conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (f'derived:thing:{f}',)).fetchone()[0])
            try:
                got = derived_properties.evaluate(conn, content, None)
            except sqlite3.Error:
                got = {}
            self.values[('thing', f)] = sorted({derived_properties.text_of(v, content['output_type']) for v in (got.get('values') or {}).values()} - {None}, key=str)

    @staticmethod
    def text(stored: bytes):
        try:
            return stored.decode('utf-8')
        except UnicodeDecodeError:
            return None

    def value(self, t, f):
        pool, roll = self.values[(t, f)], self.rnd.random()
        if roll < 0.15:   # another kind of object's key: a question put to the wrong kind (_found_elsewhere)
            return self.rnd.choice(self.values[self.rnd.choice([('place', 'name'), ('thing', 'id'), ('link', 'id')])] or ['t01'])
        return self.rnd.choice(pool) if pool and roll < 0.75 else self.rnd.choice([e for e in EDGE if e is not None])

    def condition(self, t):
        r = self.rnd
        f = r.choice(fields_of(t))
        if f in numeric_of(t) and r.random() < 0.6:
            kinds = r.sample(['more_than', 'at_least', 'less_than', 'at_most'], r.choice([1, 1, 2]))
            bounds = sorted((r.choice(BOUNDS) for _ in kinds), key=float)
            if len(kinds) == 2:
                low, high = (k for k in kinds if k in ('more_than', 'at_least')), (k for k in kinds if k in ('less_than', 'at_most'))
                low, high = next(low, 'more_than'), next(high, 'less_than')
                return {'field': f, low: bounds[0], high: bounds[1]}
            return {'field': f, kinds[0]: bounds[0]}
        if f == 'k' and r.random() < 0.5:
            label = r.choice(['zero', 'one Kelvin', 'straße', 'nothing'])
            return {'field': f, ('not_equals' if r.random() < 0.3 else 'equals'): label}
        return {'field': f, ('not_equals' if r.random() < 0.25 else 'equals'): self.value(t, f)}

    def query(self) -> dict:
        r = self.rnd
        t = r.choice(['link', 'link', 'thing', 'thing', 'place', 'thing2', 'cell'])
        q = {'start': t, 'where': [self.condition(t) for _ in range(r.choice([0, 0, 1, 1, 2]))], 'via': [], 'group_by': None, 'share': None, 'measure': None}
        shape = r.random()
        if shape < 0.45:
            dims = []
            for _ in range(r.choice([1, 1, 2])):
                if WALKS[t] and r.random() < 0.45:
                    via = r.choice(WALKS[t])
                    dims.append({'via': via, 'field': r.choice(fields_of(walked_type(t, via)))})
                else:
                    dims.append({'via': [], 'field': r.choice(fields_of(t))})
            q['group_by'] = dims
            if r.random() < 0.4:
                q['top'] = r.choice([1, 2, 3, 5])
            if r.random() < 0.3:
                q['order'] = r.choice(['largest', 'smallest'])
        elif shape < 0.55 and WALKS[t]:
            q['via'] = r.choice(WALKS[t])
        elif shape < 0.65:
            c = self.condition(t)
            if 'equals' in c:
                q['share'] = c
        if numeric_of(t) and r.random() < 0.45:
            q['measure'] = {'field': r.choice(numeric_of(t)), 'op': r.choice(['sum', 'average'])}
        if t in ('thing', 'thing2') and r.random() < 0.4:   # its rows chosen by one view or two (a view on thing read on thing2 too: they share the table)
            q['views'] = r.sample([v['name'] for v in VIEWS], r.choice([1, 1, 2]))
        return q

    def item(self, q: dict) -> dict:
        """What the scripted model writes: the query, and the definitions it read (the meanings its conditions name, the views it was given: q['views'], which
        the query as text writes o IN VIEW)."""
        used = [{'id': f'things.k={w[k]}', 'direction': 'exclude' if k == 'not_equals' else 'include', 'basis': 'b'}
                for w in q['where'] for k in ('equals', 'not_equals') if w['field'] == 'k' and k in w and w[k] in ('zero', 'one Kelvin', 'straße')]
        used += [{'id': v, 'direction': 'include', 'basis': 'b'} for v in q.get('views') or []]
        return {'query': {k: v for k, v in q.items() if k != 'views'}, 'definitions_used': used}


def _answers(said) -> list:
    """The answers in what ask returned: every dict that has a status and an answer, however deep."""
    found = []
    if isinstance(said, dict):
        if 'status' in said and 'answer' in said:
            found.append(said)
        for v in said.values():
            found += _answers(v)
    elif isinstance(said, list):
        for v in said:
            found += _answers(v)
    return found


class QueryWorld(SigningTestCase):
    MANY = False   # ManyToManyWorld: thing_cell, a many-to-many relation on a shared key, is confirmed too

    @classmethod
    def setUpClass(cls):
        """The regexp_extract worker's start-up counts against the preview budget (2 s): on a loaded machine the start alone can take longer, and then
        the formula's confirmation fails, or the engine whose start ran late refuses a question the other answers. The world's patterns are tiny, so a budget of 30 s (a run's) changes no answer;
        it only leaves room for the start, for both engines alike."""
        super().setUpClass()
        cls.enterClassContext(mock.patch.object(pipeline_regex, 'BUDGET_PREVIEW', 30.0))

    def confirm(self, client, name, enums=()):
        for column in (*enums, None):
            shown = client.get(f'/api/workspace/types/{name}')[1]
            shown = next(p for p in shown['properties'] if p['column'] == column)['meanings'] if column else shown
            status, body = client.post('/api/workspace/types/confirm', {'id': name, 'version': shown['version'], 'seen': shown['seen'], **({'column': column} if column else {})})
            self.assertEqual(status, 200, body)

    def relate(self, ann, bob, relation):
        self.assertEqual(ann.post('/api/workspace/relations', relation)[0], 200, relation['english_name'])
        detail = bob.get(f'/api/workspace/relations/{relation["english_name"]}')[1]
        status, body = bob.post('/api/workspace/queue/confirm', {'element': f'relation:{relation["english_name"]}', 'version': detail['version'], 'seen': detail['check']['signature']})
        self.assertEqual(status, 200, body)

    def build(self, base):
        team = self.people(base, 'ann', 'bob', 'rita', 'esme', 'wes', 'alba', 'hank', 'vic', roles={'vic': 'viewer'})
        ann, bob, admin = team['ann'], team['bob'], team['admin']
        self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('places.csv', PLACES), csv_part('things.csv', THINGS), csv_part('links.csv', LINKS),
                                                                               csv_part('cells.csv', CELLS)]})[0], 200)
        thing = {'english_name': 'thing', 'name': '物件', 'dataset': 'things', 'key': ['id'], 'properties': [{'column': c, **({'enum': True} if c == 'k' else {})} for c in THINGS[0]],
                 'enums': {'k': [{'value': '0', 'label': 'zero'}, {'value': '1', 'label': 'one Kelvin'}, {'value': '2', 'label': 'straße'}]}}
        other = {'english_name': 'thing2', 'name': 'thing again', 'dataset': 'things', 'key': ['id'], 'properties': [{'column': c} for c in FIELDS['thing2']]}
        link = {'english_name': 'link', 'name': 'link', 'dataset': 'links', 'key': ['id'], 'properties': [{'column': c} for c in LINKS[0]]}
        place = {'english_name': 'place', 'name': 'place', 'dataset': 'places', 'key': ['name'], 'properties': [{'column': c} for c in PLACES[0]]}
        cell = {'english_name': 'cell', 'name': 'cell', 'dataset': 'cells', 'key': ['tag', 'w'], 'properties': [{'column': c} for c in CELLS[0]]}
        for t in (thing, other, link, place, cell):
            self.assertEqual(ann.post('/api/workspace/types', t)[0], 200, t['english_name'])
        self.confirm(bob, 'thing', ('k',))
        for name in ('thing2', 'link', 'place', 'cell'):
            self.confirm(bob, name)
        self.relate(ann, bob, {'english_name': 'link_thing', 'name': 'link of thing', 'from': 'link', 'to': 'thing', 'cardinality': 'many_to_one', 'from_column': 'thing', 'to_column': 'id'})
        self.relate(ann, bob, {'english_name': 'link_cell', 'name': 'link in cell', 'from': 'link', 'to': 'cell', 'cardinality': 'many_to_one', 'from_column': ['tag', 'w'], 'to_column': ['tag', 'w']})
        self.relate(ann, bob, {'english_name': 'thing_place', 'name': 'thing at place', 'from': 'thing', 'to': 'place', 'cardinality': 'many_to_one', 'from_column': 'team', 'to_column': 'name'})
        if self.MANY:
            self.relate(ann, bob, THING_CELL)
        for name, expression in FORMULAS.items():
            payload = {'type': 'thing', 'english_name': name, 'name': name, 'kind': 'function', 'expression': expression}
            status, body = ann.post('/api/workspace/types/derived', payload)
            self.assertEqual(status, 200, (name, body))
            line = next(d for d in bob.get('/api/workspace/types/thing/derived')[1]['derived'] if d['id'] == name)
            status, body = bob.post('/api/workspace/types/derived/confirm', {'type': 'thing', 'english_name': name, 'version': line['version'], 'seen': line['seen']})
            self.assertEqual(status, 200, (name, body))
        for view in VIEWS:
            status, body = ann.post('/api/workspace/types/views', view)
            self.assertEqual(status, 200, (view['name'], body))
            shown = next(v for v in bob.get('/api/workspace/types/thing/views')[1]['views'] if v['name'] == view['name'])
            status, body = bob.post('/api/workspace/types/views/confirm', {'id': view['name'], 'version': shown['version'], 'seen': shown['seen']})
            self.assertEqual(status, 200, (view['name'], body))
        ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        rules = [{'column': 'team', 'value': 'west', 'user_ids': [ids['rita']]}, {'column': 'team', 'user_attr': 'region'}, {'column': '', 'value': '', 'user_ids': [ids['alba']]}]
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'thing', 'rules': rules})[0], 200)
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'thing2', 'rules': [{'column': 'k', 'value': '1', 'user_ids': [ids['rita'], ids['hank']]}]})[0], 200)
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'link', 'rules': [{'column': 'tag', 'value': 'a', 'user_ids': [ids['hank']]}]})[0], 200)
        self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'thing', 'column': 'txt', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
        self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'thing', 'column': 'num', 'visible_to': [ids['ann'], ids['bob'], ids['rita'], ids['vic']]})[0], 200)
        self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'link', 'column': 'thing', 'visible_to': [ids['ann'], ids['bob'], ids['rita'], ids['vic']]})[0], 200)
        return ids

    def made_values(self, conn, seed, repeat_keys=False, empty=False, odd_bytes=None):
        """The stored rows replaced by values the two engines must agree on, and a row taken out of the middle of each table."""
        rnd = random.Random(seed)
        tables = dict(conn.execute('SELECT d.name, d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id'))
        conn.execute('BEGIN IMMEDIATE')
        if empty:
            for name in ('things', 'links', 'cells'):
                conn.execute(f'DELETE FROM {_quote(tables[name])}')
            conn.execute('COMMIT')
            return
        keys = KEYS + [f'k{i}' for i in range(len(THINGS))]
        for i in range(len(THINGS)):
            key = keys[i] if not repeat_keys or i % 7 else rnd.choice(['t01', ' t01', '7.0', '8'])
            conn.execute(f'UPDATE {_quote(tables["things"])} SET id = ?, team = ?, num = ?, txt = ?, k = ?, day = ? WHERE rowid = ?',
                         (key, rnd.choice(TEAMS), rnd.choice(NUMBERS), rnd.choice(EDGE), rnd.choice(['0', '1', '2', '01', '2.0', ' 1', None, '', 'x', '1\x00']),
                          rnd.choice(['2024-01-05', '2024-1-5', None, 'soon']), i + 1))
        spellings = [*keys[:30], ' 7', '7.0', '007', 'T01', 't03', '8.0', '9', '10', '12', '6', '6.0', '5', '5\x00', '4', '-0.0', '1000', '2000.0', '', None, 'nothing', 'a\x00b']
        for i in range(len(LINKS)):
            conn.execute(f'UPDATE {_quote(tables["links"])} SET thing = ?, w = ?, tag = ? WHERE rowid = ?',
                         (rnd.choice(spellings), rnd.choice(NUMBERS[:12]) if rnd.random() < 0.6 else rnd.choice(NUMBERS), rnd.choice(TAGS), i + 1))
        cell_w = [w for w in NUMBERS[:12] if w != '2000.0']   # 2000 and 2000.0 are one key (D-4)
        for i in range(len(CELLS)):   # two-column keys, each once (in the repeat world some twice): a tag in either case, blank, or 3,000 characters long
            tag, w = (['a', 'A', 'b', '', HUGE][i % 5], cell_w[i // 5 % len(cell_w)]) if not repeat_keys else (rnd.choice(TAGS), rnd.choice(NUMBERS[:12]))
            conn.execute(f'UPDATE {_quote(tables["cells"])} SET tag = ?, w = ?, label = ?, size = ? WHERE rowid = ?', (tag, w, rnd.choice(EDGE), rnd.choice(NUMBERS), i + 1))
        if odd_bytes:   # BLOBs, and with 'and text' text that is not UTF-8 (a lone surrogate's bytes), in a key, a group, a measure and a filtered column
            for table, column, rowid in (('things', 'txt', 3), ('things', 'team', 4), ('links', 'w', 6), ('links', 'tag', 7), ('links', 'thing', 8), ('things', 'id', 9)):
                conn.execute(f'UPDATE {_quote(tables[table])} SET {_quote(column)} = ? WHERE rowid = ?', (BLOBS[rowid % len(BLOBS)], rowid))
                conn.execute(f'UPDATE {_quote(tables[table])} SET {_quote(column)} = ? WHERE rowid = ?', (BLOBS[(rowid + 1) % len(BLOBS)], rowid + 10))
                if odd_bytes == 'and text':
                    conn.execute(f"UPDATE {_quote(tables[table])} SET {_quote(column)} = CAST(x'eda080' AS TEXT) WHERE rowid = ?", (rowid + 20,))
        conn.execute(f'DELETE FROM {_quote(tables["things"])} WHERE rowid = 5')
        conn.execute(f'DELETE FROM {_quote(tables["links"])} WHERE rowid = 1')
        conn.execute(f'DELETE FROM {_quote(tables["cells"])} WHERE rowid = 2')
        conn.execute('COMMIT')
        query_sql.KEY_CHECKS.clear()   # the tables were changed in place, which no import does: what was learnt of their keys is forgotten

    def made_ties(self, conn):
        """Groups whose names differ only in case ('a', 'A', 'b', 'B', 'kk', 'KK' on links.tag; 'west', 'West', 'east', 'EAST' on things.team), as many
        objects in each, each holding the same numbers, so counts, sums, averages and shares tie and the name decides the order ('B' before 'a' by code,
        after it by case). 'a' and 'A' hold them in the same order and tie exactly; 'b' and 'B' in other orders, so a float sum may differ in its last
        place; 'kk' holds 0.1 and 0.2 where 'KK' holds 0.3 and 0. Two groups of two hold only 0.1 + 0.2 and 0.3 + 0, which differ in the last place unless the
        sum is taken otherwise than the Python engine takes it, and ten times 0.1 against 1 + 0. The other rows have no group (NULL)."""
        tables = dict(conn.execute('SELECT d.name, d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id'))
        numbers = ['0.1', '0.2', '0.3', '1', '1', '2.5', '0.7', '10', '1e3', '-0.4', '3', '0.3', '7', '1', '0.05', '2', '0.9', '1', '4', '0.6', '5', '1', '0.15', '6']
        conn.execute('BEGIN IMMEDIATE')
        small = {'links': [('p', ('0.1', '0.2')), ('P', ('0.3', '0')), ('q', ('0.1',) * 10), ('Q', ('1', '0'))], 'things': [('north', ('0.1', '0.2')), ('North', ('0.3', '0'))]}
        for table, column, measure, names in (('links', 'tag', 'w', ['a', 'A', 'b', 'B', 'kk', 'KK']), ('things', 'team', 'num', ['west', 'West', 'east', 'EAST'])):
            rows = [r for (r,) in conn.execute(f'SELECT rowid FROM {_quote(tables[table])} ORDER BY rowid')]
            extra = sum(len(held) for _, held in small[table]) + 1
            each = min((len(rows) - extra) // len(names), len(numbers))
            at = len(rows) - extra
            for name, held in small[table]:   # 0.1 + 0.2 is 0.30000000000000004 and 0.3 + 0 is 0.3; ten times 0.1 is 1.0 added as Python's sum adds, 0.9999999999999999 one by one
                for value in held:
                    conn.execute(f'UPDATE {_quote(tables[table])} SET {_quote(column)} = ?, {_quote(measure)} = ? WHERE rowid = ?', (name, value, rows[at]))
                    at += 1
            for g, name in enumerate(names):
                held = list(numbers[:each])
                if name in ('b', 'B', 'east'):
                    held = held[g % 5 + 1:] + held[:g % 5 + 1]   # the same numbers in another order
                if name == 'KK':
                    held[0], held[1] = '0.3', '0'   # 0.1 + 0.2 against 0.3 + 0
                for i, value in enumerate(held):
                    conn.execute(f'UPDATE {_quote(tables[table])} SET {_quote(column)} = ?, {_quote(measure)} = ? WHERE rowid = ?', (name, value, rows[g * each + i]))
            for rowid in rows[len(names) * each:len(rows) - extra] + rows[-1:]:
                conn.execute(f'UPDATE {_quote(tables[table])} SET {_quote(column)} = NULL WHERE rowid = ?', (rowid,))
        conn.execute('COMMIT')
        query_sql.KEY_CHECKS.clear()

    @staticmethod
    def tie_questions() -> list[dict]:
        """Every ranking over the tied groups: count, sum, average and share, all of them or the top 2, largest or smallest first."""
        out = []
        for start, field, measure in (('link', 'tag', 'w'), ('thing', 'team', 'num')):
            for what in ('count', 'sum', 'average', 'share'):
                for top in (None, 2):
                    for order in ('largest', 'smallest'):
                        q = {'start': start, 'where': [], 'via': [], 'group_by': [{'via': [], 'field': field}], 'share': None, 'measure': None, 'order': order}
                        if what in ('sum', 'average'):
                            q['measure'] = {'field': measure, 'op': what}
                        if what == 'share':
                            q['share'] = {'field': measure, 'equals': '1'}
                        if top:
                            q['top'] = top
                        out.append(q)
        return out

    def features(self, conn, questions: Questions, q: dict) -> set:
        """The classes a question falls in: its shape (start, conditions and their values' classes, walks, groups over the type or a walk, top, order, share,
        sum or average) and what its answer holds, asked once as the local person with query_sql on: the outcome, groups that tie (and ties whose order the
        letters' case decides: 'B' before 'a' by code, after it by case), ties past the top, groups cut off, objects without a value (NULL groups), groups
        without a number, an average that is not whole, the classes of the groups' values, and which fallback to the Python engine it took; what the answer
        holds is a class for each engine (query_sql or the Python engine), since a bug in one shows only in the answers it works out."""
        found = {f'start:{q["start"]}', f'conditions:{min(len(q["where"]), 2)}'}
        named = [w['field'] for w in q['where']] + [d['field'] for d in q.get('group_by') or []] + [m['field'] for m in (q.get('measure'),) if m]
        found.update(f'formula:{f}' for f in named if f in FORMULAS)
        found.update(f'view:{v}' for v in q.get('views') or [])
        found.update({f'views:{len(q["views"])}:{q["start"]}'} if q.get('views') else set())
        for w in q['where']:
            for k, v in w.items():
                if k != 'field':
                    found.add(f'condition:{k}')
                    found.update(f'condition_value:{c}' for c in value_classes(v))
        found.update({f'via:{len(q["via"])}'} if q['via'] else set())
        measure, share = q.get('measure'), q.get('share')
        what = 'measure' if measure else 'share' if share else 'count'
        for d in q.get('group_by') or []:
            found.add(f'group:{len(q["group_by"])}:{"walk" + str(len(d["via"])) if d["via"] else "own"}:{what}')
        found.update(f'{k}:{q[k]}' for k in ('top', 'order') if k in q)
        found.update({f'measure:{measure["op"]}'} if measure else set())
        found.update({'share'} if share else set())
        before, in_sql = dict(query_sql.counts()['fallbacks']), query_sql.counts()['in_sql'].get('run_query', 0)
        query_sql.ON = True
        said = outcome(lambda: wq.ask(conn, ScriptedModel(), None, json.dumps(questions.item(q), ensure_ascii=False), keep=False))
        found.update(f'fallback:{k}' for k, n in query_sql.counts()['fallbacks'].items() if n > before.get(k, 0))
        found.add(f'outcome:{said[0]}')
        what += ':sql' if query_sql.counts()['in_sql'].get('run_query', 0) > in_sql else ':python'   # which engine worked the answer out: a class of its own
        for answer in _answers(json.loads(said[1]) if said[0] == 'ok' else None):
            found.add(f'status:{answer.get("status")}')
            body = answer.get('answer') if isinstance(answer.get('answer'), dict) else {}
            groups = body.get('groups') or []
            found.add(f'groups:{min(len(groups), 2)}:{what}')
            for (a, x, *_), (b, y, *_) in zip(groups, groups[1:]):
                if x == y:
                    found.add(f'tie:{what}')
                    if isinstance(a, str) and isinstance(b, str) and (a < b) != (a.lower() < b.lower()):
                        found.add(f'tie_by_case:{what}')
            for k in ('tied_beyond_top', 'without_value', 'unread_groups', 'without_value_examples'):
                if body.get(k):
                    found.add(f'{k}:{what}')
            if body.get('total_groups', 0) > len(groups):
                found.add(f'groups_cut:{what}')
            values = [g[1] for g in groups if len(g) > 1] + [m.get('value') for m in (body.get('measure'),) if isinstance(m, dict)]
            if measure and any(isinstance(v, float) and not v.is_integer() for v in values):
                found.add(f'{measure["op"]}_not_whole:{what}')
            found.update(f'group_value:{c}' for g in groups for c in value_classes(g[0]))
        return found

    def pick(self, conn, questions: Questions, n: tuple[int, int]) -> list[dict]:
        """`n` = (generated, asked): the generated questions, or a stratified sample of them: greedily, the question that adds the most classes not yet
        asked (features), the earliest on a tie, until every class any of them falls in is asked; then the rest in turn up to the number asked. The same
        questions on every run."""
        made = [questions.query() for _ in range(n[0])]
        if n[1] >= n[0]:
            return made
        classes = [self.features(conn, questions, q) for q in made]
        chosen, covered = [], set()
        while True:
            gain = [(len(c - covered), -i) for i, c in enumerate(classes) if i not in chosen]
            best = max(gain, default=(0, 0))
            if best[0] == 0:
                break
            chosen.append(-best[1])
            covered |= classes[-best[1]]
        rest = [i for i in range(len(made)) if i not in chosen]
        chosen += rest[:max(0, n[1] - len(chosen))]
        if os.environ.get('ONTOPOC_DIFF_VERBOSE'):
            print(f'{len(chosen)} of {len(made)} questions asked, {len(covered)} classes')
        return [made[i] for i in sorted(chosen)]

    def ask_all(self, conn, ids, questions, n: tuple[int, int] | None, stats: dict):
        """`questions`: a Questions (n of them generated, picked by pick) or a list of structured queries, all asked."""
        with formulas_read_once(conn):
            self._ask_all(conn, ids, questions, n, stats)

    def _ask_all(self, conn, ids, questions, n, stats):
        askers = [None, *(accounts.get_user(conn, ids[u]) for u in ('root', 'ann', 'rita', 'esme', 'wes', 'alba', 'hank', 'vic'))]
        model = ScriptedModel()
        for q in (questions if isinstance(questions, list) else self.pick(conn, questions, n)):
            asked = json.dumps({'query': q, 'definitions_used': []} if isinstance(questions, list) else questions.item(q), ensure_ascii=False)
            for user in askers:
                for how in ('ask', 'text'):
                    if how == 'ask':
                        fn, args = (lambda u, a: wq.ask(conn, model, u, a, keep=False)), (user, asked)
                    else:
                        try:
                            text = wq.query_as_text(conn, user, q)
                        except wq.QaRefused:
                            continue
                        fn, args = (lambda u, t: wq.run_text(conn, u, t)), (user, text)
                    query_sql.ON = True
                    new = outcome(fn, *args)
                    query_sql.ON = False
                    try:
                        old = outcome(fn, *args)
                    finally:
                        query_sql.ON = True
                    stats['asked'] += 1
                    stats[new[0]] = stats.get(new[0], 0) + 1
                    if new[0] == 'ok':
                        stats['answered'] += '"status": "answered"' in new[1]
                        for said in ('"overlap"', '"merged"', '"without_value_examples"'):   # the many-to-many evidence, compared as the rest is
                            stats[said] = stats.get(said, 0) + (said in new[1])
                    if new != old:
                        self.fail(f'{how} as {user and user["username"]}: {args[1]}\nsql:    {new}\npython: {old}')

    def test_query_and_qa_answer_as_the_python_engine_does(self):
        query_sql.FALLBACKS.clear()
        query_sql.IN_SQL.clear()
        stats = {'asked': 0, 'answered': 0}
        with self.service() as (base, out):
            ids = self.build(base)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                accounts.set_attrs(conn, accounts.get_user(conn, ids['root']), ids['esme'], {'region': 'east'})
                accounts.set_attrs(conn, accounts.get_user(conn, ids['root']), ids['wes'], {'region': ' west '})
                self.made_values(conn, 1209)
                self.ask_all(conn, ids, Questions(conn, 20261209), how_many('QUERIES', 90, 30), stats)
                in_sql = sum(query_sql.counts()['in_sql'].values())
                main = query_sql.counts()['fallbacks']   # the world SQLite reads whole (no BLOB, no key repeated): a formula falls back only for what the card lists
                self.assertEqual(sorted(k for k in main if k.endswith(': a derived property')), [])
                self.assertEqual(sorted(k for k in main if k.endswith(': a view')), [])   # a view is a row condition now; latest per key stays on Python
                self.assertTrue(any(k.endswith('a view with latest per key') for k in main), main)
                seen = []   # SQLite before 3.44 has no ORDER BY inside an aggregate: the same answers without it
                conn.set_trace_callback(seen.append)
                try:
                    with mock.patch.object(query_sql, 'ORDERED', False, create=True):
                        self.ask_all(conn, ids, Questions(conn, 20261214), how_many('OLD', 30, 10), stats)
                finally:
                    conn.set_trace_callback(None)
                arrays = [q for q in seen if 'json_group_array' in q]
                self.assertTrue(arrays)
                self.assertEqual([q for q in arrays if re.search(r'json_group_array\((?:[^()]|\([^()]*\))*ORDER BY', q)], [])
                self.made_ties(conn)   # rankings over groups that tie: every one, in the default suite too, on values SQLite works out (no BLOB, no key repeated)
                ties_before = query_sql.counts()['in_sql'].get('run_query', 0)
                self.ask_all(conn, ids, self.tie_questions(), None, stats)
                self.assertGreater(query_sql.counts()['in_sql'].get('run_query', 0) - ties_before, 300)   # the tie rankings are worked out in SQLite
                self.made_values(conn, 1210, repeat_keys=True)
                self.ask_all(conn, ids, Questions(conn, 20261210), how_many('REPEATS', 15, 5), stats)
                self.made_values(conn, 1212, odd_bytes='blobs')
                self.ask_all(conn, ids, Questions(conn, 20261212), how_many('ODD', 15, 5), stats)
                self.made_values(conn, 1213, odd_bytes='and text')
                self.ask_all(conn, ids, Questions(conn, 20261213), how_many('TEXT', 8, 3), stats)
                self.made_values(conn, 1211, empty=True)
                self.ask_all(conn, ids, Questions(conn, 20261211), how_many('EMPTY', 15, 5), stats)
            finally:
                conn.close()
        counts = query_sql.counts()
        if os.environ.get('ONTOPOC_DIFF_VERBOSE'):
            print(json.dumps({'stats': stats, **counts}, ensure_ascii=False, indent=1))
        self.assertEqual([k for k in counts['fallbacks'] if 'SQLite error' in k], [])
        least = (1500, 300, 500) if FULL else (500, 100, 160)   # the default suite asks about a third
        self.assertGreater(stats['asked'], least[0])
        self.assertGreater(stats['answered'], least[1])
        self.assertGreater(in_sql, least[2])   # most of the first world's answers are worked out in SQLite
        self.assertTrue(any('repeats' in k for k in counts['fallbacks']), counts['fallbacks'])


def leak_questions() -> list[dict]:
    """Structured queries over the row-rule leak world: the C1/C2 cases of test_row_rule_leaks and the plain reads around them that SQLite works out."""
    plain = {'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}
    out = []
    for name in leaks.NAMES:
        out += [{**plain, 'start': 'customer', 'where': [{'field': 'customer_id', 'equals': c}, {'field': name, 'at_least': 0}]} for c in ('C1', 'C2', 'C3')]
        out += [{**plain, 'start': 'customer', 'where': [{'field': name, 'at_least': 0}]}, {**plain, 'start': 'customer', 'group_by': [{'via': [], 'field': name}]},
                {**plain, 'start': 'order', 'group_by': [{'via': ['order_customer'], 'field': name}]}]
    for c in ('C1', 'C2', 'C3'):
        out += [{**plain, 'start': 'customer', 'where': [{'field': 'customer_id', 'equals': c}], 'via': ['order_customer']},
                {**plain, 'start': 'order', 'where': [{'field': 'customer_id', 'equals': c}], 'measure': {'field': 'amount', 'op': 'sum'}},
                {**plain, 'start': 'order', 'where': [{'field': 'customer_id', 'equals': c}], 'group_by': [{'via': [], 'field': 'region'}]}]
    out += [{**plain, 'start': 'order'}, {**plain, 'start': 'order', 'where': [{'field': 'amount', 'equals': '900'}]}, {**plain, 'start': 'order', 'where': [{'field': 'region', 'equals': 'south'}]},
            {**plain, 'start': 'order', 'group_by': [{'via': [], 'field': 'customer_id'}], 'measure': {'field': 'amount', 'op': 'average'}},
            {**plain, 'start': 'order', 'group_by': [{'via': ['order_customer'], 'field': 'customer_id'}]},
            {**plain, 'start': 'customer', 'group_by': [{'via': ['order_customer'], 'field': 'region'}]},
            {**plain, 'start': 'customer', 'group_by': [{'via': ['order_customer'], 'field': 'status'}], 'top': 2, 'order': 'largest'},
            {**plain, 'start': 'order', 'where': [{'field': 'status', 'equals': 'cancelled'}], 'measure': {'field': 'amount', 'op': 'sum'}}]
    return out


class RowRuleLeakCases(leaks.LeakCase):
    def test_an_owner_whose_related_rows_are_all_hidden_reads_alike_from_both_engines(self):
        model, stats = ScriptedModel(), {'asked': 0, 'answered': 0, 'differ': []}
        with self.service() as (base, out):
            self.world(base)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                askers = [None, *(accounts.get_user(conn, self.ids[u]) for u in ('root', 'ann', 'bob', 'lim'))]
                lim = {}
                for q in leak_questions():
                    asked = json.dumps({'query': q, 'definitions_used': []}, ensure_ascii=False)
                    for user in askers:
                        for how in ('ask', 'text'):
                            if how == 'ask':
                                fn, arg = (lambda u, a: wq.ask(conn, model, u, a, keep=False)), asked
                            else:
                                try:
                                    arg = wq.query_as_text(conn, user, q)
                                except wq.QaRefused:
                                    continue
                                fn = lambda u, t: wq.run_text(conn, u, t)
                            query_sql.ON = True
                            new = outcome(fn, user, arg)
                            query_sql.ON = False
                            try:
                                old = outcome(fn, user, arg)
                            finally:
                                query_sql.ON = True
                            stats['asked'] += 1
                            stats['answered'] += new[0] == 'ok' and '"status": "answered"' in new[1]
                            if new != old:
                                stats['differ'].append(f'{how} as {user and user["username"]}: {arg}\nsql:    {new}\npython: {old}')
                            if user is not None and user['username'] == 'lim':
                                lim[(how, json.dumps(q, sort_keys=True))] = new
            finally:
                conn.close()
        if os.environ.get('ONTOPOC_DIFF_VERBOSE'):
            print(json.dumps({'leak_world': {k: v if k != 'differ' else len(v) for k, v in stats.items()}}))
        self.assertEqual(stats['differ'], [])
        self.assertGreater(stats['answered'], 150)
        for (how, key), got in lim.items():   # for lim, C2's question is C1's: the same bytes but for the name
            q = json.loads(key)
            if q['start'] == 'customer' and any(w.get('equals') == 'C2' for w in q['where']):
                twin = (how, key.replace('"C2"', '"C1"'))
                self.assertEqual(leaks.as_c1(json.loads(json.dumps(got))), leaks.as_c1(json.loads(json.dumps(lim[twin]))), key)


def inline_by_letter(conn, sql, params):
    """row_sql.inline as it read the SQL one letter at a time (before slice D's speed-up): the reading the faster one must give, letter for letter."""
    from ontology_poc_generator.row_sql import literal
    out, at, quote = [], 0, None
    for c in sql:
        if quote is not None:
            if c == quote:
                quote = None
        elif c in ('"', "'", '`'):
            quote = c
        elif c == '[':
            quote = ']'
        elif c == '?':
            if at >= len(params):
                return None
            written = literal(conn, params[at])
            if written is None:
                return None
            out.append(written)
            at += 1
            continue
        out.append(c)
    return ''.join(out) if at == len(params) else None


class InlineAsByLetter(unittest.TestCase):
    def test_inline_writes_the_same_sql_as_the_letter_by_letter_reading(self):
        """Every quoting SQLite has ('', "", ``, []), doubled quotes, a quote never closed, a ? inside each and outside, too few and too many parameters,
        and parameters literal() cannot write (NaN, a BLOB): inline gives what the letter-by-letter reading gives, on made and on random SQL."""
        from ontology_poc_generator import row_sql
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        made = ['', '?', '??', 'a = ?', "'?' = ?", '"?" = ?', '`?` = ?', '[?] = ?', "'it''s ?' = ?", '"a""?" = ?', "'never closed ?", '"never ?',
                '[never ?', '`never ?', "x ] ? ' ? ' ?", 'x = ? AND y IN (?, ?)', "[a'b] = ? AND 'c]d' = ?", '"a[b" = ? AND [c"d] = ?']
        values = [1, 2.5, -0.0, 10 ** 30, 'k', "it's", '', None, True, float('nan'), b'\x00', 'é\x00']
        rnd = random.Random(1209)
        cases = [(sql, values[:n]) for sql in made for n in range(5)]
        for _ in range(3000):
            sql = ''.join(rnd.choice('?"\'`[] ab=') for _ in range(rnd.randrange(0, 14)))
            cases.append((sql, [rnd.choice(values) for _ in range(rnd.randrange(0, 5))]))
        for sql, params in cases:
            self.assertEqual(row_sql.inline(conn, sql, params), inline_by_letter(conn, sql, params), (sql, params))


class UnreadableBytes(unittest.TestCase):
    """A stored value that is not UTF-8 text (a BLOB, a lone surrogate's bytes) is refused or read as the Python engine reads it."""

    def test_bytes_that_are_not_text_take_the_python_reading(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        query_sql.register(conn)
        conn.execute('CREATE TABLE t (v TEXT)')
        conn.executemany('INSERT INTO t VALUES (?)', [(b'\xff7',), (b'7',), ('7',), (b'\xed\xa0\x80',)])
        conn.execute("INSERT INTO t VALUES (CAST(x'eda080' AS TEXT))")
        for reading in (query_sql._key('v'), query_sql._spelling('v'), query_sql._normal('v'), query_sql._unreadable('v')):
            with self.subTest(reading=reading[:40]):
                try:
                    got = conn.execute(f'SELECT {reading} FROM t ORDER BY rowid').fetchall()
                except sqlite3.Error:
                    continue   # refused: the Python engine answers instead (query_sql._ask)
                self.assertEqual(len(got), 5)


class ViewsOutOfScope(unittest.TestCase):
    """A view whose filter names a meaning this person cannot read (none in their scope), or whose formula is not in their scope, is refused by
    Rows.within, so every answer read through it is the Python engine's, counted; it never raises."""

    def test_a_view_on_a_meaning_or_a_formula_out_of_scope_is_refused_not_raised(self):
        sc = {'views': {'v': {'content': {'type': 'thing', 'filters': [{'column': 'secret', 'op': 'is', 'label': 'L'}],
                                          'derived': [{'property': 'p', 'op': 'more_than', 'value': 1}], 'latest': None}}},
              'types': {'thing': {'dataset': {'name': 'things'}}}, 'meanings': {'thing': {}}, 'derived': {}}
        specs = wq._view_specs(sc, {'things': 'things'})
        self.assertIsNone(specs['v']['labels']['secret'])
        self.assertIsNone(specs['v']['formulas']['p'])
        rows = object.__new__(query_sql.Rows)
        rows.views, rows.derived, rows.refused, rows._unique, rows.chosen = specs, set(), None, {}, {}
        rows.tables = {'things': {'name': 'ds_1', 'columns': {'secret'}, 'rule': ('1', []), 'limit_key': 'k'}}
        self.assertEqual(rows.within([{'name': 'v', 'source': 'things'}]).refused, 'a view on a meaning this person cannot read')
        specs['v']['labels']['secret'], specs['v']['filters'] = {'a': 'L'}, []
        self.assertEqual(rows.within([{'name': 'v', 'source': 'things'}]).refused, 'a view whose formula is worked out in Python')


class FormulaSqlSize(unittest.TestCase):
    """A per-row formula's SQL is written once into each reading of it (text_sql, and each reading query_sql writes over a value: _holds, _compare,
    _unreadable, _spelling, _normal, _key): SQLite works a written expression out again at each place it is written, so a formula written n times over
    is worked out n times on every row. The statement grows as the formula does, never as a multiple of a multiple of it."""

    def test_each_reading_holds_the_formula_once_and_grows_linearly_with_it(self):
        from ontology_poc_generator.derived_properties import text_sql
        sizes = []
        for n in (40, 80):
            formula = '(' + ' + '.join(f'"num" * {i}' for i in range(n)) + ')'
            for output in ('decimal', 'integer', 'boolean', 'text'):
                e = f"NULLIF({text_sql({'sql': formula, 'output': output, 'callbacks': False})}, '')"
                self.assertEqual(e.count(formula), 1, output)
                readings = [query_sql._holds(e, 'more_than', 5.0)[0], query_sql._compare(e, 'more_than', 5.0)[0], query_sql._unreadable(e), query_sql._spelling(e),
                            query_sql._normal(e), query_sql._key(e)]
                for sql in readings:
                    self.assertEqual(sql.count(formula), 1, (output, sql[:200]))
                if output == 'decimal':
                    sizes.append((len(formula), sum(map(len, readings))))
        (f1, r1), (f2, r2) = sizes
        self.assertLess(r2 - r1, 7 * (f2 - f1))   # six readings: the formula once in each, and a fixed text around it


class ManyQuestions(Questions):
    """Questions across thing_cell, a many-to-many relation on a shared key (thing.num = cell.w, matched as keys are): from thing or from cell, a group on the
    other end's field (one end object in several groups, several end objects in one group, none), with conditions, a share, a measure, a top, an order; or a
    count of the objects reached. Some with a second group, which the Python engine works out (counted)."""

    def query(self) -> dict:
        r = self.rnd
        t = r.choice(['thing', 'cell'])
        q = {'start': t, 'where': [self.condition(t) for _ in range(r.choice([0, 0, 1, 2]))], 'via': [], 'group_by': None, 'share': None, 'measure': None}
        if r.random() < 0.15:
            q['via'] = ['thing_cell']
        else:
            q['group_by'] = [{'via': ['thing_cell'], 'field': r.choice(fields_of(walked_type(t, ['thing_cell'])))}]
            if r.random() < 0.1:
                q['group_by'].append({'via': [], 'field': r.choice(fields_of(t))})
            if r.random() < 0.4:
                q['top'] = r.choice([1, 2, 3])
            if r.random() < 0.3:
                q['order'] = r.choice(['largest', 'smallest'])
            if r.random() < 0.25:
                c = self.condition(t)
                if 'equals' in c:
                    q['share'] = c
        if numeric_of(t) and not q['share'] and r.random() < 0.45:
            q['measure'] = {'field': r.choice(numeric_of(t)), 'op': r.choice(['sum', 'average'])}
        return q


class ManyToManyWorld(QueryWorld):
    """A group or a count across a many-to-many relation on a shared key, worked out in SQLite as the Python engine works it out (ontology review of G6: each
    start object once per group in every clause: the counts, the shares, the sums in row order, the objects without a value, the overlap and the merged
    groups), for every asker, on the edge values (the pair cap, and a formula across the walk: OneWorld)."""
    MANY = True
    test_query_and_qa_answer_as_the_python_engine_does = None

    def test_a_walk_across_a_shared_key_many_to_many_answers_as_the_python_engine_does(self):
        query_sql.FALLBACKS.clear()
        query_sql.IN_SQL.clear()
        stats = {'asked': 0, 'answered': 0}
        with self.service() as (base, out):
            ids = self.build(base)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                self.made_values(conn, 1209)
                self.ask_all(conn, ids, ManyQuestions(conn, 20261216), how_many('MANY', 40, 12), stats)
                self.made_values(conn, 1213, odd_bytes='and text')
                self.ask_all(conn, ids, ManyQuestions(conn, 20261217), how_many('MANY_ODD', 10, 4), stats)
            finally:
                conn.close()
        counts = query_sql.counts()
        if os.environ.get('ONTOPOC_DIFF_VERBOSE'):
            print(json.dumps({'stats': stats, **counts}, ensure_ascii=False, indent=1))
        self.assertEqual([k for k in counts['fallbacks'] if 'SQLite error' in k], [])
        walked = counts['fallbacks'].get('run_query: a many-to-many walk', 0)
        self.assertGreater(counts['in_sql'].get('run_query', 0), 2 * walked, counts)   # the walks of one group or a count are worked out in SQLite
        self.assertGreater(stats['answered'], 20)
        self.assertTrue(stats['"overlap"'] and stats['"merged"'] and stats['"without_value_examples"'], stats)


class OneWorld(QueryWorld):
    """The world with thing_cell (a many-to-many relation on a shared key) confirmed and the made values in (seed 1209), built once for the class: its
    tests only ask (tearDown checks that none of them wrote to it). A formula's statements, a regexp_extract in Python, the statement deadline, a view
    answered without reading rows, and the pair cap of a many-to-many walk."""
    MANY = True
    test_query_and_qa_answer_as_the_python_engine_does = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enterClassContext(mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10))
        maker = cls()
        base, out = cls.enterClassContext(maker.service())
        cls.ids = maker.build(base)
        cls.conn = open_workspace(out / 'workspace.sqlite')
        cls.addClassCleanup(cls.conn.close)
        maker.made_values(cls.conn, 1209)

    def setUp(self):
        super().setUp()
        self.held = (self.conn.total_changes, self.conn.execute('PRAGMA data_version').fetchone()[0])

    def tearDown(self):
        self.assertEqual((self.conn.total_changes, self.conn.execute('PRAGMA data_version').fetchone()[0]), self.held, 'a test wrote to the world the class shares')
        super().tearDown()

    def test_a_formula_is_written_a_few_times_per_statement_and_only_under_the_readers_rule(self):
        """Every statement a question through a derived view, a formula condition, a formula group or a formula measure runs holds each formula's SQL a few
        times (once per reading of it), and for a person a row rule limits every one of them sits under `CASE WHEN <their rule> THEN`: SQLite never works
        a formula out on a row kept from them, whatever order it reads the WHERE in."""
        conn, ids = self.conn, self.ids
        seen, formulas, real = [], set(), query_sql.Rows._formula

        def recorded(rows, table, field):
            d = rows.formulas.get(field)
            if isinstance(d, dict):
                formulas.add(d['sql'])
            return real(rows, table, field)
        plain = {'start': 'thing', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}
        asks = [({**plain}, 'BigDoubled'), ({**plain, 'group_by': [{'via': [], 'field': 'team'}], 'measure': {'field': 'doubled', 'op': 'sum'}}, 'BigDoubled'),
                ({**plain, 'where': [{'field': 'doubled', 'at_least': 5}]}, None), ({**plain, 'group_by': [{'via': [], 'field': 'third'}]}, None)]
        for user in (None, accounts.get_user(conn, ids['rita'])):
            del seen[:]
            conn.set_trace_callback(seen.append)
            try:
                with mock.patch.object(query_sql.Rows, '_formula', recorded), mock.patch.object(wq, 'ADD_BESIDE', False):
                    for q, view in asks:
                        used = [{'id': view, 'direction': 'include', 'basis': 'b'}] if view else []
                        wq.ask(conn, ScriptedModel(), user, json.dumps({'query': q, 'definitions_used': used}), keep=False)
            finally:
                conn.set_trace_callback(None)
            self.assertTrue(formulas)
            read = [sql for sql in seen if any(f in sql for f in formulas)]
            self.assertTrue(read)
            for sql in read:
                for f in formulas:
                    self.assertLessEqual(sql.count(f), 6, (user and user['username'], sql[:300]))
                    if user is not None:
                        self.assertLessEqual(sql.count(f), sql.count('(CASE WHEN /*reader:'), sql[:300])

    def test_the_readers_rule_is_written_in_only_for_a_question_that_reads_a_formula(self):
        """The guard a formula sits under (the reader's rule with its values written in, row_sql.inline) is worked out only when a formula on a table a
        row rule limits is read: a question on that table that reads no formula never writes the rule in; one that reads a formula still sits under it."""
        conn, ids = self.conn, self.ids
        rita = accounts.get_user(conn, ids['rita'])
        plain = {'start': 'thing', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}
        calls, real = [], query_sql.inline

        def counted(*args):
            calls.append(args[1])
            return real(*args)
        for q, reads_formula in (({**plain, 'group_by': [{'via': [], 'field': 'team'}], 'measure': {'field': 'num', 'op': 'sum'}}, False),
                                 ({**plain, 'where': [{'field': 'doubled', 'at_least': 5}]}, True)):
            del calls[:]
            seen = []
            before = query_sql.counts()['in_sql'].get('run_query', 0)
            conn.set_trace_callback(seen.append)
            try:
                with mock.patch.object(query_sql, 'inline', counted), mock.patch.object(wq, 'ADD_BESIDE', False):
                    wq.ask(conn, ScriptedModel(), rita, json.dumps({'query': q, 'definitions_used': []}), keep=False)
            finally:
                conn.set_trace_callback(None)
            self.assertEqual(query_sql.counts()['in_sql'].get('run_query', 0), before + 1, q)
            if reads_formula:
                self.assertTrue(calls, q)
                self.assertTrue(any('* 2.0)' in sql and '(CASE WHEN /*reader:' in sql for sql in seen), q)
            else:
                self.assertEqual(calls, [], q)

    def test_a_formula_reached_across_the_walk_is_written_a_few_times_per_statement(self):
        conn, ids = self.conn, self.ids
        seen = []
        q = {'start': 'cell', 'where': [], 'via': [], 'group_by': [{'via': ['thing_cell'], 'field': 'doubled'}], 'share': None, 'measure': {'field': 'size', 'op': 'sum'}}
        before = query_sql.counts()['in_sql'].get('run_query', 0)
        conn.set_trace_callback(seen.append)
        try:
            with mock.patch.object(wq, 'ADD_BESIDE', False):
                wq.ask(conn, ScriptedModel(), accounts.get_user(conn, ids['rita']), json.dumps({'query': q, 'definitions_used': []}), keep=False)
        finally:
            conn.set_trace_callback(None)
        self.assertEqual(query_sql.counts()['in_sql'].get('run_query', 0), before + 1)
        self.assertTrue(any('* 2.0)' in sql for sql in seen))   # doubled (num * 2) is read in SQLite
        for sql in seen:
            self.assertLessEqual(sql.count('* 2.0)'), 6, sql[:300])

    def test_a_regexp_extract_formula_is_worked_out_in_python_and_counted(self):
        conn = self.conn
        q = {'start': 'thing', 'where': [], 'via': [], 'group_by': [{'via': [], 'field': 'digits'}], 'share': None, 'measure': None}
        before = query_sql.counts()['fallbacks'].get('run_query: regexp_extract in a derived function', 0)
        wq.ask(conn, ScriptedModel(), None, json.dumps({'query': q, 'definitions_used': []}), keep=False)
        self.assertEqual(query_sql.counts()['fallbacks'].get('run_query: regexp_extract in a derived function', 0), before + 1)

    def test_a_statement_past_its_time_is_refused_in_words_and_counted(self):
        """query_sql's statements run under a deadline (STATEMENT_SECONDS, SQLite's progress handler): a question one of them runs past it is refused in
        words (409) and counted, never handed to the Python engine, which has no deadline of its own and would take longer still; the connection is left
        without the handler, and the same question is answered once the deadline is back."""
        conn = self.conn
        q = {'start': 'thing', 'where': [], 'via': [], 'group_by': [{'via': [], 'field': 'team'}], 'share': None, 'measure': {'field': 'num', 'op': 'sum'}}
        asked = json.dumps({'query': q, 'definitions_used': []})
        query_sql.ON = False
        try:
            python = wq.ask(conn, ScriptedModel(), None, asked, keep=False)
        finally:
            query_sql.ON = True
        late = lambda: sum(n for k, n in query_sql.counts()['refused'].items() if k.endswith(': refused: statement past its time limit'))   # the first statement asked
        before = late()
        python_before = sum(n for k, n in query_sql.counts()['fallbacks'].items() if 'time limit' in k)
        with mock.patch.object(query_sql, 'STATEMENT_SECONDS', -1), mock.patch.object(wq, '_readable_rows', side_effect=AssertionError('read in Python')):
            with self.assertRaises(wq.QaRefused) as said:
                wq.ask(conn, ScriptedModel(), None, asked, keep=False)
        self.assertEqual(said.exception.status, 409)
        self.assertIn('-1', str(said.exception))   # the deadline it ran under, in its words
        self.assertNotIn('row rule', str(said.exception))   # what the asker can do: narrow the question, or ask an admin
        self.assertNotIn('行规则', str(said.exception))
        self.assertEqual(sum(n for k, n in query_sql.counts()['fallbacks'].items() if 'time limit' in k), python_before)   # not a Python fallback
        self.assertEqual(late(), before + 1)
        untimed = lambda said: [{k: v for k, v in a.items() if k not in ('asked_at', 'id', 'took_ms')} for a in _answers(said)]   # as outcome() compares them
        self.assertEqual(untimed(wq.ask(conn, ScriptedModel(), None, asked, keep=False)), untimed(python))   # no handler left on the connection

    def test_a_view_answered_in_sqlite_reads_no_row_into_python(self):
        """A question whose rows a filter or derived view chooses is answered in SQLite without the rows, the chosen rows or the graph read into Python
        (workspace_questions._readable_rows never runs), and the view's row count in the evidence is the Python engine's. Latest per key still reads them."""
        conn, ids = self.conn, self.ids
        reads, real = [], wq._readable_rows
        plain = {'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}
        with mock.patch.object(wq, '_readable_rows', lambda *a: reads.append(a[2]) or real(*a)), mock.patch.object(wq, 'ADD_BESIDE', False):
            for user in (None, accounts.get_user(conn, ids['rita'])):
                for view in ('KOne', 'Mixed', 'Over5'):
                    for q in ({**plain, 'start': 'thing'}, {**plain, 'start': 'thing', 'group_by': [{'via': [], 'field': 'team'}], 'measure': {'field': 'num', 'op': 'sum'}}):
                        asked = json.dumps({'query': q, 'definitions_used': [{'id': view, 'direction': 'include', 'basis': 'b'}]})
                        before = query_sql.counts()['in_sql'].get('run_query', 0)
                        got = wq.ask(conn, ScriptedModel(), user, asked, keep=False)
                        self.assertEqual(query_sql.counts()['in_sql'].get('run_query', 0), before + 1, (view, q))
                        self.assertEqual(reads, [], (view, q))
                        said = [v for a in _answers(got) for v in (a.get('evidence') or {}).get('views', [])]
                        self.assertEqual([v['name'] for v in said], [view])
            wq.ask(conn, ScriptedModel(), None, json.dumps({'query': {**plain, 'start': 'thing'}, 'definitions_used': [{'id': 'LatestByTeam', 'direction': 'include', 'basis': 'b'}]}), keep=False)
            self.assertTrue(reads)

    def test_more_pairs_than_a_question_may_read_are_refused_as_the_python_engine_refuses_them(self):
        conn = self.conn
        asked = json.dumps({'query': {'start': 'cell', 'where': [], 'via': [], 'group_by': [{'via': ['thing_cell'], 'field': 'team'}], 'share': None, 'measure': None},
                            'definitions_used': []})
        why = 'run_query: more pairs than a question may read'
        before = query_sql.counts()['fallbacks'].get(why, 0)
        # the relation's stored check made no more pairs than a question may read (_walk_problem); the rows read now make more
        with mock.patch.object(wq, 'MAX_SHARED_PAIRS', 3), mock.patch.object(wq, '_walk_problem', lambda sc, c: None):
            got = outcome(lambda: wq.ask(conn, ScriptedModel(), None, asked, keep=False))
            query_sql.ON = False
            try:
                python = outcome(lambda: wq.ask(conn, ScriptedModel(), None, asked, keep=False))
            finally:
                query_sql.ON = True
        self.assertEqual(got, python)
        self.assertEqual((got[0], got[2]), ('refused', 409))
        self.assertIn('3', got[1])
        self.assertEqual(query_sql.counts()['fallbacks'].get(why, 0), before + 1)


if __name__ == '__main__':
    unittest.main()
