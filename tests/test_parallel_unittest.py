"""The CI unittest job runs the suite through scripts/parallel_unittest.py: the test modules split across worker
processes, longest first by tests/module_seconds.json, one fresh process and temp folder per module. These run the
runner on small made-up suites: every test is counted once, a failure, an error, a module that does not import and a
module whose process dies each fail the run and are named, the tests package is imported first as the serial run
does, and two modules never share a temp folder. The serial command (python -m unittest discover -s tests) stays."""
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / 'scripts' / 'parallel_unittest.py'
WORKFLOW = ROOT / '.github' / 'workflows' / 'tests.yml'
SECONDS = ROOT / 'tests' / 'module_seconds.json'

INIT = """
import os
os.environ.setdefault('MADE_UP_SUITE_PACKAGE', 'imported')
"""
PASSING = """
import unittest
class T(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)
    def test_two(self):
        self.assertEqual(2, 1 + 1)
"""
SKIPPING = """
import unittest
class T(unittest.TestCase):
    @unittest.skip('made up')
    def test_skipped(self):
        pass
    @unittest.expectedFailure
    def test_expected(self):
        self.assertEqual(1, 2)
    def test_three(self):
        pass
"""
FAILING = """
import unittest
class T(unittest.TestCase):
    def test_fails(self):
        self.assertEqual('left', 'right')
    def test_errors(self):
        raise RuntimeError('made-up error')
    def test_passes(self):
        pass
"""
BROKEN_IMPORT = """
import a_module_that_is_not_there
"""
DIES = """
import os, unittest
class T(unittest.TestCase):
    def test_dies(self):
        os._exit(3)
"""
NEEDS_PACKAGE = """
import os, unittest
class T(unittest.TestCase):
    def test_package_was_imported_first(self):
        self.assertEqual(os.environ.get('MADE_UP_SUITE_PACKAGE'), 'imported')
"""
OWN_TEMP = """
import os, tempfile, time, unittest
class T(unittest.TestCase):
    def test_own_temp_folder(self):
        here = tempfile.gettempdir()
        with open(os.path.join(here, 'claimed'), 'x') as f:   # a second module in the same folder could not create it
            f.write('{name}')
        time.sleep(0.3)
        self.assertNotEqual(os.path.realpath(here), os.path.realpath(os.environ.get('RUNNER_SYSTEM_TMP', '/nonexistent')))
"""
STAMPS = """
import os, time, unittest
class T(unittest.TestCase):
    def test_stamp(self):
        with open(os.environ['STAMPS'], 'a') as f:
            f.write(f'{{__name__}} start {{time.time()}}\\n')
        time.sleep({sleep})
        with open(os.environ['STAMPS'], 'a') as f:
            f.write(f'{{__name__}} end {{time.time()}}\\n')
"""
EXITS_AFTER_PASSING = """
import atexit, os, signal, unittest
atexit.register({how})
class T(unittest.TestCase):
    def test_passes(self):
        pass
"""
FEWER_IN_A_WORKER = """
import os, tempfile, unittest
class T(unittest.TestCase):
    def test_always(self):
        pass
if os.path.realpath(tempfile.gettempdir()) == os.path.realpath(os.environ['RUNNER_SYSTEM_TMP']):   # only where discover runs, not in a worker
    class U(unittest.TestCase):
        def test_only_outside_a_worker(self):
            pass
"""
SLEEPY = """
import time, unittest
class T(unittest.TestCase):
    def test_quick(self):
        pass
    def test_waits(self):
        time.sleep(60)
"""
LOAD_TESTS = """
import unittest
class T(unittest.TestCase):
    def test_kept(self):
        pass
    def test_left_out(self):
        pass
def load_tests(loader, standard, pattern):
    return unittest.TestSuite([T('test_kept')])
"""


def made_up_suite(root: Path, modules: dict, package: bool = True) -> Path:
    tests = root / 'tests'
    tests.mkdir()
    if package:
        (tests / '__init__.py').write_text(INIT, encoding='utf-8')
    (tests / 'helper_not_a_test.py').write_text('raise SystemExit("not a test module")\n', encoding='utf-8')
    for name, body in modules.items():   # 'deep/test_x' makes the folder deep (a package only when 'deep/__init__' is given too)
        path = tests / f'{name}.py'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body), encoding='utf-8')
    return tests


def run(tests: Path, *args: str, **extra: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != 'MADE_UP_SUITE_PACKAGE'}
    env['RUNNER_SYSTEM_TMP'] = tempfile.gettempdir()
    env.update(extra)
    return subprocess.run([sys.executable, str(RUNNER), '--tests', str(tests), *args], cwd=tests.parent, env=env,
                          capture_output=True, text=True, timeout=120)


def serial_count(tests: Path) -> int:
    """What python -m unittest discover -s tests runs, from the same folder."""
    done = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=tests.parent,
                          env={**os.environ, 'RUNNER_SYSTEM_TMP': tempfile.gettempdir()}, capture_output=True, text=True, timeout=120)
    return int(re.search(r'^Ran (\d+) tests?', done.stderr, re.M).group(1))


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)

    def tearDown(self):
        self.dir.cleanup()

    def test_a_green_suite_passes_and_counts_every_test_as_the_serial_run_does(self):
        tests = made_up_suite(self.root, {'test_a': PASSING, 'test_b': SKIPPING, 'test_c': LOAD_TESTS,
                                          'test_d': NEEDS_PACKAGE})
        done = run(tests, '-j', '2')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(serial_count(tests), 7)
        self.assertRegex(done.stdout, r'(?m)^Ran 7 tests in [\d.]+s$')
        self.assertRegex(done.stdout, r'(?m)^OK \(skipped=1, expected failures=1\)$')
        self.assertIn('4 modules', done.stdout)

    def test_a_failure_and_an_error_fail_the_run_and_are_named_as_unittest_names_them(self):
        tests = made_up_suite(self.root, {'test_a': PASSING, 'test_f': FAILING})
        done = run(tests, '-j', '2')
        self.assertEqual(done.returncode, 1)
        self.assertIn('FAIL: test_fails (test_f.T.test_fails)', done.stdout)
        self.assertIn('ERROR: test_errors (test_f.T.test_errors)', done.stdout)
        self.assertIn("AssertionError: 'left' != 'right'", done.stdout)
        self.assertIn('RuntimeError: made-up error', done.stdout)
        self.assertRegex(done.stdout, r'(?m)^Ran 5 tests in [\d.]+s$')
        self.assertRegex(done.stdout, r'(?m)^FAILED \(failures=1, errors=1\)$')

    def test_a_module_that_does_not_import_is_an_error_as_in_the_serial_run(self):
        tests = made_up_suite(self.root, {'test_a': PASSING, 'test_broken': BROKEN_IMPORT})
        done = run(tests, '-j', '2')
        self.assertEqual(done.returncode, 1)
        self.assertEqual(serial_count(tests), 3)
        self.assertRegex(done.stdout, r'(?m)^Ran 3 tests in [\d.]+s$')
        self.assertIn('ERROR: test_broken', done.stdout)
        self.assertIn('a_module_that_is_not_there', done.stdout)

    def test_a_module_whose_process_dies_fails_the_run(self):
        tests = made_up_suite(self.root, {'test_a': PASSING, 'test_dies': DIES})
        done = run(tests, '-j', '2')
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stdout, r'(?m)^ERROR: test_dies .*exit code 3')
        self.assertRegex(done.stdout, r'(?m)^FAILED \(.*errors=1')

    def test_a_module_whose_process_exits_badly_after_its_tests_pass_fails_the_run(self):
        # a death by signal is SIGKILL, not SIGSEGV or SIGABRT: macOS writes a crash report (and shows a window) for those
        for how, code in (('lambda: os._exit(3)', '3'), ('lambda: os.kill(os.getpid(), signal.SIGKILL)', '-9')):
            with self.subTest(how=how):
                with tempfile.TemporaryDirectory() as d:
                    tests = made_up_suite(Path(d), {'test_a': PASSING, 'test_exits': EXITS_AFTER_PASSING.format(how=how)})
                    serial = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=tests.parent, capture_output=True, timeout=120)
                    self.assertNotEqual(serial.returncode, 0)   # the serial run fails too
                    done = run(tests, '-j', '2')
                    self.assertEqual(done.returncode, 1, done.stdout)
                    self.assertRegex(done.stdout, rf'(?m)^ERROR: test_exits .*exit code {code}\b')
                    self.assertRegex(done.stdout, r'(?m)^FAILED \(.*errors=1')

    def test_modules_in_sub_packages_run_as_discover_finds_them(self):
        tests = made_up_suite(self.root, {'test_a': PASSING, 'deep/__init__': '', 'deep/test_deep': FAILING,
                                          'deep/deeper/__init__': '', 'deep/deeper/test_a': PASSING,
                                          'not_a_package/test_skipped_by_discover': FAILING})
        self.assertEqual(serial_count(tests), 7)
        done = run(tests, '-j', '2')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('FAIL: test_fails (deep.test_deep.T.test_fails)', done.stdout)
        self.assertRegex(done.stdout, r'(?m)^Ran 7 tests in [\d.]+s$')
        self.assertRegex(done.stdout, r'(?m)^FAILED \(failures=1, errors=1\)$')
        self.assertIn('deep.deeper.test_a', done.stdout)

    def test_a_count_that_differs_from_discover_fails_the_run(self):
        tests = made_up_suite(self.root, {'test_a': PASSING, 'test_fewer': FEWER_IN_A_WORKER})
        self.assertEqual(serial_count(tests), 4)
        done = run(tests, '-j', '2')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertRegex(done.stdout, r'(?m)^Ran 3 tests in [\d.]+s$')
        self.assertRegex(done.stdout, r'(?m)^ERROR: the workers loaded 3 tests, discover finds 4\b')
        self.assertRegex(done.stdout, r'(?m)^FAILED')

    def test_a_module_past_its_timeout_is_killed_and_named_with_the_test_it_was_on(self):
        tests = made_up_suite(self.root, {'test_a': PASSING, 'test_sleepy': SLEEPY})
        started = time.monotonic()
        done = run(tests, '-j', '2', '--module-timeout', '3')
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertRegex(done.stdout, r'(?m)^ERROR: test_sleepy .*timed out after 3s.*last test started: test_waits \(test_sleepy\.T\.test_waits\)')
        self.assertRegex(done.stdout, r'(?m)^FAILED \(.*errors=1')

    def test_the_tests_package_is_imported_before_a_module_that_does_not_import_it(self):
        tests = made_up_suite(self.root, {'test_d': NEEDS_PACKAGE})
        done = run(tests, '-j', '1')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_modules_running_at_once_do_not_share_a_temp_folder(self):
        tests = made_up_suite(self.root, {f'test_t{i}': OWN_TEMP.replace('{name}', str(i)) for i in range(4)})
        done = run(tests, '-j', '4')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertRegex(done.stdout, r'(?m)^Ran 4 tests in [\d.]+s$')

    def test_verbose_prints_each_test_line(self):
        tests = made_up_suite(self.root, {'test_a': PASSING})
        done = run(tests, '-j', '1', '-v')
        self.assertIn('test_one (test_a.T.test_one) ... ok', done.stdout)

    def test_a_module_named_alone_runs_after_the_parallel_phase_with_nothing_beside_it(self):
        tests = made_up_suite(self.root, {'test_a': STAMPS.format(sleep=0.6), 'test_b': STAMPS.format(sleep=0.6),
                                          'test_c': STAMPS.format(sleep=0.6), 'test_slow_alone': STAMPS.format(sleep=0.2)})
        stamps = self.root / 'stamps'
        done = run(tests, '-j', '4', '--alone', 'test_slow_alone', STAMPS=str(stamps))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        seen = [line.split() for line in stamps.read_text().splitlines()]
        alone_start = min(float(t) for name, what, t in seen if name == 'test_slow_alone' and what == 'start')
        others_end = max(float(t) for name, what, t in seen if name != 'test_slow_alone' and what == 'end')
        self.assertGreater(alone_start, others_end)
        self.assertRegex(done.stdout, r'(?m)^Alone after the parallel phase \(1 module\): [\d.]+s$')
        self.assertRegex(done.stdout, r'(?m)^Ran 4 tests in [\d.]+s$')

    def test_the_pattern_worker_module_runs_alone_with_a_reason(self):
        sys.path.insert(0, str(RUNNER.parent))
        try:
            import parallel_unittest
        finally:
            sys.path.remove(str(RUNNER.parent))
        self.assertIn('test_pipeline_operators_more', parallel_unittest.ALONE)
        for name, reason in parallel_unittest.ALONE.items():
            self.assertTrue((ROOT / 'tests' / f'{name}.py').is_file(), name)
            self.assertGreater(len(reason), 20, name)

    def test_longest_known_modules_start_first_and_unknown_ones_early(self):
        sys.path.insert(0, str(RUNNER.parent))
        try:
            import parallel_unittest
        finally:
            sys.path.remove(str(RUNNER.parent))
        order = parallel_unittest.plan(['test_a', 'test_b', 'test_c', 'test_new'], {'test_a': 1.0, 'test_b': 300.0, 'test_c': 20.0})
        self.assertEqual(order, ['test_b', 'test_new', 'test_c', 'test_a'])


class SuiteTests(unittest.TestCase):
    def test_the_unittest_job_runs_the_parallel_runner_with_the_same_name_and_timeout(self):
        text = WORKFLOW.read_text(encoding='utf-8')
        job = text.split('\n  unittest:\n', 1)[1].split('\n\n', 1)[0]
        self.assertIn('timeout-minutes: 45', job)
        self.assertIn('python scripts/parallel_unittest.py', job)
        self.assertNotIn('matrix', job)

    def test_the_module_seconds_name_test_modules_with_numbers(self):
        seconds = json.loads(SECONDS.read_text(encoding='utf-8'))
        modules = {p.stem for p in (ROOT / 'tests').glob('test*.py')}
        self.assertGreater(len(set(seconds) & modules), 100)
        for name, value in seconds.items():
            self.assertIsInstance(value, (int, float), name)


LEAKS = """
import multiprocessing, os, tempfile, time, unittest
class T(unittest.TestCase):
    def test_leaks_a_folder_and_a_manager(self):
        folder = tempfile.mkdtemp()
        open(os.path.join(folder, 'workspace.sqlite'), 'w').close()
        time.sleep({sleep})
"""


class NothingLeftInTheTempFolder(unittest.TestCase):
    """A run leaves nothing behind in the user's temp folder: each check gives the child a private temp folder and
    counts what is left in it (so other sessions' entries cannot disturb the count)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.home = self.root / 'home'
        self.home.mkdir()
        self.addCleanup(self.dir.cleanup)

    def left(self) -> list[str]:
        return sorted(p.name for p in self.home.iterdir())

    def test_the_runner_deletes_its_run_folder_and_what_a_test_leaks_in_it(self):
        tests = made_up_suite(self.root, {'test_a': LEAKS.format(sleep=0), 'test_b': LEAKS.format(sleep=0)})
        done = run(tests, '-j', '2', TMPDIR=str(self.home))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.left(), [])

    def test_the_runner_deletes_its_run_folder_when_it_is_terminated(self):
        tests = made_up_suite(self.root, {'test_a': LEAKS.format(sleep=30)})
        env = {**os.environ, 'TMPDIR': str(self.home)}
        proc = subprocess.Popen([sys.executable, str(RUNNER), '--tests', str(tests), '-j', '1'], cwd=tests.parent, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and not any(self.home.glob('ontopoc-tests-*/test_a-*/tmp*')):
                time.sleep(0.1)
            self.assertTrue(any(self.home.glob('ontopoc-tests-*/test_a-*/tmp*')), 'the test never started')
            proc.terminate()
            proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        self.assertEqual(self.left(), [])

    def test_keep_tmp_opts_out(self):
        tests = made_up_suite(self.root, {'test_a': LEAKS.format(sleep=0)})
        done = run(tests, '-j', '1', TMPDIR=str(self.home), ONTOPOC_KEEP_TMP='1')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(self.left()), 1)

    def test_a_representative_subset_run_by_unittest_leaves_nothing(self):
        modules = ['test_first_admin_setup', 'test_import_limits', 'test_streaming_pull', 'test_owl_export', 'test_memory_round14',
                   'test_store_wal', 'test_audit_log', 'test_pipeline_python']
        done = subprocess.run([sys.executable, '-m', 'unittest', *[f'tests.{m}' for m in modules]], cwd=ROOT,
                              env={**os.environ, 'TMPDIR': str(self.home), 'PYTHONPATH': str(ROOT / 'src')},
                              capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertEqual(self.left(), [])


if __name__ == '__main__':
    unittest.main()
