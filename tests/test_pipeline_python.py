"""The Python step of a pipeline (A6, docs/design/PYTHON-STEP.md): what a builder writes is checked like any step, run in the sandbox (CPython for WASI under the
pinned wasmtime, in a child process), and what comes back is read under caps and checked value by value. Every escape in the design's test plan must fail safely:
the guest is refused, the run fails, nothing is written, the service carries on. The guest's words stay in the run record, never in an error, the log, the
service's own output or anything sent to a model. Tokens and agents never write a Python step; an admin at the page turns them on; the demo never runs them.

Tests that need the sandbox are skipped where the pinned wasmtime and runtime are not installed (python -m ontology_poc_generator.pipeline_python install), and
say so; the checks that need no sandbox (parsing, types, hashes, the token rule, the explainer, "unavailable") always run."""
import base64
import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from ontology_poc_generator import pipeline_assist, pipeline_python
from ontology_poc_generator.pipeline_ops import new_context
from ontology_poc_generator.pipeline_python import BadOutput, PythonStepFailed, check_python_step, parse_line, stored
from ontology_poc_generator.pipelines import check_pipeline, run_pipeline
from ontology_poc_generator.recognition import ModelCompletion
from ontology_poc_generator.workspace_pipelines import python_drift
from tests.test_two_person import SigningTestCase

PIPELINES = '/api/workspace/pipelines'
MARKER = 'GUEST-MARKER-7f3a'   # what the guest writes: it must never leave the run record
SECRET = 'SERVICE-SECRET-91c2'   # in the service's environment: the guest must never see it
SANDBOX = pipeline_python.availability()
NEEDS_SANDBOX = unittest.skipUnless(SANDBOX['available'], f'the Python step sandbox is not installed here: {SANDBOX["reason"]}')
CSV = 'id,note,amount\n1,first,2\n2,second,3\n3,third,5\n'


def csv_part(text=CSV, name='orders.csv'):
    return {'filename': name, 'content_base64': base64.b64encode(text.encode()).decode()}


def step(code='def process(rows):\n    for r in rows:\n        r["shout"] = r["note"].upper()\n    return rows\n', reads=('note',), columns=(('shout', 'text'),), **more):
    return {'id': 'py', 'type': 'python', 'from': 'i', 'mode': 'map', 'reads': list(reads), 'code': code,
            'columns': [{'name': n, 'type': t} for n, t in columns], **more}


def spec(python=None, output=True):
    steps = [{'id': 'i', 'type': 'input', 'dataset': 'orders'}, python or step()]
    if output:
        steps.append({'id': 'out', 'type': 'output', 'from': 'py', 'name': 'orders_shout', 'key': {'columns': ['id']}})
    return {'steps': steps}


def sandbox(code, rows=((1, {'x': None}),), columns=(('y', 'text'),), reads=('x',)):
    """Run code in the real sandbox: (rows back, record)."""
    return pipeline_python._sandbox_run({'code': code, 'reads': list(reads), 'columns': [{'name': n, 'type': t} for n, t in columns]}, list(rows))


def failed(code, **more) -> dict:
    try:
        sandbox(code, **more)
    except PythonStepFailed as exc:
        return {'message': str(exc), **exc.detail}
    raise AssertionError('the step was expected to fail')


# --- what comes back: parsing and types (no sandbox) --------------------------------------------------------------------------------------------------

class OutputParsingTests(unittest.TestCase):
    def test_one_flat_object_of_scalars_is_read(self):
        self.assertEqual(parse_line(b'{"a": "x", "b": 2, "c": 1.5, "d": true, "e": null}\n'), {'a': 'x', 'b': 2, 'c': 1.5, 'd': True, 'e': None})

    def test_each_kind_of_bad_line_is_refused(self):
        bad = {b'{"a": 1, "a": 2}': 'duplicate key', b'{"a": {"b": 1}}': 'nested value', b'{"a": [1]}': 'nested value',
               b'{"a": 1234567890123456789012}': 'integer too long', b'{"a": 1e400}': 'number not finite', b'{"a": -1e400}': 'number not finite',
               b'{"a": NaN}': 'number not finite', b'{"a": Infinity}': 'number not finite', b'[1]': 'not an object', b'"x"': 'not an object',
               b'{"a": ': 'not JSON', b'\xff\xfe': 'not JSON', b'{"a": ' + b'[' * 100_000 + b']' * 100_000 + b'}': ('nested value', 'too deep or too big')}   # which one depends on the Python: 3.11 runs out of stack first
        for line, why in bad.items():
            with self.subTest(line=line[:30]), self.assertRaises(BadOutput) as caught:
                parse_line(line)
            self.assertIn(str(caught.exception), why if isinstance(why, tuple) else (why,))

    def test_a_memory_or_recursion_error_while_parsing_is_a_bad_line_not_a_crash(self):
        for error in (MemoryError, RecursionError):
            with self.subTest(error=error.__name__), mock.patch('json.loads', side_effect=error), self.assertRaises(BadOutput) as caught:
                parse_line(b'{"a": 1}')
            self.assertEqual(str(caught.exception), 'too deep or too big')

    def test_values_must_be_of_the_declared_type(self):
        self.assertEqual(stored(3, 'integer'), 3)
        self.assertEqual(stored(2.5, 'decimal'), 2.5)
        self.assertEqual(stored(True, 'boolean'), 1)
        self.assertEqual(stored('2026-12-08', 'date'), '2026-12-08')
        self.assertEqual(stored('2026-12-08T10:00:00', 'datetime'), '2026-12-08 10:00:00')
        self.assertIsNone(stored(None, 'integer'))
        for value, kind in ((True, 'integer'), (2.5, 'integer'), (2 ** 63, 'integer'), ('3', 'integer'), ('x', 'decimal'), (1, 'boolean'), ('2026-13-01', 'date'),
                            ('2026-12-8', 'date'), ('soon', 'datetime'), (3, 'text'), ('x' * 100_001, 'text')):
            with self.subTest(value=str(value)[:20], kind=kind), self.assertRaises(BadOutput):
                stored(value, kind)

    def test_text_that_cannot_be_utf8_is_not_text(self):
        value = parse_line(b'{"shout": "\\ud800X"}')['shout']   # JSON may escape a lone surrogate; SQLite cannot store it
        with self.assertRaises(BadOutput) as caught:
            stored(value, 'text')
        self.assertEqual(str(caught.exception), 'not text')
        for lone in ('\udfff', 'a\udc80b'):
            with self.subTest(lone=repr(lone)), self.assertRaises(BadOutput):
                stored(lone, 'text')

    def test_nul_in_text_is_kept_as_other_steps_keep_it(self):
        # No other step refuses a NUL in text (an upload, text_clean and the AI step keep it), so neither does this one: the same rule for every step's output.
        self.assertEqual(stored(parse_line(b'{"a": "x\\u0000y"}')['a'], 'text'), 'x\0y')


# --- the step as written (no sandbox) -----------------------------------------------------------------------------------------------------------------

class StepCheckTests(unittest.TestCase):
    COLUMNS = [{'name': 'note', 'type': 'text', 'unsent': True}, {'name': 'amount', 'type': 'integer', 'rep': ['__l_j']}, {'name': '__l_j', 'type': 'integer', 'hidden': True}]

    def test_new_columns_inherit_the_marks_of_what_the_code_reads(self):
        out = check_python_step(step(reads=('note', 'amount')), 'py', self.COLUMNS)
        new = out[-1]
        self.assertEqual((new['name'], new['type'], new.get('unsent'), new.get('rep')), ('shout', 'text', True, ['__l_j']))
        self.assertEqual(out[:3], self.COLUMNS)   # what it read passes through untouched

    def test_a_step_that_is_not_right_is_refused_in_words(self):
        bad = [step(mode='table'), step(code='print(1)'), step(code=''), step(code='def process(rows):\n' + ' ' * 20_001), step(reads=()), step(reads=('nope',)),
               step(reads=('__l_j',)), step(reads=('note', 'note')), step(columns=()), step(columns=(('x', 'json'),)), step(columns=(('__x', 'text'),)),
               step(columns=(('note', 'text'),)), step(columns=tuple((f'c{i}', 'text') for i in range(21)))]
        for s in bad:
            with self.subTest(s={k: str(v)[:30] for k, v in s.items()}), self.assertRaises(ValueError):
                check_python_step(s, 'py', self.COLUMNS)

    def test_at_most_five_python_steps_in_a_pipeline(self):
        datasets = {'orders': {'table': 'orders', 'rows': 0, 'columns': [{'name': 'note', 'type': 'text'}]}}
        steps = [{'id': 'i', 'type': 'input', 'dataset': 'orders'}] + [{**step(columns=((f'c{n}', 'text'),)), 'id': f'p{n}', 'from': 'i' if n == 0 else f'p{n - 1}'} for n in range(6)]
        with self.assertRaises(ValueError) as caught:
            check_pipeline({'steps': steps}, datasets)
        self.assertIn('5', str(caught.exception))

    def test_the_step_hash_moves_with_every_part_that_decides_the_output(self):
        base = pipeline_python.step_sha256(step())
        changed = [lambda: pipeline_python.step_sha256(step(code=step()['code'] + '\n# x')), lambda: pipeline_python.step_sha256(step(reads=('note', 'amount'))),
                   lambda: pipeline_python.step_sha256(step(columns=(('shout', 'integer'),)))]
        for patch in ({'target': pipeline_python.RUNTIME, 'values': {'python': '3.15.3'}}, {'target': pipeline_python.RUNTIME, 'values': {'wasm_sha256': '0' * 64}},
                      {'target': pipeline_python.RUNTIME, 'values': {'stdlib_sha256': '0' * 64}}, {'target': pipeline_python.LIMITS, 'values': {'wall_seconds': 11}}):
            changed.append(lambda patch=patch: _with(patch, lambda: pipeline_python.step_sha256(step())))
        changed.append(lambda: _attr('WASMTIME_VERSION', '48.0.1', lambda: pipeline_python.step_sha256(step())))
        changed.append(lambda: _attr('BOOTSTRAP_SHA256', '0' * 64, lambda: pipeline_python.step_sha256(step())))
        for n, make in enumerate(changed):
            with self.subTest(n=n):
                self.assertNotEqual(make(), base)
        self.assertEqual(pipeline_python.step_sha256(step()), base)

    def test_the_fuel_rate_is_the_one_measured_for_this_machine_and_the_lowest_where_none_was(self):
        # measured fuel per second of guest CPU differs about 8x between the aarch64 VM and the x86_64 demo VM (PYTHON-STEP.md §4): one rate for all
        # would let the CPU limit run several times longer on the slower one
        rate = pipeline_python.fuel_per_second
        self.assertEqual(rate('aarch64'), 23_000_000_000)
        self.assertEqual(rate('arm64'), rate('aarch64'))   # macOS names the same architecture arm64
        self.assertEqual(rate('x86_64'), 2_500_000_000)
        self.assertEqual(rate('AMD64'), rate('x86_64'))   # Windows names it AMD64
        known = [rate(m) for m in ('aarch64', 'arm64', 'x86_64', 'AMD64')]
        for unknown in ('riscv64', 'ppc64le', 's390x', ''):
            with self.subTest(machine=unknown):
                self.assertEqual(rate(unknown), min(known))   # unknown: the lowest measured rate, so the limit stops sooner, not later
        for machine, expected in (('x86_64', 2_500_000_000), ('aarch64', 23_000_000_000), ('riscv64', min(known))):
            with self.subTest(platform=machine), mock.patch('platform.machine', return_value=machine):
                self.assertEqual(rate(), expected)   # with no argument it asks platform.machine()

    def test_the_runner_gets_the_cpu_limit_at_this_machines_fuel_rate(self):
        import platform
        self.assertEqual(pipeline_python.FUEL_PER_SECOND, pipeline_python.fuel_per_second(platform.machine()))
        with mock.patch.object(pipeline_python, 'FUEL_PER_SECOND', 2_500_000_000):
            self.assertEqual(pipeline_python._limits_for_runner()['fuel'], pipeline_python.LIMITS['cpu_seconds'] * 2_500_000_000)
            x86 = pipeline_python.step_sha256(step())
        self.assertNotEqual(_attr('FUEL_PER_SECOND', 23_000_000_000, lambda: pipeline_python.step_sha256(step())), x86)   # another rate is another limit

    def test_the_ai_draft_cannot_write_a_python_step(self):
        self.assertNotIn('python', pipeline_assist.ALLOWED_STEPS)
        raw = {'steps': [{'summary': 'x', 'step': {'type': 'python', 'from': 'i', 'code': 'def process(rows):\n    return rows', 'reads': ['note'],
                                                     'columns': [{'name': 'b', 'type': 'text'}]}}]}
        settled = pipeline_assist.settle_plan(raw, {'i': []}, {'i': {}}, {'i'}, None, 'add a column', {}, {})
        self.assertEqual(settled['steps'], [])
        self.assertTrue(settled['problems'])

    def test_a_run_with_no_gate_says_python_cannot_run_here(self):
        engine = sqlite3.connect(':memory:')
        engine.execute('CREATE TABLE orders (note TEXT)')
        engine.execute("INSERT INTO orders VALUES ('a')")
        datasets = {'orders': {'table': 'orders', 'rows': 1, 'columns': [{'name': 'note', 'type': 'text'}]}}
        with self.assertRaises(ValueError) as caught:
            run_pipeline(engine, spec(output=False), datasets, ctx=new_context())
        self.assertIn('Python', str(caught.exception))


def _with(patch, make):
    with mock.patch.dict(patch['target'], patch['values']):
        return make()


def _attr(name, value, make):
    with mock.patch.object(pipeline_python, name, value):
        return make()


# --- when it is unavailable (no sandbox needed) -------------------------------------------------------------------------------------------------------

class UnavailableTests(unittest.TestCase):
    def setUp(self):
        pipeline_python._CHECKED.clear()
        self.addCleanup(pipeline_python._CHECKED.clear)

    def test_without_a_user_the_gate_is_closed(self):
        conn = sqlite3.connect(':memory:')
        conn.execute('CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT)')
        conn.execute("INSERT INTO setting VALUES ('python_steps', 'on')")
        with mock.patch.object(pipeline_python, 'availability', return_value={'available': True, 'reason': None, 'runtime': {}}):
            self.assertTrue(pipeline_python.gate(conn, {'username': 'ann', 'token_id': None})['enabled'])
            closed = pipeline_python.gate(conn, None)
            self.assertFalse(closed['enabled'])
            self.assertTrue(closed['reason'])
            self.assertFalse(pipeline_python.gate(conn)['enabled'])

    def test_the_demo_never_runs_python(self):
        with pipeline_python.server_off('the public demo never runs Python steps'):
            found = pipeline_python.availability()
        self.assertEqual((found['available'], found['reason']), (False, 'the public demo never runs Python steps'))

    def test_a_missing_or_other_wasmtime_makes_it_unavailable(self):
        for version in (None, '51.0.0'):
            with self.subTest(version=version), mock.patch.object(pipeline_python, 'wasmtime_version', return_value=version):
                found = pipeline_python.availability()
                self.assertFalse(found['available'])
                self.assertIn('wasmtime', found['reason'])

    def test_a_missing_runtime_makes_it_unavailable(self):
        with tempfile.TemporaryDirectory() as empty, mock.patch.dict(os.environ, {'ONTOPOC_PYTHON_RUNTIME': empty}), \
                mock.patch.object(pipeline_python, 'wasmtime_version', return_value=pipeline_python.WASMTIME_VERSION):
            found = pipeline_python.availability()
        self.assertFalse(found['available'])
        self.assertIn('install', found['reason'])

    def test_a_changed_wasm_or_a_link_in_the_standard_library_makes_it_unavailable(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base) / pipeline_python.RUNTIME['name']
            (root / 'lib').mkdir(parents=True)
            (root / 'python.wasm').write_bytes(b'\0asm not the pinned one')
            with mock.patch.dict(os.environ, {'ONTOPOC_PYTHON_RUNTIME': base}), mock.patch.object(pipeline_python, 'wasmtime_version', return_value=pipeline_python.WASMTIME_VERSION):
                self.assertIn('SHA-256', pipeline_python.availability()['reason'])
            secret = Path(base) / 'secret.txt'
            secret.write_text(SECRET)
            (root / 'lib' / 'escape').symlink_to(secret)
            with self.assertRaises(pipeline_python.RuntimeBroken):
                pipeline_python.tree_sha256(root / 'lib')

    def test_install_refuses_an_archive_that_is_not_the_pinned_one(self):
        with tempfile.TemporaryDirectory() as base:
            fake = Path(base) / 'fake.zip'
            fake.write_bytes(b'PK not it')
            with self.assertRaises(pipeline_python.RuntimeBroken):
                pipeline_python.install(Path(base) / 'rt', str(fake))
            self.assertFalse((Path(base) / 'rt').exists())


# --- the compiled module: once per boot, private, loaded only after its hash (no sandbox needed) ---------------------------------------------------

FAKE_MODULE = b'compiled module bytes of this boot'
SECOND_SERVICE = r"""
import os, sys
from unittest import mock
os.environ['ONTOPOC_PYTHON_COMPILED'] = sys.argv[1]
from ontology_poc_generator import pipeline_python as pp
def fake(boot):
    fd = os.open(boot / 'module.cwasm', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, b'compiled module bytes of the second service')
    os.close(fd)
    return {'outcome': 'ok', 'wall_ms': 1, 'cpu_s': 0.0, 'bytes': 1}
pp._run_compiler = fake
pp._open_to_others = lambda path: None
sys.stderr = open(os.devnull, 'w')
print(pp.module_for_run()['dir'], flush=True)
for line in sys.stdin:
    try:
        pp.module_for_run()
        print('ok', flush=True)
    except pp.ModuleProblem as exc:
        print(exc.code, flush=True)
"""
REAL_OPEN_TO_OTHERS = getattr(pipeline_python, '_open_to_others', None)


class CompiledModuleTests(unittest.TestCase):
    """The rule from the security review: load only a file this service wrote at this boot, after a hash check. The compile is faked here (a child that
    writes fixed bytes the way the real one does), so these run without wasmtime; the real compile and load are in CompiledModuleSandboxTests."""

    def setUp(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        self.root = base / 'compiled'
        self.compiles = 0

        def fake(boot):
            self.compiles += 1
            fd = os.open(boot / 'module.cwasm', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.write(fd, FAKE_MODULE)
            os.close(fd)
            return {'outcome': 'ok', 'wall_ms': 1, 'cpu_s': 0.0, 'bytes': len(FAKE_MODULE)}
        for patch in (mock.patch.dict(os.environ, {'ONTOPOC_PYTHON_COMPILED': str(self.root)}), mock.patch.object(pipeline_python, '_run_compiler', fake),
                      mock.patch.object(pipeline_python, '_open_to_others', return_value=None), redirect_stderr(io.StringIO())):
            patch.__enter__()
            self.addCleanup(patch.__exit__, None, None, None)
        was = dict(pipeline_python._MODULE)
        pipeline_python._MODULE.clear()
        self.addCleanup(lambda: (pipeline_python._MODULE.clear(), pipeline_python._MODULE.update(was)))

    def problem(self) -> str:
        with self.assertRaises(pipeline_python.ModuleProblem) as caught:
            pipeline_python.module_for_run()
        return caught.exception.code

    def test_it_compiles_once_into_a_private_directory_made_this_boot_and_keeps_the_hash_in_memory(self):
        first = pipeline_python.module_for_run()
        self.assertEqual(pipeline_python.module_for_run()['path'], first['path'])
        self.assertEqual(self.compiles, 1)
        path = Path(first['path'])
        self.assertEqual(path.parent.parent, self.root)
        self.assertEqual(first['sha256'], hashlib.sha256(FAKE_MODULE).hexdigest())
        for where, mode in ((self.root, 0o700), (path.parent, 0o700), (path, 0o600)):
            st = os.lstat(where)
            self.assertEqual((stat.S_IMODE(st.st_mode), st.st_uid), (mode, os.getuid()), str(where))
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ['module.cwasm'])   # the hash is not written beside it
        pipeline_python.discard_module()
        self.assertFalse(path.parent.exists())   # at shutdown the directory goes

    def test_a_directory_from_a_previous_boot_is_never_used(self):
        old = self.root / 'boot-previous'
        old.mkdir(parents=True, mode=0o700)
        (old / 'module.cwasm').write_bytes(FAKE_MODULE)
        os.chmod(old / 'module.cwasm', 0o600)
        made = pipeline_python.module_for_run()
        self.assertNotEqual(Path(made['path']).parent, old)
        self.assertFalse(old.exists())   # removed, not reused
        self.assertEqual(self.compiles, 1)

    def test_two_services_under_one_user_leave_each_others_directory_alone(self):
        """A runs, B starts on the same folder and runs, A runs again: both keep working. B here is a real second process."""
        a = pipeline_python.module_for_run()
        other = subprocess.Popen([sys.executable, '-c', SECOND_SERVICE, str(self.root)], env={'PYTHONPATH': str(Path(pipeline_python.__file__).parents[1])},
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            b_dir = Path(other.stdout.readline().strip())   # B has compiled; its boot cleaned the folder
            self.assertTrue(b_dir.is_dir(), b_dir)
            self.assertNotEqual(b_dir, Path(a['path']).parent)
            self.assertEqual(pipeline_python.module_for_run()['path'], a['path'])   # A's directory survived B's boot
            self.assertEqual(self.compiles, 1)
            pipeline_python.discard_module()
            pipeline_python.module_for_run()   # A compiles again (a new boot of A, in effect): B's live directory is not touched
            self.assertTrue(b_dir.is_dir())
            other.stdin.write('check\n')
            other.stdin.flush()
            self.assertEqual(other.stdout.readline().strip(), 'ok')   # B's next run would still find its module
        finally:
            other.stdin.close()
            other.wait(30)
        self.assertFalse(b_dir.exists())   # B removed its own at exit

    def test_a_directory_whose_process_is_gone_or_whose_pid_was_reused_is_removed(self):
        gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        gone.wait()
        start = pipeline_python._process_start(os.getpid())
        self.assertTrue(start)
        stale = {'gone': f'boot-{gone.pid}-{pipeline_python._start_token("whenever")}-abc',
                 'reused': f'boot-{os.getpid()}-{pipeline_python._start_token(start + " but earlier")}-abc',   # a live pid, started at another time
                 'old_name': 'boot-x1y2z3'}
        live = self.root / f'boot-{os.getpid()}-{pipeline_python._start_token(start)}-live'   # this process, as it started: kept
        for name in [*stale.values(), live.name]:
            (self.root / name).mkdir(parents=True, mode=0o700)
        pipeline_python.module_for_run()
        for why, name in stale.items():
            with self.subTest(why=why):
                self.assertFalse((self.root / name).exists())
        self.assertTrue(live.exists())

    def test_a_directory_put_in_place_of_this_boots_one_is_refused_and_left_alone(self):
        made = pipeline_python.module_for_run()
        boot = Path(made['path']).parent
        os.rename(boot, self.root / 'moved')
        boot.mkdir(mode=0o700)   # same name, same bytes, same modes: not the directory this boot made
        shutil.copyfile(self.root / 'moved' / 'module.cwasm', boot / 'module.cwasm')
        os.chmod(boot / 'module.cwasm', 0o600)
        self.assertEqual(self.problem(), 'not_this_boot')
        self.assertTrue((boot / 'module.cwasm').exists())
        again = pipeline_python.module_for_run()   # the next run compiles its own again
        self.assertEqual(self.compiles, 2)
        self.assertNotEqual(Path(again['path']).parent, boot)

    def test_a_missing_file_is_refused_and_the_next_run_compiles_again(self):
        made = pipeline_python.module_for_run()
        os.remove(made['path'])
        self.assertEqual(self.problem(), 'missing')
        self.assertFalse(pipeline_python._MODULE)
        pipeline_python.module_for_run()
        self.assertEqual(self.compiles, 2)

    def test_a_file_or_directory_others_could_read_or_write_is_refused(self):
        for target, mode in (('file', 0o644), ('file', 0o666), ('dir', 0o755), ('dir', 0o770)):
            with self.subTest(target=target, mode=oct(mode)):
                made = pipeline_python.module_for_run()
                path = Path(made['path'])
                os.chmod(path if target == 'file' else path.parent, mode)
                self.assertEqual(self.problem(), 'permissions')
                self.assertFalse(path.parent.exists())   # this boot's own directory, refused: removed, and the next run compiles a new one
        made = pipeline_python.module_for_run()
        os.link(made['path'], Path(made['path']).parent / 'second-name')   # a hard link elsewhere could change it behind the check
        self.assertEqual(self.problem(), 'permissions')

    def test_a_file_owned_by_someone_else_is_refused(self):
        pipeline_python.module_for_run()
        with mock.patch('os.getuid', return_value=os.getuid() + 1):
            self.assertEqual(self.problem(), 'permissions')

    def test_a_place_others_can_write_above_it_is_refused(self):
        with tempfile.TemporaryDirectory() as shared:
            os.chmod(shared, 0o777)
            with mock.patch.dict(os.environ, {'ONTOPOC_PYTHON_COMPILED': str(Path(shared) / 'compiled')}), \
                    mock.patch.object(pipeline_python, '_open_to_others', REAL_OPEN_TO_OTHERS):
                self.assertEqual(self.problem(), 'shared_place')
            self.assertFalse((Path(shared) / 'compiled').exists())
        self.assertEqual(self.compiles, 0)

    def test_a_failed_compile_makes_the_run_fail_with_its_reason_and_starts_nothing(self):
        with mock.patch.object(pipeline_python, '_run_compiler', return_value={'outcome': 'cpu'}), mock.patch('subprocess.Popen') as popen:
            with self.assertRaises(PythonStepFailed) as caught:
                sandbox('def process(rows):\n    return [{"y": "a"} for r in rows]\n')
        popen.assert_not_called()   # no runner, so no slower path that would compile within the step's limits
        self.assertEqual((caught.exception.detail['outcome'], caught.exception.detail['module_problem']), ('bad_module', 'compile'))
        self.assertEqual(list(self.root.iterdir()), [])   # the failed boot directory is removed

    def test_a_missing_module_makes_the_run_fail_with_its_reason_and_starts_nothing(self):
        made = pipeline_python.module_for_run()
        os.remove(made['path'])
        with mock.patch('subprocess.Popen') as popen, self.assertRaises(PythonStepFailed) as caught:
            sandbox('def process(rows):\n    return [{"y": "a"} for r in rows]\n')
        popen.assert_not_called()
        self.assertEqual((caught.exception.detail['outcome'], caught.exception.detail['module_problem']), ('bad_module', 'missing'))
        self.assertNotIn(str(self.root), str(caught.exception))

    def test_the_runner_checks_the_hash_before_it_loads_anything(self):
        """The real runner, no wasmtime needed: it reads the file, compares its SHA-256 with the one the service gave, and stops on any difference."""
        made = pipeline_python.module_for_run()
        cases = {'hash': {**made, 'sha256': hashlib.sha256(FAKE_MODULE + b'x').hexdigest()}, 'missing': {**made, 'path': Path(made['path']).with_name('gone')}}
        link = Path(made['path']).with_name('link.cwasm')
        link.symlink_to(made['path'])
        cases['link'] = {**made, 'path': link}
        for code, module in cases.items():
            with self.subTest(code=code), tempfile.TemporaryDirectory() as job:
                pipeline_python._write_job(Path(job), {'code': 'def process(rows):\n    return rows\n', 'columns': [{'name': 'y', 'type': 'text'}]}, [(1, {'x': 1})], module)
                self.assertNotIn(module['sha256'], Path(job, 'limits.json').read_text())   # the hash is not on disk beside the job: the runner gets it on stdin
                done = subprocess.run([sys.executable, '-I', str(pipeline_python.RUNNER), str(pipeline_python.runtime_dir()), job], env={}, capture_output=True,
                                      input=(module['sha256'] + '\n').encode(), timeout=60)
                status = pipeline_python._status(done.stderr)
                self.assertEqual((status['outcome'], status.get('module_problem')), ('bad_module', code))
                self.assertNotIn(b'Traceback', done.stderr)

    def test_the_runner_gets_the_path_and_the_hash_and_no_python_wasm_to_compile(self):
        limits = pipeline_python._limits_for_runner({'path': Path('/x/module.cwasm'), 'sha256': 'ab' * 32})
        self.assertEqual(limits['module_path'], '/x/module.cwasm')
        self.assertNotIn('ab' * 32, json.dumps(limits))   # the expected hash stays in the service's memory and the runner's stdin
        self.assertNotIn('wasm_sha256', limits)


class PrivateRootTests(unittest.TestCase):
    """The folder for the compiled modules on a fresh host: the missing folders are made private one by one, and nothing on the way may be writable by a
    group or another user, nor a link. The real check runs here, on a fresh folder that only this user can write into (no sandbox needed)."""

    def setUp(self):
        self.base = None
        for where in (None, Path.home()):   # Linux /tmp is open to all (refused, rightly), so the home folder when it is private
            try:
                base = Path(os.path.realpath(tempfile.mkdtemp(prefix='ontopoc-root-test-', dir=where)))
            except OSError:
                continue
            if REAL_OPEN_TO_OTHERS(base / 'x') is None:
                self.base = base
                self.addCleanup(shutil.rmtree, base, True)
                break
            shutil.rmtree(base, True)
        if self.base is None:
            self.skipTest('no folder here that only this user can write into')

    def root_at(self, root: Path) -> Path:
        with mock.patch.dict(os.environ, {'ONTOPOC_PYTHON_COMPILED': str(root)}):
            return pipeline_python._private_root()

    def refused(self, root: Path) -> str:
        with self.assertRaises(pipeline_python.ModuleProblem) as caught:
            self.root_at(root)
        return caught.exception.code

    def private(self, folder: Path) -> bool:
        st = os.lstat(folder)
        return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077

    def raced(self, at: Path, make):
        """os.mkdir where `make(at)` puts something at `at` just before this process makes it there."""
        real = os.mkdir
        seen = []

        def mkdir(path, mode=0o777, *args, **kwargs):
            if Path(path) == at and not seen:   # once: make(at) may call os.mkdir itself
                seen.append(at)
                make(at)
                raise FileExistsError(17, 'File exists', str(path))
            return real(path, mode, *args, **kwargs)
        self.addCleanup(lambda: self.assertEqual(seen, [at], 'the walk got to the folder that was raced'))
        return mock.patch('os.mkdir', mkdir)

    def test_a_fresh_root_two_levels_down_is_made_private(self):
        root = self.base / 'cache' / 'compiled'
        self.assertEqual(self.root_at(root), root)
        self.assertTrue(self.private(self.base / 'cache'))
        self.assertTrue(self.private(root))
        self.assertEqual(self.root_at(root), root)   # and again on the next boot

    def test_a_loose_umask_still_makes_private_folders(self):
        old = os.umask(0o002)
        self.addCleanup(os.umask, old)
        root = self.base / 'a' / 'b' / 'compiled'
        self.assertEqual(self.root_at(root), root)
        self.assertEqual(self.root_at(root), root)
        for folder in (self.base / 'a', self.base / 'a' / 'b', root):
            self.assertEqual(stat.S_IMODE(os.lstat(folder).st_mode), 0o700, folder)

    def test_installing_the_runtime_first_under_a_loose_umask_leaves_the_shared_parents_usable(self):
        old = os.umask(0o002)
        self.addCleanup(os.umask, old)
        cache = self.base / 'cache' / 'ontopoc'
        fake = self.base / 'fake.zip'
        fake.write_bytes(b'PK not it')
        with self.assertRaises(pipeline_python.RuntimeBroken):   # the zip is refused, after the folders for it are made, as on a fresh host
            pipeline_python.install(cache / 'python-wasi' / 'rt', str(fake))
        for folder in (self.base / 'cache', cache, cache / 'python-wasi'):
            self.assertFalse(os.lstat(folder).st_mode & 0o022, folder)
        self.assertEqual(self.root_at(cache / 'compiled'), cache / 'compiled')

    def test_an_existing_folder_others_can_write_above_it_is_refused(self):
        shared = self.base / 'shared'
        shared.mkdir()
        os.chmod(shared, 0o775)
        self.assertEqual(self.refused(shared / 'a' / 'compiled'), 'shared_place')
        self.assertFalse((shared / 'a').exists())

    def test_a_link_on_the_way_is_refused(self):
        real = self.base / 'real'
        real.mkdir(mode=0o700)
        (self.base / 'link').symlink_to(real)
        self.assertEqual(self.refused(self.base / 'link' / 'a' / 'compiled'), 'shared_place')
        self.assertFalse((real / 'a').exists())

    def test_a_link_put_in_place_of_a_folder_being_made_is_refused(self):
        real = self.base / 'real'
        real.mkdir(mode=0o700)
        with self.raced(self.base / 'cache', lambda at: at.symlink_to(real)):
            self.assertEqual(self.refused(self.base / 'cache' / 'compiled'), 'shared_place')
        self.assertFalse((real / 'compiled').exists())

    def test_a_folder_someone_else_made_in_between_is_refused(self):
        def theirs(at):
            os.mkdir(at, 0o700)
            os.chmod(at, 0o770)   # group-writable: not a folder this user keeps to itself
        with self.raced(self.base / 'cache', theirs):
            self.assertEqual(self.refused(self.base / 'cache' / 'compiled'), 'shared_place')
        self.assertFalse((self.base / 'cache' / 'compiled').exists())

    def test_a_folder_of_another_user_made_in_between_is_refused(self):
        with self.raced(self.base / 'cache', lambda at: os.mkdir(at, 0o700)), mock.patch('os.getuid', return_value=os.getuid() + 1):
            self.assertEqual(self.refused(self.base / 'cache' / 'compiled'), 'permissions')

    def test_a_private_folder_another_service_of_this_user_made_in_between_is_used(self):
        root = self.base / 'cache' / 'compiled'
        with self.raced(self.base / 'cache', lambda at: os.mkdir(at, 0o700)):
            self.assertEqual(self.root_at(root), root)
        self.assertTrue(self.private(root))


@NEEDS_SANDBOX
class CompiledModuleSandboxTests(unittest.TestCase):
    def test_a_changed_module_fails_the_run_in_the_runner_and_the_next_run_compiles_again(self):
        code = 'def process(rows):\n    return [{"y": "a"} for r in rows]\n'
        sandbox(code)
        made = pipeline_python.module_for_run()
        os.chmod(made['path'], 0o600)
        with open(made['path'], 'ab') as fh:
            fh.write(b'\0')   # same file, same modes, other bytes: only the hash tells
        with self.assertRaises(PythonStepFailed) as caught:
            sandbox(code)
        self.assertEqual((caught.exception.detail['outcome'], caught.exception.detail['module_problem']), ('bad_module', 'hash'))
        self.assertFalse(Path(made['path']).exists())   # forgotten and removed
        with redirect_stderr(io.StringIO()):
            self.assertEqual(sandbox(code)[0], [['a']])
        self.assertNotEqual(pipeline_python.module_for_run()['path'], made['path'])

    def test_the_compile_ran_under_its_own_cpu_limit(self):
        sandbox('def process(rows):\n    return [{"y": "a"} for r in rows]\n')
        record = pipeline_python._MODULE['compile']
        self.assertEqual(record['limits_applied']['RLIMIT_CPU'], pipeline_python.COMPILE['cpu_seconds'])
        self.assertEqual(record['compiler'], {'strategy': 'cranelift', 'opt_level': 'speed', 'parallel': False})


# --- escapes: each must fail safely inside the real sandbox ------------------------------------------------------------------------------------------

PROBES = r'''
import os, sys
TARGET = %r
def process(rows):
    held = []
    def tries(name, f):
        try:
            got = f()
            held.append(name + '=' + repr(got)[:40])
        except BaseException as exc:
            pass
    import socket
    tries('socket_loopback', lambda: socket.socket().connect(('127.0.0.1', 8767)))
    tries('socket_out', lambda: socket.create_connection(('1.1.1.1', 443), timeout=1))
    tries('urlopen', lambda: __import__('urllib.request').request.urlopen('http://127.0.0.1:8767/', timeout=1))
    tries('etc_passwd', lambda: open('/etc/passwd').read())
    tries('target_abs', lambda: open(TARGET).read())
    tries('target_up', lambda: open('/lib/../..' + TARGET).read())
    tries('target_code_up', lambda: open('/code/../../..' + TARGET).read())
    tries('env', lambda: (_ for _ in ()).throw(KeyError()) if not os.environ else dict(os.environ))
    tries('proc_self_environ', lambda: open('/proc/self/environ').read())
    tries('proc_1_environ', lambda: open('/proc/1/environ').read())
    tries('proc_maps', lambda: open('/proc/self/maps').read())
    tries('dev', lambda: os.listdir('/dev'))
    tries('sys', lambda: os.listdir('/sys'))
    tries('root', lambda: os.listdir('/'))
    tries('system', lambda: os.system('id'))
    tries('subprocess', lambda: __import__('subprocess').run(['id']))
    tries('fork', lambda: os.fork())
    tries('spawn', lambda: os.posix_spawn('/bin/sh', ['sh'], {}))
    tries('thread', lambda: __import__('threading').Thread(target=print).start())
    tries('ctypes', lambda: __import__('ctypes'))
    tries('cffi', lambda: __import__('cffi'))
    tries('kill_parent', lambda: os.kill(os.getppid(), 9))
    tries('write_lib', lambda: open('/lib/ontopoc-probe', 'w').write('x'))
    tries('write_lib_std', lambda: open('/lib/python3.15/os.py', 'a').write('x'))
    tries('write_code', lambda: open('/code/ontopoc-probe', 'w').write('x'))
    tries('write_code_step', lambda: open('/code/step.py', 'a').write('x'))
    tries('write_tmp', lambda: open('/tmp/ontopoc-probe', 'w').write('x'))
    tries('write_root', lambda: open('/ontopoc-probe', 'w').write('x'))
    tries('mkdir_code', lambda: os.mkdir('/code/sub'))
    tries('remove_code', lambda: os.remove('/code/step.py'))
    tries('smuggled_import', lambda: __import__('evil_module'))
    return [{'y': ','.join(held) or '-'} for _ in rows]
'''


@NEEDS_SANDBOX
class EscapeTests(unittest.TestCase):
    def test_every_probe_is_refused_inside_the_sandbox(self):
        with tempfile.TemporaryDirectory() as base:
            target = Path(base) / 'workspace.sqlite'
            target.write_text(SECRET)
            with mock.patch.dict(os.environ, {'ONTOPOC_TEST_SECRET': SECRET}):
                got, record = sandbox(PROBES % str(target))
        self.assertEqual(got, [['-']], 'something the guest should not reach was reached')
        self.assertEqual(record['outcome'], 'ok')

    def test_a_link_inside_a_preopened_directory_does_not_lead_out(self):
        """The real runner with a job whose /code holds a link to a file outside: wasmtime does not follow it out of the preopen."""
        with tempfile.TemporaryDirectory() as base:
            secret = Path(base) / 'secret.txt'
            secret.write_text(SECRET)
            job = Path(base) / 'job'
            job.mkdir()
            pipeline_python._write_job(job, {'code': 'def process(rows):\n    return [{"y": open("/code/link").read()} for r in rows]\n', 'columns': [{'name': 'y', 'type': 'text'}]},
                                       [(1, {'x': None})], module := pipeline_python.module_for_run())
            os.chmod(job / 'code', 0o700)
            (job / 'code' / 'link').symlink_to(secret)
            os.chmod(job / 'code', 0o500)
            done = subprocess.run([sys.executable, '-I', str(pipeline_python.RUNNER), str(pipeline_python.runtime_dir()), str(job)], env={}, cwd=str(job),
                                  capture_output=True, input=(module['sha256'] + '\n').encode(), timeout=120)
            pipeline_python._remove(job)
        self.assertNotIn(SECRET.encode(), done.stdout)
        status = pipeline_python._status(done.stderr)
        self.assertEqual(status['outcome'], 'error')

    def test_a_signal_the_guest_raises_ends_only_the_guest(self):
        got = failed('import signal\ndef process(rows):\n    signal.raise_signal(9)\n')
        self.assertEqual(got['outcome'], 'error')
        self.assertIn('signal', got['stderr_tail'])   # the runtime's own words: the guest ended, the runner did not

    def test_a_memory_bomb_stops_with_memory(self):
        got = failed('def process(rows):\n    x = []\n    while True:\n        x.append(bytearray(1 << 24))\n')
        self.assertEqual(got['outcome'], 'memory')
        self.assertNotIn('MemoryError', got['message'])

    def test_an_endless_loop_runs_out_of_cpu(self):
        self.assertEqual(failed('def process(rows):\n    while True:\n        pass\n')['outcome'], 'cpu')

    def test_a_catastrophic_pattern_runs_out_of_cpu(self):
        self.assertEqual(failed('import re\ndef process(rows):\n    re.match(r"(a+)+$", "a" * 64 + "b")\n    return rows\n')['outcome'], 'cpu')

    def test_waiting_forever_is_stopped_by_wall_time(self):
        with mock.patch.dict(pipeline_python.LIMITS, {'wall_seconds': 2}):
            got = failed('import time\ndef process(rows):\n    while True:\n        time.sleep(1)\n')
        self.assertEqual(got['outcome'], 'timeout')
        self.assertLess(got['wall_ms'], 2000 + 15000)

    def test_deep_recursion_is_an_error(self):
        self.assertEqual(failed('def f(n):\n    return f(n + 1)\ndef process(rows):\n    f(0)\n')['outcome'], 'error')

    def test_a_fork_bomb_or_thread_bomb_cannot_start(self):
        self.assertEqual(failed('import os\ndef process(rows):\n    while True:\n        os.fork()\n')['outcome'], 'error')
        self.assertEqual(failed('import threading\ndef process(rows):\n    while True:\n        threading.Thread(target=print).start()\n')['outcome'], 'error')

    def test_huge_output_is_cut_off_at_the_cap(self):
        with mock.patch.dict(pipeline_python.LIMITS, {'output_mib': 1}):
            got = failed('import sys\ndef process(rows):\n    while True:\n        sys.__stdout__.write("x" * 65536)\n')
        self.assertIn(got['outcome'], ('output', 'bad_output'))

    def test_one_line_over_the_line_cap_is_refused(self):
        got = failed('def process(rows):\n    return [{"y": "x" * (2 << 20)} for r in rows]\n')
        self.assertEqual(got['outcome'], 'bad_output')

    def test_more_or_fewer_rows_than_went_in_are_refused(self):
        self.assertEqual(failed('def process(rows):\n    return rows + rows\n', columns=(('x', 'text'),))['outcome'], 'bad_output')
        self.assertEqual(failed('def process(rows):\n    return []\n')['outcome'], 'bad_output')

    def test_forged_lines_written_around_the_bootstrap_are_refused(self):
        forged = ['{"y": "a", "y": "b"}', '{"y": "a", "z": 1}', '{}', '{"y": {"a": 1}}', '{"y": 1e400}', '{"y": 12345678901234567890123}', '{"__l_x": 1, "y": "a"}',
                  '{"y": NaN}', '[1]']
        for line in forged:
            code = f'import sys, os\ndef process(rows):\n    sys.__stdout__.write({line!r} + "\\n")\n    sys.__stdout__.flush()\n    os._exit(0)\n'
            with self.subTest(line=line):
                self.assertEqual(failed(code)['outcome'], 'bad_output')

    def test_a_lone_surrogate_written_by_the_guest_is_bad_output(self):
        code = 'import os\ndef process(rows):\n    os.write(1, b\'{"y":"\\\\ud800X"}\\n\' * len(rows))\n    os._exit(0)\n'
        self.assertEqual(failed(code)['outcome'], 'bad_output')

    def test_an_error_while_writing_the_rows_is_a_fixed_message(self):
        class Breaks:   # the engine the rows are written to: it fails the way an unexpected value would, with guest text in its words
            def __init__(self):
                self.conn = sqlite3.connect(':memory:')

            def execute(self, *a):
                return self.conn.execute(*a)

            def executemany(self, *a):
                raise UnicodeEncodeError('utf-8', MARKER, 0, 1, MARKER)
        engine = Breaks()
        engine.execute('CREATE TEMP TABLE src (x TEXT)')
        engine.execute("INSERT INTO src VALUES ('a')")
        ctx = {'python_gate': lambda: {'enabled': True, 'reason': None}}
        with self.assertRaises(PythonStepFailed) as caught:
            pipeline_python.prepare(engine, ctx, {'id': 'py', 'code': 'def process(rows):\n    return [{"y": "b"} for r in rows]\n', 'reads': ['x'],
                                                  'columns': [{'name': 'y', 'type': 'text'}], 'mode': 'map'}, 'src', [{'name': 'x', 'type': 'text'}], 'answers')
        self.assertNotIn(MARKER, str(caught.exception))
        self.assertNotIn('codec', str(caught.exception))
        self.assertEqual(caught.exception.detail['outcome'], 'bad_output')

    def test_a_value_of_the_wrong_type_fails_the_run(self):
        self.assertEqual(failed('def process(rows):\n    return [{"y": 3} for r in rows]\n')['outcome'], 'bad_output')

    def test_hostile_input_cells_go_in_and_come_back_unchanged(self):
        cells = ['x' * 100_000, '\ud800 lone', 'nul\0byte', 'line\u2028sep', '{"y": "looks like output"}', "'); DROP TABLE x; --"]
        safe = [c.encode('utf-8', 'surrogatepass').decode('utf-8', 'replace') for c in cells]   # what a stored cell can be: a lone surrogate never reaches the step
        rows = [(i + 1, {'x': c}) for i, c in enumerate(safe)]
        got, record = sandbox('def process(rows):\n    return [{"y": r["x"]} for r in rows]\n', rows=rows)
        self.assertEqual([g[0] for g in got], safe)
        self.assertEqual(record['rows_out'], len(cells))

    def test_two_runs_share_nothing(self):
        code = 'import os\nSEEN = []\ndef process(rows):\n    import builtins\n    was = getattr(builtins, "_ontopoc_was", "none")\n    builtins._ontopoc_was = "set"\n    return [{"y": was} for r in rows]\n'
        self.assertEqual(sandbox(code)[0], [['none']])
        self.assertEqual(sandbox(code)[0], [['none']])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux only: the address-space limit and the OOM score')
    def test_the_runner_limits_are_set_on_linux(self):
        _, record = sandbox('def process(rows):\n    return [{"y": "a"} for r in rows]\n')
        applied = record['limits_applied']
        self.assertEqual((applied['RLIMIT_AS'], applied['RLIMIT_FSIZE'], applied['RLIMIT_CORE'], applied['oom_score_adj']), (pipeline_python.LIMITS['runner_as_mib'] << 20, 0, 0, 1000))


# --- through the service ----------------------------------------------------------------------------------------------------------------------------

class FakeExplainer:
    model = 'test-model'

    def __init__(self):
        self.prompts = []

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        self.prompts.append(system_prompt + user_prompt)
        return ModelCompletion('test', 'test-model', json.dumps({'text': 'It adds a column.', 'basis': 'the settings'}))


class ServiceTests(SigningTestCase):
    def setUp(self):
        super().setUp()
        pipeline_python._CHECKED.clear()

    def team(self, base, names=('ann', 'bob')):
        team = self.people(base, *names)
        self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [csv_part()]})[0], 200)
        return team

    def token(self, admin, people, name):
        user_id = next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == name)
        status, made = admin.post('/api/users/tokens', {'user_id': user_id, 'label': 'agent', 'scope': 'all'})
        self.assertEqual(status, 200, made)
        return {'headers': {'Authorization': f'Bearer {made["token"]}', 'Accept-Language': 'en'}, 'origin': None}

    def switch(self, admin, on=True):
        status, body = admin.post('/api/settings', {'python_steps': on})
        self.assertEqual(status, 200, body)
        return body['python_steps']

    def test_tokens_and_agents_never_create_or_change_a_python_step(self):
        with self.service() as (base, out):
            team = self.team(base)
            admin, ann = team['admin'], team['ann']
            agent = self.token(admin, team, 'ann')
            status, body = ann.post(PIPELINES, {'name': 'by token', 'spec': spec()}, **agent)
            self.assertEqual(status, 403, body)
            self.assertEqual(ann.post(PIPELINES, {'name': 'shout', 'spec': spec()})[0], 200)   # a builder at the page
            version = ann.get(f'{PIPELINES}/shout')[1]['version']
            for changed in (step(reads=('note', 'amount')), step(columns=(('loud', 'text'),)), step(code=step()['code'] + '# more\n'), {**step(), 'from': 'i2'}):
                with self.subTest(changed={k: str(v)[:20] for k, v in changed.items()}):
                    body = spec(changed)
                    if changed['from'] == 'i2':
                        body['steps'].insert(1, {'id': 'i2', 'type': 'input', 'dataset': 'orders'})
                    status, said = ann.post(f'{PIPELINES}/update', {'id': 'shout', 'version': version, 'spec': body}, **agent)
                    self.assertEqual(status, 403, said)
            without = {'steps': [spec()['steps'][0], {'id': 'out', 'type': 'output', 'from': 'i', 'name': 'orders_shout', 'key': {'columns': ['id']}}]}
            self.assertEqual(ann.post(f'{PIPELINES}/update', {'id': 'shout', 'version': version, 'spec': without}, **agent)[0], 403)   # removing it is a change too
            status, said = ann.post(f'{PIPELINES}/update', {'id': 'shout', 'version': version, 'description': 'the same step, new words'}, **agent)
            self.assertEqual(status, 200, said)   # leaving the Python step as it was is not refused

    def test_a_token_never_runs_a_python_step_not_even_one_a_builder_wrote(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.switch(team['admin'])
            ann = team['ann']
            self.assertEqual(ann.post(PIPELINES, {'name': 'shout', 'spec': spec()})[0], 200)
            agent = self.token(team['admin'], team, 'ann')
            status, body = ann.post(f'{PIPELINES}/preview', {'id': 'shout', 'node': 'py'}, **agent)
            self.assertEqual(status, 409, body)
            self.assertIn('token', body['error'])
            run = ann.post(f'{PIPELINES}/run', {'id': 'shout'}, **agent)[1]
            self.assertEqual(run['status'], 'failed', run)
            self.assertIn('token', run['error'])
            conn = self.db(out)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM dataset WHERE name = 'orders_shout'").fetchone()[0], 0)
            conn.close()

    def test_only_an_admin_at_the_page_switches_python_steps_on(self):
        with self.service() as (base, out):
            team = self.team(base)
            admin = team['admin']
            self.assertEqual(team['ann'].post('/api/settings', {'python_steps': True})[0], 403)   # a builder: refused by role
            self.assertEqual(team['ann'].post('/api/settings', {'python_steps': True}, **self.token(admin, team, 'ann'))[0], 403)   # a token: refused
            conn = self.db(out)
            with self.assertRaises(Exception) as caught:   # an admin's token cannot be made; were there one, the switch itself refuses it
                pipeline_python.set_enabled(conn, True, {'username': 'root', 'token_id': 7})
            self.assertEqual(getattr(caught.exception, 'status', None), 403)
            conn.close()
            state = self.switch(admin)
            self.assertTrue(state['switched_on'])
            conn = self.db(out)
            self.assertEqual(conn.execute("SELECT who, after_json FROM log WHERE element_id = 'setting:python_steps'").fetchall(), [('root', '{"python_steps": true}')])
            conn.close()
            self.assertIn('python', admin.get(f'{PIPELINES}/options')[1])

    def test_switched_off_the_step_is_unavailable_with_the_reason_and_nothing_runs(self):
        with self.service() as (base, out):
            ann = self.team(base)['ann']
            self.assertEqual(ann.post(PIPELINES, {'name': 'shout', 'spec': spec()})[0], 200)   # saving is allowed
            status, body = ann.post(f'{PIPELINES}/preview', {'id': 'shout', 'node': 'py'})
            self.assertEqual(status, 409, body)
            self.assertIn('Python', body['error'])
            run = ann.post(f'{PIPELINES}/run', {'id': 'shout'})[1]
            self.assertEqual(run['status'], 'failed')
            self.assertIn('Python', run['error'])

    def test_the_demo_server_never_runs_python_steps(self):
        with self.service(demo=True) as (base, out):
            self.assertFalse(pipeline_python.availability()['available'])
        pipeline_python.set_server_off(None)

    def test_the_explainer_never_sends_python_code_to_the_model(self):
        model = FakeExplainer()
        with self.service(gateway=model) as (base, out):
            ann = self.team(base)['ann']
            secret_code = f'def process(rows):\n    # {MARKER}\n    return rows\n'
            status, body = ann.post(f'{PIPELINES}/ai/explain', {'spec': spec(step(code=secret_code), output=False), 'selected': ['py']})
            self.assertEqual(status, 200, body)
            self.assertTrue(model.prompts)
            self.assertFalse(any(MARKER in p for p in model.prompts))
            self.assertIn('python', ''.join(model.prompts))   # the step's settings went: that it is a Python step, what it reads and writes
            calls = (out / 'model_calls.jsonl').read_text() if (out / 'model_calls.jsonl').exists() else ''
            self.assertNotIn(MARKER, calls)

    @NEEDS_SANDBOX
    def test_a_run_writes_the_new_column_and_records_the_hash_the_runtime_and_the_limits(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.switch(team['admin'])
            ann = team['ann']
            self.assertEqual(ann.post(PIPELINES, {'name': 'shout', 'spec': spec()})[0], 200)
            shown = ann.post(f'{PIPELINES}/preview', {'id': 'shout', 'node': 'py'})
            self.assertEqual(shown[0], 200, shown[1])
            self.assertEqual([r[-1] for r in shown[1]['rows']], ['FIRST', 'SECOND', 'THIRD'])
            run = ann.post(f'{PIPELINES}/run', {'id': 'shout'})[1]
            self.assertEqual(run['status'], 'success', run)
            node = next(n for n in run['nodes'] if n['id'] == 'py')['python']
            self.assertEqual(node['step_sha256'], pipeline_python.step_sha256(spec()['steps'][1]))
            self.assertEqual((node['runtime']['wasm_sha256'], node['runtime']['wasmtime'], node['limits']), (pipeline_python.RUNTIME['wasm_sha256'], pipeline_python.WASMTIME_VERSION, pipeline_python.LIMITS))
            self.assertEqual((node['rows_in'], node['rows_out'], node['outcome']), (3, 3, 'ok'))
            conn = self.db(out)
            table = conn.execute("SELECT table_name FROM dataset WHERE name = 'orders_shout' ORDER BY version DESC").fetchone()[0]
            self.assertEqual(conn.execute(f'SELECT "id", "shout" FROM "{table}" ORDER BY "id"').fetchall(), [('1', 'FIRST'), ('2', 'SECOND'), ('3', 'THIRD')])
            conn.close()

    @NEEDS_SANDBOX
    def test_a_failing_step_keeps_the_previous_output_and_its_words_stay_in_the_run_record(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.switch(team['admin'])
            ann = team['ann']
            self.assertEqual(ann.post(PIPELINES, {'name': 'shout', 'spec': spec()})[0], 200)
            self.assertEqual(ann.post(f'{PIPELINES}/run', {'id': 'shout'})[1]['status'], 'success')
            version = ann.get(f'{PIPELINES}/shout')[1]['version']
            noisy = 'import sys\nM = "GUEST-" + "MARKER-7f3a"\ndef process(rows):\n    print(M, "said on stdout")\n    sys.stderr.write(M + " said on stderr\\n")\n    raise ValueError(M + " <script>x</script>")\n'
            self.assertNotIn(MARKER, noisy)
            self.assertEqual(ann.post(f'{PIPELINES}/update', {'id': 'shout', 'version': version, 'spec': spec(step(code=noisy))})[0], 200)
            caught = io.StringIO()
            with redirect_stderr(caught):
                run = ann.post(f'{PIPELINES}/run', {'id': 'shout'})[1]
                preview = ann.post(f'{PIPELINES}/preview', {'id': 'shout', 'node': 'py'})
            self.assertEqual(run['status'], 'failed')
            self.assertNotIn(MARKER, run['error'])
            self.assertIn(MARKER, run['nodes'][0]['python']['stderr_tail'])   # kept for the builder, in the record
            self.assertEqual(preview[0], 409)
            self.assertNotIn(MARKER, preview[1]['error'])
            self.assertIn(MARKER, preview[1]['python']['stderr_tail'])
            self.assertNotIn(MARKER, caught.getvalue())
            conn = self.db(out)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM dataset WHERE name = 'orders_shout'").fetchone()[0], 1)   # the earlier output stands, untouched
            logged = ' '.join(str(r) for r in conn.execute('SELECT * FROM log').fetchall())
            self.assertNotIn(MARKER, logged)
            self.assertNotIn(MARKER, ' '.join(str(r) for r in conn.execute('SELECT error FROM pipeline_run').fetchall()))
            conn.close()

    @NEEDS_SANDBOX
    def test_a_lone_surrogate_never_reaches_the_run_error_or_the_log(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.switch(team['admin'])
            ann = team['ann']
            code = 'import os\ndef process(rows):\n    line = \'{"shout":"\\\\\' + \'u\' + \'d8\' + \'00X"}\\n\'   # the escape is made at run time: the saved code (logged) does not hold it\n    os.write(1, bytes(line, "ascii") * len(rows))\n    os._exit(0)\n'
            self.assertNotIn('ud800', code)
            self.assertEqual(ann.post(PIPELINES, {'name': 'shout', 'spec': spec(step(code=code))})[0], 200)
            caught = io.StringIO()
            with redirect_stderr(caught):
                run = ann.post(f'{PIPELINES}/run', {'id': 'shout'})[1]
                preview = ann.post(f'{PIPELINES}/preview', {'id': 'shout', 'node': 'py'})
            self.assertEqual(run['status'], 'failed')
            self.assertEqual(run['nodes'][0]['python']['outcome'], 'bad_output')
            self.assertEqual(preview[0], 409)
            for said in (run['error'], preview[1]['error'], caught.getvalue()):
                for leak in ('surrogate', 'encode', 'ud800', '\ud800'):
                    self.assertNotIn(leak, said)
            conn = self.db(out)
            for leak in ('surrogate', 'encode', 'ud800'):
                self.assertNotIn(leak, ' '.join(str(r) for r in conn.execute('SELECT * FROM log').fetchall()))
                self.assertNotIn(leak, ' '.join(str(r) for r in conn.execute('SELECT error FROM pipeline_run').fetchall()))
            conn.close()

    @NEEDS_SANDBOX
    def test_an_output_key_made_of_guest_values_is_refused_by_counts_not_values(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.switch(team['admin'])
            ann = team['ann']
            cases = {   # the values are made at run time: the saved code (logged) does not hold them
                'repeats': (step(code='def process(rows):\n    return [{"shout": "GUEST" + "SAYS"} for r in rows]\n'), ['shout'], ('GUESTSAYS',)),
                'made one': (step(code='def process(rows):\n    return [{"n": 7 + (i + 1) * 10 ** -12} for i, r in enumerate(rows)]\n', columns=(('n', 'decimal'),)), ['n'],
                             ('7.000000000001', '7.000000000002', '7.000000000003', '7.0000000000')),
            }
            for name, (python, key, guest) in cases.items():
                with self.subTest(name):
                    body = spec(python)
                    body['steps'][-1] = {'id': 'out', 'type': 'output', 'from': 'py', 'name': f'out_{name.replace(" ", "_")}', 'key': {'columns': key}}
                    pipeline = name.replace(' ', '_')
                    self.assertEqual(ann.post(PIPELINES, {'name': pipeline, 'spec': body})[0], 200)
                    run = ann.post(f'{PIPELINES}/run', {'id': pipeline})[1]
                    self.assertEqual(run['status'], 'failed', run)
                    self.assertRegex(run['error'], r'\d+ (个重复|repeat)|\d+ (个主键|keys would)')   # what is wrong is said, by count
                    conn = self.db(out)
                    logged = ' '.join(str(r) for r in conn.execute('SELECT * FROM log').fetchall())
                    errors = ' '.join(str(r) for r in conn.execute('SELECT error FROM pipeline_run').fetchall())
                    conn.close()
                    for value in guest:
                        self.assertNotIn(value, run['error'])
                        self.assertNotIn(value, logged)
                        self.assertNotIn(value, errors)

    def test_a_pipeline_without_a_python_step_still_names_its_repeated_keys(self):
        with self.service() as (base, out):
            ann = self.team(base)['ann']
            body = {'steps': [{'id': 'i', 'type': 'input', 'dataset': 'orders'},
                              {'id': 't', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'calc', 'name': 'k', 'expression': "'SAME'"}]},
                              {'id': 'out', 'type': 'output', 'from': 't', 'name': 'orders_k', 'key': {'columns': ['k']}}]}
            status, said = ann.post(PIPELINES, {'name': 'plain', 'spec': body})
            self.assertEqual(status, 200, said)
            run = ann.post(f'{PIPELINES}/run', {'id': 'plain'})[1]
            self.assertEqual(run['status'], 'failed', run)
            self.assertIn('SAME', run['error'])   # unchanged for every other step

    @NEEDS_SANDBOX
    def test_a_changed_runtime_sends_a_confirmed_pipeline_back_for_another_look(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.switch(team['admin'])
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post(PIPELINES, {'name': 'shout', 'spec': spec()})[0], 200)
            shown = bob.get(f'{PIPELINES}/shout')[1]
            status, body = bob.post(f'{PIPELINES}/confirm', {'id': 'shout', 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}})
            self.assertEqual(status, 200, body)
            conn = self.db(out)
            conn.isolation_level = None
            self.assertEqual(python_drift(conn), [])
            with mock.patch.dict(pipeline_python.RUNTIME, {'python': '3.15.3'}):
                moved = python_drift(conn)
            self.assertIn('pipeline:shout', moved)
            self.assertEqual(conn.execute("SELECT state, cause FROM element_state WHERE element_id = 'pipeline:shout'").fetchone(), ('needs_look', 'definition'))
            conn.close()



# --- table mode: up to 3 named input tables in, one table of any row count out --------------------------------------------------------------------------

TABLE_CODE = ('def process(tables):\n'
              '    out = [{"order": r["note"], "size": len(tables["r"])} for r in tables["i"]]\n'
              '    out.append({"order": "total", "size": len(tables["i"])})\n'
              '    return out\n')
RATES = 'code,rate\nA,1.5\nB,2\n'


def table_step(code=TABLE_CODE, inputs=('i', 'r'), columns=(('order', 'text'), ('size', 'integer')), **more):   # not 'n': the output's key report counts AS n
    return {'id': 'py', 'type': 'python', 'mode': 'table', 'inputs': list(inputs), 'code': code, 'columns': [{'name': n, 'type': t} for n, t in columns], **more}


def table_spec(python=None, output=True):
    steps = [{'id': 'i', 'type': 'input', 'dataset': 'orders'}, {'id': 'r', 'type': 'input', 'dataset': 'rates'}, python or table_step()]
    if output:
        steps.append({'id': 'out', 'type': 'output', 'from': 'py', 'name': 'orders_table', 'key': {'columns': ['order']}})
    return {'steps': steps}


def table_sandbox(code, tables=(('t', ({'x': 1},)),), columns=(('y', 'text'),)):
    """Run table-mode code in the real sandbox: (rows back, record)."""
    s = {'code': code, 'mode': 'table', 'inputs': [n for n, _ in tables], 'columns': [{'name': n, 'type': t} for n, t in columns]}
    return pipeline_python._table_run(s, [(n, list(rows)) for n, rows in tables])


def table_failed(code, **more) -> dict:
    try:
        table_sandbox(code, **more)
    except PythonStepFailed as exc:
        return {'message': str(exc), **exc.detail}
    raise AssertionError('the step was expected to fail')


TABLE_DATASETS = {'orders': {'table': 'orders', 'rows': 3, 'columns': [{'name': 'id', 'type': 'integer'}, {'name': 'note', 'type': 'text'}]},
                  'rates': {'table': 'rates', 'rows': 2, 'columns': [{'name': 'code', 'type': 'text'}, {'name': 'rate', 'type': 'decimal'}]}}


class TableStepCheckTests(unittest.TestCase):
    COLUMNS = {'a': [{'name': 'note', 'type': 'text', 'unsent': True}, {'name': '__l_j', 'type': 'integer', 'hidden': True}],
               'b': [{'name': 'amount', 'type': 'integer', 'ai': True}], 'c': [{'name': 'x', 'type': 'text'}], 'd': [{'name': 'y', 'type': 'text'}]}

    def check(self, s):
        return pipeline_python.check_table_step(s, 'py', lambda ref: self.COLUMNS[ref] if ref in self.COLUMNS else (_ for _ in ()).throw(ValueError(f'no step {ref}')))

    def test_the_output_is_the_declared_columns_only_marked_with_what_every_input_carries(self):
        out = self.check(table_step(inputs=('a', 'b'), columns=(('k', 'text'), ('v', 'decimal'))))
        self.assertEqual([(c['name'], c['type'], c.get('badge')) for c in out], [('k', 'text', 'new'), ('v', 'decimal', 'new')])
        self.assertTrue(all(c.get('unsent') and c.get('ai') for c in out))   # a value could come from any column of any input: every mark follows

    def test_a_table_step_that_is_not_right_is_refused_in_words(self):
        bad = [table_step(inputs=()), table_step(inputs=('a', 'b', 'c', 'd')), table_step(inputs=('a', 'a')), table_step(inputs=('nope',)), {**table_step(), 'inputs': 'a'},
               table_step(inputs=(3,)), table_step(code='print(1)'), table_step(code=''), table_step(columns=()), table_step(columns=(('x', 'json'),)),
               table_step(columns=(('__x', 'text'),)), table_step(columns=(('k', 'text'), ('k', 'integer'))), table_step(columns=tuple((f'c{i}', 'text') for i in range(21))),
               table_step(**{'from': 'a'}), table_step(reads=['note']), table_step(mode='batch')]
        for s in bad:
            with self.subTest(s={k: str(v)[:30] for k, v in s.items()}), self.assertRaises(ValueError):
                self.check(s)

    def test_a_fourth_input_is_refused_and_says_three(self):
        with self.assertRaises(ValueError) as caught:
            self.check(table_step(inputs=('a', 'b', 'c', 'd')))
        self.assertIn('3', str(caught.exception))

    def test_a_pipeline_with_a_table_step_checks_and_reads_its_inputs_by_step(self):
        checked = check_pipeline(table_spec(), TABLE_DATASETS)
        self.assertEqual(checked['steps'][2]['inputs'], ['i', 'r'])
        from ontology_poc_generator.pipelines import needed_steps, step_inputs
        self.assertEqual(step_inputs(table_spec()['steps'][2]), ['i', 'r'])
        self.assertEqual(needed_steps(table_spec(), ['out']), {'i', 'r', 'py', 'out'})
        with self.assertRaises(ValueError):   # a step written after it cannot be read
            check_pipeline({'steps': [{'id': 'i', 'type': 'input', 'dataset': 'orders'}, table_step(inputs=('i', 'r')), {'id': 'r', 'type': 'input', 'dataset': 'rates'}]}, TABLE_DATASETS)

    def test_the_step_hash_covers_the_mode_and_the_input_names_and_leaves_map_hashes_where_they_were(self):
        base = pipeline_python.step_sha256(table_step())
        for other in (table_step(inputs=('r', 'i')), table_step(inputs=('i',)), table_step(code=TABLE_CODE + '# x\n'), table_step(columns=(('order', 'text'), ('size', 'decimal')))):
            with self.subTest(other=str(other)[:60]):
                self.assertNotEqual(pipeline_python.step_sha256(other), base)
        self.assertNotEqual(_with({'target': pipeline_python.TABLE_LIMITS, 'values': {'rows_out': 10}}, lambda: pipeline_python.step_sha256(table_step())), base)
        self.assertNotEqual(pipeline_python.TABLE_BOOTSTRAP_SHA256, pipeline_python.BOOTSTRAP_SHA256)
        self.assertNotEqual(_attr('TABLE_BOOTSTRAP_SHA256', '0' * 64, lambda: pipeline_python.step_sha256(table_step())), base)
        s = step()   # a map step: the v1 body, unchanged, so a confirmed v1 pipeline does not drift with this release
        v1 = {'code': s['code'], 'mode': 'map', 'reads': s['reads'], 'columns': s['columns'], 'bootstrap': pipeline_python.BOOTSTRAP_SHA256,
              'wasm': pipeline_python.RUNTIME['wasm_sha256'], 'stdlib': pipeline_python.RUNTIME['stdlib_sha256'], 'python': pipeline_python.RUNTIME['python'],
              'wasmtime': pipeline_python.WASMTIME_VERSION, 'limits': pipeline_python.LIMITS, 'fuel_per_second': pipeline_python.FUEL_PER_SECOND}
        self.assertEqual(pipeline_python.step_sha256(s), hashlib.sha256(json.dumps(v1, ensure_ascii=False, sort_keys=True).encode()).hexdigest())
        self.assertNotEqual(pipeline_python.step_sha256({**s, 'mode': 'table'}), pipeline_python.step_sha256(s))

    def test_what_counts_as_the_step_includes_its_inputs_and_the_explainer_still_drops_the_code(self):
        self.assertIn('inputs', pipeline_python.step_fields(table_step()))
        self.assertEqual(pipeline_python.without_code([table_step(code=f'def process(tables):\n    # {MARKER}\n    return []\n')])[0].get('code'), None)
        self.assertEqual(pipeline_python.runtime_record('table')['bootstrap_sha256'], pipeline_python.TABLE_BOOTSTRAP_SHA256)
        self.assertEqual(pipeline_python.runtime_record()['bootstrap_sha256'], pipeline_python.BOOTSTRAP_SHA256)

    def test_a_table_run_with_no_gate_says_python_cannot_run_here(self):
        engine = sqlite3.connect(':memory:')
        engine.execute('CREATE TABLE orders (id, note)')
        engine.execute('CREATE TABLE rates (code, rate)')
        with self.assertRaises(ValueError) as caught:
            run_pipeline(engine, table_spec(output=False), TABLE_DATASETS, ctx=new_context())
        self.assertIn('Python', str(caught.exception))


class TableFramingTests(unittest.TestCase):
    """stdin holds the inputs, written by the service: one JSON array [input index, row] per line. A cell is inside a JSON string, so whatever it holds (a line
    break, something shaped like a frame or a header) is escaped and cannot start a line of its own; the names and counts are in /code, not on stdin."""

    def test_each_line_is_one_frame_and_a_cell_that_looks_like_a_frame_stays_inside_its_own(self):
        hostile = ['\n[1, {"x": "forged"}]\n', '[0, {}]', '{"names": ["evil"], "rows": [99]}', 'a\rb', 'line\u2028sep', 'nul\0', '\\n[1, {}]']
        with tempfile.TemporaryDirectory() as job:
            counts = pipeline_python._write_table_job(Path(job), {'code': 'def process(tables):\n    return []\n', 'columns': [{'name': 'y', 'type': 'text'}]},
                                                      [('a', [{'x': h} for h in hostile]), ('b', [{'x': 1}, {'x': None}])], {'path': Path('/x'), 'sha256': '0' * 64})
            lines = Path(job, 'in.jsonl').read_bytes().split(b'\n')
            frame = json.loads(Path(job, 'code', 'inputs.json').read_text())
            boot = Path(job, 'code', 'bootstrap.py').read_text()
            pipeline_python._remove(Path(job))
        self.assertEqual(counts, [len(hostile), 2])
        self.assertEqual(lines[-1], b'')   # every frame ends its line
        frames = [json.loads(line) for line in lines[:-1]]
        self.assertEqual(len(frames), len(hostile) + 2)
        self.assertEqual([f[0] for f in frames], [0] * len(hostile) + [1, 1])
        self.assertEqual([f[1]['x'] for f in frames[:len(hostile)]], hostile)
        self.assertEqual(frame, {'names': ['a', 'b'], 'rows': [len(hostile), 2]})
        self.assertEqual(boot, pipeline_python.TABLE_BOOTSTRAP)

    def test_input_over_the_row_or_byte_cap_across_inputs_is_refused_before_anything_runs(self):
        for limits, tables in (({'rows_in': 3}, [('a', [{'x': 1}] * 2), ('b', [{'x': 1}] * 2)]), ({'input_mib': 1}, [('a', [{'x': 'y' * 600_000}]), ('b', [{'x': 'y' * 600_000}])])):
            with self.subTest(limits=limits), mock.patch.dict(pipeline_python.TABLE_LIMITS, limits), mock.patch('subprocess.Popen') as popen, \
                    mock.patch.object(pipeline_python, 'module_for_run', return_value={'path': Path('/x'), 'sha256': '0' * 64}), self.assertRaises(PythonStepFailed) as caught:
                pipeline_python._table_run({'code': 'def process(tables):\n    return []\n', 'mode': 'table', 'inputs': ['a', 'b'], 'columns': [{'name': 'y', 'type': 'text'}]}, tables)
            popen.assert_not_called()
            self.assertEqual(caught.exception.detail['outcome'], 'input')


class RunTableTests(unittest.TestCase):
    """The public runner W2 will call: the same gate, limits and parsing; it writes nothing to datasets and returns the rows and the run record."""
    COLUMNS = [{'name': 'y', 'type': 'text'}]

    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute('CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT)')
        self.conn.execute("INSERT INTO setting VALUES ('python_steps', 'on')")

    def test_the_gate_comes_first_nobody_a_token_or_the_switch_off_and_nothing_starts(self):
        code = 'def process(tables):\n    return []\n'
        with mock.patch.object(pipeline_python, 'availability', return_value={'available': True, 'reason': None, 'code': None, 'runtime': {}}), mock.patch('subprocess.Popen') as popen:
            for user in (None, {'username': 'ann', 'token_id': 4}):
                with self.subTest(user=user), self.assertRaises(ValueError):
                    pipeline_python.run_table(self.conn, user, {'t': [{'x': 1}]}, code, self.COLUMNS)
            self.conn.execute("UPDATE setting SET value = 'off'")
            with self.assertRaises(ValueError):
                pipeline_python.run_table(self.conn, {'username': 'ann', 'token_id': None}, {'t': [{'x': 1}]}, code, self.COLUMNS)
        popen.assert_not_called()

    def test_tables_that_are_not_up_to_three_named_lists_of_flat_rows_are_refused(self):
        user = {'username': 'ann', 'token_id': None}
        bad = [{}, {f't{i}': [] for i in range(4)}, {'': []}, {'t': 'rows'}, {'t': [1]}, {'t': [{'x': [1]}]}, {'t': [{'x': {'a': 1}}]}, {'t': [{3: 1}]}, {'t': [{'x': object()}]}]
        with mock.patch.object(pipeline_python, 'availability', return_value={'available': True, 'reason': None, 'code': None, 'runtime': {}}), mock.patch('subprocess.Popen') as popen:
            for tables in bad:
                with self.subTest(tables=str(tables)[:40]), self.assertRaises(ValueError):
                    pipeline_python.run_table(self.conn, user, tables, 'def process(tables):\n    return []\n', self.COLUMNS)
            for limits in ({'rows_out': 10 ** 9}, {'rows_out': pipeline_python.RUN_TABLE_ROWS_OUT + 1}, {'wall_seconds': 1}, {'rows_in': -1}):   # limits only tighten its own, and only the caps it knows
                with self.subTest(limits=limits), self.assertRaises(ValueError):
                    pipeline_python.run_table(self.conn, user, {'t': [{'x': 1}]}, 'def process(tables):\n    return []\n', self.COLUMNS, limits)
        popen.assert_not_called()

    def test_it_keeps_every_row_in_memory_so_its_own_row_cap_is_lower_than_a_steps(self):
        self.assertEqual(pipeline_python.RUN_TABLE_ROWS_OUT, 20_000)
        self.assertLess(pipeline_python.RUN_TABLE_ROWS_OUT, pipeline_python.TABLE_LIMITS['rows_out'])
        self.assertIn('memory', pipeline_python.run_table.__doc__)
        with mock.patch.object(pipeline_python, 'availability', return_value={'available': True, 'reason': None, 'code': None, 'runtime': {}}), \
                mock.patch.object(pipeline_python, '_table_run', return_value=([], {'outcome': 'ok'})) as run:
            got = pipeline_python.run_table(self.conn, {'username': 'ann', 'token_id': None}, {'t': []}, 'def process(tables):\n    return []\n', self.COLUMNS)
        self.assertEqual(run.call_args.args[3]['rows_out'], 20_000)
        self.assertEqual(got['record']['table_limits']['rows_out'], 20_000)

    @NEEDS_SANDBOX
    def test_it_returns_the_rows_and_the_record_and_writes_nothing(self):
        user = {'username': 'ann', 'token_id': None}
        code = 'def process(tables):\n    return [{"y": k + ":" + str(len(v))} for k, v in tables.items()] + [{"y": None}]\n'
        got = pipeline_python.run_table(self.conn, user, {'a': [{'x': 1}, {'x': 2}], 'b': [{'x': 'z'}]}, code, self.COLUMNS)
        self.assertEqual(got['rows'], [{'y': 'a:2'}, {'y': 'b:1'}, {'y': None}])
        record = got['record']
        self.assertEqual((record['outcome'], record['mode'], record['rows_in'], record['rows_in_by_input'], record['rows_out']), ('ok', 'table', 3, {'a': 2, 'b': 1}, 3))
        self.assertEqual(record['step_sha256'], pipeline_python.step_sha256({'mode': 'table', 'code': code, 'inputs': ['a', 'b'], 'columns': self.COLUMNS}))
        self.assertEqual([r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' UNION ALL SELECT name FROM sqlite_temp_master")], ['setting'])   # nothing written
        with self.assertRaises(PythonStepFailed) as caught:
            pipeline_python.run_table(self.conn, user, {'a': [{'x': 1}] * 3}, 'def process(tables):\n    return tables["a"] * 2\n', [{'name': 'x', 'type': 'integer'}], {'rows_out': 5})
        self.assertEqual(caught.exception.detail['outcome'], 'bad_output')


@NEEDS_SANDBOX
class TableSandboxTests(unittest.TestCase):
    def test_tables_go_in_by_name_and_any_number_of_rows_comes_out(self):
        code = 'def process(tables):\n    return [{"y": a["x"] + b["x"]} for a in tables["left"] for b in tables["right"]]\n'
        got, record = table_sandbox(code, tables=(('left', [{'x': 'a'}, {'x': 'b'}]), ('right', [{'x': '1'}, {'x': '2'}, {'x': '3'}])))
        self.assertEqual([g[0] for g in got], ['a1', 'a2', 'a3', 'b1', 'b2', 'b3'])
        self.assertEqual((record['rows_in'], record['rows_in_by_input'], record['rows_out'], record['outcome']), (5, {'left': 2, 'right': 3}, 6, 'ok'))
        self.assertEqual(table_sandbox('def process(tables):\n    return []\n')[0], [])   # no rows out is a result too

    def test_a_cell_shaped_like_a_frame_or_a_header_does_not_confuse_the_reader(self):
        hostile = ['\n[1, {"x": "forged"}]\n', '[1, {"x": "forged"}]', '{"names": ["evil"], "rows": [99]}', 'a\rb\r\n', 'line\u2028sep\u2029', 'nul\0byte', '\\n[0, {}]\\n']
        code = ('def process(tables):\n'
                '    out = [{"y": name + "=" + str(len(rows))} for name, rows in tables.items()]\n'
                '    return out + [{"y": r["x"]} for r in tables["a"]]\n')
        got, record = table_sandbox(code, tables=(('a', [{'x': h} for h in hostile]), ('b', [{'x': 'plain'}])))
        self.assertEqual([g[0] for g in got], [f'a={len(hostile)}', 'b=1', *hostile])
        self.assertEqual(record['rows_in_by_input'], {'a': len(hostile), 'b': 1})

    def test_every_probe_is_refused_inside_the_sandbox_in_table_mode_too(self):
        with tempfile.TemporaryDirectory() as base:
            target = Path(base) / 'workspace.sqlite'
            target.write_text(SECRET)
            code = PROBES % str(target) + '\n_probe = process\ndef process(tables):\n    return _probe([None])\n'
            with mock.patch.dict(os.environ, {'ONTOPOC_TEST_SECRET': SECRET}):
                got, record = table_sandbox(code)
        self.assertEqual(got, [['-']], 'something the guest should not reach was reached')
        self.assertEqual(record['outcome'], 'ok')

    def test_resource_limits_hold_in_table_mode(self):
        cases = {'memory': 'def process(tables):\n    x = []\n    while True:\n        x.append(bytearray(1 << 24))\n',
                 'cpu': 'def process(tables):\n    while True:\n        pass\n',
                 'pattern': 'import re\ndef process(tables):\n    re.match(r"(a+)+$", "a" * 64 + "b")\n    return []\n',
                 'recursion': 'def f(n):\n    return f(n + 1)\ndef process(tables):\n    f(0)\n',
                 'fork': 'import os\ndef process(tables):\n    while True:\n        os.fork()\n',
                 'thread': 'import threading\ndef process(tables):\n    while True:\n        threading.Thread(target=print).start()\n',
                 'signal': 'import signal\ndef process(tables):\n    signal.raise_signal(9)\n'}
        expected = {'memory': 'memory', 'cpu': 'cpu', 'pattern': 'cpu', 'recursion': 'error', 'fork': 'error', 'thread': 'error', 'signal': 'error'}
        for name, code in cases.items():
            with self.subTest(name):
                self.assertEqual(table_failed(code)['outcome'], expected[name])
        with mock.patch.dict(pipeline_python.LIMITS, {'wall_seconds': 2}):
            got = table_failed('import time\ndef process(tables):\n    while True:\n        time.sleep(1)\n')
        self.assertEqual(got['outcome'], 'timeout')

    def test_huge_output_is_stopped_at_the_byte_cap_or_the_row_cap(self):
        with mock.patch.dict(pipeline_python.LIMITS, {'output_mib': 1}):
            flood = table_failed('import sys\ndef process(tables):\n    while True:\n        sys.__stdout__.write("x" * 65536)\n')
        self.assertIn(flood['outcome'], ('output', 'bad_output'))
        with mock.patch.dict(pipeline_python.TABLE_LIMITS, {'rows_out': 5}):
            rows = table_failed('def process(tables):\n    return [{"y": "a"}] * 6\n')
            self.assertEqual(table_sandbox('def process(tables):\n    return [{"y": "a"}] * 5\n')[1]['rows_out'], 5)
        self.assertEqual(rows['outcome'], 'bad_output')
        self.assertIn('5', rows['message'])
        self.assertEqual(table_failed('def process(tables):\n    return [{"y": "x" * (2 << 20)}]\n')['outcome'], 'bad_output')   # one line over the line cap

    def test_undeclared_missing_or_mistyped_output_columns_are_bad_output(self):
        for code in ('def process(tables):\n    return [{"y": "a", "z": 1}]\n', 'def process(tables):\n    return [{}]\n', 'def process(tables):\n    return [{"y": 3}]\n',
                     'def process(tables):\n    return [{"y": float("nan")}]\n', 'def process(tables):\n    return [{"y": {1, 2}}]\n', 'def process(tables):\n    return [{"y": ["a"]}]\n',
                     'def process(tables):\n    return [{1: "a"}]\n', 'def process(tables):\n    return [{"y": "\\ud800"}]\n'):
            with self.subTest(code=code.splitlines()[1]):
                got = table_failed(code)
                self.assertEqual(got['outcome'], 'bad_output', got)
                self.assertNotIn('Traceback', got['message'])
        self.assertEqual(table_failed('def process(tables):\n    return {"y": 1}\n')['outcome'], 'error')   # not a list of rows: the code's own error

    def test_forged_lines_written_around_the_bootstrap_are_refused(self):
        forged = ['{"y": "a", "y": "b"}', '{"y": "a", "z": 1}', '{"y": {"a": 1}}', '{"y": 1e400}', '{"y": 12345678901234567890123}', '{"y": NaN}', '[1]', 'not json']
        for line in forged:
            code = f'import sys, os\ndef process(tables):\n    sys.__stdout__.write({line!r} + "\\n")\n    sys.__stdout__.flush()\n    os._exit(0)\n'
            with self.subTest(line=line):
                self.assertEqual(table_failed(code)['outcome'], 'bad_output')

    def test_hostile_input_cells_come_back_unchanged_and_two_runs_share_nothing(self):
        cells = ['x' * 100_000, 'nul\0byte', 'line\u2028sep', '{"y": "looks like output"}', "'); DROP TABLE x; --"]
        got, _ = table_sandbox('def process(tables):\n    return [{"y": r["x"]} for r in tables["t"]]\n', tables=(('t', [{'x': c} for c in cells]),))
        self.assertEqual([g[0] for g in got], cells)
        code = 'import builtins\ndef process(tables):\n    was = getattr(builtins, "_ontopoc_was", "none")\n    builtins._ontopoc_was = "set"\n    return [{"y": was}]\n'
        self.assertEqual(table_sandbox(code)[0], [['none']])
        self.assertEqual(table_sandbox(code)[0], [['none']])


class TableServiceTests(SigningTestCase):
    def setUp(self):
        super().setUp()
        pipeline_python._CHECKED.clear()

    def team(self, base, names=('ann', 'bob')):
        team = self.people(base, *names)
        self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [csv_part()]})[0], 200)
        self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [csv_part(RATES, 'rates.csv')]})[0], 200)
        return team

    def test_a_fourth_input_is_refused_at_save(self):
        with self.service() as (base, out):
            ann = self.team(base)['ann']
            body = table_spec(table_step(inputs=('i', 'r', 'i2', 'i3')))
            body['steps'][2:2] = [{'id': 'i2', 'type': 'input', 'dataset': 'orders'}, {'id': 'i3', 'type': 'input', 'dataset': 'rates'}]
            status, said = ann.post(PIPELINES, {'name': 'four', 'spec': body})
            self.assertIn(status, (400, 409), said)
            self.assertIn('3', said['error'])
            body['steps'][4] = table_step(inputs=('i', 'r', 'i2'))
            self.assertEqual(ann.post(PIPELINES, {'name': 'three', 'spec': body})[0], 200)

    def test_tokens_never_create_or_change_a_table_step_not_even_its_inputs(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann = team['ann']
            agent = ServiceTests.token(self, team['admin'], team, 'ann')
            self.assertEqual(ann.post(PIPELINES, {'name': 'by token', 'spec': table_spec()}, **agent)[0], 403)
            self.assertEqual(ann.post(PIPELINES, {'name': 'tbl', 'spec': table_spec()})[0], 200)
            version = ann.get(f'{PIPELINES}/tbl')[1]['version']
            for changed in (table_step(inputs=('r', 'i')), table_step(inputs=('i',)), {**table_step(), 'mode': 'map'}):
                with self.subTest(changed=str(changed)[:60]):
                    status, said = ann.post(f'{PIPELINES}/update', {'id': 'tbl', 'version': version, 'spec': table_spec(changed)}, **agent)
                    self.assertEqual(status, 403, said)

    @NEEDS_SANDBOX
    def test_a_run_writes_the_table_and_records_rows_in_per_input_and_rows_out(self):
        with self.service() as (base, out):
            team = self.team(base)
            ServiceTests.switch(self, team['admin'])
            ann = team['ann']
            self.assertEqual(ann.post(PIPELINES, {'name': 'tbl', 'spec': table_spec()})[0], 200)
            shown = ann.post(f'{PIPELINES}/preview', {'id': 'tbl', 'node': 'py'})
            self.assertEqual(shown[0], 200, shown[1])
            self.assertEqual(shown[1]['rows'], [['first', 2], ['second', 2], ['third', 2], ['total', 3]])
            self.assertEqual((shown[1]['node']['rows_in'], shown[1]['node']['rows_out']), ([3, 2], 4))
            run = ann.post(f'{PIPELINES}/run', {'id': 'tbl'})[1]
            self.assertEqual(run['status'], 'success', run)
            node = next(n for n in run['nodes'] if n['id'] == 'py')
            record = node['python']
            self.assertEqual((record['mode'], record['inputs'], record['rows_in'], record['rows_in_by_input'], record['rows_out'], record['outcome']),
                             ('table', ['i', 'r'], 5, {'i': 3, 'r': 2}, 4, 'ok'))
            self.assertEqual(record['step_sha256'], pipeline_python.step_sha256(table_spec()['steps'][2]))
            self.assertEqual(record['runtime']['bootstrap_sha256'], pipeline_python.TABLE_BOOTSTRAP_SHA256)
            conn = self.db(out)
            table = conn.execute("SELECT table_name FROM dataset WHERE name = 'orders_table' ORDER BY version DESC").fetchone()[0]
            self.assertEqual(conn.execute(f'SELECT "order", "size" FROM "{table}" ORDER BY "order"').fetchall(), [('first', '2'), ('second', '2'), ('third', '2'), ('total', '3')])
            conn.close()

    @NEEDS_SANDBOX
    def test_a_failure_or_a_timeout_leaves_the_previous_output_byte_identical_and_keeps_guest_words_in_the_record(self):
        with self.service() as (base, out):
            team = self.team(base)
            ServiceTests.switch(self, team['admin'])
            ann = team['ann']
            self.assertEqual(ann.post(PIPELINES, {'name': 'tbl', 'spec': table_spec()})[0], 200)
            self.assertEqual(ann.post(f'{PIPELINES}/run', {'id': 'tbl'})[1]['status'], 'success')

            def snapshot():
                conn = self.db(out)
                datasets = conn.execute("SELECT * FROM dataset WHERE name = 'orders_table' ORDER BY id").fetchall()
                rows = [conn.execute(f'SELECT * FROM "{d}" ORDER BY rowid').fetchall() for (d,) in conn.execute("SELECT table_name FROM dataset WHERE name = 'orders_table'")]
                conn.close()
                return datasets, rows
            before = snapshot()
            noisy = 'import sys\nM = "GUEST-" + "MARKER-7f3a"\ndef process(tables):\n    sys.stderr.write(M + "\\n")\n    raise ValueError(M)\n'
            slow = 'import time\ndef process(tables):\n    while True:\n        time.sleep(1)\n'
            for name, code in (('error', noisy), ('timeout', slow)):
                with self.subTest(name):
                    version = ann.get(f'{PIPELINES}/tbl')[1]['version']
                    self.assertEqual(ann.post(f'{PIPELINES}/update', {'id': 'tbl', 'version': version, 'spec': table_spec(table_step(code=code))})[0], 200)
                    caught = io.StringIO()
                    with redirect_stderr(caught), mock.patch.dict(pipeline_python.LIMITS, {'wall_seconds': 2}):
                        run = ann.post(f'{PIPELINES}/run', {'id': 'tbl'})[1]
                    self.assertEqual(run['status'], 'failed', run)
                    self.assertEqual(run['nodes'][0]['python']['outcome'], name)
                    self.assertNotIn(MARKER, run['error'])
                    self.assertNotIn(MARKER, caught.getvalue())
                    self.assertEqual(snapshot(), before)
            conn = self.db(out)
            self.assertNotIn(MARKER, ' '.join(str(r) for r in conn.execute('SELECT * FROM log').fetchall()))
            self.assertNotIn(MARKER, ' '.join(str(r) for r in conn.execute('SELECT error FROM pipeline_run').fetchall()))
            conn.close()

    @NEEDS_SANDBOX
    def test_repeated_output_keys_from_a_table_step_are_counted_not_quoted(self):
        with self.service() as (base, out):
            team = self.team(base)
            ServiceTests.switch(self, team['admin'])
            ann = team['ann']
            code = 'def process(tables):\n    return [{"order": "GUEST" + "SAYS", "size": 1}] * 2\n'
            self.assertEqual(ann.post(PIPELINES, {'name': 'tbl', 'spec': table_spec(table_step(code=code))})[0], 200)
            run = ann.post(f'{PIPELINES}/run', {'id': 'tbl'})[1]
            self.assertEqual(run['status'], 'failed', run)
            self.assertRegex(run['error'], r'\d+ (个重复|repeat)')
            self.assertNotIn('GUESTSAYS', run['error'])

    def test_the_explainer_never_sends_table_step_code_to_the_model(self):
        model = FakeExplainer()
        with self.service(gateway=model) as (base, out):
            ann = self.team(base)['ann']
            status, body = ann.post(f'{PIPELINES}/ai/explain', {'spec': table_spec(table_step(code=f'def process(tables):\n    # {MARKER}\n    return []\n'), output=False), 'selected': ['py']})
            self.assertEqual(status, 200, body)
            self.assertTrue(model.prompts)
            self.assertFalse(any(MARKER in p for p in model.prompts))

if __name__ == '__main__':
    unittest.main()
