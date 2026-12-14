"""The derived column read in SQLite (card G6 step 2, slice D): the explorer and the objects page work a per-row formula out in the statement that reads the
rows asked for, under the reader's rule; a statistic, an AI-generated property, a regexp_extract and a number SQLite would read otherwise stay on
derived_properties.evaluate, counted (query_sql: derived_column).

  - DerivedColumnCounts: what is worked out where, counted by why.
  - ObjectsPageDifferential: the objects page with query_sql.ON and without, the same JSON for every page and every asker of the made world (a row taken out,
    BLOBs, NUL), under the reader probe (tests.reader_probe.MODULES).
  - OneBadCell (open question 1): a value no reading can decode fails only the pages that hold it, with the error it fails every page with today.
  - EveryRowUnderTheDeadline (open question 2): the explorer's reads of every row for a derived field run under Query's statement deadline and are refused
    as Query refuses, counted; for a person a row rule limits, in the same words."""
from __future__ import annotations

import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import accounts, derived_properties, explorer, object_types, query_sql
from ontology_poc_generator.object_types import OBJECT_PAGE, TypeRefused
from ontology_poc_generator.workspace_store import _quote, open_workspace
from tests import test_row_rule_leaks as leaks
from tests import test_store_queries as made
from tests.test_ai_property import AiPropertyCase
from tests.test_pipeline_llm import RowModel
from tests.test_two_person import SigningTestCase
from tests.test_which_ones import csv_part

DOUBLED = {'type': 'order', 'english_name': 'doubled', 'name': 'Doubled', 'kind': 'function', 'expression': 'amount * 2'}
LETTERS = {'type': 'order', 'english_name': 'letters', 'name': 'Letters', 'kind': 'function', 'expression': "regexp_extract(region, '[a-z]+')"}
WHY_PYTHON = 'a derived statistic or an AI-generated property'


def outcome(call):
    """What a reading gives (its repr: a page may hold bytes, as keys too), or the error it stops on (its words up to the column SQLite names: the two
    readings name it by their own SQL)."""
    try:
        return ('ok', repr(call()))
    except TypeRefused as exc:
        return ('refused', str(exc), exc.status)
    except sqlite3.Error as exc:
        return ('error', type(exc).__name__, str(exc).split(' column ')[0])
    except (ValueError, KeyError, TypeError) as exc:   # as test_store_queries.outcome: a page the type's own reading refuses on bytes (type_detail, unchanged here)
        return ('error', type(exc).__name__, str(exc))


class DerivedColumnCounts(leaks.LeakCase):
    def test_what_is_worked_out_where_is_counted(self):
        """Slice D test 2: the statistics of customer and a regexp_extract on order fall back to evaluate, each counted under derived_column with its
        reason; the per-row formula Doubled is worked out in SQLite, counted under in_sql."""
        with self.service() as (base, out):
            team = self.world(base)
            rules = [{'column': 'region', 'value': 'north', 'user_ids': [self.ids['lim']]}, {'column': '', 'value': '', 'user_ids': [self.ids['ann'], self.ids['bob']]}]
            self.assertEqual(team['admin'].post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)   # Bob reads every order too: he confirms
            for d in (DOUBLED, LETTERS):
                self.assertEqual(team['ann'].post('/api/workspace/types/derived', d)[0], 200, d['english_name'])
                self.assertEqual(self.confirm(team['bob'], d)[0], 200, d['english_name'])
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                for user in (None, accounts.get_user(conn, self.ids['lim'])):
                    for type_name, why, sql in (('customer', WHY_PYTHON, False), ('order', 'regexp_extract in a derived function', True)):
                        fell, ran = query_sql.counts()['fallbacks'].get(f'derived_column: {why}', 0), query_sql.counts()['in_sql'].get('derived_column', 0)
                        explorer.explore_table(conn, user, {'type': type_name}, 1)
                        self.assertGreater(query_sql.counts()['fallbacks'].get(f'derived_column: {why}', 0), fell, (type_name, user and user['username']))
                        self.assertEqual(query_sql.counts()['in_sql'].get('derived_column', 0) > ran, sql, (type_name, user and user['username']))
            finally:
                conn.close()


class AiColumnCounts(AiPropertyCase):
    def test_an_ai_generated_property_is_read_from_its_stored_values_and_counted(self):
        with self.service(gateway=RowModel()) as (base, out):
            team = self.team(base)
            self.create(team['ann'])
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                ann = accounts.get_user(conn, next(u['id'] for u in team['admin'].get('/api/users')[1]['users'] if u['username'] == 'ann'))
                fell = query_sql.counts()['fallbacks'].get(f'derived_column: {WHY_PYTHON}', 0)
                shown = explorer.explore_table(conn, ann, {'type': 'ticket'}, 1)
                self.assertTrue(any(c.get('ai_generated') for c in shown['columns']))
                self.assertGreater(query_sql.counts()['fallbacks'].get(f'derived_column: {WHY_PYTHON}', 0), fell)
            finally:
                conn.close()


class ObjectsPageDifferential(made.MadeWorld):
    test_the_explorer_answers_as_before_on_made_values_under_every_rule = None   # MadeWorld's own test runs in its module

    def test_the_objects_page_answers_as_before_for_every_page_and_asker(self):
        """Slice D test 4: type_objects with query_sql.ON and without (every derived value from evaluate) gives the same JSON, for every page (and one past
        the last, and 0) of every type of the made world, as every person of it."""
        asked = 0
        with self.made() as (conn, ids), made.formulas_read_once(conn):
            for user in self.askers(conn):
                for type_name in self.TYPES:
                    pages = outcome(lambda: object_types.type_objects(conn, type_name, 1, user))
                    last = object_types.type_objects(conn, type_name, 1, user)['pages'] if pages[0] == 'ok' else 1
                    for page in (*range(1, last + 2), 0):
                        query_sql.ON = False
                        try:
                            old = outcome(lambda: object_types.type_objects(conn, type_name, page, user))
                        finally:
                            query_sql.ON = True
                        new = outcome(lambda: object_types.type_objects(conn, type_name, page, user))
                        self.assertEqual(new, old, (type_name, page, user and user['username']))
                        asked += 1
        self.assertGreater(asked, 60)


class SmallWorld(SigningTestCase):
    """120 things (three pages) with a per-row formula on txt, confirmed; a row rule gives lim the things of team a."""
    ROWS = [{'id': f's{i:03d}', 'team': 'a' if i % 2 else 'b', 'num': str(i), 'txt': f'w{i}'} for i in range(120)]

    def world(self, base, out, expression="concat(txt, '!')"):
        team = self.people(base, 'ann', 'bob', 'lim')
        ann, bob, admin = team['ann'], team['bob'], team['admin']
        self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('things.csv', self.ROWS)]})[0], 200)
        self.assertEqual(ann.post('/api/workspace/types', {'english_name': 'thing', 'name': 'thing', 'dataset': 'things', 'key': ['id'],
                                                           'properties': [{'column': c} for c in self.ROWS[0]]})[0], 200)
        made.MadeWorld.confirm(self, bob, 'thing')
        payload = {'type': 'thing', 'english_name': 'said', 'name': 'Said', 'kind': 'function', 'expression': expression}
        self.assertEqual(ann.post('/api/workspace/types/derived', payload)[0], 200)
        line = next(d for d in bob.get('/api/workspace/types/thing/derived')[1]['derived'] if d['id'] == 'said')
        self.assertEqual(bob.post('/api/workspace/types/derived/confirm', {'type': 'thing', 'english_name': 'said', 'version': line['version'], 'seen': line['seen']})[0], 200)
        ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'thing', 'rules': [{'column': 'team', 'value': 'a', 'user_ids': [ids['lim']]}]})[0], 200)
        conn = open_workspace(out / 'workspace.sqlite')
        return conn, [None, accounts.get_user(conn, ids['lim'])]


class FormulaUnderTheRule(SmallWorld):
    def test_a_formula_read_for_a_limited_reader_sits_under_their_rule_in_every_statement(self):
        """Security review, slice D: in every statement of the explorer (a page, a filter on the formula, a chart, its options, page_after, select_some) and of the objects page that
        works the formula out (onto_derived_text), for lim (a row rule) each reading of it sits under `CASE WHEN <their rule> THEN`, as Query's do: SQLite
        never works it out on a row kept from them, whatever order it reads the WHERE in. For someone no rule limits there is no guard."""
        with self.service() as (base, out):
            conn, askers = self.world(base, out)
            try:
                reads = [lambda u: explorer.explore_table(conn, u, {'type': 'thing'}, 2),
                         lambda u: explorer.explore_table(conn, u, {'type': 'thing', 'filters': [{'field': 'derived:said', 'op': 'contains', 'value': '1'}]}, 1),
                         lambda u: explorer.explore_chart(conn, u, {'type': 'thing'}, {'kind': 'bar', 'group': 'derived:said', 'fn': 'count'}),
                         lambda u: explorer.explore_meta(conn, u, 'thing'),
                         lambda u: object_types.type_objects(conn, 'thing', 2, u),
                         lambda u: explorer.page_after(conn, u, explorer.normalize_query({'type': 'thing'}), 3, 5),   # /api/v1/objects/load
                         lambda u: explorer.select_some(conn, u, explorer.normalize_query({'type': 'thing'}), lambda rows: len(rows) > 7)]   # an action batch's set
                text = derived_properties.DERIVED_TEXT
                for user in askers:
                    for i, read in enumerate(reads):
                        seen = []
                        conn.set_trace_callback(seen.append)
                        try:
                            read(user)
                        finally:
                            conn.set_trace_callback(None)
                        worked = [sql for sql in seen if f'{text}(' in sql]
                        self.assertTrue(worked, (i, user and user['username']))
                        for sql in worked:
                            guards = sql.count('(CASE WHEN /*reader:')
                            if user is None:
                                self.assertEqual(guards, 0, sql[:300])
                            else:
                                self.assertGreaterEqual(guards, sql.count(f'{text}('), (i, sql[:300]))
            finally:
                conn.close()


class PageAfterAsBefore(SmallWorld):
    def test_page_after_gives_the_formula_as_before_for_every_reader(self):
        """page_after (/api/v1/objects/load, which reads its rows with a statement of its own) with query_sql.ON and without (every derived value from
        evaluate) gives the same answer, from the start and after a row, a page smaller and larger than the explorer's, for everyone and for lim."""
        with self.service() as (base, out):
            conn, askers = self.world(base, out)
            try:
                asked = 0
                for user in askers:
                    for query in ({'type': 'thing'}, {'type': 'thing', 'filters': [{'field': 'num', 'op': 'gt', 'value': '30'}]}):
                        for after in (None, 3, 60, 119):
                            for size in (5, 60):
                                read = lambda: explorer.page_after(conn, user, explorer.normalize_query(query), after, size)
                                query_sql.ON = False
                                try:
                                    old = outcome(read)
                                finally:
                                    query_sql.ON = True
                                self.assertEqual(outcome(read), old, (user and user['username'], query, after, size))
                                asked += old[0] == 'ok'
                self.assertEqual(asked, 32)
            finally:
                conn.close()


class SelectSomeAsBefore(SmallWorld):
    def test_select_some_picks_and_gives_the_formula_as_before_for_every_reader(self):
        """select_some (an action batch's set, action_batches.submit: it reads its rows with a statement of its own) with query_sql.ON and without picks the
        same rows with the same derived values, whole and stopped early, unfiltered, filtered on the formula and on a stored column, for everyone and for lim."""
        with self.service() as (base, out), mock.patch.object(explorer, 'SOME_PAGE', 17):   # pages of 17: 120 things cross page boundaries, whole and early
            conn, askers = self.world(base, out)
            try:
                asked = 0
                for user in askers:
                    for query in ({'type': 'thing'}, {'type': 'thing', 'filters': [{'field': 'derived:said', 'op': 'contains', 'value': '1!'}]},
                                  {'type': 'thing', 'filters': [{'field': 'num', 'op': 'gt', 'value': '30'}]}):
                        for cap in (7, 40, 1000):
                            read = lambda: explorer.select_some(conn, user, explorer.normalize_query(query), lambda rows: len(rows) > cap)
                            query_sql.ON = False
                            try:
                                old = outcome(read)
                            finally:
                                query_sql.ON = True
                            self.assertEqual(outcome(read), old, (user and user['username'], query, cap))
                            asked += old[0] == 'ok'
                self.assertEqual(asked, 9 * len(askers))
            finally:
                conn.close()


class OneBadCell(SmallWorld):
    def test_a_value_no_reading_can_decode_fails_only_the_pages_that_hold_it(self):
        """Open question 1 (agreed): a txt that is not UTF-8 on the third page. evaluate reads every row, so today every page of the type fails on it; read
        in the page's statement, the first page answers, and the third fails with the error it fails with today."""
        with self.service() as (base, out):
            conn, askers = self.world(base, out)
            try:
                table = conn.execute("SELECT d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id WHERE d.name = 'things'").fetchone()[0]
                conn.execute('BEGIN IMMEDIATE')
                conn.execute(f"UPDATE {_quote(table)} SET txt = CAST(x'eda080' AS TEXT) WHERE rowid = ?", (2 * OBJECT_PAGE + 5,))   # a thing of team b: everyone's third page
                conn.execute('COMMIT')
                user = askers[0]
                reads = {'explorer': lambda p: explorer.explore_table(conn, user, {'type': 'thing'}, p), 'objects': lambda p: object_types.type_objects(conn, 'thing', p, user)}
                for what, read in reads.items():
                    query_sql.ON = False
                    try:
                        before = {p: outcome(lambda: read(p)) for p in (1, 3)}
                    finally:
                        query_sql.ON = True
                    self.assertEqual(before[1][0], 'error', what)
                    self.assertEqual(before[1], before[3], what)
                    self.assertEqual(outcome(lambda: read(1))[0], 'ok', what)
                    self.assertEqual(outcome(lambda: read(3)), before[3], what)
            finally:
                conn.close()


class EveryRowUnderTheDeadline(SmallWorld):
    def test_a_read_of_every_row_for_a_derived_field_past_the_deadline_is_refused_as_query_refuses(self):
        """Open question 2 (agreed): the options of a derived field and a filter on it read every row the person may read; past Query's statement deadline
        the read is refused with Query's code and words, counted, the same words for lim (whose rule keeps half the rows). An action batch's set (select_some) reads its pages under one deadline,
        refused the same way. A page, which reads its own rows, is answered."""
        with self.service() as (base, out):
            conn, askers = self.world(base, out)
            try:
                reads = {'options': lambda u: explorer.explore_meta(conn, u, 'thing'),
                         'filter': lambda u: explorer.explore_table(conn, u, {'type': 'thing', 'filters': [{'field': 'derived:said', 'op': 'contains', 'value': '1'}]}, 1),
                         'batch set': lambda u: explorer.select_some(conn, u, explorer.normalize_query({'type': 'thing', 'filters': [{'field': 'derived:said', 'op': 'contains', 'value': '1'}]}),
                                                                     lambda rows: False)}   # an action batch's set (select_some): its pages, read under one deadline
                said = set()
                for user in askers:
                    for what, read in reads.items():
                        late = query_sql.counts()['refused'].get('derived_column: refused: statement past its time limit', 0)
                        with mock.patch.object(query_sql, 'STATEMENT_SECONDS', -1):
                            words = query_sql.time_limit_words()   # Query's words, with the deadline they ran under
                            with self.assertRaises(TypeRefused) as refused:
                                read(user)
                            self.assertEqual(len(explorer.explore_table(conn, user, {'type': 'thing'}, 1)['rows']), OBJECT_PAGE)
                        self.assertEqual(refused.exception.status, 409)
                        self.assertEqual(str(refused.exception), words)
                        self.assertEqual(query_sql.counts()['refused'].get('derived_column: refused: statement past its time limit', 0), late + 1, (what, user and user['username']))
                        said.add(str(refused.exception))
                        read(user)   # answered once the deadline is back
                self.assertEqual(len(said), 1)
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()
