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
