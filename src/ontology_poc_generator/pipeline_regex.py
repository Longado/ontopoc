"""The patterns of regexp_extract, run in a worker process that is killed when it takes too long.

Python's re backtracks and cannot be interrupted while it matches one cell, and no engine with a time limit is installed, so a rule about what a pattern may look
like (pipeline_expr.check_pattern) can only refuse the obvious cases: a pattern it accepts can still be slow on some data. The guarantee is the clock. The cells a step
gives a pattern are sent in one batch to a worker started with the spawn method (it shares nothing with the server, and does nothing but match); the step waits at most
its budget (BUDGET_PREVIEW in a preview or trial, BUDGET_RUN in a run: ctx['pattern_budget']) and, past it, kills the worker and fails with PatternTooSlow, naming the
row of the cell the worker was on. One worker serves a whole run and is stopped when the run ends, whatever way it ends.

This module imports nothing of the package, so the worker starts quickly.
"""
from __future__ import annotations

from contextlib import contextmanager
import multiprocessing
import sqlite3
import threading
import time

BUDGET_PREVIEW = 2.0   # seconds of pattern work one step may take in a preview, a trial or a check
BUDGET_RUN = 30.0   # ... and in a run that writes datasets
START_SECONDS = 60.0   # how long the worker may take to start (not counted in the budget)
_SPAWN = multiprocessing.get_context('spawn')
_local = threading.local()


class PatternTooSlow(ValueError):
    """A pattern took more than its budget on this data; `row` is the row of the cell the worker was on, when known."""

    def __init__(self, budget: float, row: int | None):
        from ontology_poc_generator.lang import tr
        self.budget, self.row = budget, row
        at = (tr(f'，卡在第 {row} 行', f', stuck on row {row}') if row is not None else '')
        super().__init__(tr(f'regexp_extract 的规则在这份数据上太慢（每步限 {budget:g} 秒）{at}。把规则写得更具体，例如用 [^-]* 代替 .*',
                            f'pattern too slow on this data (budget {budget:g} s){at}. Make the pattern more specific, such as [^-]* instead of .*'))


def _serve(pipe, at) -> None:   # the worker: [(pattern, group, [text])] in, [[result]] out, until None
    import re
    pipe.send('ready')
    while True:
        jobs = pipe.recv()
        if jobs is None:
            return
        out, i = [], 0
        for pattern, group, texts in jobs:
            compiled, found = re.compile(pattern), []
            for text in texts:
                at.value = i
                i += 1
                m = compiled.search(text)
                found.append(None if m is None else m.group(group))
            out.append(found)
        at.value = -1
        pipe.send(out)


class PatternScope:
    """The worker of one run (started at the first pattern), the results it gave ({(pattern, group, text): value}, cleared at each step) and the budget left in this step."""

    def __init__(self, budget: float):
        self.budget, self.left, self.cache, self.failed = budget, budget, {}, None
        self.process = self.pipe = self.at = None

    def begin_step(self) -> None:
        self.left, self.failed = self.budget, None
        self.cache.clear()

    def _start(self) -> None:
        parent, child = _SPAWN.Pipe()
        self.at = _SPAWN.Value('q', -1, lock=False)
        self.process = _SPAWN.Process(target=_serve, args=(child, self.at), daemon=True, name='ontopoc-pattern-worker')
        self.process.start()
        child.close()
        self.pipe = parent
        if not parent.poll(START_SECONDS) or parent.recv() != 'ready':
            self.close()
            raise RuntimeError('the pattern worker did not start')

    def run(self, jobs: list[tuple[str, int, list[str]]], rows: list[int | None] | None = None) -> None:
        """Match each (pattern, group, texts) in the worker and keep the results; PatternTooSlow (the worker killed) past the budget left. `rows`: the row of each
        text, in the order the jobs list them."""
        jobs = [(p, g, ts) for p, g, ts in jobs if ts]
        if not jobs:
            return
        if self.process is None:
            self._start()
        started = time.monotonic()
        self.pipe.send(jobs)
        if not self.pipe.poll(max(self.left, 0)):
            stuck = self.at.value
            self.close(kill=True)
            self.left = 0
            self.failed = PatternTooSlow(self.budget, rows[stuck] if rows and 0 <= stuck < len(rows) else None)
            raise self.failed
        results = self.pipe.recv()
        self.left -= time.monotonic() - started
        for (pattern, group, texts), found in zip(jobs, results):
            self.cache.update(zip(((pattern, group, t) for t in texts), found))

    def close(self, kill: bool = False) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        if not kill:
            try:
                self.pipe.send(None)
            except OSError:
                pass
            process.join(2)
        if process.is_alive():
            process.kill()
        process.join()
        process.close()
        self.pipe.close()
        self.pipe = None


def current() -> PatternScope | None:
    return getattr(_local, 'scope', None)


def open_scope(budget: float | None = None) -> tuple[PatternScope, bool]:
    """(the scope of this thread, whether this call opened it): a scope already open (a run inside a run) is used as it is."""
    scope = current()
    if scope is not None:
        return scope, False
    _local.scope = PatternScope(BUDGET_PREVIEW if budget is None else budget)
    return _local.scope, True


def close_scope(scope: PatternScope, opened: bool) -> None:
    if opened:
        _local.scope = None
        scope.close()


@contextmanager
def pattern_scope(budget: float | None = None):
    """A scope for SQL outside a pipeline run (the formulas of the ontology): PatternTooSlow comes out as itself, not as the error SQLite makes of it."""
    scope, opened = open_scope(budget)
    try:
        yield scope
    except sqlite3.OperationalError:
        if scope.failed is not None:
            raise scope.failed from None
        raise
    finally:
        close_scope(scope, opened)
