"""The patterns of regexp_extract, run in a worker process that is killed when it takes too long, and that ends itself if the server goes away.

Python's re backtracks and cannot be interrupted from outside while it matches one cell, and no engine with a time limit is installed, so a rule about what a pattern
may look like (pipeline_expr.check_pattern) can only refuse the obvious cases: a pattern it accepts can still be slow on some data. The guarantee is the clock. Each step
that has patterns starts one worker with the spawn method (it shares nothing with the server and does nothing but match) and sends it the step's cells in one batch per
pattern. The step's budget (BUDGET_PREVIEW in a preview, trial or check, BUDGET_RUN in a run or a confirmation's dry run: ctx['pattern_budget'], or the environment
variables ONTOPOC_PATTERN_BUDGET_PREVIEW / ONTOPOC_PATTERN_BUDGET_RUN) counts from the moment the worker is asked to start, so its start-up is inside the budget. Past
the budget the server kills the worker and the step fails with PatternTooSlow, naming the row of the cell the worker was on.

The worker does not rely on the server to stop it:
- the kernel: RLIMIT_CPU is set to the budget plus 1 s (soft, SIGXCPU) and plus 2 s (hard, SIGKILL) of CPU, counted from its start-up; the limit is set once, because a
  hard limit cannot be raised again, and one worker serves one step, whose budget all its jobs share;
- its own clock: an interval timer every TICK seconds ends it when a job has run past the budget plus 1 s, or when its parent has changed (the server was killed, by
  SIGKILL or anything else). re checks for signals while it matches, so the timer runs even in the middle of a slow cell;
- Ctrl-C: the worker ignores SIGINT (the terminal sends it to the whole group); the server, on KeyboardInterrupt or on its way out, kills every worker it has.
Its results are checked: one string or None per cell, in the order sent; anything else fails the step.

This module imports nothing of the package at load, so the worker starts quickly.
"""
from __future__ import annotations

import atexit
from contextlib import contextmanager
import multiprocessing
import os
import sqlite3
import threading
import time

TICK = 0.2   # how often the worker looks at its parent and its clock
_SPAWN = multiprocessing.get_context('spawn')
_local = threading.local()
_live: set = set()   # the workers of this process, killed when it ends
_live_lock = threading.Lock()


def _seconds(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, default))
    except ValueError:
        return default
    return value if value > 0 else default


BUDGET_PREVIEW = _seconds('ONTOPOC_PATTERN_BUDGET_PREVIEW', 2.0)   # seconds of pattern work one step may take in a preview, a trial or a check, start-up included
BUDGET_RUN = _seconds('ONTOPOC_PATTERN_BUDGET_RUN', 30.0)   # ... and in a run that writes datasets, or the dry run of a confirmation


class PatternFailed(ValueError):
    """regexp_extract could not finish a step: the words say why."""


class PatternTooSlow(PatternFailed):
    """A pattern took more than its budget on this data; `row` is the row of the cell the worker was on, when known."""

    def __init__(self, budget: float, row: int | None, starting: bool = False):
        from ontology_poc_generator.lang import tr
        self.budget, self.row = budget, row
        if starting:
            super().__init__(tr(f'regexp_extract 的工作进程在这一步的时限内没有启动（每步限 {budget:g} 秒，启动也算在内）',
                                f'the pattern worker did not start within the step\'s budget ({budget:g} s, start-up included)'))
            return
        at = (tr(f'，卡在第 {row} 行', f', stuck on row {row}') if row is not None else '')
        super().__init__(tr(f'regexp_extract 的规则在这份数据上太慢（每步限 {budget:g} 秒）{at}。把规则写得更具体，例如用 [^-]* 代替 .*',
                            f'pattern too slow on this data (budget {budget:g} s){at}. Make the pattern more specific, such as [^-]* instead of .*'))


def _failed(zh: str, en: str) -> PatternFailed:
    from ontology_poc_generator.lang import tr
    return PatternFailed(tr(zh, en))


def _serve(pipe, at, budget: float, parent: int) -> None:   # the worker: [(pattern, group, [text])] in, [[result]] out, until None
    import re
    import resource
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)   # Ctrl-C reaches the whole group: the server decides what happens to the worker
    used = resource.getrusage(resource.RUSAGE_SELF)
    spent = int(used.ru_utime + used.ru_stime) + 1
    soft, hard = spent + int(budget) + 1, spent + int(budget) + 2
    _, ceiling = resource.getrlimit(resource.RLIMIT_CPU)
    if ceiling != resource.RLIM_INFINITY:
        soft, hard = min(soft, ceiling), min(hard, ceiling)
    resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))
    job_started = [None]

    def look(signum, frame):
        if os.getppid() != parent or (job_started[0] is not None and time.monotonic() - job_started[0] > budget + 1):
            os._exit(3)
    signal.signal(signal.SIGALRM, look)
    signal.setitimer(signal.ITIMER_REAL, TICK, TICK)
    pipe.send('ready')
    while True:
        try:
            jobs = pipe.recv()
        except EOFError:   # the server closed its end
            return
        if jobs is None:
            return
        job_started[0] = time.monotonic()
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
        job_started[0] = None
        pipe.send(out)


def _kill(process) -> None:
    if process.is_alive():
        process.kill()
    process.join()


def _kill_all() -> None:
    """Every worker of this process, killed: run as the process ends, before Python waits for its threads, so a request still waiting on a worker is let go."""
    with _live_lock:
        live = list(_live)
        _live.clear()
    for process in live:
        try:
            _kill(process)
        except (ValueError, OSError):
            pass


atexit.register(_kill_all)
if hasattr(threading, '_register_atexit'):   # runs before the interpreter joins its threads (concurrent.futures uses it the same way)
    threading._register_atexit(_kill_all)


class PatternScope:
    """The worker of the current step (started at its first pattern and stopped at the step's end), the results it gave ({(pattern, group, text): value}, cleared at
    each step) and the budget left in this step."""

    def __init__(self, budget: float):
        self.budget, self.left, self.cache, self.failed = budget, budget, {}, None
        self.process = self.pipe = self.at = None

    def begin_step(self) -> None:
        self.close()
        self.left, self.failed = self.budget, None
        self.cache.clear()

    def _give_up(self, error: PatternFailed):
        self.close(kill=True)
        self.left = 0
        self.failed = error
        raise error

    def _stopped(self, started: float, rows: list | None, starting: bool = False, late: bool = False) -> PatternFailed:
        """What a worker that died or stopped answering means: past the budget it is the pattern that was too slow (whatever ended it: the server's wait, the
        worker's own clock or its CPU limit, which under load can come first), naming the row it was on, or else the last row sent; before it, a reason of its own."""
        if late or time.monotonic() - started >= self.left:
            if starting:
                return PatternTooSlow(self.budget, None, starting=True)
            stuck = self.at.value if self.at is not None else -1
            return PatternTooSlow(self.budget, (rows[stuck] if 0 <= stuck < len(rows) else rows[-1]) if rows else None)
        self.process.join(0.5)
        code = self.process.exitcode
        return _failed(f'regexp_extract 的工作进程在这一步的时限之前就停了（退出码 {code}），这一步没有算完',
                       f'the pattern worker stopped before the step\'s budget was up (exit code {code}), so the step was not finished')

    def _start(self) -> None:
        started = time.monotonic()
        parent, child = _SPAWN.Pipe()
        self.at = _SPAWN.Value('q', -1, lock=False)
        self.process = _SPAWN.Process(target=_serve, args=(child, self.at, self.budget, os.getpid()), daemon=True, name='ontopoc-pattern-worker')
        with _live_lock:
            _live.add(self.process)
        self.pipe = parent
        try:
            self.process.start()
            child.close()
            ready = parent.poll(max(self.left, 0)) and parent.recv() == 'ready'
        except (EOFError, OSError):
            self._give_up(self._stopped(started, None, starting=True))
        except BaseException:
            self.close(kill=True)
            raise
        if not ready:
            self._give_up(PatternTooSlow(self.budget, None, starting=True))
        self.left -= time.monotonic() - started   # the start-up is inside the budget

    def run(self, jobs: list[tuple[str, int, list[str]]], rows: list[int | None] | None = None) -> None:
        """Match each (pattern, group, texts) in the worker and keep the results. PatternTooSlow (the worker killed) past the budget left, PatternFailed when the worker
        stopped or answered with something else than one text or None per cell. `rows`: the row of each text, in the order the jobs list them."""
        jobs = [(p, g, ts) for p, g, ts in jobs if ts]
        if not jobs:
            return
        if self.left <= 0:
            self._give_up(PatternTooSlow(self.budget, None))
        if self.process is None:
            self._start()
        started = time.monotonic()
        if not self.process.is_alive():   # it ended between two jobs: nothing to send it
            self._give_up(self._stopped(started, rows))
        try:
            self.pipe.send(jobs)
            done = self.pipe.poll(max(self.left, 0))
            if done:
                results = self.pipe.recv()
        except (EOFError, OSError):
            self._give_up(self._stopped(started, rows))
        except BaseException:   # Ctrl-C, or the server stopping: the worker goes with it
            self.close(kill=True)
            raise
        if not done:   # the wait ran out: past the budget by definition
            self._give_up(self._stopped(started, rows, late=True))
        self.left -= time.monotonic() - started
        if not (isinstance(results, list) and len(results) == len(jobs)
                and all(isinstance(found, list) and len(found) == len(texts) and all(v is None or isinstance(v, str) for v in found)
                        for (_, _, texts), found in zip(jobs, results))):
            self._give_up(_failed('regexp_extract 的工作进程给的结果不对（要每格一个文字或空值，按顺序），这一步没有用它',
                                  'the pattern worker answered with something else than one text or empty value per cell, in order, so the step did not use it'))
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
            process.join(1)
        _kill(process)
        with _live_lock:
            _live.discard(process)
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
    """A scope for SQL outside a pipeline run (the formulas of the ontology): PatternFailed comes out as itself, not as the error SQLite makes of it."""
    scope, opened = open_scope(budget)
    try:
        yield scope
    except sqlite3.OperationalError:
        if scope.failed is not None:
            raise scope.failed from None
        raise
    finally:
        close_scope(scope, opened)
