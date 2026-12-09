"""The reader probe (card row-rule-checkpoint 2.3, CI check 1, the mechanism): while the tests of MODULES run, every statement the service runs on a
dataset's table is checked against whose work it is (reader_rows.acting), so a read that tells a row-limited person about rows they may not read fails
the test that made it, whether or not any test compares what they were told.

Inside the work of a person a row rule or a kept column limits (a request, work after its response, a thread it started with lang.carry, a schedule run
for its maker), every dataset table a statement reads (each ds_N after FROM or JOIN: every one, not only the first) must carry its own marker:
  - /*reader:<key>:ds_N*/ whose limit (reader_rows.KNOWN) is at least as narrow as the person's own, recomputed here from the definitions
    (reader_rows.own_limit: row_rules.restriction and type_access.hidden_columns): every clause of theirs is in it, and the columns it removes include
    theirs. row_rules.without_rules(person), None and every row's key fail. A marker for another recipient (narrower for none of the person's clauses)
    is allowed only at a listed site;
  - /*whole:<purpose>:ds_N*/, allowed only at a site of WHOLE_DATA_SITES, each listed with its one reason.
Outside anyone's work (a thread nobody's request or schedule started), a read must carry a whole marker. A test's own calls (the main thread and the
threads a test started, heavy_probe._a_tests_own) are not checked, nor schema reads (PRAGMA) and writes into a table.

The site of a read is the service's function just above reader_rows (the one that called rows, everything or whole_marker's statement), never the
innermost frame. It is on around the classes of MODULES as the suite runs them (tests/__init__.py, beside the heavy-work probe), and
tests/test_reader_rows_gate.py checks it covers every module and fails on what it guards."""
from __future__ import annotations

import collections
import json
import re
import sqlite3
import sys
import threading
import traceback
from unittest import mock

from tests import heavy_probe

MODULES = (*heavy_probe.ROUTES, 'tests.test_row_rule_leaks_undo', 'tests.test_action_choices', 'tests.test_action_drafts', 'tests.test_agent_action_requests',
           'tests.test_mcp_server', 'tests.test_mcp_ask_filter', 'tests.test_mcp_relations', 'tests.test_mcp_rules', 'tests.test_mcp_form', 'tests.test_mcp_open_items',
           'tests.test_mcp_wrong_hidden', 'tests.test_mcp_model_filters', 'tests.test_notices', 'tests.test_notify_more', 'tests.test_reader_rows')
TABLE = re.compile(r'\bds_\d+\b')
MARKER = re.compile(r'/\*(reader|whole):([0-9a-z]+):(ds_\d+)\*/')
READ = re.compile(r'\b(?:FROM|JOIN)\s+(?:/\*(?:reader|whole):[0-9a-z]+:ds_\d+\*/\s*)*"?(ds_\d+)"?', re.IGNORECASE)
WHOLE_DATA_SITES: dict[tuple[str, str], str] = {
    # (the service's function that read, purpose): why every row is read there while a limited person's work runs. 'recipient': a reader's rows of another person.
}
SKIP = ('reader_rows.py', 'workspace_store.py')   # the primitive and the store's readers: a site is the function above them


def _site(stack) -> str:
    """The service's function a read was made for: just above the outermost reader_rows frame when one is on the stack, else the innermost function of
    the service outside the store's readers."""
    frames = [f for f in stack if '/ontology_poc_generator/' in f.filename]
    inner = [i for i, f in enumerate(frames) if f.filename.endswith('/reader_rows.py')]
    if inner:
        above = frames[:inner[0]]
        return f'{above[-1].filename.rsplit("/", 1)[1][:-3]}.{above[-1].name}' if above else '?'
    for f in reversed(frames):
        if not f.filename.endswith(SKIP):
            return f'{f.filename.rsplit("/", 1)[1][:-3]}.{f.name}'
    return '?'


def _where() -> str:
    frames = [f for f in traceback.extract_stack() if '/ontology_poc_generator/' in f.filename]
    return ' > '.join(f'{f.filename.rsplit("/", 1)[1][:-3]}.{f.name}' for f in frames[-5:])


def _named(module: str) -> str:
    return module if module.startswith('tests.') else f'tests.{module}'


def probed(cls) -> bool:
    if _named(getattr(cls, '__module__', '') or '') in MODULES:
        return True
    for name, module in list(sys.modules.items()):
        if module is not None and _named(name) in MODULES and any(value is cls for value in vars(module).values()):
            return True
    return False


class Probe:
    def __init__(self):
        self.lock = threading.Lock()
        self.busy = threading.local()
        self.found_list: list = []
        self.seen_up_to = 0
        self.statements = 0   # statements on a dataset table checked (in someone's limited work, or nobody's)
        self.sites: collections.Counter = collections.Counter()
        self.whole: collections.Counter = collections.Counter()
        self._patches: list = []

    def start(self) -> None:
        heavy_probe.STATEMENT_HOOKS.append(self.check)
        if not getattr(sqlite3.connect, 'probing', False):
            p = mock.patch.object(sqlite3, 'connect', heavy_probe._probing(sqlite3.connect, lambda cursor, rows: None))
            p.start()
            self._patches.append(p)

    def stop(self) -> None:
        if self.check in heavy_probe.STATEMENT_HOOKS:
            heavy_probe.STATEMENT_HOOKS.remove(self.check)
        for p in reversed(self._patches):
            p.stop()
        self._patches = []

    # --- the check ---------------------------------------------------------------------------------------------------------------------------------------
    def _limited(self, conn, user) -> bool:
        if user is None or user.get('role') == 'admin':
            return False
        from ontology_poc_generator.row_rules import restriction
        if any(user.get('id') not in json.loads(ids) for (ids,) in conn.execute('SELECT user_ids_json FROM column_access').fetchall()):
            return True
        return any(restriction(conn, t, user) is not None for (t,) in conn.execute('SELECT DISTINCT type_id FROM row_rule').fetchall())

    def check(self, cursor, sql) -> None:
        if not isinstance(sql, str) or 'ds_' not in sql or getattr(self.busy, 'on', False):
            return
        here = threading.current_thread()
        if here is threading.main_thread() or heavy_probe._a_tests_own(here):
            return
        head = sql.lstrip()[:16].upper()
        if head.startswith(('PRAGMA', 'DELETE', 'DROP', 'UPDATE')):
            return
        read = set(READ.findall(sql))
        if not read:
            return
        from ontology_poc_generator import reader_rows
        acting, user = reader_rows.acting()
        self.busy.on = True
        try:
            conn = cursor.connection
            if acting and not self._limited(conn, user):
                return
            marks: dict[str, list] = {}
            for kind, key, table in MARKER.findall(sql):
                marks.setdefault(table, []).append((kind, key))
            stack = traceback.extract_stack()[:-2]
            site = _site(stack)
            said = []
            with self.lock:
                self.statements += 1
                self.sites[site] += 1
            for table in sorted(read):
                kinds = marks.get(table) or []
                if not kinds:
                    said.append(f'{table} read unmarked at {site} ({"nobody" if not acting else user.get("display_name")}): {_where()}')
                    continue
                for kind, key in kinds:
                    if kind == 'whole':
                        with self.lock:
                            self.whole[(site, key)] += 1
                        if (site, key) not in WHOLE_DATA_SITES:
                            said.append(f'{table} read whole for {key} at {site}, not a listed site ({"nobody" if not acting else user.get("display_name")}): {_where()}')
                    elif not acting:
                        said.append(f'{table} read for a reader at {site} in nobody\'s work: {_where()}')
                    else:
                        if not self._narrow(conn, table, key, user):
                            with self.lock:
                                self.whole[(site, 'recipient')] += 1
                            if (site, 'recipient') not in WHOLE_DATA_SITES:
                                said.append(f'{table} read for a limit wider than {user.get("display_name")}\'s at {site}: {_where()}')
            if said:
                with self.lock:
                    self.found_list.extend(said)
        finally:
            self.busy.on = False

    def _narrow(self, conn, table: str, key: str, user) -> bool:
        from ontology_poc_generator import reader_rows
        limit = reader_rows.known(key)
        if limit is None:
            return False
        found = conn.execute('SELECT name FROM dataset WHERE table_name = ?', (table,)).fetchone()
        if found is None:
            return False
        clauses, removed = reader_rows.own_limit(conn, found[0], user)
        mine, gone = reader_rows._canonical_limit(clauses, removed)
        theirs, theirs_gone = limit
        if mine is not None and (theirs is None or not set(mine) <= set(theirs)):
            return False
        return gone <= theirs_gone

    def found(self) -> list[str]:
        with self.lock:
            new = self.found_list[self.seen_up_to:]
            self.seen_up_to = len(self.found_list)
        if not new:
            return []
        counted = collections.Counter(new)
        return [f'{len(new)} reads of a dataset table not as the reader may read: ' + ' | '.join(f'{n}× {s}' for s, n in counted.most_common(12))]


class ReaderProbeFailure(AssertionError):
    pass


LAST: list = []
TOTALS = {'statements': 0, 'sites': collections.Counter(), 'whole': collections.Counter()}


def class_started(cls, result) -> None:
    if not probed(cls) or getattr(result, '_reader_probe', None) is not None:
        return
    probe = Probe()
    probe.cls = cls
    probe.start()
    result._reader_probe = probe


def class_ended(result) -> None:
    probe = getattr(result, '_reader_probe', None)
    if probe is None:
        return
    result._reader_probe = None
    probe.stop()
    LAST.append(probe)
    del LAST[:-64]
    TOTALS['statements'] += probe.statements
    TOTALS['sites'].update(probe.sites)
    TOTALS['whole'].update(probe.whole)
    said = probe.found()
    if said:
        from unittest.suite import _ErrorHolder
        try:
            raise ReaderProbeFailure('; '.join(said))
        except ReaderProbeFailure:
            result.addError(_ErrorHolder(f'tearDownClass ({probe.cls.__module__}.{probe.cls.__qualname__}) reader probe'), sys.exc_info())


def after_test(test, result) -> None:
    probe = getattr(result, '_reader_probe', None)
    if probe is None:
        return
    said = probe.found()
    if said:
        try:
            raise ReaderProbeFailure('; '.join(said))
        except ReaderProbeFailure:
            result.addFailure(test, sys.exc_info())
