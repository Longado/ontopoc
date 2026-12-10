"""The heavy-work probe (G6.2b reviews two to four): while the tests of a route module run, every read of a whole table, every statement on a dataset's table
and every model call is watched, and a test fails when, during a request, a whole table was read without a slot of heavy_work, a statement handed Python more
than a page of a dataset's rows outside a slot, or a model was asked while the request it works for held a slot. In a module of PATHS (the paths that read
rows for an answer), a read through workspace_questions' own readers fails on any thread, a request's or the test's own.

It used to be two tests (tests.test_heavy_gated) that ran the 33 route modules a second time under the watch, 214 s of the suite's time; tests/__init__ now
turns it on around the classes of those modules as they run in the suite (hooked like check D-1), so each runs once, watched. tests.test_heavy_gated checks
that the hook covers every module of ROUTES, that the readers it wraps are seen reading, and that each check fails when the code it guards is taken out.

While a probed class runs, the gate has one slot and a 15 s wait (as the old test had), so a request waiting on a slot its own work holds fails, not hangs."""
from __future__ import annotations

import collections
import importlib
import json
import re
import sqlite3
import sys
import threading
import traceback
from pathlib import Path
from unittest import mock

PATHS = ('tests.test_views_in_query_text', 'tests.test_derived_view_exact', 'tests.test_relations_many', 'tests.test_workspace_questions', 'tests.test_ask_in_steps',
         'tests.test_board_drafter', 'tests.test_dashboards', 'tests.test_checked_numbers', 'tests.test_outside_mcp')
WATCHED = ('_readable_rows', 'evaluate_derived', 'kept_positions', 'build_graph')
ROUTES = (*PATHS, 'tests.test_every_route_twice', 'tests.test_access', 'tests.test_explorer', 'tests.test_object_types', 'tests.test_action_chains',
          'tests.test_action_kinds', 'tests.test_published_functions', 'tests.test_derived_properties', 'tests.test_board_query', 'tests.test_named_views',
          'tests.test_mcp_derived', 'tests.test_mcp_query', 'tests.test_agent_profiles', 'tests.test_ai_property', 'tests.test_case_drafter', 'tests.test_rule_drafter',
          'tests.test_type_meaning_draft', 'tests.test_needed_questions', 'tests.test_code_meanings', 'tests.test_field_descriptions',
          'tests.test_pipeline_llm', 'tests.test_downloads', 'tests.test_row_rule_leaks', 'tests.test_row_rule_leaks_2', 'tests.test_api_v1_same_answers',
          'tests.test_api_v1_cursor', 'tests.test_api_v1_access', 'tests.test_sdk_client')
READERS = (('workspace_store', 'dataset_records'), ('workspace_questions', '_readable_rows'), ('ai_properties', '_readable_rows'), ('ai_properties', '_rows'),
           ('derived_properties', 'evaluate'), ('explorer', '_fetch'), ('explorer', '_pivot'), ('object_types', 'visible_rows'), ('object_actions', '_find'),
           ('object_views', 'view_summary'), ('published_functions', 'read_input'))
LEAVES = ('workspace_store.dataset_records', 'explorer._fetch', 'ai_properties._rows')   # what reads rows itself; the others read through these
PAGE = 50   # rows a page shows at most: a read that hands Python more rows of a dataset's table than this reads it whole, or a large part of it
DATASET_TABLE = re.compile(r'\bds_\d+\b')
SRC = Path(__file__).resolve().parents[1] / 'src' / 'ontology_poc_generator'


def _named(module: str) -> str:
    return module if module.startswith('tests.') else f'tests.{module}'   # discover -s tests loads tests/test_x.py as test_x


def probed(cls) -> bool:
    """The probe is on around this test class: one of a module of ROUTES (as the suite loads it, or as run on its own), or one such a module takes from
    another and so runs as its own (test_field_descriptions runs test_ontology_server's OntologyServerTests)."""
    if _named(getattr(cls, '__module__', '') or '') in ROUTES:
        return True
    for name, module in list(sys.modules.items()):
        if module is not None and _named(name) in ROUTES and any(value is cls for value in vars(module).values()):
            return True
    return False


def _wq():
    from ontology_poc_generator import workspace_questions
    return workspace_questions


def _held() -> bool:
    return getattr(_wq()._HEAVY, 'held', None) is not None


def _in_slot() -> bool:
    return _held() or getattr(_wq()._HEAVY, 'serial', 0) > 0


def _whole(name: str, args: tuple, kwargs: dict) -> bool:
    """explorer._fetch reads a page (offset, limit) or everything the selection picks: only the second is a whole-table read."""
    return name != '_fetch' or (kwargs.get('limit', args[3] if len(args) > 3 else None) is None)


def _a_tests_own(thread) -> bool:
    """A thread a test started to call the code directly (two approvals at once), not one serving a request: its target is in tests.test_x, or in test_x as
    discover -s tests names the module."""
    module = getattr(getattr(thread, '_target', None), '__module__', None) or ''
    return module.startswith('tests.') or module.split('.', 1)[0].startswith('test_')


def _where() -> str:
    """The service's functions on the stack, innermost last: where a read was made."""
    frames = [f for f in traceback.extract_stack() if '/ontology_poc_generator/' in f.filename]
    return ' > '.join(f'{f.filename.rsplit("/", 1)[1][:-3]}.{f.name}' for f in frames[-4:])


def _serving() -> bool:
    """This thread works for a request that has not had its answer: the request's own, or one it started with its context (lang.carry)."""
    from ontology_poc_generator import heavy_work
    r = heavy_work.REQUEST.get()
    return r is not None and not r.done


def _holds_through_the_model() -> bool:
    """A model call is starting while the request it works for holds a slot: from another thread (a batch's workers), or the request's own thread holding an
    answer's slot (one need took is given back by ask_model itself)."""
    from ontology_poc_generator import heavy_work
    if _held() and not getattr(_wq()._HEAVY, 'pinned', False):
        return True
    r = heavy_work.REQUEST.get()
    return r is not None and not r.done and r.held and r.thread is not threading.current_thread()


STATEMENT_HOOKS: list = []   # called with (cursor, sql) before every statement a probed connection runs: the reader probe (tests/reader_probe.py)


class _Counting(sqlite3.Cursor):
    """Counts the rows a statement on a dataset's table hands to Python (a JSON array of rows counts each row in it) and tells `seen` once it is done."""
    seen = None

    def execute(self, sql, *args):
        for hook in STATEMENT_HOOKS:
            hook(self, sql)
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
    opened.probing = True   # the reader probe adds its hook to this one instead of wrapping connect again
    return opened


_IMPORTED = []


def _import_binders() -> None:
    """The service's modules that may hold a reader or ask_model under a name of their own (from x import name), imported once, so that the probe finds
    them however few test modules were loaded (a module run on its own): the old test loaded all of ROUTES before it looked."""
    if _IMPORTED:
        return
    names = {name for _, name in READERS} | {'ask_model'}
    pattern = re.compile(r'\b(' + '|'.join(map(re.escape, sorted(names))) + r')\b')
    for path in sorted(SRC.glob('*.py')):
        if path.stem != '__main__' and pattern.search(path.read_text(encoding='utf-8')):
            importlib.import_module(f'ontology_poc_generator.{path.stem}')
    _IMPORTED.append(True)


class Probe:
    """The watch over one probed test class: the readers of whole tables wrapped wherever the service holds them, sqlite3.connect counting at the cursor,
    ask_model checked, and in a module of PATHS workspace_questions' own readers checked on every thread. What it finds is in `found()`; `counts` and
    `paths_counts` say what it saw read (tests.test_heavy_gated checks they are not zero)."""

    def __init__(self, strict: bool):
        self.strict = strict
        self.lock = threading.Lock()
        self.counts: collections.Counter = collections.Counter()
        self.paths_counts: collections.Counter = collections.Counter()
        self.outside: list = []
        self.asked_holding: list = []
        self.unbounded: list = []
        self.paths_outside: list = []
        self._patches: list = []
        self._seen_up_to = (0, 0, 0, 0)
        self._gate_before = None

    # --- the checks ------------------------------------------------------------------------------------------------------------------------------------
    def _watched(self, label, fn):
        leaves, main, probe = self._leaves, threading.main_thread(), self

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
                    with probe.lock:
                        probe.counts[label] += 1
                        if not _in_slot():
                            probe.outside.append((label, re.sub(r'-\d+', '', here.name)))
        return run

    def _asking(self, fn):
        main, probe = threading.main_thread(), self

        def run(*args, **kwargs):
            if threading.current_thread() is not main and _holds_through_the_model():
                with probe.lock:
                    probe.asked_holding.append((args[1] if len(args) > 1 else kwargs.get('agent'), re.sub(r'-\d+', '', threading.current_thread().name)))
            return fn(*args, **kwargs)
        return run

    def _counted(self, cursor, rows: int) -> None:
        """The rows a statement on a dataset's table hands to Python, outside a slot, during a request."""
        here = threading.current_thread()
        if rows > PAGE and cursor.dataset and here is not threading.main_thread() and not _a_tests_own(here) and _serving() and not _in_slot():
            with self.lock:
                self.unbounded.append(_where())

    def _on_path(self, name, fn):
        probe = self

        def run(*args, **kwargs):
            with probe.lock:
                probe.paths_counts[name] += 1
                if not _in_slot():
                    probe.paths_outside.append((name, threading.current_thread().name))
            return fn(*args, **kwargs)
        return run

    # --- on and off --------------------------------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        from ontology_poc_generator import agent_harness, heavy_work
        _import_binders()
        self._leaves = threading.local()   # n: the reads of rows this thread made
        self._gate_before = heavy_work.GATE
        heavy_work.GATE = heavy_work.Gate(slots=1, queue=64, wait=15, per_person=1000)
        patches = [mock.patch.object(sqlite3, 'connect', _probing(sqlite3.connect, self._counted))]
        originals = {}
        for module, name in READERS:
            originals[getattr(importlib.import_module(f'ontology_poc_generator.{module}'), name)] = f'{module}.{name}'
        ask = agent_harness.ask_model
        for loaded in list(sys.modules.values()):
            if not (getattr(loaded, '__name__', '') or '').startswith('ontology_poc_generator'):
                continue
            for attr, value in list(vars(loaded).items()):
                if callable(value) and value in originals:
                    patches.append(mock.patch.object(loaded, attr, self._watched(originals[value], value)))
                elif value is ask:
                    patches.append(mock.patch.object(loaded, attr, self._asking(value)))
        for p in patches:
            p.start()
            self._patches.append(p)
        if self.strict:   # over the wrapped readers: a read through them is checked on every thread
            wq = _wq()
            for name in WATCHED:
                p = mock.patch.object(wq, name, self._on_path(name, getattr(wq, name)))
                p.start()
                self._patches.append(p)

    def stop(self) -> None:
        from ontology_poc_generator import heavy_work
        for p in reversed(self._patches):
            p.stop()
        self._patches = []
        heavy_work.GATE = self._gate_before

    def refresh_gate(self) -> None:
        """Before each test: the probe's gate again if a test before it put its own back to None (its cleanup)."""
        from ontology_poc_generator import heavy_work
        if heavy_work.GATE is None:
            heavy_work.GATE = heavy_work.Gate(slots=1, queue=64, wait=15, per_person=1000)

    def found(self) -> list[str]:
        """What it found since it was last asked, in words: empty when every read and call was as it must be."""
        with self.lock:
            a, b, c, d = self._seen_up_to
            outside, asked, unbounded, paths = self.outside[a:], self.asked_holding[b:], self.unbounded[c:], self.paths_outside[d:]
            self._seen_up_to = (len(self.outside), len(self.asked_holding), len(self.unbounded), len(self.paths_outside))
        said = []
        if outside:
            said.append(f'{len(outside)} reads of a whole table during a request without a slot: {collections.Counter(outside).most_common(10)}')
        if asked:
            said.append(f'a model was asked, from some thread, while the request it works for held a slot: {collections.Counter(asked).most_common(10)}')
        if unbounded:
            said.append(f'statements on a dataset table that handed more than {PAGE} rows to Python outside a slot: {collections.Counter(unbounded).most_common(10)}')
        if paths:
            said.append(f'{len(paths)} reads through workspace_questions without a slot: {collections.Counter(paths).most_common(10)}')
        return said


class ProbeFailure(AssertionError):
    pass


LAST: list = []   # the probes of the last classes run (tests.test_heavy_gated reads what they saw)


def class_started(cls, result) -> None:
    """A probed class is about to set up: its probe is turned on (tests/__init__._fresh_class)."""
    if not probed(cls) or getattr(result, '_heavy_probe', None) is not None:
        return
    probe = Probe(strict=_named(cls.__module__) in PATHS or any(_named(name) in PATHS and any(value is cls for value in vars(module).values())
                                                                for name, module in list(sys.modules.items()) if module is not None))
    probe.cls = cls
    probe.start()
    result._heavy_probe = probe


def class_ended(result) -> None:
    """The probed class has torn down: its probe is turned off, and what it found after its last test is an error of the class."""
    probe = getattr(result, '_heavy_probe', None)
    if probe is None:
        return
    result._heavy_probe = None
    probe.stop()
    LAST.append(probe)
    del LAST[:-64]
    said = probe.found()
    if said:
        from unittest.suite import _ErrorHolder
        try:
            raise ProbeFailure('; '.join(said))
        except ProbeFailure:
            result.addError(_ErrorHolder(f'tearDownClass ({probe.cls.__module__}.{probe.cls.__qualname__}) heavy-work probe'), sys.exc_info())


def before_test(result) -> None:
    probe = getattr(result, '_heavy_probe', None)
    if probe is not None:
        probe.refresh_gate()


def after_test(test, result) -> None:
    """What the probe found while the test ran (or while its class set up) fails the test."""
    probe = getattr(result, '_heavy_probe', None)
    if probe is None:
        return
    said = probe.found()
    if said:
        try:
            raise ProbeFailure('; '.join(said))
        except ProbeFailure:
            result.addFailure(test, sys.exc_info())
