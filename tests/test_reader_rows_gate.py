"""CI check 1 of the row-rule checkpoint, the mechanism (card row-rule-checkpoint 2.3): the reader probe (tests/reader_probe.py) is on around every class of
its modules as the suite runs them, and fails a test whose work for a row-limited person read a dataset's table unmarked, marked for a wider limit, or
whole at a site WHOLE_DATA_SITES does not list. Here: it covers every module, and it fails on what it guards, on planted reads in a statement joining two
tables, after a response was written, and in a schedule run (the three gaps the security review found in the first design)."""
from __future__ import annotations

import functools
import json
import os
import sqlite3
import tempfile
import threading
import traceback
import unittest
from unittest import mock

import tests  # noqa: F401  the package turns the probes on (tests/__init__.py)
from ontology_poc_generator import heavy_work, reader_rows, workspace_schedules
from ontology_poc_generator.row_rules import without_rules
from ontology_poc_generator.workspace_store import _quote, current_dataset, import_records, open_workspace
from tests import heavy_probe, reader_probe
from tests.test_two_person import SigningTestCase

LENA = {'id': 2, 'role': 'builder', 'display_name': 'lena', 'disabled': 0}
ANN = {'id': 1, 'role': 'admin', 'display_name': 'ann', 'disabled': 0}


def _flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


def _served(fn):
    """fn on a thread of the service's own (not one a test started: its target is not in a test module), as a request's or a schedule's thread is."""
    errors = []

    def run():
        try:
            fn()
        except BaseException as exc:   # noqa: BLE001  handed back to the test
            errors.append(exc)
    t = threading.Thread(target=functools.partial(run))
    t.start()
    t.join()
    if errors:
        raise errors[0]


class ProbeCoverageTests(unittest.TestCase):
    def test_the_probe_is_on_around_every_class_of_every_module(self):
        import tests as package
        self.assertIs(unittest.suite.TestSuite._handleClassSetUp, package._probe_class)
        self.assertEqual(len(set(reader_probe.MODULES)), len(reader_probe.MODULES))
        loader = unittest.TestLoader()
        for name in reader_probe.MODULES:
            classes = {type(t) for t in _flatten(loader.loadTestsFromName(name))}
            self.assertTrue(classes, name)
            for cls in classes:
                self.assertTrue(reader_probe.probed(cls), (name, cls))
        self.assertFalse(reader_probe.probed(type(self)))

    def test_every_listed_whole_data_site_has_a_purpose_and_a_reason_and_there_are_at_most_25(self):
        self.assertLessEqual(len(reader_probe.WHOLE_DATA_SITES), 25)
        for (site, purpose), reason in reader_probe.WHOLE_DATA_SITES.items():
            self.assertIn(purpose, (*reader_rows.PURPOSES, 'recipient'), site)
            self.assertRegex(site, r'^[a-z_]+\.[A-Za-z_]+$')
            self.assertTrue(reason.strip(), site)


@functools.lru_cache(maxsize=None)
def _names(text: str) -> tuple:
    """One module read once: (its `from x import a as b` as (x, a, b), its `import x as y` as (x, y), every name it reads as (top-level function or
    '<module>', name, None) and every module.attribute as (function, module name, attribute))."""
    import ast
    tree = ast.parse(text)
    froms = [(n.module or '', a.name, a.asname or a.name) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names]
    imports = [(a.name, a.asname or a.name) for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    reads = []

    def visit(node, top):
        for child in ast.iter_child_nodes(node):
            inside = top or (child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else None)
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
                reads.append((inside or '<module>', child.id, None))
            elif isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name):
                reads.append((inside or '<module>', child.value.id, child.attr))
            visit(child, inside)
    visit(tree, None)
    return froms, imports, reads


def calls_of(sources: dict, producer: str) -> set[str]:
    """The service's functions (module.top-level function, or module.<module> at module level) that use `producer` (module.function), from {module: source}:
    by its bare name in its own module or where it is imported by name, and as module.function where the module is imported. A use is any reading of the
    name, called or not: handed on as a value (a callback, a default, a table of functions) it is used there too."""
    module, name = producer.split('.')
    found = set()
    for here, text in sources.items():
        froms, imports, reads = _names(text)
        bare = {alias for source, n, alias in froms if source.endswith(module) and n == name} | ({name} if here == module else set())
        modules = {alias for source, n, alias in froms if source == 'ontology_poc_generator' and n == module} | {alias for n, alias in imports if n.endswith(f'.{module}')}
        found |= {f'{here}.{inside}' for inside, first, attr in reads if (attr is None and first in bare) or (attr == name and first in modules)}
    return found


def code_strings(text: str):
    """(top-level function or '<module>', the string) for every string constant of a module's code: docstrings are left out, comments are not in the tree."""
    import ast
    tree = ast.parse(text)
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str)}

    def visit(node, top):
        for child in ast.iter_child_nodes(node):
            inside = top or (child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else None)
            if isinstance(child, ast.Constant) and isinstance(child.value, str) and id(child) not in docs:
                yield inside or '<module>', child.value
            yield from visit(child, inside)
    yield from visit(tree, None)


class AllRowFactTests(unittest.TestCase):
    """reader_probe.ALL_ROW_FACTS: every function of the service that calls a function working out a fact over every row is classed, and nothing else is listed."""
    SRC = heavy_probe.SRC
    _read: dict = {}

    def sources(self) -> dict:
        if not self._read:
            type(self)._read = {p.stem: p.read_text(encoding='utf-8') for p in sorted(self.SRC.glob('*.py'))}
        return self._read

    def test_every_caller_of_an_all_row_fact_is_classed_and_every_listed_caller_calls_it(self):
        sources = self.sources()
        for producer, callers in reader_probe.ALL_ROW_FACTS.items():
            self.assertEqual(calls_of(sources, producer), set(callers), producer)
            for caller, (kind, reason) in callers.items():
                self.assertIn(kind, (reader_probe.PER_READER, reader_probe.ROOT_ONLY, reader_probe.GUARDED, reader_probe.OPEN, reader_probe.NAMES, reader_probe.PATH), caller)
                self.assertTrue(reason.strip(), caller)

    def test_the_stored_column_profile_is_read_only_where_listed(self):
        import re
        named = re.compile(r'distinct_count|missing_count|value_counts_json|SELECT \* FROM "column"')
        found = {f'{module}.{where}' for module, text in self.sources().items() for where, value in code_strings(text) if named.search(value)}
        self.assertEqual(found, set(reader_probe.PROFILE_SITES))

    def test_every_per_reader_path_names_a_producer_as_the_source_writes_it_and_callers_that_are_there(self):
        """READER_PATHS (the per-reader paths the probe holds while the tests run): each producer's parameters, with their defaults, are listed as its source
        writes them (so the all-row form is read off the right argument), and each caller is a function of the service."""
        import ast
        defs = {}
        for module, text in self.sources().items():
            for node in ast.parse(text).body:
                if isinstance(node, ast.FunctionDef):
                    a = node.args
                    defaults = [None] * (len(a.args) - len(a.defaults)) + [d.value if isinstance(d, ast.Constant) else ast.unparse(d) for d in a.defaults]
                    defs[f'{module}.{node.name}'] = dict(zip([p.arg for p in a.args], defaults))
        for producer, (params, _, _) in reader_probe.ALL_ROW_FORMS.items():
            self.assertEqual(params, defs.get(producer), producer)
        for producer, caller in reader_probe.READER_PATHS:
            self.assertIn(producer, reader_probe.ALL_ROW_FORMS)
            self.assertIn(caller, defs, caller)

    def test_the_known_open_ones_do_not_grow(self):
        opened = [c for callers in reader_probe.ALL_ROW_FACTS.values() for c, (kind, _) in callers.items() if kind == reader_probe.OPEN]
        self.assertLessEqual(len(opened), reader_probe.OPEN_AT_MOST, opened)

    def test_a_new_caller_or_one_that_counts_over_every_row_again_is_caught(self):
        sources = self.sources()
        planted = {**sources, 'planted': 'from ontology_poc_generator.object_relations import shared_pairs\n\ndef told(conn, c):\n    return shared_pairs(conn, c, None)\n'}
        self.assertIn('planted.told', calls_of(planted, 'object_relations.shared_pairs'))
        also = {**sources, 'planted': 'from ontology_poc_generator import object_views\n\ndef shown(conn, c):\n    return object_views.view_summary(conn, c)\n'}
        self.assertIn('planted.shown', calls_of(also, 'object_views.view_summary'))
        # handed on as a value is a use too
        passed = {**sources, 'planted': 'from ontology_poc_generator.object_relations import shared_pairs as counted\n\nKEEP = {"pairs": counted}\n\ndef later(conn, c, r):\n    return list(map(counted, [conn], [c], [r]))\n'}
        self.assertTrue({'planted.<module>', 'planted.later'} <= calls_of(passed, 'object_relations.shared_pairs'))
        # a docstring or a comment naming a profile column is not a read of it
        self.assertEqual(list(code_strings('def f():\n    """reads distinct_count"""\n    # value_counts_json\n    return 1\n')), [])
        self.assertEqual([v for _, v in code_strings('def f(conn):\n    """doc"""\n    return conn.execute("SELECT distinct_count FROM t")\n')], ['SELECT distinct_count FROM t'])

    def test_the_pair_count_has_no_reader_of_every_row(self):
        """The walk-pairs leak: scope decided on a count over every row (shared_pairs had no reader). Now a reader is required, and no use passes None."""
        import ast
        import inspect
        from ontology_poc_generator.object_relations import shared_pairs
        self.assertIs(inspect.signature(shared_pairs).parameters['reader'].default, inspect.Parameter.empty)
        for module, text in self.sources().items():
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Call) and getattr(node.func, 'id', getattr(node.func, 'attr', None)) == 'shared_pairs':
                    given = [*node.args[2:3], *(k.value for k in node.keywords if k.arg == 'reader')]
                    self.assertEqual(len(given), 1, module)
                    self.assertFalse(isinstance(given[0], ast.Constant), module)


class PlantedReadTests(unittest.TestCase):
    """A probe of its own, on a workspace of its own: lena reads only team west of the things."""

    def setUp(self):
        self.probe = reader_probe.Probe()
        self.probe.start()
        self.addCleanup(self.probe.stop)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        path = os.path.join(self.dir.name, 'w.sqlite')
        open_workspace(path).close()
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)   # the probe's connection class; used from the service's threads below
        self.addCleanup(self.conn.close)
        import_records(self.conn, 'things', [{'id': 't1', 'team': 'west'}, {'id': 't2', 'team': 'east'}], 'test', 'a')
        import_records(self.conn, 'others', [{'oid': 'o1', 'team': 'west'}], 'test', 'b')
        self.things, self.others = current_dataset(self.conn, 'things'), current_dataset(self.conn, 'others')
        for user in (ANN, LENA):
            self.conn.execute("INSERT INTO user(id, username, display_name, role, created_at) VALUES (?, ?, ?, ?, '2026-01-01')", (user['id'], user['display_name'], user['display_name'], user['role']))
        for name, dataset in (('thing', 'things'), ('other', 'others')):
            self.conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES (?, 'confirmed', 1, ?)",
                              (f'objtype:{name}', json.dumps({'english_name': name, 'dataset': dataset, 'key': ['id'], 'properties': []})))
            self.conn.execute("INSERT INTO row_rule(type_id, column_name, value, user_ids_json) VALUES (?, 'team', 'west', ?)", (f'objtype:{name}', json.dumps([LENA['id']])))
        self.probe.found()

    def table(self, dataset) -> str:
        return _quote(dataset['table_name'])

    def marked(self, dataset, user) -> tuple[str, list]:
        return reader_rows.where(self.conn, dataset, reader_rows.reader_of(self.conn, user), ['id', 'oid', 'team'], _quote)

    def test_lenas_own_marked_reads_pass(self):
        def work():
            with reader_rows.acting_as(LENA):
                reader_rows.rows(self.conn, self.things, reader_rows.reader_of(self.conn, LENA))
                (one, first), (two, second) = self.marked(self.things, LENA), self.marked(self.others, LENA)
                self.conn.execute(f'SELECT COUNT(*) FROM (SELECT team FROM {self.table(self.things)} WHERE {one}) t '
                                  f'JOIN (SELECT team FROM {self.table(self.others)} WHERE {two}) o ON o.team = t.team', first + second).fetchall()
        _served(work)
        self.assertEqual(self.probe.found(), [])

    def test_a_statement_joining_two_tables_with_a_marker_on_only_the_first_fails(self):
        def work():
            with reader_rows.acting_as(LENA):
                one, first = self.marked(self.things, LENA)
                self.conn.execute(f'SELECT COUNT(*) FROM (SELECT team FROM {self.table(self.things)} WHERE {one}) t '
                                  f'JOIN {self.table(self.others)} o ON o.team = t.team', first).fetchall()
        _served(work)
        said = ' '.join(self.probe.found())
        self.assertIn(f'{self.others["table_name"]} read unmarked', said)
        self.assertNotIn(f'{self.things["table_name"]} read unmarked', said)

    def test_a_marker_for_every_row_or_for_the_person_without_their_rule_fails_in_their_work(self):
        for wide in (None, ANN, without_rules(LENA)):
            def work(wide=wide):
                with reader_rows.acting_as(LENA):
                    sql, params = self.marked(self.things, wide)
                    self.conn.execute(f'SELECT COUNT(*) FROM {self.table(self.things)} WHERE {sql}', params).fetchall()
            _served(work)
            self.assertIn('read for a limit wider than lena', ' '.join(self.probe.found()), wide)

    def test_a_whole_read_at_a_site_not_listed_fails_and_nobodys_unmarked_read_fails(self):
        def whole():
            with reader_rows.acting_as(LENA):
                reader_rows.everything(self.conn, self.things, 'integrity')
        _served(whole)
        self.assertIn('read whole for integrity', ' '.join(self.probe.found()))
        _served(lambda: self.conn.execute(f'SELECT * FROM {self.table(self.things)}').fetchall())
        self.assertIn('(nobody)', ' '.join(self.probe.found()))
        _served(lambda: reader_rows.everything(self.conn, self.things, 'write'))   # nobody's work, marked whole: listed sites only
        self.assertIn('read whole for write', ' '.join(self.probe.found()))

    def test_a_read_after_the_response_was_written_is_still_the_persons_work(self):
        def request():
            with heavy_work.request(lambda: ()):
                reader_rows.act_as(LENA)   # as the gate does once it knows who asks
            # the response is written; work after it (a notice told, the watchers refreshed) runs on in the same thread
            self.conn.execute(f'SELECT * FROM {self.table(self.things)}').fetchall()
        _served(request)
        self.assertIn(f'{self.things["table_name"]} read unmarked at ? (lena)', ' '.join(self.probe.found()))

    def test_a_read_in_a_schedule_run_is_the_makers_work(self):
        self.conn.execute("INSERT INTO schedule(name, kind, target, scope_json, cadence, minute, hour, weekday, tz, enabled, created_by, created_by_user_id, created_at, updated_at) "
                          "VALUES ('nightly', 'source', 'src', '{}', 'daily', 0, 0, NULL, 'UTC', 1, 'lena', ?, '2026-01-01', '2026-01-01')", (LENA['id'],))
        s = workspace_schedules._rows(self.conn)[0]
        planted = lambda conn, s, reason, lock, user: conn.execute(f'SELECT * FROM {self.table(self.things)}').fetchall() and []
        with mock.patch.object(workspace_schedules, '_run_source', planted):
            _served(lambda: workspace_schedules.run_schedule(self.conn, s, 'schedule', threading.Lock()))
        said = ' '.join(self.probe.found())
        self.assertIn('(lena)', said)
        self.assertNotIn('(nobody)', said)



class WhoseWorkTests(SigningTestCase):
    def test_a_request_is_the_work_of_the_person_who_signed_in_to_it(self):
        probe = reader_probe.Probe()
        probe.start()
        self.addCleanup(probe.stop)
        seen = []
        def hook(cursor, sql):   # the route's own statements, after the gate let the request in
            if threading.current_thread() is not threading.main_thread() and 'FROM dataset' in sql and 'admit' not in {f.name for f in traceback.extract_stack()}:
                seen.append(reader_rows.acting())
        heavy_probe.STATEMENT_HOOKS.append(hook)
        self.addCleanup(heavy_probe.STATEMENT_HOOKS.remove, hook)
        with self.service() as (base, out):
            ann = self.people(base, 'ann')['ann']
            del seen[:]
            self.assertEqual(ann.get('/api/workspace/datasets')[0], 200)
        self.assertTrue(seen)
        self.assertEqual({(a, (u or {}).get('display_name')) for a, u in seen}, {(True, 'Ann')})


if __name__ == '__main__':
    unittest.main()


# --- the row-number gap (G6 step 2): the leak tests again, on tables whose row numbers are not their places --------------------------------------------------

from tests import test_row_rule_leaks as leaks, test_row_rule_leaks_2 as leaks_2   # noqa: E402  (the leak worlds, mixed with the gap below)

GAPPED = [type(f'Gapped{c.__name__}', (reader_probe.GapWorld, c), {'__module__': __name__, '__doc__': f'{c.__name__}, its tables renumbered one up (reader_probe.gap_rows).'})
          for c in (leaks.RelationCheckTests, leaks.StatisticTests, leaks.BuilderToolTests, leaks.AiValueTests, leaks_2.CheckedNumberTests, leaks_2.WriteTests,
                    leaks_2.TallyTests)]
globals().update({c.__name__: c for c in GAPPED})

DOUBLED = {'type': 'order', 'english_name': 'doubled', 'name': 'Doubled', 'kind': 'function', 'expression': 'amount * 2'}
BIG = {'name': 'Big orders', 'type': 'order', 'filters': [], 'derived': [{'property': 'doubled', 'op': 'at_least', 'value': 1000}]}   # O3 only (900 * 2)
EVERY_DOUBLED = {'O1': '200', 'O2': '300', 'O3': '1800', 'O4': '400', 'O5': '600', 'O6': '400'}
LIM_DOUBLED = {'O1': '200', 'O2': '300', 'O4': '400'}   # the north orders


class GappedFormulaTests(reader_probe.GapWorld, leaks.LeakCase):
    """A per-row formula and a view on it, on an orders table whose row numbers are one more than their places: lim, who reads the north orders, gets
    each of them its own value and a view that keeps none of theirs (the view keeps O3, a south order); place for number would give O4 the doubled
    amount of O3 (row 4), and the view one of lim's rows."""

    def formula_world(self, base):
        team = self.world(base)
        ann, bob = team['ann'], team['bob']
        rules = [{'column': 'region', 'value': 'north', 'user_ids': [self.ids['lim']]}, {'column': '', 'value': '', 'user_ids': [self.ids['ann'], self.ids['bob']]}]
        self.assertEqual(team['admin'].post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)   # Bob reads every order too: he confirms
        self.assertEqual(ann.post('/api/workspace/types/derived', DOUBLED)[0], 200)
        self.assertEqual(self.confirm(bob, DOUBLED)[0], 200)
        status, body = ann.post('/api/workspace/types/views', BIG)
        self.assertEqual(status, 200, body)
        shown = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == BIG['name'])
        status, body = bob.post('/api/workspace/types/views/confirm', {'id': BIG['name'], 'version': shown['version'], 'seen': shown['seen']})
        self.assertEqual(status, 200, body)
        return team

    def test_each_order_reads_its_own_formula_value_and_the_view_keeps_its_own_rows(self):
        with self.service() as (base, _):
            team = self.formula_world(base)
            for who, doubled in (('admin', EVERY_DOUBLED), ('lim', LIM_DOUBLED)):
                client = team[who]
                shown = self.objects(client, 'order')
                columns = [c['name'] for c in shown['columns']]
                self.assertEqual({r[columns.index('order_id')]: r[columns.index('Doubled')] for r in shown['rows']}, doubled, who)
                status, table = client.post('/api/workspace/explore/table', {'query': {'type': 'order'}})
                self.assertEqual(status, 200, table)
                columns = [c['name'] for c in table['columns']]
                self.assertEqual({r[columns.index('order_id')]: r[columns.index('Doubled')] for r in table['rows']}, doubled, who)
                kept = sum(int(v) >= 1000 for v in doubled.values())   # every row: O3; lim: none
                view = next(v for v in client.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == BIG['name'])
                self.assertEqual((view['rows'], view['of']), (kept, len(doubled)), who)
                status, table = client.post('/api/workspace/explore/table', {'query': {'type': 'order', 'view': BIG['name']}})
                self.assertEqual(status, 200, table)
                self.assertEqual(len(table['rows']), kept, who)

