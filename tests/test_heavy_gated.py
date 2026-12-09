"""G6.2b second review: everything that reads a whole table into Python does so while its thread holds a slot of heavy_work, on every path that reads rows
for an answer: OntoPoc Query, an ask (a structured query, OntoPoc Query text, a plan in steps), an answer worked out again, a board and its draft, a needed
question, a checked number, an outside tool. The review found 31 of 69 reads of rows outside a slot: the rows, the confirmed views' rows, the derived
properties and the pairs of a many-to-many relation on a shared key were all read in workspace_questions._inputs, before any slot was taken.

The check wraps what reads the rows (_readable_rows), what works a derived property out over every row (evaluate_derived), what picks a view's rows
(kept_positions) and what builds the object graph (build_graph), and runs the tests of those paths with it: none may run without a slot. What was read
into Python is let go when the slot is given back (_Later.forget), so nothing read stays while the model is asked or while a request waits for a slot.

Third review: the same holds on every route (EveryRouteReadHoldsASlot), with the readers of whole tables the older surfaces use wrapped too."""
from __future__ import annotations

import collections
import importlib
import io
import json
import re
import sqlite3
import sys
import threading
import traceback
import unittest
from unittest import mock

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from ontology_poc_generator import heavy_work, workspace_questions as wq

PATHS = ('tests.test_views_in_query_text', 'tests.test_derived_view_exact', 'tests.test_relations_many', 'tests.test_workspace_questions', 'tests.test_ask_in_steps',
         'tests.test_board_drafter', 'tests.test_dashboards', 'tests.test_checked_numbers', 'tests.test_outside_mcp')
WATCHED = ('_readable_rows', 'evaluate_derived', 'kept_positions', 'build_graph')


class EveryReadHoldsASlot(unittest.TestCase):
    def test_no_whole_table_is_read_without_a_slot_on_any_path_that_answers(self):
        calls, outside = {name: 0 for name in WATCHED}, []
        lock = threading.Lock()

        def watched(name, fn):
            def run(*args, **kwargs):
                with lock:
                    calls[name] += 1
                    if not _in_slot():
                        outside.append((name, threading.current_thread().name))
                return fn(*args, **kwargs)
            return run
        loader = unittest.TestLoader()
        suite = unittest.TestSuite(loader.loadTestsFromName(name) for name in PATHS)
        with mock.patch.multiple(wq, **{name: watched(name, getattr(wq, name)) for name in WATCHED}):
            result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
        self.assertTrue(result.wasSuccessful(), [str(t) for t, _ in result.failures + result.errors][:5])
        self.assertGreater(calls['_readable_rows'], 50, calls)
        self.assertGreater(calls['evaluate_derived'], 5, calls)
        self.assertGreater(calls['kept_positions'], 5, calls)
        self.assertEqual(outside, [], f'{len(outside)} of {sum(calls.values())} reads without a slot: {calls}')


ROUTES = (*PATHS, 'tests.test_every_route_twice', 'tests.test_access', 'tests.test_explorer', 'tests.test_object_types', 'tests.test_action_chains',
          'tests.test_action_kinds', 'tests.test_published_functions', 'tests.test_derived_properties', 'tests.test_board_query', 'tests.test_named_views',
          'tests.test_mcp_derived', 'tests.test_mcp_query', 'tests.test_agent_profiles', 'tests.test_ai_property', 'tests.test_case_drafter', 'tests.test_rule_drafter',
          'tests.test_type_meaning_draft', 'tests.test_needed_questions', 'tests.test_code_meanings', 'tests.test_field_descriptions',
          'tests.test_pipeline_llm', 'tests.test_downloads', 'tests.test_row_rule_leaks', 'tests.test_row_rule_leaks_2')
READERS = (('workspace_store', 'dataset_records'), ('workspace_questions', '_readable_rows'), ('ai_properties', '_readable_rows'), ('ai_properties', '_rows'),
           ('derived_properties', 'evaluate'), ('explorer', '_fetch'), ('explorer', '_pivot'), ('object_types', 'visible_rows'), ('object_actions', '_find'),
           ('object_views', 'view_summary'), ('published_functions', 'read_input'))
LEAVES = ('workspace_store.dataset_records', 'explorer._fetch', 'ai_properties._rows')   # what reads rows itself; the others read through these


def _held() -> bool:
    return getattr(wq._HEAVY, 'held', None) is not None


def _in_slot() -> bool:
    return _held() or getattr(wq._HEAVY, 'serial', 0) > 0


def _whole(name: str, args: tuple, kwargs: dict) -> bool:
    """explorer._fetch reads a page (offset, limit) or everything the selection picks: only the second is a whole-table read."""
    return name != '_fetch' or (kwargs.get('limit', args[3] if len(args) > 3 else None) is None)


def _a_tests_own(thread) -> bool:
    """A thread a test started to call the code directly (two approvals at once), not one serving a request."""
    return (getattr(getattr(thread, '_target', None), '__module__', None) or '').startswith('tests.')


PAGE = 50   # rows a page shows at most: a read that hands Python more rows of a dataset's table than this reads it whole, or a large part of it
DATASET_TABLE = re.compile(r'\bds_\d+\b')


def _where() -> str:
    """The service's functions on the stack, innermost last: where a read was made."""
    frames = [f for f in traceback.extract_stack() if '/ontology_poc_generator/' in f.filename]
    return ' > '.join(f'{f.filename.rsplit("/", 1)[1][:-3]}.{f.name}' for f in frames[-4:])


def _serving() -> bool:
    """This thread works for a request that has not had its answer: the request's own, or one it started with its context (lang.carry)."""
    var = getattr(heavy_work, 'REQUEST', None)
    if var is None:   # a build from before requests were tracked: a thread of the HTTP server
        return 'process_request_thread' in threading.current_thread().name
    r = var.get()
    return r is not None and not r.done


def _holds_through_the_model() -> bool:
    """A model call is starting while the request it works for holds a slot: from another thread (a batch's workers), or the request's own thread holding an
    answer's slot (one need took is given back by ask_model itself)."""
    if _held() and not getattr(wq._HEAVY, 'pinned', False):
        return True
    r = getattr(heavy_work, 'REQUEST', None)
    r = r.get() if r is not None else None
    return r is not None and not r.done and r.held and r.thread is not threading.current_thread()


class _Counting(sqlite3.Cursor):
    """Counts the rows a statement on a dataset's table hands to Python (a JSON array of rows counts each row in it) and tells `seen` once it is done."""
    seen = None

    def execute(self, sql, *args):
        self.dataset, self.rows = (DATASET_TABLE.search(sql).group(0) if DATASET_TABLE.search(sql) else None), 0
        self.grouped, self.told = 'json_group_array' in sql, False
        return super().execute(sql, *args)

    def _took(self, rows):
        if getattr(self, 'dataset', None):
            for row in rows:
                cell = row[0] if row else None
                self.rows += 1
                if self.grouped and isinstance(cell, str) and cell.startswith('['):
                    try:
                        self.rows += max(len(json.loads(cell)) - 1, 0)
                    except ValueError:
                        pass
            if self.rows > PAGE and not getattr(self, 'told', False):
                self.told = True
                type(self).seen(self, self.rows)
        return rows

    def __next__(self):
        row = super().__next__()
        self._took([row])
        return row

    def fetchone(self):
        row = super().fetchone()
        return row if row is None else self._took([row])[0]

    def fetchmany(self, *args):
        return self._took(super().fetchmany(*args))

    def fetchall(self):
        return self._took(super().fetchall())


def _probing(connect, seen):
    """sqlite3.connect for every connection the service opens: its statements are run through _Counting."""
    class Connection(sqlite3.Connection):
        def cursor(self, factory=None):
            return super().cursor(factory or Counting)

        def execute(self, sql, *args):
            return self.cursor().execute(sql, *args)

    class Counting(_Counting):
        pass
    Counting.seen = staticmethod(seen)

    def opened(*args, **kwargs):
        kwargs.setdefault('factory', Connection)
        return connect(*args, **kwargs)
    return opened


class EveryRouteReadHoldsASlot(unittest.TestCase):
    """The third review: the older reads of whole tables were outside the gate (the explorer and boards' view_summary, the type lists' visible_rows, the
    action chains' _find, the published functions' inputs, the derived-property columns, the second loop of the outside tool's kept_values). The tests of
    every route are run with every reader of a whole table wrapped: during a request (a thread of the HTTP server, or one it started), none may have read
    without a slot (or the upload lock, whose holders read one at a time), and no model may be asked while a slot is held. The gate has one slot and a short
    wait, so a request waiting on a slot its own work holds would show as a failure, not a hang.

    Fourth review: two checks that need no list of readers. Every connection the service opens counts, at the cursor, the rows a statement on a dataset's
    table hands to Python (each row of a JSON array too): more than a page of them during a request, outside a slot, fails, whatever function read them. And a
    model call fails if the request it works for holds a slot, seen from any thread: the request is carried into the threads it starts (heavy_work.REQUEST),
    so the workers of a batch of model calls (pipeline_llm.call_many) are checked as the request's own thread is."""

    def test_no_route_reads_a_whole_table_without_a_slot(self):
        from ontology_poc_generator import agent_harness
        heavy_work.GATE = heavy_work.Gate(slots=1, queue=64, wait=15, per_person=1000)
        self.addCleanup(setattr, heavy_work, 'GATE', None)
        calls, outside, asked_holding, unbounded, patches = {}, [], [], [], []
        lock = threading.Lock()
        main = threading.main_thread()

        leaves = threading.local()   # n: the reads of rows this thread made

        def watched(label, fn):
            def run(*args, **kwargs):
                before = getattr(leaves, 'n', 0)
                got = None
                try:
                    got = fn(*args, **kwargs)
                    return got
                finally:
                    here = threading.current_thread()
                    name = label.split('.')[1]
                    if label in LEAVES:
                        read = _whole(name, args, kwargs)
                    elif label == 'derived_properties.evaluate':
                        read = isinstance(got, dict) and 'values' in got   # a value for every object was read (not refused before reading)
                    else:
                        read = getattr(leaves, 'n', 0) > before   # it read rows through one of LEAVES
                    if read:
                        leaves.n = getattr(leaves, 'n', 0) + 1
                    if read and here is not main and not _a_tests_own(here):
                        with lock:
                            calls[label] = calls.get(label, 0) + 1
                            if not _in_slot():
                                outside.append((label, re.sub(r'-\d+', '', here.name)))
            return run

        def asking(fn):
            def run(*args, **kwargs):
                if threading.current_thread() is not main and _holds_through_the_model():
                    with lock:
                        asked_holding.append((args[1] if len(args) > 1 else kwargs.get('agent'), re.sub(r'-\d+', '', threading.current_thread().name)))
                return fn(*args, **kwargs)
            return run

        def counted(label):   # the rows a statement on a dataset's table hands to Python, outside a slot, during a request
            def seen(cursor, rows: int) -> None:
                here = threading.current_thread()
                if rows > PAGE and cursor.dataset and here is not main and not _a_tests_own(here) and _serving() and not _in_slot():
                    with lock:
                        unbounded.append(_where())
            return seen
        patches.append(mock.patch.object(sqlite3, 'connect', _probing(sqlite3.connect, counted('sql'))))
        originals = {}
        for module, name in READERS:
            originals[getattr(importlib.import_module(f'ontology_poc_generator.{module}'), name)] = f'{module}.{name}'
        ask = agent_harness.ask_model
        for loaded in list(sys.modules.values()):
            if not (getattr(loaded, '__name__', '') or '').startswith('ontology_poc_generator'):
                continue
            for attr, value in list(vars(loaded).items()):
                if callable(value) and value in originals:
                    patches.append(mock.patch.object(loaded, attr, watched(originals[value], value)))
                elif value is ask:
                    patches.append(mock.patch.object(loaded, attr, asking(value)))
        loader = unittest.TestLoader()
        suite = unittest.TestSuite(loader.loadTestsFromName(name) for name in ROUTES)
        for p in patches:
            p.start()
        try:
            result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
        finally:
            for p in reversed(patches):
                p.stop()
        self.assertTrue(result.wasSuccessful(), [str(t) for t, _ in result.failures + result.errors][:5])
        self.assertGreater(result.testsRun, 400)
        for label in ('workspace_store.dataset_records', 'object_types.visible_rows', 'object_actions._find', 'object_views.view_summary', 'derived_properties.evaluate',
                      'explorer._fetch', 'published_functions.read_input'):
            self.assertGreater(calls.get(label, 0), 0, (label, calls))
        self.assertFalse(outside, f'{collections.Counter(outside).most_common(40)} {len(outside)} of {sum(calls.values())} reads during a request without a slot: {calls}')
        self.assertEqual(collections.Counter(asked_holding), {}, 'a model was asked, from some thread, while the request it works for held a slot')
        self.assertFalse(bool(unbounded), f'statements on a dataset table that handed more than {PAGE} rows to Python outside a slot: {collections.Counter(unbounded).most_common(30)}')


class ReadRowsAreLetGo(unittest.TestCase):
    def test_what_was_read_in_a_slot_is_let_go_when_the_slot_is_given_back(self):
        heavy_work.GATE = heavy_work.Gate(slots=1, queue=0, wait=0.1)
        self.addCleanup(setattr, heavy_work, 'GATE', None)
        read = []
        later = wq._Later(lambda: read.append(1) or [(1, {'a': '1'})])
        with wq._heavy():
            self.assertEqual(list(later), [(1, {'a': '1'})])
            self.assertEqual(len(later), 1)   # read once while the slot is held
            self.assertEqual(read, [1])
        self.assertIsNone(later._got)   # let go with the slot
        with wq._heavy():
            self.assertEqual(len(later), 1)   # read again in the next slot
        self.assertEqual(read, [1, 1])

    def test_inside_a_kept_slot_the_first_slot_taken_is_kept_until_the_end(self):
        heavy_work.GATE = gate = heavy_work.Gate(slots=1, queue=0, wait=0.1)
        self.addCleanup(setattr, heavy_work, 'GATE', None)
        later = wq._Later(lambda: [1])
        with wq._kept_slot():
            self.assertEqual(gate.running(), 0)   # nothing taken yet: the model may be asked
            with wq._heavy():
                list(later)
            self.assertEqual(gate.running(), 1)   # the answer's slot stays for what comes after it
            self.assertEqual(later._got, [1])
            with wq._heavy():
                self.assertEqual(gate.running(), 1)
        self.assertEqual(gate.running(), 0)
        self.assertIsNone(later._got)


if __name__ == '__main__':
    unittest.main()
