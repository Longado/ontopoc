"""Runs the test modules (tests/test*.py, what `python -m unittest discover -s tests` finds) in parallel worker
processes, for the CI unittest job; the serial command stays the local default and runs the same tests.

Each module runs in a fresh Python process of its own, with its own empty temp folder (TMPDIR), from the folder above
tests/, after the tests package is imported (as the serial run imports it before any test runs: check D-1 and the
heavy-work and reader probes hook in there). At most N run at once (-j, default: the CPUs this process may use),
longest first by tests/module_seconds.json (seconds each module took in CI; a module not listed is taken as 60 s, so
a new one starts early), the next module starting as soon as a worker is free. The modules of ALONE run after that,
one at a time with nothing beside them: their tests hold to wall-clock limits that a loaded machine can miss.

Prints one line per module as it ends, and its whole output when it fails (with -v, always); then, as unittest does,
each FAIL and ERROR with its traceback, `Ran N tests in Xs` and OK or FAILED with the counts. Exits 1 when any test
fails or errors, a module does not import, or a module's process ends without reporting.

Run: PYTHONPATH=src python scripts/parallel_unittest.py [-j N] [-v] [--alone MODULE ...] [--write-seconds tests/module_seconds.json]"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNKNOWN_SECONDS = 60.0
SEP1, SEP2 = '=' * 70, '-' * 70

# Modules that run alone, after the parallel phase: each with why it cannot share the machine.
ALONE = {
    'test_pipeline_operators_more': "its pattern-worker budgets (1 s, 0.5 s) count the worker's spawn, which took over 1 s with every CPU busy",
}


def plan(modules: list[str], seconds: dict[str, float], unknown: float = UNKNOWN_SECONDS) -> list[str]:
    """The order modules start in: longest first, a module with no measured time taken as `unknown` seconds."""
    return sorted(modules, key=lambda name: (-float(seconds.get(name, unknown)), name))


def cpus() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:   # macOS
        return os.cpu_count() or 1


# The child: one module, in this process.

class _Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.problems: list[dict] = []

    def _note(self, kind: str, test, err) -> None:
        self.problems.append({'kind': kind, 'test': self.getDescription(test), 'traceback': self._exc_info_to_string(err, test)})

    def addError(self, test, err):
        super().addError(test, err)
        self._note('ERROR', test, err)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._note('FAIL', test, err)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self._note('FAIL' if issubclass(err[0], test.failureException) else 'ERROR', subtest, err)

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.problems.append({'kind': 'UNEXPECTED SUCCESS', 'test': self.getDescription(test), 'traceback': ''})


def child(name: str, tests: Path, result_path: Path) -> int:
    sys.path[0] = str(tests.parent)   # not scripts/: as `python -m unittest` run from the folder above tests/
    if (tests / '__init__.py').is_file():
        __import__(tests.name)
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(tests), pattern=f'{name}.py', top_level_dir=str(tests))
    runner = unittest.TextTestRunner(stream=sys.stderr, verbosity=2, resultclass=_Result)
    result = runner.run(suite)
    report = {'run': result.testsRun, 'failures': len(result.failures), 'errors': len(result.errors),
              'skipped': len(result.skipped), 'expected_failures': len(result.expectedFailures),
              'unexpected_successes': len(result.unexpectedSuccesses), 'ok': result.wasSuccessful(),
              'problems': result.problems}
    sys.stdout.flush()
    sys.stderr.flush()
    result_path.write_text(json.dumps(report), encoding='utf-8')
    return 0 if result.wasSuccessful() else 1


# The parent: every module, N at a time.

class Run:
    def __init__(self, tests: Path, jobs: int, verbose: bool):
        self.tests, self.jobs, self.verbose = tests, jobs, verbose
        self.lock = threading.Lock()
        self.reports: dict[str, dict] = {}
        self.seconds: dict[str, float] = {}
        self.done = 0
        self.total = 0
        self.root = Path(tempfile.mkdtemp(prefix='put-'))
        self.alone: list[str] = []
        self.alone_took = 0.0

    def one(self, name: str) -> None:
        tmp = Path(tempfile.mkdtemp(prefix=f'{name[:24]}-', dir=self.root))
        result_path = self.root / f'{name}.result.json'
        env = {**os.environ, 'TMPDIR': str(tmp), 'TEMP': str(tmp), 'TMP': str(tmp)}
        started = time.monotonic()
        done = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--child', name, '--tests', str(self.tests),
                               '--result', str(result_path)],
                              cwd=self.tests.parent, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        took = time.monotonic() - started
        output = done.stdout.decode('utf-8', 'replace')
        try:
            report = json.loads(result_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            report = {'run': 0, 'failures': 0, 'errors': 1, 'skipped': 0, 'expected_failures': 0, 'unexpected_successes': 0,
                      'ok': False, 'problems': [{'kind': 'ERROR', 'test': f'{name} (the module\'s process ended with exit code '
                                                 f'{done.returncode} before reporting)', 'traceback': output[-4000:]}]}
        shutil.rmtree(tmp, ignore_errors=True)
        with self.lock:
            self.done += 1
            self.reports[name] = report
            self.seconds[name] = round(took, 1)
            status = 'ok' if report['ok'] else 'FAILED'
            print(f"{status:<6} {took:7.1f}s {report['run']:5d} tests  {name}  [{self.done}/{self.total}]", flush=True)
            if self.verbose or not report['ok']:
                print(output.rstrip('\n'), flush=True)
                print(SEP2, flush=True)

    def all(self, names: list[str], alone: list[str]) -> float:
        self.total = len(names) + len(alone)
        started = time.monotonic()
        try:
            with ThreadPoolExecutor(max_workers=self.jobs) as pool:
                list(pool.map(self.one, names))
            self.alone_started = time.monotonic()
            for name in alone:
                self.one(name)
            self.alone_took = time.monotonic() - self.alone_started
        finally:
            shutil.rmtree(self.root, ignore_errors=True)
        return time.monotonic() - started

    def summary(self, took: float) -> bool:
        reports = self.reports.values()
        total = {key: sum(r[key] for r in reports) for key in ('run', 'failures', 'errors', 'skipped', 'expected_failures', 'unexpected_successes')}
        problems = [p for name in sorted(self.reports) for p in self.reports[name]['problems']]
        for kind in ('ERROR', 'FAIL'):
            for p in problems:
                if p['kind'] == kind:
                    print(SEP1)
                    print(f"{p['kind']}: {p['test']}")
                    print(SEP2)
                    print(p['traceback'].rstrip('\n'))
        print('\nSlowest modules:')
        for name, s in sorted(self.seconds.items(), key=lambda kv: -kv[1])[:10]:
            print(f'  {s:7.1f}s  {name}')
        print(SEP2)
        print(f"Ran {total['run']} tests in {took:.3f}s")
        print(f'({len(self.reports) - len(self.alone)} modules in parallel on {self.jobs} workers)')
        n = len(self.alone)
        print(f"Alone after the parallel phase ({n} module{'' if n == 1 else 's'}): {self.alone_took:.1f}s")
        ok = all(r['ok'] for r in reports)
        infos = [f'{label}={total[key]}' for key, label in (('failures', 'failures'), ('errors', 'errors'), ('skipped', 'skipped'),
                 ('expected_failures', 'expected failures'), ('unexpected_successes', 'unexpected successes'))
                 if total[key] and (not ok or key not in ('failures', 'errors'))]
        print(('OK' if ok else 'FAILED') + (f" ({', '.join(infos)})" if infos else ''), flush=True)
        return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('-j', '--jobs', type=int, default=0, help='worker processes (default: the CPUs this process may use)')
    parser.add_argument('-v', '--verbose', action='store_true', help="print each module's whole output, not only when it fails")
    parser.add_argument('--tests', type=Path, default=ROOT / 'tests', help='the tests folder (default: tests/ of this repository)')
    parser.add_argument('--seconds', type=Path, default=None, help='seconds per module, for the order (default: <tests>/module_seconds.json)')
    parser.add_argument('--alone', nargs='*', default=None, help='modules to run alone after the parallel phase (default: ALONE)')
    parser.add_argument('--write-seconds', type=Path, default=None, help="write this run's seconds per module here")
    parser.add_argument('--child', help=argparse.SUPPRESS)
    parser.add_argument('--result', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    tests = args.tests.resolve()
    if args.child:
        return child(args.child, tests, args.result)
    seconds_path = args.seconds or tests / 'module_seconds.json'
    try:
        seconds = json.loads(seconds_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        seconds = {}
    found = sorted(p.stem for p in tests.glob('test*.py') if p.stem.isidentifier())
    alone = [name for name in (list(ALONE) if args.alone is None else args.alone) if name in found]
    names = plan([name for name in found if name not in alone], seconds)
    run = Run(tests, max(1, args.jobs or cpus()), args.verbose)
    run.alone = alone
    took = run.all(names, alone)
    if args.write_seconds:
        args.write_seconds.write_text(json.dumps(dict(sorted(run.seconds.items())), indent=0) + '\n', encoding='utf-8')
    return 0 if run.summary(took) else 1


if __name__ == '__main__':
    sys.exit(main())
