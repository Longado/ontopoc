"""The Python step of a pipeline: a builder's `def process(rows)` run over one step's input in a sandbox, its new columns checked like any other step's.

    {"id": "py", "type": "python", "from": "clean", "mode": "map", "reads": ["订单号", "备注"],
     "code": "def process(rows):\n    for r in rows:\n        r['型号'] = r['备注'][:4]\n    return rows",
     "columns": [{"name": "型号", "type": "text"}]}

The sandbox (docs/design/PYTHON-STEP.md): CPython built for WASI (a pinned release, checked by SHA-256), run by the pinned `wasmtime` in a child process of its
own (python_runner.py) with an empty environment, no inherited descriptors, resource limits, and inside the guest no sockets, no processes, no threads, no
environment and only two read-only directories. When anything of that is missing or does not check (the package, the runtime files, the self-test), the step
is unavailable and says why: there is no weaker way to run it. An admin turns Python steps on for the workspace; the public demo never runs them.

Two modes. `map`: the script gets the rows (only the columns in `reads`, as {column: value}) and gives back one row per row, in order; the new columns
(`columns`, each with a type) are taken from each and put beside the input row, every other column passes through untouched with its marks. A new column
inherits the marks of the columns read (not sent to the model, written by the model, copied by a join). `table`: `def process(tables)` gets up to three whole
tables by the ids of the steps they come from ({"orders": [{column: value}, ...], ...}, every column a person sees) and gives back one table of any number of
rows holding exactly the declared columns, which every mark of every input follows:

    {"id": "py", "type": "python", "mode": "table", "inputs": ["orders", "rates"],
     "code": "def process(tables):\n    return [...]", "columns": [{"name": "订单号", "type": "text"}, {"name": "金额", "type": "decimal"}]}

What comes back is read by the service line by line under caps and checked value by value; one bad value fails the run, nothing is dropped or coerced. The
guest's words (its stderr, its exception) go into the run record's `stderr_tail` only, never into an error message, the log or anything sent to a model.
`run_table` runs table-mode code over tables given in memory under the same gate, limits and parsing, and writes nothing.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
import atexit
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile

from ontology_poc_generator.lang import tr
from ontology_poc_generator.sql_names import row_name, table_row
from ontology_poc_generator.pipeline_ops import _new_name, carry, visible

RUNTIME = {'name': 'cpython-3.15.2-wasi', 'python': '3.15.2',
           'url': 'https://github.com/brettcannon/cpython-wasi-build/releases/download/v3.15.2/python-3.15.2-wasi_sdk-33.zip',
           'zip_sha256': 'b8a63559c56760bbdc310dedb74fd69d10bcbafae26b705bea0ad353ad256888',
           'wasm_sha256': 'dd076791fb6d1286a5dfe105852dfb3367e10562de68ca0a618e615625cdf636',
           'stdlib_sha256': '61183b27bef8aef27112e5cf9b136fb2f37ec87ddf8ecaca9190cd323d14b1f1'}
WASMTIME_VERSION = '48.0.0'
MODES = ('map', 'table')
TYPES = ('text', 'integer', 'decimal', 'boolean', 'date', 'datetime')
# Fuel per second of guest CPU, by platform.machine(), measured with the pinned wasmtime and runtime (docs/design/PYTHON-STEP.md §4). The rate depends on the
# CPU, not only the architecture; a faster CPU than the one measured gets a shorter CPU limit, never a longer one.
FUEL_RATES = {'aarch64': 23_000_000_000,   # 2026-12-08, Linux aarch64 VM on Apple silicon
              'arm64': 23_000_000_000,     # macOS's name for aarch64
              'x86_64': 2_500_000_000,     # 2026-12-08, demo VM (GCE e2-small, Intel Xeon @ 2.20GHz, Broadwell): 2.51e9–2.89e9 measured, the lowest kept
              'amd64': 2_500_000_000}      # Windows's name for x86_64
FUEL_RATE_UNKNOWN = min(FUEL_RATES.values())   # a machine not measured: the lowest rate, so the limit stops sooner, not later


def fuel_per_second(machine: str | None = None) -> int:
    return FUEL_RATES.get((platform.machine() if machine is None else machine).lower(), FUEL_RATE_UNKNOWN)


FUEL_PER_SECOND = fuel_per_second()
LIMITS = {'wall_seconds': 10, 'cpu_seconds': 5, 'guest_memory_mib': 256, 'runner_as_mib': 1536, 'output_mib': 64, 'input_mib': 64, 'line_bytes': 1 << 20,
          'run_python_seconds': 30, 'code_chars': 20_000, 'steps': 5, 'reads': 50, 'columns': 20, 'text_chars': 100_000, 'int_digits': 18}
ROW_CAP = 200_000   # pipelines.OUTPUT_CAP: the most rows that go in
# Table mode's own caps, apart from LIMITS so that a map step's hash stays what it was: input tables, rows and MB in over all inputs together, rows out.
TABLE_LIMITS = {'inputs': 3, 'rows_in': ROW_CAP, 'input_mib': 64, 'rows_out': ROW_CAP}
RUN_TABLE_ROWS_OUT = 20_000   # run_table keeps every row it returns in memory (a 48 MiB output came to about 277 MiB): its own cap, lower than a step's
BATCH = 1000
GRACE_SECONDS = 20   # what the child gets on top of the guest's wall time to start, load the module and stop, before it is killed
COMPILE = {'cpu_seconds': 120, 'wall_seconds': 300, 'as_mib': 4096, 'file_mib': 512}   # the once-per-boot compile's own limits (§4: ~30 CPU s on a small host)
SETTING = 'python_steps'
RUNNER = Path(__file__).with_name('python_runner.py')

BOOTSTRAP = '''import json, sys
def _main():
    out = sys.stdout
    sys.stdout = sys.stderr   # a print() in the step is for its author, in the step's error output; the rows go out on the real stdout only
    with open('/code/columns.json', encoding='utf-8') as fh:
        columns = json.load(fh)
    with open('/code/step.py', encoding='utf-8') as fh:
        source = fh.read()
    rows = [json.loads(line) for line in sys.stdin]
    space = {'__name__': 'step'}
    exec(compile(source, 'step.py', 'exec'), space)
    process = space.get('process')
    if not callable(process):
        raise SystemExit('step.py defines no process(rows)')
    got = process(rows)
    if not isinstance(got, list):
        raise SystemExit('process(rows) must return a list')
    for n, row in enumerate(got):
        if not isinstance(row, dict):
            raise SystemExit(f'row {n + 1}: process(rows) must return dicts')
        missing = [c for c in columns if c not in row]
        if missing:
            raise SystemExit(f'row {n + 1}: no value for {missing[0]}')
        out.write(json.dumps({c: row[c] for c in columns}, ensure_ascii=False, allow_nan=False) + '\\n')
    out.flush()
try:
    _main()
except MemoryError:
    sys.stderr.write('MemoryError\\n')
    raise SystemExit(3)
'''
BOOTSTRAP_SHA256 = hashlib.sha256(BOOTSTRAP.encode()).hexdigest()

# Table mode. stdin holds one JSON array [input index, row] per line, written by the service, the inputs one after another; a cell is inside a JSON string, so
# nothing it holds can start a line or look like a frame. The names and the row counts are in /code/inputs.json (read-only), and the reader checks that the
# frames come in order and add up to them. Each row out is written as it is (ASCII only, NaN and all): the service, not the guest, decides what is valid,
# and a value JSON cannot hold goes out as a list, which the service refuses.
TABLE_BOOTSTRAP = '''import json, sys
def _main():
    out = sys.stdout
    sys.stdout = sys.stderr   # a print() in the step is for its author, in the step's error output; the rows go out on the real stdout only
    with open('/code/inputs.json', encoding='utf-8') as fh:
        frame = json.load(fh)
    with open('/code/step.py', encoding='utf-8') as fh:
        source = fh.read()
    names, counts = frame['names'], frame['rows']
    tables = {name: [] for name in names}
    at = 0
    for line in sys.stdin.buffer:
        index, row = json.loads(line)
        while at < len(names) and len(tables[names[at]]) >= counts[at]:
            at += 1
        if index != at or not isinstance(row, dict):
            raise SystemExit('the input frames are out of order')
        tables[names[at]].append(row)
    if [len(tables[name]) for name in names] != counts:
        raise SystemExit('the input frames are incomplete')
    space = {'__name__': 'step'}
    exec(compile(source, 'step.py', 'exec'), space)
    process = space.get('process')
    if not callable(process):
        raise SystemExit('step.py defines no process(tables)')
    got = process(tables)
    if not isinstance(got, list):
        raise SystemExit('process(tables) must return a list of rows')
    for n, row in enumerate(got):
        if not isinstance(row, dict):
            raise SystemExit(f'row {n + 1}: process(tables) must return dicts')
        out.write(json.dumps(row, default=lambda value: [type(value).__name__]) + '\\n')
    out.flush()
try:
    _main()
except MemoryError:
    sys.stderr.write('MemoryError\\n')
    raise SystemExit(3)
'''
TABLE_BOOTSTRAP_SHA256 = hashlib.sha256(TABLE_BOOTSTRAP.encode()).hexdigest()

_SERVER_OFF: list[str | None] = [None]   # why this server never runs Python steps (the public demo), or None
_CHECKED: dict = {}   # the self-test, once per process for the runtime files it ran on
_ONE_AT_A_TIME = threading.Semaphore(1)
_MODULE: dict = {}   # this boot's compiled module: its directory (and that directory's identity), its file and its SHA-256. In memory only, never on disk
_MODULE_LOCK = threading.Lock()
_AT_EXIT: list = []
_CHECK_LOCK = threading.Lock()


class PythonStepFailed(ValueError):
    """A Python step that did not give a usable result. The message is ours and says what kind of failure; `detail` is the node's record (with the guest's
    stderr tail), kept in the run record and shown to the builder escaped, never put into the message."""

    def __init__(self, message: str, detail: dict):
        super().__init__(message)
        self.detail = detail


class RuntimeBroken(Exception):
    """The pinned runtime is missing, changed or holds a link."""


# --- the step as written ---------------------------------------------------------------------------------------------------------------------------------

def _mode_word(label: str) -> str:
    return tr(f'{label}：Python 步骤有两种方式：map（每行进，每行出）和 table（整张表进，一张表出）', f'{label}: a Python step has two modes: map (one row out for each row in) and table (whole tables in, one table out)')


def _check_code(step: dict, label: str, argument: str) -> None:
    code = step.get('code')
    if not isinstance(code, str) or not code.strip() or len(code) > LIMITS['code_chars']:
        raise ValueError(tr(f'{label}：代码（code）要写，最多 {LIMITS["code_chars"]} 个字', f'{label}: the code is required, at most {LIMITS["code_chars"]} characters'))
    if not re.search(r'^def process\(', code, re.M):
        raise ValueError(tr(f'{label}：代码里要有 def process({argument})', f'{label}: the code must define def process({argument})'))


def _new_columns(step: dict, label: str, columns: list[dict], marks: dict) -> list[dict]:
    """The step's declared columns, each with its type and the marks given, after the columns already there; ValueError names what is wrong."""
    new = step.get('columns')
    if not isinstance(new, list) or not 1 <= len(new) <= LIMITS['columns'] or not all(isinstance(c, dict) for c in new):
        raise ValueError(tr(f'{label}：新列（columns）写成 1 到 {LIMITS["columns"]} 个，每个写名字和类型', f'{label}: the new columns (columns) must be 1 to {LIMITS["columns"]}, each with a name and a type'))
    added = []
    for c in new:
        if c.get('type') not in TYPES:
            raise ValueError(tr(f'{label}：新列的类型只能是 {"、".join(TYPES)}', f'{label}: a new column type must be one of {", ".join(TYPES)}'))
        try:
            _new_name([*columns, *added], c.get('name'), label)
        except ValueError as exc:
            raise ValueError(str(exc)) from None
        added.append({'name': c['name'], 'type': c['type'], 'badge': 'new', 'python': True, **marks})
    return added


def check_python_step(step: dict, sid: str, columns: list[dict]) -> list[dict]:
    """A map step: the columns it leaves: what it read, untouched, then its new columns (marked with what the columns read carry). ValueError names what is
    wrong. A table step is checked by check_table_step."""
    label = tr(f'步骤 {sid}', f'Step {sid}')
    if step.get('mode', 'map') != 'map':
        raise ValueError(_mode_word(label) if step.get('mode') not in MODES else tr(f'{label}：table 方式读整张表（inputs），不读 from 和 reads', f'{label}: table mode reads whole tables (inputs), not from and reads'))
    _check_code(step, label, 'rows')
    shown = {c['name']: c for c in visible(columns)}
    reads = step.get('reads')
    if not isinstance(reads, list) or not 1 <= len(reads) <= LIMITS['reads'] or len(set(map(str, reads))) != len(reads):
        raise ValueError(tr(f'{label}：要读的列（reads）写成 1 到 {LIMITS["reads"]} 个不重复的列名', f'{label}: the columns it reads (reads) must be 1 to {LIMITS["reads"]} different column names'))
    for name in reads:
        if not isinstance(name, str) or name not in shown:
            raise ValueError(tr(f'{label}：读的步骤里没有列 {name}', f'{label}: the step it reads has no column {name}'))
    return [*columns, *_new_columns(step, label, columns, carry(*(shown[n] for n in reads)))]


def check_table_step(step: dict, sid: str, read) -> list[dict]:
    """A table step: the columns of the one table it gives back, which are its declared columns only, each marked with what every column of every input carries
    (a value may come from any of them). `read(step id)` gives the columns of a step it reads (ValueError when it may not). Up to TABLE_LIMITS['inputs'] inputs,
    named by the step they come from; ValueError names what is wrong."""
    label = tr(f'步骤 {sid}', f'Step {sid}')
    if step.get('mode') != 'table':
        raise ValueError(_mode_word(label))
    if step.get('from') is not None or step.get('reads') is not None:
        raise ValueError(tr(f'{label}：table 方式读整张表（inputs），不读 from 和 reads', f'{label}: table mode reads whole tables (inputs), not from and reads'))
    _check_code(step, label, 'tables')
    inputs, most = step.get('inputs'), TABLE_LIMITS['inputs']
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= most or not all(isinstance(r, str) and r for r in inputs) or len(set(inputs)) != len(inputs):
        raise ValueError(tr(f'{label}：输入的表（inputs）写成 1 到 {most} 个不重复的步骤', f'{label}: the input tables (inputs) must be 1 to {most} different steps'))
    shown = [c for ref in inputs for c in visible(read(ref))]
    return _new_columns(step, label, [], carry(*shown))


def count_steps(spec: dict) -> None:
    steps = [s for s in spec.get('steps') or [] if isinstance(s, dict) and s.get('type') == 'python']
    if len(steps) > LIMITS['steps']:
        raise ValueError(tr(f'一条管道最多 {LIMITS["steps"]} 个 Python 步骤', f'A pipeline can have at most {LIMITS["steps"]} Python steps'))


def python_sql(table: str, src: str, source_columns: list[dict], added: list[dict], answers: str) -> str:
    q = lambda name: '"' + name.replace('"', '""') + '"'
    selects = [f's.{q(c["name"])}' for c in source_columns] + [f'a.v{i} AS {q(c["name"])}' for i, c in enumerate(added)]
    return f'CREATE TEMP TABLE {table} AS SELECT {", ".join(selects)} FROM {src} AS s LEFT JOIN {answers} AS a ON a.rid = s.{row_name(c["name"] for c in source_columns)}'


def step_fields(step: dict) -> dict:
    """What of a step counts as the step: the token rule and the hash compare all of it, not only the code."""
    return {k: step.get(k) for k in ('id', 'from', 'mode', 'reads', 'inputs', 'columns', 'code')}


def code_sha256(step: dict) -> str:
    return hashlib.sha256(str(step.get('code') or '').encode()).hexdigest()


def step_sha256(step: dict) -> str:
    """One hash over everything that decides what the step writes: the code, the mode, the bootstrap, the runtime (wasm, standard library, wasmtime), the
    limits, what it reads (a table step: its input names, in order) and what it writes. Any change sends what reads the outputs back for another look. A map
    step's body is the one v1 hashed, key for key, so its hash does not move with table mode."""
    body = {'code': step.get('code'), 'mode': step.get('mode', 'map'), 'reads': step.get('reads'), 'columns': step.get('columns'), 'bootstrap': BOOTSTRAP_SHA256,
            'wasm': RUNTIME['wasm_sha256'], 'stdlib': RUNTIME['stdlib_sha256'], 'python': RUNTIME['python'], 'wasmtime': WASMTIME_VERSION, 'limits': LIMITS,
            'fuel_per_second': FUEL_PER_SECOND}
    if body['mode'] == 'table':
        body.update(bootstrap=TABLE_BOOTSTRAP_SHA256, inputs=step.get('inputs'), table_limits=TABLE_LIMITS)
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def step_hashes(spec: dict) -> dict:
    return {s['id']: step_sha256(s) for s in spec.get('steps') or [] if isinstance(s, dict) and s.get('type') == 'python'}


def without_code(steps: list[dict]) -> list[dict]:
    """The steps with a Python step's code left out: what may go to a model (the explainer)."""
    return [{k: v for k, v in s.items() if k != 'code'} if isinstance(s, dict) and s.get('type') == 'python' else s for s in steps]


# --- the runtime: where it is, installing it, checking it ---------------------------------------------------------------------------------------------

def _missing_folders(path: Path) -> list[Path]:
    """The folders of `path` that are not there yet, the top one first (/ always is)."""
    missing = []
    while not os.path.lexists(path):
        missing.insert(0, path)
        path = path.parent
    return missing


def runtime_dir() -> Path:
    base = os.environ.get('ONTOPOC_PYTHON_RUNTIME') or str(Path.home() / '.cache' / 'ontopoc' / 'python-wasi')
    return Path(base) / RUNTIME['name']


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def tree_sha256(root: Path) -> str:
    """One hash over every file under root (its path and its SHA-256), in order. A link anywhere is refused: a preopened directory must hold only files."""
    digest = hashlib.sha256()
    for here, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(dirs):
            if os.path.islink(os.path.join(here, name)):
                raise RuntimeBroken(tr('标准库里有链接', 'the standard library holds a link'))
        for name in sorted(files):
            path = Path(here) / name
            if path.is_symlink() or not path.is_file():
                raise RuntimeBroken(tr('标准库里有链接或特殊文件', 'the standard library holds a link or a special file'))
            digest.update(f'{path.relative_to(root).as_posix()}\0{_file_sha256(path)}\n'.encode())
    return digest.hexdigest()


def verify_runtime(path: Path | None = None) -> None:
    path = path or runtime_dir()
    wasm, lib = path / 'python.wasm', path / 'lib'
    if not wasm.is_file() or not lib.is_dir():
        raise RuntimeBroken(tr(f'没有装运行环境（{RUNTIME["name"]}）：在服务器上运行 python -m ontology_poc_generator.pipeline_python install',
                               f'the runtime ({RUNTIME["name"]}) is not installed: run python -m ontology_poc_generator.pipeline_python install on the server'))
    if wasm.is_symlink() or lib.is_symlink() or _file_sha256(wasm) != RUNTIME['wasm_sha256']:
        raise RuntimeBroken(tr('运行环境 python.wasm 和固定的 SHA-256 对不上', 'the runtime python.wasm does not match its pinned SHA-256'))
    if tree_sha256(lib) != RUNTIME['stdlib_sha256']:
        raise RuntimeBroken(tr('运行环境的标准库和固定的 SHA-256 对不上', 'the runtime standard library does not match its pinned SHA-256'))


def install(target: Path | None = None, source: str | None = None) -> Path:
    """Download the pinned runtime (or read it from `source`, a local copy of the zip), check the zip's SHA-256, unpack python.wasm and lib/ only (no link,
    no path out of the folder), check both pinned hashes, and move it into place. A copy already there that checks is kept."""
    target = target or runtime_dir()
    try:
        verify_runtime(target)
        return target
    except RuntimeBroken:
        pass
    for folder in _missing_folders(target.parent):   # 0755 whatever the umask: the compiled modules' folder may sit in these (no group write above it)
        try:
            os.mkdir(folder, 0o755)
        except FileExistsError:
            pass
    work = Path(tempfile.mkdtemp(prefix='.install-', dir=target.parent))
    try:
        archive = work / 'runtime.zip'
        if source:
            shutil.copyfile(source, archive)
        else:
            with urllib.request.urlopen(RUNTIME['url'], timeout=120) as response, open(archive, 'wb') as out:
                shutil.copyfileobj(response, out)
        if _file_sha256(archive) != RUNTIME['zip_sha256']:
            raise RuntimeBroken(tr('下载的运行环境和固定的 SHA-256 对不上', 'the downloaded runtime does not match its pinned SHA-256'))
        unpacked = work / 'runtime'
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                name = info.filename
                if not (name == 'python.wasm' or name == 'LICENSE' or name.startswith('lib/')):
                    continue
                parts = Path(name).parts
                if name.startswith('/') or '..' in parts or (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise RuntimeBroken(tr('运行环境的压缩包里有不安全的路径', 'the runtime archive holds an unsafe path'))
                zf.extract(info, unpacked)
        verify_runtime(unpacked)
        for here, dirs, files in os.walk(unpacked):
            for name in dirs:
                os.chmod(os.path.join(here, name), 0o755)
            for name in files:
                os.chmod(os.path.join(here, name), 0o644)
        if target.exists():
            shutil.rmtree(target)
        os.replace(unpacked, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return target


# --- the compiled module: once per boot, in a private directory, loaded only after its hash ---------------------------------------------------------------

class ModuleProblem(Exception):
    """This boot's compiled module cannot be used: `code` says why (compile, shared_place, permissions, missing, not_this_boot). The run is refused; the
    module is forgotten and the next run compiles again, into a new directory."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def compiled_root() -> Path:
    """Where each boot makes its directory: a folder of the service user's own, never a shared or temporary one (ONTOPOC_PYTHON_COMPILED to move it)."""
    return Path(os.environ.get('ONTOPOC_PYTHON_COMPILED') or str(Path.home() / '.cache' / 'ontopoc' / 'python-wasi-compiled'))


def _open_to_others(path: Path) -> Path | None:
    """The first folder above `path` that a group or another user can write into (so could swap what is under it), or that is a link or cannot be read,
    or None. No exception for sticky folders: /tmp is refused. The caller passes a path whose parents all exist."""
    for parent in path.parents:
        try:
            st = os.lstat(parent)
        except OSError:
            return parent
        if st.st_mode & 0o022 or stat.S_ISLNK(st.st_mode):
            return parent
    return None


def _make_private(folder: Path) -> None:
    """Make one missing folder of the path, 0700, never through a link. Something put there in between is used only when it is a folder of this user's
    that no one else can write into."""
    try:
        os.mkdir(folder, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(folder)
    if stat.S_ISLNK(st.st_mode) or st.st_mode & 0o022:
        raise ModuleProblem('shared_place')
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise ModuleProblem('permissions')


def _private_root() -> Path:
    root = Path(os.path.abspath(compiled_root()))
    missing = _missing_folders(root)
    if _open_to_others(missing[0] if missing else root) is not None:   # the deepest folder that is there and all above it, as they are now
        raise ModuleProblem('shared_place')
    for folder in missing:
        _make_private(folder)
    st = os.lstat(root)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise ModuleProblem('permissions')
    if st.st_mode & 0o077:
        os.chmod(root, 0o700)   # ours, made before it was kept to us alone
    return root


def _run_compiler(boot: Path) -> dict:
    """Compile python.wasm in a child process with the compile's own limits; its status line."""
    spec = {'cpu_seconds': COMPILE['cpu_seconds'], 'as_bytes': COMPILE['as_mib'] << 20, 'file_bytes': COMPILE['file_mib'] << 20,
            'guest_memory_bytes': LIMITS['guest_memory_mib'] << 20, 'wasm_sha256': RUNTIME['wasm_sha256']}
    try:
        done = subprocess.run([sys.executable, '-I', str(RUNNER), '--compile', str(runtime_dir()), str(boot), json.dumps(spec)], env={}, cwd=str(boot),
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, close_fds=True, start_new_session=True,
                              timeout=COMPILE['wall_seconds'])
    except subprocess.TimeoutExpired:
        return {'outcome': 'timeout'}
    return _status(done.stderr)


_BOOT_NAME = re.compile(r'boot-(\d+)-([0-9a-f]{16})-')


def _process_start(pid: int) -> str | None:
    """When process `pid` started, as the kernel keeps it (Linux: clock ticks since boot, field 22 of /proc/<pid>/stat; macOS: p_starttime from
    sysctl KERN_PROC_PID), or None when there is no such process or this system does not say."""
    if sys.platform.startswith('linux'):
        try:
            with open(f'/proc/{pid}/stat', 'rb') as fh:
                data = fh.read()
            return data[data.rindex(b')') + 2:].split()[19].decode()
        except (OSError, ValueError, IndexError):
            return None
    if sys.platform == 'darwin':
        try:
            import ctypes
            import ctypes.util
            import struct
            libc = ctypes.CDLL(ctypes.util.find_library('c'))
            mib = (ctypes.c_int * 4)(1, 14, 1, pid)   # CTL_KERN, KERN_PROC, KERN_PROC_PID: a kinfo_proc, whose first field is the start timeval
            buf = ctypes.create_string_buffer(1024)
            size = ctypes.c_size_t(len(buf))
            if libc.sysctl(mib, 4, buf, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0 or size.value < 16:
                return None
            sec, usec = struct.unpack_from('qq', buf.raw)
            return f'{sec}.{usec:06d}'
        except (OSError, AttributeError, ValueError):
            return None
    return None


UNKNOWN_START = '0' * 16   # in a name when this process could not read its own start: others then go by the pid alone and leave it while that pid lives


def _start_token(start: str | None) -> str:
    return hashlib.sha256(start.encode()).hexdigest()[:16] if start else UNKNOWN_START


def _owner_alive(name: str) -> bool:
    """Whether the service that made boot directory `name` still runs: its pid is alive and started when the name says, so a reused pid does not keep a
    stale directory. An old-style name says neither and counts as gone. When the start of a live pid cannot be read, it counts as alive (left alone)."""
    found = _BOOT_NAME.match(name)
    if not found:
        return False
    pid = int(found.group(1))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except OverflowError:
        return False
    start = _process_start(pid)
    return start is None or found.group(2) == UNKNOWN_START or _start_token(start) == found.group(2)


def _compile() -> dict:
    root = _private_root()
    for old in root.iterdir():   # an earlier boot's directory is never used: removed when its service is gone; another live service's is left alone
        if old.name.startswith('boot-') and not old.is_symlink() and not _owner_alive(old.name):
            _remove(old)
    boot = Path(tempfile.mkdtemp(prefix=f'boot-{os.getpid()}-{_start_token(_process_start(os.getpid()))}-', dir=root))   # 0700; this process's, with a random part
    st = os.lstat(boot)
    state = {'dir': boot, 'dir_id': (st.st_dev, st.st_ino), 'path': boot / 'module.cwasm'}
    status = _run_compiler(boot)
    if status.get('outcome') != 'ok':
        _remove(boot)
        print(f'python steps: compiling the runtime failed ({status.get("outcome")})', file=sys.stderr, flush=True)
        raise ModuleProblem('compile')
    problem = _module_problem(state)
    if problem:
        _remove(boot)
        raise ModuleProblem(problem)
    digest = hashlib.sha256()
    with open(state['path'], 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            digest.update(chunk)
    state['sha256'] = digest.hexdigest()
    state['compile'] = {k: status.get(k) for k in ('wall_ms', 'cpu_s', 'bytes', 'compiler', 'limits_applied')}
    if not _AT_EXIT:   # the directory goes when the service stops (where the process gets to exit normally)
        atexit.register(discard_module)
        _AT_EXIT.append(True)
    print(f'python steps: compiled {RUNTIME["name"]} once for this boot in {status.get("wall_ms", 0) / 1000:.1f} s ({status.get("cpu_s")} s CPU, '
          f'{(status.get("bytes") or 0) >> 20} MiB) into {boot}', file=sys.stderr, flush=True)
    return state


def _module_problem(state: dict) -> str | None:
    """Why the module in `state` may not be loaded, or None: its directory must be the one made this boot (same identity), ours and 0700; its file ours,
    0600, a plain file with one link."""
    try:
        st = os.lstat(state['dir'])
    except FileNotFoundError:
        return 'missing'
    if not stat.S_ISDIR(st.st_mode) or (st.st_dev, st.st_ino) != state['dir_id']:
        return 'not_this_boot'
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        return 'permissions'
    try:
        st = os.lstat(state['path'])
    except FileNotFoundError:
        return 'missing'
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o600:
        return 'permissions'
    return None


def module_for_run() -> dict:
    """This boot's module ({'path', 'sha256', ...}), compiled on first use. ModuleProblem when it cannot be used: the module is forgotten (the next call
    compiles again, into a new directory) and this run does not start. There is no slower way to run without it."""
    with _MODULE_LOCK:
        if not _MODULE:
            _MODULE.update(_compile())
        state = dict(_MODULE)
    problem = _module_problem(state)
    if problem:
        discard_module(state)
        raise ModuleProblem(problem)
    return state


def discard_module(state: dict | None = None) -> None:
    """Forget this boot's module and remove its directory (at exit too). Only the directory this boot made is removed: one put in its place is left alone."""
    state = state or dict(_MODULE)
    if _MODULE.get('dir_id') == state.get('dir_id'):
        _MODULE.clear()
    if not state.get('dir'):
        return
    try:
        st = os.lstat(state['dir'])
    except OSError:
        return
    if stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) == state['dir_id']:
        _remove(state['dir'])


def warm_up() -> None:
    """At service start, when a workspace has Python steps on: check, compile and self-test in the background, so the first run does not wait for it."""
    threading.Thread(target=availability, name='python-step-warm-up', daemon=True).start()


def wasmtime_version() -> str | None:
    try:
        return importlib.metadata.version('wasmtime')
    except importlib.metadata.PackageNotFoundError:
        return None


def set_server_off(reason: str | None) -> None:
    """The server says Python steps never run here (the public demo), whatever the workspace setting."""
    _SERVER_OFF[0] = reason


def runtime_record(mode: str = 'map') -> dict:
    return {'kind': 'cpython-wasi', 'name': RUNTIME['name'], 'python': RUNTIME['python'], 'wasm_sha256': RUNTIME['wasm_sha256'],
            'stdlib_sha256': RUNTIME['stdlib_sha256'], 'wasmtime': WASMTIME_VERSION, 'bootstrap_sha256': TABLE_BOOTSTRAP_SHA256 if mode == 'table' else BOOTSTRAP_SHA256}


def availability() -> dict:
    """{'available', 'reason', 'code', 'runtime'} for this server: the demo is off; the pinned wasmtime package, the pinned runtime files and the self-test must all
    hold. `code` says which did not (demo, no_wasmtime, no_runtime, self_test), None when all hold. The files are checked on every call (a run calls it just
    before it starts); the self-test once per process for those files."""
    out = {'available': False, 'reason': None, 'code': None, 'runtime': runtime_record()}
    if _SERVER_OFF[0]:
        return {**out, 'reason': _SERVER_OFF[0], 'code': 'demo'}
    found = wasmtime_version()
    if found != WASMTIME_VERSION:
        return {**out, 'code': 'no_wasmtime', 'reason': tr(f'没有装固定版本的 wasmtime {WASMTIME_VERSION}（现在：{found or "没装"}）：pip install -r requirements/python-step.txt --require-hashes',
                                    f'the pinned wasmtime {WASMTIME_VERSION} is not installed (now: {found or "none"}): pip install -r requirements/python-step.txt --require-hashes')}
    try:
        verify_runtime()
    except RuntimeBroken as exc:
        return {**out, 'reason': str(exc), 'code': 'no_runtime'}
    key = str(runtime_dir())
    with _CHECK_LOCK:   # one self-test (and one compile) at a time, even when the warm-up and a request ask together
        if key not in _CHECKED:
            _CHECKED[key] = self_test()
    if _CHECKED[key]:
        return {**out, 'reason': _CHECKED[key], 'code': 'self_test'}
    return {**out, 'available': True}


SELF_TEST = r'''
import os
def process(rows):
    held = []
    def tries(name, f):
        try:
            f()
            held.append(name)
        except BaseException:
            pass
    import socket
    tries('socket', lambda: socket.socket().connect(('127.0.0.1', 80)))
    tries('passwd', lambda: open('/etc/passwd').read())
    tries('env', lambda: 1 / 0 if not os.environ else None)
    tries('write_lib', lambda: open('/lib/ontopoc-probe', 'w').write('x'))
    tries('write_code', lambda: open('/code/ontopoc-probe', 'w').write('x'))
    tries('fork', lambda: os.fork())
    tries('thread', lambda: __import__('threading').Thread(target=print).start())
    return [{'held': ','.join(held) or '-'} for _ in rows]
'''


def self_test() -> str | None:
    """None when the sandbox holds: every probe in SELF_TEST is refused inside the real sandbox. Otherwise why not (the step is then unavailable)."""
    rows = [(1, {'x': None})]
    try:
        got, status = _sandbox_run({'code': SELF_TEST, 'reads': ['x'], 'columns': [{'name': 'held', 'type': 'text'}]}, rows)
    except PythonStepFailed as exc:
        return tr(f'沙箱自检没有跑通（{exc.detail.get("outcome")}）', f'the sandbox self-test did not run ({exc.detail.get("outcome")})')
    held = got[0][0] if got else None
    if held != '-':
        return tr(f'沙箱自检发现没有挡住：{held}', f'the sandbox self-test found something not blocked: {held}')
    return None


# --- reading what comes back -----------------------------------------------------------------------------------------------------------------------------

class BadOutput(ValueError):
    pass


def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise BadOutput('duplicate key')
        if isinstance(value, (dict, list)):
            raise BadOutput('nested value')
        seen[key] = value
    return seen


def _int(text: str):
    if len(text.lstrip('-')) > LIMITS['int_digits']:
        raise BadOutput('integer too long')
    return int(text)


def _float(text: str):
    value = float(text)
    if not math.isfinite(value):
        raise BadOutput('number not finite')
    return value


def _constant(text: str):
    raise BadOutput('number not finite')


def parse_line(line: bytes) -> dict:
    """One line of output as {column: value}: one JSON object of scalars, no repeated key, no NaN or infinity, integers of at most int_digits digits.
    BadOutput for anything else, including what would blow the parser's stack or memory."""
    try:
        got = json.loads(line, object_pairs_hook=_no_duplicates, parse_int=_int, parse_float=_float, parse_constant=_constant)
    except (RecursionError, MemoryError):
        raise BadOutput('too deep or too big') from None
    except BadOutput:
        raise
    except ValueError:
        raise BadOutput('not JSON') from None
    if not isinstance(got, dict):
        raise BadOutput('not an object')
    return got


_DATETIME = re.compile(r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}')


def stored(value, kind: str):
    """The value as the pipeline's tables keep it, or BadOutput when it is not of the declared type."""
    if value is None:
        return None
    if kind == 'text':
        if not isinstance(value, str) or len(value) > LIMITS['text_chars']:
            raise BadOutput('not text')
        try:
            value.encode('utf-8')   # JSON can escape a lone surrogate, which SQLite cannot store: refused here, never left to fail in the write with the text in its words
        except UnicodeEncodeError:
            raise BadOutput('not text') from None
        return value
    if kind == 'integer':
        if isinstance(value, bool) or not isinstance(value, int) or not -(2 ** 63) <= value < 2 ** 63:
            raise BadOutput('not an integer')
        return value
    if kind == 'decimal':
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, int) and not -(2 ** 63) <= value < 2 ** 63):
            raise BadOutput('not a number')
        return value
    if kind == 'boolean':
        if not isinstance(value, bool):
            raise BadOutput('not true or false')
        return int(value)
    if kind == 'date':
        try:
            if not isinstance(value, str) or len(value) != 10:
                raise ValueError
            return date.fromisoformat(value).isoformat()
        except ValueError:
            raise BadOutput('not a date YYYY-MM-DD') from None
    if not isinstance(value, str) or not _DATETIME.fullmatch(value):
        raise BadOutput('not a date and time YYYY-MM-DD HH:MM:SS')
    try:
        return datetime.fromisoformat(value.replace('T', ' ')).strftime('%Y-%m-%d %H:%M:%S')
    except ValueError:
        raise BadOutput('not a date and time YYYY-MM-DD HH:MM:SS') from None


# --- running ---------------------------------------------------------------------------------------------------------------------------------------------

def _limits_for_runner(module: dict | None = None) -> dict:
    return {'wall_seconds': LIMITS['wall_seconds'], 'fuel': LIMITS['cpu_seconds'] * FUEL_PER_SECOND, 'guest_memory_bytes': LIMITS['guest_memory_mib'] << 20,
            'runner_as_bytes': LIMITS['runner_as_mib'] << 20, 'runner_cpu_seconds': LIMITS['cpu_seconds'] + GRACE_SECONDS, 'output_bytes': LIMITS['output_mib'] << 20,
            'module_path': str(module['path']) if module else None}   # the expected hash is not written here: the runner gets it on stdin


def _write_job(job: Path, step: dict, rows, module: dict | None = None) -> int:
    code = job / 'code'
    code.mkdir(mode=0o700)
    (code / 'bootstrap.py').write_text(BOOTSTRAP, encoding='utf-8')
    (code / 'step.py').write_text(step['code'], encoding='utf-8')
    (code / 'columns.json').write_text(json.dumps([c['name'] for c in step['columns']], ensure_ascii=False), encoding='utf-8')
    (job / 'limits.json').write_text(json.dumps(_limits_for_runner(module)), encoding='utf-8')
    count, size = 0, 0
    cap = LIMITS['input_mib'] << 20
    with open(job / 'in.jsonl', 'w', encoding='utf-8') as fh:
        for _, values in rows:
            line = json.dumps(values, ensure_ascii=False) + '\n'
            size += len(line.encode())
            count += 1
            if size > cap or count > ROW_CAP:
                raise PythonStepFailed(tr(f'输入超过 {LIMITS["input_mib"]} MB 或 {ROW_CAP:,} 行，没有运行', f'The input is over {LIMITS["input_mib"]} MB or {ROW_CAP:,} rows, so it was not run'),
                                       {'outcome': 'input', 'stderr_tail': ''})
            fh.write(line)
    for path in code.iterdir():
        os.chmod(path, 0o400)
    os.chmod(code, 0o500)
    return count


def _too_much_in(caps: dict) -> PythonStepFailed:
    return PythonStepFailed(tr(f'输入的表加起来超过 {caps["input_mib"]} MB 或 {caps["rows_in"]:,} 行，没有运行', f'The input tables together are over {caps["input_mib"]} MB or {caps["rows_in"]:,} rows, so it was not run'),
                            {'outcome': 'input', 'stderr_tail': ''})


def _write_table_job(job: Path, step: dict, tables, module: dict | None = None, caps: dict | None = None) -> list[int]:
    """A table step's job: the table bootstrap, the code, the declared columns; stdin as one [input index, row] JSON array per line, the inputs one after
    another, under one row cap and one byte cap over all of them; the names and the row counts in /code/inputs.json. The rows of each input in order."""
    caps = caps or TABLE_LIMITS
    code = job / 'code'
    code.mkdir(mode=0o700)
    (code / 'bootstrap.py').write_text(TABLE_BOOTSTRAP, encoding='utf-8')
    (code / 'step.py').write_text(step['code'], encoding='utf-8')
    (code / 'columns.json').write_text(json.dumps([c['name'] for c in step['columns']], ensure_ascii=False), encoding='utf-8')
    (job / 'limits.json').write_text(json.dumps(_limits_for_runner(module)), encoding='utf-8')
    counts, total, size, cap = [], 0, 0, caps['input_mib'] << 20
    try:
        with open(job / 'in.jsonl', 'wb') as fh:
            for index, (_, rows) in enumerate(tables):
                n = 0
                for values in rows:
                    line = (json.dumps([index, values], ensure_ascii=False) + '\n').encode('utf-8')   # json escapes every line break inside a value
                    size += len(line)
                    total += 1
                    if size > cap or total > caps['rows_in']:
                        raise _too_much_in(caps)
                    fh.write(line)
                    n += 1
                counts.append(n)
    except PythonStepFailed:
        raise
    except (TypeError, ValueError):   # a value JSON cannot hold, or text that is not UTF-8: refused before anything runs, the value not quoted
        raise PythonStepFailed(tr('输入的表里有写不成 JSON 的值，没有运行', 'An input table holds a value that cannot be written as JSON, so it was not run'),
                               {'outcome': 'input', 'stderr_tail': ''}) from None
    (code / 'inputs.json').write_text(json.dumps({'names': [name for name, _ in tables], 'rows': counts}, ensure_ascii=False), encoding='utf-8')
    for path in code.iterdir():
        os.chmod(path, 0o400)
    os.chmod(code, 0o500)
    return counts


def _kill(proc) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _sandbox_run(step: dict, rows, on_row=None) -> tuple[list, dict]:
    """Run a map step's code over `rows` ([(rid, {column: value})]) in the sandbox. Each row that comes back, checked and stored, goes to `on_row(rid, values)`
    (or into the returned list). PythonStepFailed when the sandbox stops, the output is bad or the rows do not match one for one."""
    rows = list(rows)
    return _run_job(step, lambda job, module: (_write_job(job, step, rows, module), {}), lambda n: rows[n][0], on_row, None)


def _table_run(step: dict, tables, on_row=None, caps: dict | None = None) -> tuple[list, dict]:
    """Run a table step's code over `tables` ([(name, rows of {column: value})], in the order of its inputs) in the sandbox. Each row that comes back, checked and
    stored, goes to `on_row(n, values)` (n from 1) or into the returned list. Any number of rows, up to caps['rows_out']. The record counts the rows of each
    input (`rows_in_by_input`), all of them (`rows_in`) and the rows out. PythonStepFailed when the sandbox stops or the output is bad."""
    caps = caps or TABLE_LIMITS
    names = [name for name, _ in tables]

    def write(job, module):
        counts = _write_table_job(job, step, tables, module, caps)
        return sum(counts), {'rows_in_by_input': dict(zip(names, counts))}
    return _run_job(step, write, lambda n: n + 1, on_row, caps['rows_out'])


def _run_job(step: dict, write, rid, on_row, most: int | None) -> tuple[list, dict]:
    """The sandbox run both modes share: the module, the job (`write(job, module)` -> (rows in, more of the record)), the runner, the output read line by line
    under caps. `most` None: one row out per row in (map); a number: at most that many rows out (table)."""
    kinds = [c['type'] for c in step['columns']]
    names = [c['name'] for c in step['columns']]
    kept: list = []
    job = Path(tempfile.mkdtemp(prefix='ontopoc-py-'))
    proc = None
    detail = {'outcome': 'error', 'stderr_tail': ''}
    try:
        try:
            module = module_for_run()
        except ModuleProblem as exc:
            raise PythonStepFailed(_failure_text('bad_module'), {'outcome': 'bad_module', 'module_problem': exc.code, 'stderr_tail': ''}) from None
        expected, extra = write(job, module)
        proc = subprocess.Popen([sys.executable, '-I', str(RUNNER), str(runtime_dir()), str(job)], env={}, cwd=str(job), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=True, start_new_session=True)
        try:
            proc.stdin.write((module['sha256'] + '\n').encode())   # the hash goes from memory to the runner, never to disk
            proc.stdin.close()
        except OSError:
            pass
        killer = threading.Timer(LIMITS['wall_seconds'] + GRACE_SECONDS, _kill, (proc,))
        killer.daemon = True
        killer.start()
        errs = bytearray()

        def drain():
            for chunk in iter(lambda: proc.stderr.read(65536), b''):
                errs.extend(chunk)
                if len(errs) > 65536:
                    del errs[:len(errs) - 65536]
        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        n, bad = 0, None
        try:
            while True:
                line = proc.stdout.readline(LIMITS['line_bytes'] + 1)
                if not line:
                    break
                if len(line) > LIMITS['line_bytes'] or not line.endswith(b'\n'):
                    bad = tr(f'第 {n + 1} 行输出超过 {LIMITS["line_bytes"] >> 10} KB', f'output line {n + 1} is over {LIMITS["line_bytes"] >> 10} KB')
                    break
                if most is None and n >= expected:
                    bad = tr(f'输出的行比输入的 {expected} 行多', f'there are more output rows than the {expected} input rows')
                    break
                if most is not None and n >= most:
                    bad = tr(f'输出超过 {most:,} 行', f'there are more than {most:,} output rows')
                    break
                try:
                    got = parse_line(line)
                    if set(got) != set(names):
                        raise BadOutput('columns')
                    values = [stored(got[name], kind) for name, kind in zip(names, kinds)]
                except BadOutput as exc:
                    bad = tr(f'第 {n + 1} 行输出不合格（{_said(str(exc))}）', f'output row {n + 1} is not valid ({_said(str(exc))})')
                    break
                try:
                    (on_row(rid(n), values) if on_row else kept.append(values))
                except Exception:   # whatever the write says may quote the guest's values: a fixed message only
                    bad = tr(f'第 {n + 1} 行输出写不进去', f'output row {n + 1} could not be written')
                    break
                n += 1
        finally:
            if bad:
                _kill(proc)
            proc.wait()
            killer.cancel()
            reader.join(5)
        status = _status(bytes(errs))
        detail = {'outcome': status.get('outcome', 'error'), 'exit': status.get('exit'), 'fuel_used': status.get('fuel_used'), 'wall_ms': status.get('wall_ms'),
                  'stdout_bytes': status.get('stdout_bytes'), 'limits_applied': status.get('limits_applied'), 'stderr_tail': status.get('stderr_tail', ''),
                  'rows_in': expected, **extra, 'rows_out': n, **({'module_problem': status['module_problem']} if status.get('module_problem') else {})}
        if detail['outcome'] == 'bad_module':   # the runner refused the file: forgotten, the next run compiles again
            discard_module(module)
        if bad:
            detail['outcome'] = 'bad_output'
            raise PythonStepFailed(tr(f'Python 步骤的输出不合格：{bad}。没有写任何东西', f'The Python step gave output that is not valid: {bad}. Nothing was written'), detail)
        if detail['outcome'] != 'ok':
            raise PythonStepFailed(_failure_text(detail['outcome']), detail)
        if most is None and n != expected:
            detail['outcome'] = 'bad_output'
            raise PythonStepFailed(tr(f'Python 步骤进了 {expected} 行、出了 {n} 行；map 方式要每行进、每行出。没有写任何东西',
                                      f'The Python step took {expected} rows and gave {n}; map mode needs one row out for each row in. Nothing was written'), detail)
        return kept, detail
    finally:
        if proc is not None:
            if proc.poll() is None:
                _kill(proc)
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()
        _remove(job)


def _said(code: str) -> str:
    return {'duplicate key': tr('键重复', 'a repeated key'), 'nested value': tr('值不是单个值', 'a value that is not a single value'),
            'integer too long': tr('整数太长', 'an integer that is too long'), 'number not finite': tr('数不是有限的', 'a number that is not finite'),
            'too deep or too big': tr('太深或太大', 'too deep or too big'), 'not JSON': tr('不是 JSON', 'not JSON'), 'not an object': tr('不是一个对象', 'not an object'),
            'columns': tr('列和声明的新列不一样', 'columns other than the declared new columns'), 'not text': tr('不是文字或太长', 'text that is not text or too long'),
            'not an integer': tr('不是整数', 'not a whole number'), 'not a number': tr('不是数', 'not a number'), 'not true or false': tr('不是 true 或 false', 'not true or false'),
            'not a date YYYY-MM-DD': tr('不是 YYYY-MM-DD 的日期', 'not a date YYYY-MM-DD'),
            'not a date and time YYYY-MM-DD HH:MM:SS': tr('不是 YYYY-MM-DD HH:MM:SS 的日期时间', 'not a date and time YYYY-MM-DD HH:MM:SS')}.get(code, tr('格式不对', 'malformed'))


def _failure_text(outcome: str) -> str:
    return {'error': tr('Python 步骤的代码出错了（错误输出在这次运行的记录里）。没有写任何东西', 'The Python step\'s code raised an error (its error output is in this run\'s record). Nothing was written'),
            'memory': tr(f'Python 步骤用的内存超过 {LIMITS["guest_memory_mib"]} MB，已经停下。没有写任何东西', f'The Python step used more than {LIMITS["guest_memory_mib"]} MB of memory and was stopped. Nothing was written'),
            'cpu': tr(f'Python 步骤算了超过 {LIMITS["cpu_seconds"]} 秒的 CPU，已经停下。没有写任何东西', f'The Python step used more than {LIMITS["cpu_seconds"]} seconds of CPU and was stopped. Nothing was written'),
            'timeout': tr(f'Python 步骤运行超过 {LIMITS["wall_seconds"]} 秒，已经停下。没有写任何东西', f'The Python step ran for more than {LIMITS["wall_seconds"]} seconds and was stopped. Nothing was written'),
            'output': tr(f'Python 步骤的输出超过 {LIMITS["output_mib"]} MB，已经停下。没有写任何东西', f'The Python step wrote more than {LIMITS["output_mib"]} MB of output and was stopped. Nothing was written'),
            'bad_runtime': tr('Python 步骤的运行环境检查没有通过，没有运行', 'The Python step\'s runtime did not check, so it was not run'),
            'bad_module': tr('Python 步骤编译好的运行环境不在、被改过或者权限不对，没有运行（下一次运行会重新编译）',
                             'The Python step\'s compiled runtime was missing, changed or not private, so it was not run (the next run compiles it again)'),
            'killed': tr('Python 步骤被停下了（超时或超出限制）。没有写任何东西', 'The Python step was stopped (time or a limit). Nothing was written')}.get(
        outcome, tr('Python 步骤没有跑完。没有写任何东西', 'The Python step did not finish. Nothing was written'))


def _status(errs: bytes) -> dict:
    for line in reversed(errs.decode('utf-8', 'replace').splitlines()):
        if line.startswith('{'):
            try:
                got = json.loads(line)
                return got if isinstance(got, dict) else {'outcome': 'killed'}
            except ValueError:
                break
    return {'outcome': 'killed'}


def _remove(job: Path) -> None:
    for here, dirs, files in os.walk(job):
        for name in dirs:
            try:
                os.chmod(os.path.join(here, name), 0o700)
            except OSError:
                pass
    shutil.rmtree(job, ignore_errors=True)


# --- the workspace switch and the step inside a run --------------------------------------------------------------------------------------------------

def enabled(conn) -> bool:
    """The admin's switch for this workspace (accounts' setting table): off unless an admin turned it on."""
    try:
        row = conn.execute('SELECT value FROM setting WHERE key = ?', (SETTING,)).fetchone()
    except sqlite3.OperationalError:
        return False
    return bool(row and row[0] == 'on')


def set_enabled(conn, on, user: dict) -> dict:
    """An admin at the page turns Python steps on or off for the workspace (never a token). Logged. Returns the gate."""
    from ontology_poc_generator.accounts import AccountError, _log
    if not isinstance(on, bool):
        raise AccountError(tr('python_steps 要写 true 或 false', 'python_steps must be true or false'))
    if user is None or user.get('token_id') is not None:
        raise AccountError(tr('Python 步骤只能由管理员在页面上打开或关上，令牌不行', 'Only an admin at the page can turn Python steps on or off, not a token'), 403)
    conn.execute('INSERT OR REPLACE INTO setting(key, value) VALUES (?, ?)', (SETTING, 'on' if on else 'off'))
    _log(conn, user['username'], f'setting:{SETTING}', 'setting_changed', {SETTING: on})
    return gate(conn, user)


def gate(conn, user: dict | None = None) -> dict:
    """{'enabled', 'reason', 'available', 'switched_on', 'runtime', 'limits'}: whether a Python step may run in this workspace now, for `user`, and if not why. A token
    (an agent, a script) never runs one, not even one a builder wrote: a person at the page or a schedule (which runs as its maker) does."""
    return {k: v for k, v in gate_state(conn, user).items() if k != 'code'}


def gate_state(conn, user: dict | None = None) -> dict:
    """gate() with `code`: why not, as a reason code (nobody, token, availability()'s code, or switched_off; None when enabled). The one check a run (prepare,
    through gate) and the readiness answer (readiness.py) make."""
    found = availability()
    on = enabled(conn)
    token = user is not None and user.get('token_id') is not None
    reason = (tr('不知道是谁在运行，Python 步骤不运行', 'nobody is signed in for this run, so Python steps do not run') if user is None else
              tr('令牌和智能体不能运行 Python 步骤，要建设者在页面上或按计划运行', 'a token or an agent cannot run a Python step; a builder at the page or a schedule can') if token else
              found['reason'] if not found['available'] else
              None if on else tr('管理员还没有在这个工作区打开 Python 步骤', 'an admin has not turned on Python steps in this workspace'))
    code = ('nobody' if user is None else 'token' if token else found.get('code') if not found['available'] else None if on else 'switched_off')
    return {'enabled': found['available'] and on and user is not None and not token, 'reason': reason, 'code': code, 'available': found['available'], 'switched_on': on,
            'runtime': found['runtime'], 'limits': LIMITS}


def unavailable_text(sid: str, reason: str | None) -> str:
    return tr(f'步骤 {sid}：这里不能运行 Python 步骤：{reason}', f'Step {sid}: Python steps cannot run here: {reason}')


def _admit(ctx: dict, step: dict) -> list:
    """The gate and the run's Python budget, before anything runs: ValueError with the reason. The run's time spent so far (a one-item list)."""
    gate_of = ctx.get('python_gate')
    state = gate_of() if gate_of else {'enabled': False, 'reason': tr('这里没有打开 Python 步骤', 'Python steps are not turned on here')}
    if not state['enabled']:
        raise ValueError(unavailable_text(step['id'], state['reason']))
    spent = ctx.setdefault('python_spent', [0.0])
    if spent[0] >= LIMITS['run_python_seconds']:
        raise ValueError(tr(f'步骤 {step["id"]}：这次运行的 Python 步骤一共已经用了 {LIMITS["run_python_seconds"]} 秒，没有再运行', f'Step {step["id"]}: the Python steps of this run have used {LIMITS["run_python_seconds"]} seconds in all, so this one was not run'))
    return spent


def _in_turn(step: dict, record: dict, work, spent: list | None = None, lease=None):
    """`work()` with the one-at-a-time lock (refused after waiting the wall time); a failure gets the step's id and record, its message stays ours. The time it
    took goes on the run's budget and back to the SQLite lease."""
    waited = time.monotonic()
    if not _ONE_AT_A_TIME.acquire(timeout=LIMITS['wall_seconds']):
        raise ValueError(tr(f'步骤 {step["id"]}：另一个 Python 步骤正在运行，等了 {LIMITS["wall_seconds"]} 秒还没轮到，请稍后再试', f'Step {step["id"]}: another Python step is running and this one waited {LIMITS["wall_seconds"]} seconds; try again shortly'))
    try:
        return work()
    except PythonStepFailed as exc:
        exc.detail = {'id': step['id'], **record, **exc.detail}
        raise PythonStepFailed(tr(f'步骤 {step["id"]}：{exc}', f'Step {step["id"]}: {exc}'), exc.detail) from None
    finally:
        _ONE_AT_A_TIME.release()
        took = time.monotonic() - waited
        if spent is not None:
            spent[0] += took
        if lease is not None:
            lease.extend(took)   # the sandbox's time is not the engine's


def prepare(engine, ctx: dict, step: dict, src: str, source_columns: list[dict], answers: str, lease=None) -> dict:
    """A map step: run it over the rows of `src` and make the table `answers` (rid, v0…) beside them; the node's record. Refused when Python steps are not
    available or not switched on, before anything runs."""
    spent = _admit(ctx, step)
    q = lambda name: '"' + name.replace('"', '""') + '"'
    reads = step['reads']
    row = table_row(engine, src)   # rowid, or its other name when a column is called rowid (sql_names)
    rows = [(r[0], dict(zip(reads, r[1:]))) for r in engine.execute(f'SELECT {row}, {", ".join(q(c) for c in reads)} FROM {src} ORDER BY {row}')]
    width = len(step['columns'])
    engine.execute(f'DROP TABLE IF EXISTS temp.{answers}')
    engine.execute(f'CREATE TEMP TABLE {answers} (rid INTEGER PRIMARY KEY{"".join(f", v{i}" for i in range(width))})')
    batch: list = []
    insert = f'INSERT INTO temp.{answers} VALUES ({",".join("?" * (width + 1))})'

    def on_row(rid, values):
        batch.append((rid, *values))
        if len(batch) >= BATCH:
            engine.executemany(insert, batch)
            batch.clear()
    record = {'step_sha256': step_sha256(step), 'code_sha256': code_sha256(step), 'mode': step.get('mode', 'map'), 'reads': reads,
              'columns': step['columns'], 'runtime': runtime_record(), 'limits': LIMITS}

    def work():
        _, detail = _sandbox_run(step, rows, on_row)
        _flush(engine, insert, batch, detail)
        return detail
    return {**record, **_in_turn(step, record, work, spent, lease)}


def _flush(engine, insert: str, batch: list, detail: dict) -> None:
    if batch:
        try:
            engine.executemany(insert, batch)
        except Exception:   # whatever the write says may quote the guest's values: a fixed message and a bad_output record only
            raise PythonStepFailed(tr('Python 步骤的输出写不进去。没有写任何东西', 'The Python step gave output that could not be written. Nothing was written'),
                                   {**detail, 'outcome': 'bad_output'}) from None
        batch.clear()


def prepare_table(engine, ctx: dict, step: dict, sources: list, target: str, lease=None) -> dict:
    """A table step: run it over the tables of its inputs (`sources`: [(step id, table, the column names a person sees)], every row, in rowid order, never a
    hidden column or the rowid) and make `target`, a table of the declared columns holding the rows that came back, written in batches. The node's record.
    Refused when Python steps are not available or not switched on, before anything runs."""
    spent = _admit(ctx, step)
    q = lambda name: '"' + name.replace('"', '""') + '"'
    names = [c['name'] for c in step['columns']]
    engine.execute(f'DROP TABLE IF EXISTS temp.{target}')
    engine.execute(f'CREATE TEMP TABLE {target} ({", ".join(q(n) for n in names)})')
    insert = f'INSERT INTO temp.{target} VALUES ({",".join("?" * len(names))})'
    batch: list = []

    def on_row(_, values):
        batch.append(tuple(values))
        if len(batch) >= BATCH:
            engine.executemany(insert, batch)
            batch.clear()

    def rows_of(table: str, columns: list[str]):
        for row in engine.execute(f'SELECT {", ".join(q(c) for c in columns)} FROM {table} ORDER BY {table_row(engine, table)}'):
            yield dict(zip(columns, row))
    record = {'step_sha256': step_sha256(step), 'code_sha256': code_sha256(step), 'mode': 'table', 'inputs': [ref for ref, _, _ in sources],
              'columns': step['columns'], 'runtime': runtime_record('table'), 'limits': LIMITS, 'table_limits': TABLE_LIMITS}

    def work():
        _, detail = _table_run(step, [(ref, rows_of(table, columns)) for ref, table, columns in sources], on_row)
        _flush(engine, insert, batch, detail)
        return detail
    return {**record, **_in_turn(step, record, work, spent, lease)}


def _tightened(limits) -> dict:
    """run_table's caps: TABLE_LIMITS with rows_out at RUN_TABLE_ROWS_OUT, and what a caller asked to lower (rows_in, input_mib, rows_out): never higher than
    these, never another limit."""
    own = {**TABLE_LIMITS, 'rows_out': min(RUN_TABLE_ROWS_OUT, TABLE_LIMITS['rows_out'])}
    caps = dict(own)
    if limits is None:
        return caps
    if not isinstance(limits, dict):
        raise ValueError(tr('limits 要写成 {名字: 数}', 'limits must be written as {name: number}'))
    for key, value in limits.items():
        if key not in ('rows_in', 'input_mib', 'rows_out') or isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= own[key]:
            raise ValueError(tr(f'limits 只能把 rows_in、input_mib、rows_out 调低（1 到 Python 步骤自己的上限）：{key}', f'limits can only lower rows_in, input_mib or rows_out (1 up to the step\'s own limit): {key}'))
        caps[key] = value
    return caps


def _scalar(value) -> bool:
    return value is None or isinstance(value, (bool, int, str)) or (isinstance(value, float) and math.isfinite(value))


def _check_tables(tables) -> list[tuple[str, list]]:
    if not isinstance(tables, dict) or not 1 <= len(tables) <= TABLE_LIMITS['inputs']:
        raise ValueError(tr(f'tables 要写成 1 到 {TABLE_LIMITS["inputs"]} 张有名字的表', f'tables must be 1 to {TABLE_LIMITS["inputs"]} named tables'))
    out = []
    for name, rows in tables.items():
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or '\n' in name:
            raise ValueError(tr('表名要写 1 到 100 个字，不能换行', 'A table name must be 1 to 100 characters, with no line break'))
        if not isinstance(rows, list) or not all(isinstance(r, dict) and all(isinstance(k, str) and _scalar(v) for k, v in r.items()) for r in rows):
            raise ValueError(tr(f'表 {name} 要写成一组行，每行是 {{列名: 单个值}}', f'The table {name} must be a list of rows, each {{column: a single value}}'))
        out.append((name, rows))
    return out


def run_table(conn, user: dict | None, tables: dict, code: str, columns: list[dict], limits: dict | None = None, *, granted: bool = False) -> dict:
    """Table-mode code run over tables held in memory ({name: [{column: value}, ...]}, up to TABLE_LIMITS['inputs']), for a caller that is not a pipeline. The
    same gate as a step (the admin's switch, the runtime and self-test, a person and never a token or nobody), the same sandbox, limits and output checks;
    `limits` may only lower rows_in, input_mib and rows_out. Writes nothing: {'rows': [{column: value as a dataset keeps it}], 'record': the run record}.
    ValueError before anything runs; PythonStepFailed (a ValueError, its message ours, the guest's words in `detail`) when the run fails.

    `granted`: the caller has already checked that a token may run this code (published_functions: a published function, through a confirmed agent profile
    that names it): the token is then gated like its person. Nothing else changes: the admin's switch, the runtime and the self-test still decide.

    It holds every row it returns in memory, as Python objects: about 277 MiB for a 48 MiB output. So its own rows_out is RUN_TABLE_ROWS_OUT (20,000), not a
    step's 200,000; a future caller that needs more must stream the rows (an on_row like prepare_table's) or keep rows_out low, never raise it."""
    state = gate(conn, {**user, 'token_id': None} if granted and user is not None else user)
    if not state['enabled']:
        raise ValueError(tr(f'这里不能运行 Python 步骤：{state["reason"]}', f'Python steps cannot run here: {state["reason"]}'))
    caps = _tightened(limits)
    named = _check_tables(tables)
    step = {'id': 'table', 'mode': 'table', 'code': code, 'inputs': [name for name, _ in named], 'columns': columns}
    label = tr('Python 代码', 'Python code')
    _check_code(step, label, 'tables')
    _new_columns(step, label, [], {})
    record = {'step_sha256': step_sha256(step), 'code_sha256': code_sha256(step), 'mode': 'table', 'inputs': step['inputs'], 'columns': columns,
              'runtime': runtime_record('table'), 'limits': LIMITS, 'table_limits': caps}
    kept, detail = _in_turn(step, record, lambda: _table_run(step, named, None, caps))
    names = [c['name'] for c in columns]
    return {'rows': [dict(zip(names, values)) for values in kept], 'record': {**record, **detail}}


@contextmanager
def server_off(reason: str | None):
    """For tests: the server-wide switch for the length of a block."""
    was = _SERVER_OFF[0]
    _SERVER_OFF[0] = reason
    try:
        yield
    finally:
        _SERVER_OFF[0] = was


def main(argv: list[str]) -> int:
    if argv[:1] == ['install']:
        path = install(source=argv[1] if len(argv) > 1 else None)
        print(f'installed {RUNTIME["name"]} at {path}')
        return 0
    if argv[:1] == ['check']:
        found = availability()
        print(json.dumps({k: found[k] for k in ('available', 'reason')}, ensure_ascii=False))
        return 0 if found['available'] else 1
    print('usage: python -m ontology_poc_generator.pipeline_python install [zip] | check')
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
