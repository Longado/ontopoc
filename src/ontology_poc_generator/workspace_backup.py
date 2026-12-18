"""Backup, restore and verify-backup of the workspace folder: `ontopoc backup | verify-backup | restore` (also `python -m ontology_poc_generator.workspace_backup`).

A command for the person who runs the server, on the machine that holds the data; no HTTP route and no MCP tool (a test greps both). A backup is a folder
ontopoc-backup-<UTC time>-<4 hex> under a backup root: workspace.sqlite (one online copy, a single backup call from a read-only connection), files/ (the run files
and per-run folders the views need) and MANIFEST.json (size and sha256 of each file, counts, no name or datum). sources.key is never in it. Transient or rebuilt
names are left out; any other name in the data folder is left out with a warning.

The checks (the security review's S1 to S9, tests/test_workspace_backup.py): a file from a backup is never trusted (its sqlite_master and every known table's shape
are compared with what this build makes, then it is opened with trusted_schema OFF); nothing runs as root; the backup root is opened once by descriptor; names are
never taken from the manifest; retention (--keep N, N >= 1) removes only our own folders, never the new one, never after a failure.
Exit codes: 0 done, 1 a check failed, 2 usage or a path that is not there, 3 the file is newer than this build, 4 a link where a folder was named."""
from __future__ import annotations

import argparse
import contextlib
import errno
import functools
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

from ontology_poc_generator import __version__, audit_log, lang, log_chain, schema_version, source_vault, sql_shape, table_forms
from ontology_poc_generator.lang import tr
from ontology_poc_generator.schema_version import SchemaError, SchemaTooNew

FORMAT = 1
PREFIX = 'ontopoc-backup-'
BACKUP_NAME = re.compile(r'^ontopoc-backup-\d{8}T\d{6}Z-[0-9a-f]{4}$')
RUN_FILE = re.compile(r'^\d{8}T\d{6,12}Z-[0-9a-f]{8}(\.bundle)?\.json$')   # ontology_server.SAVED_NAME and its bundle
RUN_DIRS = ('forms', 'rules', 'references', 'acceptance', 'derived', 'cards', 'code_meanings')
DIR_FILE = re.compile(r'^[0-9A-Za-z][0-9A-Za-z_.-]{0,127}\.json$')
DB = 'workspace.sqlite'
KEY = 'sources.key'
MANIFEST = 'MANIFEST.json'
MANIFEST_LIMIT = 4 * 1024 * 1024
MANIFEST_DEPTH = 6
CHUNK = 1 << 20
MAX_FILES = 20000
SKIPPED_SILENTLY = {'jobs', 'staged', 'model_calls.jsonl', 'first-admin-code', DB + '-wal', DB + '-shm', '.ontopoc-demo', '.ontopoc-demo-ready', 'demo-admin-password.txt'}
SKIPPED_PATTERNS = (re.compile(r'\.part$'), schema_version.UPGRADE_COPY, re.compile(r'^\.sources\.key\.'), re.compile(r'^\.tmp-'))
NEEDS = 3   # a file at the backup root's folder and its temp copy, and the upgrade's own copy: about this many times the size must be free


class BackupError(SchemaError):
    """A refusal or a failed check; str() is in the asker's language (zh and en hold both). code is the exit code."""
    code = 1


class UsageError(BackupError):
    code = 2


def _err(zh: str, en: str, cls=BackupError) -> BackupError:
    return cls(zh, en)


def _owner() -> int | None:
    return schema_version.owner()


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _shown(name: str) -> str:
    """A top-level name of the data folder, safe to print (printable, short)."""
    return ''.join(c if c.isprintable() else '?' for c in name)[:80]


def _refuse_root() -> None:
    if hasattr(os, 'geteuid') and os.geteuid() == 0:
        raise _err('不要用 root 运行备份、检查或恢复：只读地打开 WAL 文件会在数据文件夹里留下属于 root 的 -wal、-shm，服务之后可能读不了数据库。请用运行服务的用户。',
                   'Do not run backup, verify-backup or restore as root: opening a WAL file read-only leaves -wal and -shm files in the data folder that root would own, and the service '
                   'could then lose the database. Use the user that runs the service.')


def _free_bytes(fd: int) -> int:
    info = os.fstatvfs(fd)
    return info.f_bavail * info.f_frsize


# --- what the data folder holds -----------------------------------------------------------------------------------------------------------------------------

def classify(name: str) -> str:
    """'include' (copied into files/), 'db' (the database), 'key', 'skip' (transient or rebuilt) or 'unknown' (left out with a warning)."""
    if name == DB:
        return 'db'
    if name == KEY:
        return 'key'
    if RUN_FILE.match(name) or name in RUN_DIRS:
        return 'include'
    if name in SKIPPED_SILENTLY or any(p.search(name) for p in SKIPPED_PATTERNS):
        return 'skip'
    return 'unknown'


# The columns the code seals with source_vault (card 3.3): module -> (table, column). A test fails when another module seals.
SEALED_BY_MODULE = {'workspace_sources.py': (('data_source', 'secret'),), 'outside_mcp.py': (('outside_mcp_server', 'secret'),), 'writeback.py': (('writeback_secret', 'sealed'),),
                    'notice_email.py': (('setting', 'value'),)}   # setting 'smtp': a JSON text with the sealed 'secret'
SEALED = tuple(sorted({pair for pairs in SEALED_BY_MODULE.values() for pair in pairs}))

# What the build makes on first use besides tables (a test fails when src makes an index or trigger that is not named here).
FIRST_USE_INDEXES = frozenset('''agent_request_idem agent_request_record agent_request_token ask_budget_who doc_passage_element function_ask_call_user notify_attempt_delivery
notify_delivery_run outside_call_token outside_call_user writeback_send_action'''.split())
APPEND_ONLY = ('agent_request', 'function_ask_call', 'outside_call')   # each with <table>_no_update and <table>_no_delete
FTS = ('doc_terms_all', 'doc_terms_builders', 'doc_terms_waiting')
FTS_SHADOWS = tuple(f'{name}_{part}' for name in FTS for part in ('data', 'idx', 'content', 'docsize', 'config'))
DATASET_TABLE = re.compile(r'^ds_\d+$')
RUN_VIEW = re.compile(r'__[0-9a-f]{8}$')
PLAIN_INDEX = re.compile(r'^CREATE (?:UNIQUE )?INDEX "?\w+"? ON "?\w+"? ?\((?: ?"?\w+"?(?: COLLATE \w+)?(?: ASC| DESC)?,?)+ ?\)(?: WHERE [\w "\'=<>!(),.]+)?$', re.I)


def _flat(sql: str | None) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'\s+;?$', '', sql or '').strip())


def _trigger_sql(table: str, kind: str) -> str:
    event = 'UPDATE' if kind == 'update' else 'DELETE'
    return f"CREATE TRIGGER {table}_no_{kind} BEFORE {event} ON {table} BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"


@functools.lru_cache(maxsize=1)
def _fresh() -> dict:
    """What this build makes in a new workspace: {(type, name): its text as SQLite stores it}."""
    from ontology_poc_generator.workspace_store import open_workspace
    conn = open_workspace(':memory:')
    try:
        return {(t, n): s or '' for t, n, s in conn.execute('SELECT type, name, sql FROM sqlite_master')}
    finally:
        conn.close()


def known_objects() -> dict:
    """Every table, index and trigger name this build makes: a new file's, and what is made on first use."""
    fresh = _fresh()
    out = {kind: {n for (t, n) in fresh if t == kind} for kind in ('table', 'index', 'trigger', 'view')}
    out['table'] |= set(table_forms.FORMS) | set(FTS) | set(FTS_SHADOWS)
    out['index'] |= set(FIRST_USE_INDEXES)
    out['trigger'] |= {f'{t}_no_{k}' for t in APPEND_ONLY for k in ('update', 'delete')}
    return out


MAX_TABLE_TEXT = 65536   # a table's text is never longer than this
CONSTRAINT_STARTS = {('k', 'primary'), ('k', 'unique'), ('k', 'foreign'), ('k', 'check'), ('k', 'constraint')}   # an item that starts so is a table constraint, not a column
STAGED_TABLE = re.compile(r'^ontopoc_staged_[0-9a-f]{16}$')   # the table a copy in pieces fills (import_staging), left behind by an import that stopped


@functools.lru_cache(maxsize=1)
def _shipped() -> dict:
    """{table: [(items, tail)]}: every text of the table this repo has shipped (table_forms), the text a new file has now, and each of them as an upgrade rebuilds it."""
    from ontology_poc_generator.workspace_store import form_changes
    texts: dict = {}
    for name, forms in table_forms.FORMS.items():
        texts.setdefault(name, []).extend(forms)
    for (kind, name), sql in _fresh().items():
        if kind == 'table' and not name.startswith('sqlite_'):
            texts.setdefault(name, []).append(sql)
    out: dict = {}
    for name, forms in texts.items():
        for form in forms:
            for text in [form] + [change(form) for change in form_changes().get(name, ())]:
                _, _, items, tail = sql_shape.parse(text)
                out.setdefault(name, set()).add((items, tail))
    return out


@functools.lru_cache(maxsize=1)
def _extras() -> dict:
    """{table: {column: its canonical item}}: the columns an upgrade appends to a table's text, as the registry (workspace_store.added_columns) declares them."""
    from ontology_poc_generator.workspace_store import added_columns
    out: dict = {}
    for (table, column), declared in added_columns().items():
        out.setdefault(table, {})[column] = sql_shape.item(f'{column} {declared}')
    return out


@functools.lru_cache(maxsize=1)
def _fts_reference() -> dict:
    """{name: parsed text} of the fts5 tables and their shadow tables as the build's own statements make them (document_answers), in a memory database."""
    from ontology_poc_generator import document_answers
    conn = sqlite3.connect(':memory:')
    try:
        conn.executescript(document_answers._SCHEMA)
        return {n: sql_shape.parse(sql) for n, sql in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name LIKE 'doc_terms%'").fetchall()}
    except sqlite3.DatabaseError:   # this SQLite has no fts5: such a table cannot be vouched for
        return {}
    finally:
        conn.close()


def table_ok(name: str, sql: str, datasets=()) -> bool:
    """Whether a table's stored text is exactly one this build could have made; nothing about what the text might do is judged.
    - a table with shipped forms (table_forms, today's new file, and the rebuilds an upgrade makes): its items start with exactly the items of one of them, and each item
      after is a column an upgrade appends (workspace_store.added_columns), none twice;
    - the fts5 tables and their shadow tables: equal to what the build's own statement makes in a memory database;
    - a dataset's rows (ds_<n>, a table the file's dataset rows name, or a staged copy): exactly one name TEXT item for each column, as the build writes them.
    Anything longer than MAX_TABLE_TEXT, or not readable as one CREATE TABLE, is refused."""
    if len(sql) > MAX_TABLE_TEXT:
        return False
    try:
        kind, parsed_name, items, tail = sql_shape.parse(sql)
    except sql_shape.Refused:
        return False
    if name in FTS or name in FTS_SHADOWS:
        return _fts_reference().get(name) == (kind, parsed_name, items, tail)
    if kind != 'table' or parsed_name != name.lower():
        return False
    shipped = _shipped().get(name)
    if shipped is None:
        if not (DATASET_TABLE.match(name) or STAGED_TABLE.match(name) or name in datasets):
            return False
        columns = [it[0][1] for it in items if len(it) == 2 and it[0][0] == 'n']
        return not tail and len(columns) == len(items) == len(set(columns)) and all(it[1] == ('n', 'text') for it in items)
    extras = _extras().get(name, {})
    for form, form_tail in shipped:
        cut = next((i for i, it in enumerate(form) if it[0] in CONSTRAINT_STARTS), len(form))   # the form's columns, then its table constraints
        columns, constraints = form[:cut], form[cut:]
        # SQLite writes an added column into the text after the last column and before the table constraints
        rest = items[len(columns):len(items) - len(constraints)]
        if (tail == form_tail and len(items) >= len(form) and items[:len(columns)] == columns and items[len(items) - len(constraints):] == constraints
                and all(it and it[0][0] == 'n' and extras.get(it[0][1]) == it for it in rest) and len({it[0] for it in rest}) == len(rest)):
            return True
    return False


def _user_version(conn) -> int:
    return conn.execute('PRAGMA user_version').fetchone()[0]


def _trigger_table(sql: str) -> str | None:
    """The table a CREATE TRIGGER statement is on."""
    found = re.search(r'\bON\s+["`\[]?(\w+)', sql or '', re.I)
    return found.group(1) if found else None


def schema_problems(conn) -> tuple[dict, list[str]]:
    """({kind: how many} of what the file holds that this build does not make, [names of run views]). Reads sqlite_master only: nothing runs."""
    fresh, known = _fresh(), known_objects()
    try:   # the tables a dataset's rows are kept in (ds_<id> now; an older file named them otherwise): plain tables of the file's own, never code
        datasets = {r[0] for r in conn.execute('SELECT table_name FROM dataset')}
    except sqlite3.DatabaseError:
        datasets = set()
    wanted_triggers = {f'{t}_no_{k}': _trigger_sql(t, k) for t in APPEND_ONLY for k in ('update', 'delete')}
    bad: dict = {}
    run_views = []
    tables, triggers = set(), {}
    for kind, name, table, sql in conn.execute('SELECT type, name, tbl_name, sql FROM sqlite_master').fetchall():
        raw, sql = sql or '', _flat(re.sub(r'--[^\n]*', '', sql or ''))
        ok = True
        if name.startswith('sqlite_'):
            ok = kind in ('table', 'index')
        elif kind == 'trigger':
            ok = (kind, name) in fresh and _flat(fresh[(kind, name)]) == sql or wanted_triggers.get(name) == sql
        elif kind == 'view':
            if RUN_VIEW.search(name):
                run_views.append(name)
            else:
                ok = False
        elif kind == 'index':
            ok = name in known['index'] and (PLAIN_INDEX.match(sql) is not None or _flat(fresh.get((kind, name))) == sql)
        elif kind == 'table':
            ok = table_ok(name, raw, datasets)
        else:
            ok = False
        if not ok:
            bad[kind] = bad.get(kind, 0) + 1
        elif kind == 'table':
            tables.add(name)
        elif kind == 'trigger':
            triggers[name] = sql
    at_this_version = _user_version(conn) >= schema_version.current()   # an older file gets a later step's tables and triggers when it is opened (upgraded)
    if at_this_version:
        gone = sum(1 for (kind, name) in fresh if kind == 'table' and not name.startswith('sqlite_') and name not in tables)
        if gone:   # a table the new file has is not made again on opening a file already at this version
            bad['missing table'] = gone
    expected = {name: _flat(text) for (kind, name), text in fresh.items()
                if kind == 'trigger' and (at_this_version or _trigger_table(text) in tables)}   # a new file's triggers: all at this version, else those of the tables the file holds
    expected.update({f'{t}_no_{k}': _trigger_sql(t, k) for t in APPEND_ONLY if t in tables for k in ('update', 'delete')})   # and a first-use table's, once the table is there
    missing = sum(1 for name, text in expected.items() if triggers.get(name) != text)
    if missing:   # a dropped trigger is not repaired on opening a file that is already at this version, so a file that lacks one is refused
        bad['missing trigger'] = missing
    return bad, run_views


def _problem_error(bad: dict) -> BackupError:
    parts = ', '.join(f'{n} {k}' for k, n in sorted(bad.items()))
    return _err(f'这份备份里的数据库和本版本建出来的不一致（{parts}：多了本版本不会建立的内容，或缺了应有的触发器），所以不打开它，也不恢复。可能是被人改过，或是更新版本的 OntoPoc 做的。没有做任何改动。',
                f'The database in this backup does not match what this build makes ({parts}: objects it never makes, or triggers it lacks), so it is not opened and not restored. It may have been changed by hand, or made by a '
                'newer OntoPoc. Nothing was changed.')


# --- descriptors ---------------------------------------------------------------------------------------------------------------------------------------------

def _dir_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _open_dir(path_or_name, dir_fd=None) -> int:
    return os.open(path_or_name, _dir_flags(), dir_fd=dir_fd)


class LinkRefused(BackupError):
    code = 4


def _open_user_dir(path, dir_fd=None) -> int:
    """A folder the user named, opened O_NOFOLLOW. Looked at with lstat first (on macOS a link under O_NOFOLLOW | O_DIRECTORY reports ENOTDIR, not ELOOP): a missing
    path or one that is not a folder is a usage error (exit 2), a link a refusal of its own (exit 4); never a traceback."""
    try:
        mode = os.lstat(path, dir_fd=dir_fd).st_mode
    except (FileNotFoundError, NotADirectoryError):
        raise _err('指定的备份或文件夹不存在。', 'The backup or folder you named does not exist.', UsageError) from None
    if stat.S_ISLNK(mode):
        raise _err('指定的备份或文件夹是一个链接，不会跟随它。请给出真实的路径。', 'The backup or folder you named is a link, and links are not followed. Give the real path.', LinkRefused)
    if not stat.S_ISDIR(mode):
        raise _err('指定的路径不是文件夹。', 'The path you named is not a folder.', UsageError)
    try:
        return _open_dir(path, dir_fd)
    except OSError as exc:
        raise _err(f'打不开指定的文件夹（{errno.errorcode.get(exc.errno, exc.errno)}）。', f'The folder you named cannot be opened ({errno.errorcode.get(exc.errno, exc.errno)}).') from None


def _identity(info) -> tuple:
    return info.st_dev, info.st_ino


def _check_dir_fd(fd: int, zh: str, en: str) -> None:
    if schema_version.unsafe_folder(os.fstat(fd)):
        raise _err(f'{zh}不属于运行这条命令的用户，或者组、其他人可写。请先改：chmod 700（并确认它属于这个用户；Docker 的卷要属于 uid 10001）。没有做任何改动。',
                   f'The {en} is not owned by the user running this command, or is writable by its group or others. Fix it first: chmod 700 (and make sure that user owns it; '
                   'a Docker volume must belong to uid 10001). Nothing was changed.')


def _ancestors(path: str):
    path = os.path.realpath(path)
    while True:
        yield path
        parent = os.path.dirname(path)
        if parent == path:
            return
        path = parent


def _inside(root_path: str, data_path: str) -> bool:
    """True when root is the data folder or under it, by realpath and by (device, inode) of each parent, so a link into it does not get past."""
    try:
        wanted = _identity(os.stat(data_path))
    except OSError:
        return False
    data_real = os.path.realpath(data_path)
    for parent in _ancestors(root_path):
        if parent == data_real:
            return True
        try:
            if _identity(os.stat(parent)) == wanted:
                return True
        except OSError:
            continue
    return False


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _create(dir_fd: int, name: str) -> int:
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
    os.fchmod(fd, 0o600)
    return fd


def _read_file(dir_fd: int, name: str, limit: int | None = None):
    """Chunks of a regular file opened O_NOFOLLOW; a link, a folder or a special file is refused."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0), dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENXIO, errno.EMLINK):
            raise _err('备份里有链接或特殊文件，不读取它。', 'The backup holds a link or a special file; it is not read.') from None
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise _err('备份里有链接或特殊文件，不读取它。', 'The backup holds a link or a special file; it is not read.')
        if limit is not None and info.st_size > limit:
            raise _err('文件超过了允许的大小。', 'A file is larger than allowed.')
        while True:
            chunk = os.read(fd, CHUNK)
            if not chunk:
                return
            yield chunk
    finally:
        os.close(fd)


def _put(dir_fd: int, name: str, chunks) -> tuple[int, str]:
    """Writes chunks into a new file (O_EXCL, 0600, fsync); returns (size, sha256) of what was written."""
    fd = _create(dir_fd, name)
    digest, size = hashlib.sha256(), 0
    try:
        for chunk in chunks:
            _write_all(fd, chunk)
            digest.update(chunk)
            size += len(chunk)
        os.fsync(fd)
    finally:
        os.close(fd)
    return size, digest.hexdigest()


def _mkdir(dir_fd: int, name: str) -> int:
    os.mkdir(name, 0o700, dir_fd=dir_fd)
    fd = _open_dir(name, dir_fd)
    os.fchmod(fd, 0o700)
    return fd


def _fsync_dir(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError:
        pass


def _remove_tree(parent_fd: int, name: str) -> None:
    shutil.rmtree(name, dir_fd=parent_fd, ignore_errors=True)   # by descriptor: a link inside is removed as a link and never followed


@contextlib.contextmanager
def _open_path(root_fd: int, name: str):
    """(descriptor of the folder holding a/b/c under root_fd, 'c'): each folder opened O_NOFOLLOW, closed on the way out."""
    parts, opened, fd = name.split('/'), [], root_fd
    try:
        for part in parts[:-1]:
            fd = _open_dir(part, fd)
            opened.append(fd)
        yield fd, parts[-1]
    finally:
        for o in opened:
            os.close(o)


def _digest(root_fd: int, name: str) -> tuple[int, str]:
    digest, size = hashlib.sha256(), 0
    with _open_path(root_fd, name) as (fd, leaf):
        for chunk in _read_file(fd, leaf):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


# --- the read-only source ------------------------------------------------------------------------------------------------------------------------------------

def _ro(path) -> sqlite3.Connection:
    """A read-only connection with trusted_schema off; use it as contextlib.closing(_ro(path))."""
    try:
        conn = sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro', uri=True)
        conn.execute('PRAGMA trusted_schema = OFF')
    except sqlite3.DatabaseError:
        raise _err('数据库读不出来，这份备份不能用。', 'The database cannot be read; this backup cannot be used.') from None
    return conn


def _idle_remove(path: str) -> None:
    """Removes -wal and -shm that our read made, when nobody else holds them (a posix lock on the whole -shm file is free), as SQLite itself does on the last close."""
    try:
        import fcntl
        fd = os.open(path + '-shm', os.O_RDWR | os.O_NOFOLLOW)
    except (ImportError, OSError):
        return
    try:
        info = os.fstat(fd)
        if info.st_uid != _owner():
            return
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
        try:
            wal = path + '-wal'
            if os.path.lexists(wal) and os.lstat(wal).st_size == 0 and stat.S_ISREG(os.lstat(wal).st_mode):
                os.unlink(wal)
            os.unlink(path + '-shm')
        except OSError:
            pass
    finally:
        os.close(fd)


class _Source:
    """The workspace file opened read-only. A read-only open of a WAL file makes -wal and -shm beside it; those that were not there before are removed again."""

    def __init__(self, path: Path):
        self.path = str(path)
        self.before = {suffix: os.path.lexists(self.path + suffix) for suffix in ('-wal', '-shm')}
        self.conn = _ro(path)

    def close(self) -> None:
        self.conn.close()
        if not self.before['-wal'] and not self.before['-shm']:
            _idle_remove(self.path)

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        self.close()


def _sqlite_copy(source: str, target: str) -> None:
    """One call, all pages, from a read-only connection (a stepped copy never finishes under a writer); the copy is then one file with no -wal."""
    src = _ro(source)
    try:
        dest = sqlite3.connect(target)
        try:
            src.backup(dest)
            dest.execute('PRAGMA journal_mode = DELETE')
        finally:
            dest.close()
    finally:
        src.close()


# --- the manifest --------------------------------------------------------------------------------------------------------------------------------------------

def _depth(value, level=0) -> int:
    children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return max([level + 1 if children != () else level] + [_depth(v, level + 1) for v in children])


def _bad_manifest(why_zh: str = '清单文件不能用', why_en: str = 'The manifest cannot be used') -> BackupError:
    return _err(f'{why_zh}。', f'{why_en}.')


def _read_manifest(dir_fd: int) -> dict:
    try:
        data = b''.join(_read_file(dir_fd, MANIFEST, MANIFEST_LIMIT))
    except OSError:
        raise _err('这个文件夹里没有可读的 MANIFEST.json，它不是一份备份。', 'There is no readable MANIFEST.json in this folder; it is not a backup.') from None
    try:
        manifest = json.loads(data.decode('utf-8'))
    except (ValueError, RecursionError):
        raise _bad_manifest('清单文件读不出来（太深或不是 JSON）', 'The manifest cannot be read (too deep, or not JSON)') from None
    if not isinstance(manifest, dict) or _depth(manifest) > MANIFEST_DEPTH:
        raise _bad_manifest('清单文件的结构不对', 'The manifest has the wrong shape')
    fmt = manifest.get('format')
    if not isinstance(fmt, int) or isinstance(fmt, bool) or fmt < 1:
        raise _bad_manifest('清单文件没有版本号', 'The manifest has no format number')
    if fmt > FORMAT:
        raise _err('这份备份是更新版本的 OntoPoc 做的，请用更新的 OntoPoc 检查或恢复它。没有做任何改动。',
                   'This backup was made by a newer OntoPoc; verify or restore it with a newer OntoPoc. Nothing was changed.', SchemaTooNewBackup)
    files = manifest.get('files')
    if not isinstance(files, dict) or len(files) > MAX_FILES:
        raise _bad_manifest('清单文件里的文件表不对', 'The manifest\'s file table is wrong')
    for name, entry in files.items():
        if not _allowed_path(name) or not isinstance(entry, dict) or not isinstance(entry.get('size'), int) or not re.fullmatch(r'[0-9a-f]{64}', str(entry.get('sha256'))):
            raise _bad_manifest('清单文件里有不允许的文件名', 'The manifest names a file that is not allowed')
    return manifest


class SchemaTooNewBackup(BackupError):
    code = 3


def _allowed_path(name) -> bool:
    if name == DB:
        return True
    if not isinstance(name, str) or not name.startswith('files/'):
        return False
    parts = name.split('/')[1:]
    if len(parts) == 1:
        return RUN_FILE.match(parts[0]) is not None
    return len(parts) == 2 and parts[0] in RUN_DIRS and DIR_FILE.match(parts[1]) is not None


# --- opening a backup ----------------------------------------------------------------------------------------------------------------------------------------

def _open_checked(path) -> sqlite3.Connection:
    """The copy opened through the store, which brings an older file up to this build, with trusted_schema off. Only called on a file whose schema was checked."""
    from ontology_poc_generator.workspace_store import open_workspace
    return open_workspace(path, untrusted=True)


def _list_backup(bk_fd: int) -> list[str]:
    """The names a backup holds, found on disk by the fixed lists (never from the manifest); a link, a special file or anything unknown is refused."""
    def refuse():
        return _err('这不是一份完整的备份，或里面有链接、特殊文件或不认识的内容，不读取它。', 'This is not a whole backup, or it holds a link, a special file or something unknown; it is not read.')
    kind = {e.name: os.lstat(e.name, dir_fd=bk_fd).st_mode for e in os.scandir(bk_fd)}
    if set(kind) != {DB, MANIFEST, 'files'} or not (stat.S_ISREG(kind[DB]) and stat.S_ISREG(kind[MANIFEST]) and stat.S_ISDIR(kind['files'])):
        raise refuse()
    names = [DB]
    files_fd = _open_dir('files', bk_fd)
    try:
        for entry in sorted(os.listdir(files_fd)):
            mode = os.lstat(entry, dir_fd=files_fd).st_mode
            if RUN_FILE.match(entry) and stat.S_ISREG(mode):
                names.append(f'files/{entry}')
            elif entry in RUN_DIRS and stat.S_ISDIR(mode):
                sub = _open_dir(entry, files_fd)
                try:
                    for inner in sorted(os.listdir(sub)):
                        if not (DIR_FILE.match(inner) and stat.S_ISREG(os.lstat(inner, dir_fd=sub).st_mode)):
                            raise refuse()
                        names.append(f'files/{entry}/{inner}')
                finally:
                    os.close(sub)
            else:
                raise refuse()
    finally:
        os.close(files_fd)
    return names


def _sizes(bk_fd: int, names: list[str]) -> dict:
    out = {}
    for name in names:
        with _open_path(bk_fd, name) as (fd, leaf):
            out[name] = os.lstat(leaf, dir_fd=fd).st_size
    return out


def _copy_files(src_fd: int, names: list[str], manifest: dict, dest_fd: int, drop_files: bool = False) -> None:
    """The named files from src into dest (folders made 0700 as needed), each opened O_NOFOLLOW and hashed as it is read once: what is written is what was hashed, and it
    is checked against the manifest. Used to copy a backup into the temp folder and the checked copies into the target (drop_files: the run files go to the top of
    the data folder, as the server keeps them)."""
    made: dict = {}

    def dir_for(parts):
        key = '/'.join(parts)
        if key not in made:
            made[key] = _mkdir(dir_for(parts[:-1]) if len(parts) > 1 else dest_fd, parts[-1])
        return made[key]
    try:
        for name in names:
            where = name.split('/')
            where = where[1:] if drop_files and where[0] == 'files' else where
            with _open_path(src_fd, name) as (fd, leaf):
                size, digest = _put(dir_for(where[:-1]) if len(where) > 1 else dest_fd, where[-1], _read_file(fd, leaf))
            entry = manifest['files'][name]
            if (size, digest) != (entry['size'], entry['sha256']):
                raise _err('这份备份里的一个文件和清单对不上（大小或 sha256），可能已损坏或被改过。没有做任何改动。',
                           'A file in this backup does not match its manifest (size or sha256); it may be damaged or changed. Nothing was changed.')
    finally:
        for fd in made.values():
            os.close(fd)


class _Checked:
    """A backup copied into a private temp folder under the backup root and checked: the manifest, every sha256 (while copying), the schema (S1) and, through the
    store's own open, the file at this build's version, integrity and the audit chain. Use it as a context; the temp folder is removed on every way out."""

    def __init__(self, folder, key=None):
        self.folder, self.key = Path(folder), key
        self.report: dict = {'warnings': []}

    def __enter__(self):
        _refuse_root()
        folder = self.folder
        parent = os.path.dirname(os.path.abspath(folder))
        self.parent_fd = _open_user_dir(parent)
        try:
            self.bk_fd = _open_user_dir(os.path.basename(folder), self.parent_fd)
            try:
                _check_dir_fd(self.parent_fd, '备份所在的文件夹', 'folder the backup is in')
                _check_dir_fd(self.bk_fd, '备份文件夹', 'backup folder')
                self.manifest = _read_manifest(self.bk_fd)
                names = _list_backup(self.bk_fd)
                if set(names) != set(self.manifest['files']):
                    raise _err('备份里的文件和清单对不上（多了或少了文件）。没有做任何改动。', 'The files in this backup and the manifest do not agree (a file more or less). Nothing was changed.')
                sizes = _sizes(self.bk_fd, names)
                need = sum(sizes.values()) * NEEDS + (1 << 20)
                if need > _free_bytes(self.parent_fd):
                    raise _err('备份所在的磁盘空间不够检查它（需要约三倍大小的空闲空间）。没有做任何改动。', 'There is not enough free space where the backup is to check it (about three times its size). Nothing was changed.')
                self.temp = f'.tmp-verify-{secrets.token_hex(8)}'
                self.temp_fd = _mkdir(self.parent_fd, self.temp)
            except BaseException:
                os.close(self.bk_fd)
                raise
        except BaseException:
            os.close(self.parent_fd)
            raise
        try:
            self.names = names
            _copy_files(self.bk_fd, names, self.manifest, self.temp_fd)
            self.work = '.work'
            work_fd = _mkdir(self.temp_fd, self.work)   # the checks open (and may upgrade) a copy, so the verified bytes in the temp folder stay what the manifest says
            try:
                _put(work_fd, DB, _read_file(self.temp_fd, DB))
            finally:
                os.close(work_fd)
            self.db_path = os.path.join(os.path.realpath(parent), self.temp, self.work, DB)
            self._check(names)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc):
        for fd in (getattr(self, 'temp_fd', None), getattr(self, 'bk_fd', None)):
            if fd is not None:
                os.close(fd)
        if getattr(self, 'temp', None):
            _remove_tree(self.parent_fd, self.temp)
        os.close(self.parent_fd)
        return False

    def _check(self, names):
        report = self.report
        report['files'] = len(names) - 1   # every file under files/, as backup counts them
        with contextlib.closing(_ro(self.db_path)) as conn:
            version = schema_version.read(conn)
            schema_version.refuse_if_newer(version)
            bad, run_views = schema_problems(conn)
        if bad:
            raise _problem_error(bad)
        report['run_views'] = len(run_views)
        report['schema_before'] = version
        for name in names:
            if name.startswith('files/') and name.endswith('.json') and not name.endswith('.bundle.json') and '/' not in name[len('files/'):]:
                if f'{name[:-5]}.bundle.json' not in names:
                    report['warnings'].append(tr('有的运行文件没有对应的 bundle 文件。', 'A run file has no bundle file.'))
                    break
        if run_views:
            _drop_views(self.db_path, run_views)
        conn = _open_checked(self.db_path)
        try:
            report['upgraded'] = version != schema_version.current()
            report['schema_after'] = schema_version.read(conn)
            if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise _err('数据库没有通过完整性检查（integrity_check），这份备份不能用。', 'The database failed its integrity check; this backup cannot be used.')
            report['integrity'] = 'ok'
            result = audit_log.verify(conn)
            report['audit_lines'], report['audit_breaks'] = result['lines'], result['breaks']
            if result['first_break'] is not None:
                raise _err('审计日志的哈希链在这份备份里是断的，这份备份不能用。', 'The audit log\'s hash chain is broken in this backup; it cannot be used.')
            report['datasets'] = conn.execute('SELECT COUNT(*) FROM current_dataset').fetchone()[0]
            report['object_types'] = conn.execute("SELECT COUNT(*) FROM element_state WHERE element_id LIKE 'objtype:%'").fetchone()[0]
            report['accounts'] = conn.execute('SELECT COUNT(*) FROM user').fetchone()[0]
            report['tokens'] = conn.execute('SELECT COUNT(*) FROM api_token').fetchone()[0]
            report['sessions'] = conn.execute('SELECT COUNT(*) FROM session').fetchone()[0]
            with _key_folder(os.path.dirname(self.db_path), self.key) as keydir:
                report.update(_sealed_counts(conn, keydir))
        except sqlite3.DatabaseError as exc:
            raise _err(f'数据库读不出来，这份备份不能用：{type(exc).__name__}', f'The database cannot be read; this backup cannot be used: {type(exc).__name__}') from None
        finally:
            conn.close()


def _drop_views(path: str, names: list[str]) -> None:
    """The views of runs (they carry the run's suffix) are dropped: the next sync rebuilds them from the run files."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute('PRAGMA trusted_schema = OFF')
        conn.execute('BEGIN IMMEDIATE')
        for name in names:
            conn.execute('DROP VIEW "' + name.replace('"', '""') + '"')
        conn.execute('COMMIT')
    finally:
        conn.close()


def _sealed_values(conn):
    for table, column in SEALED:
        try:
            if table == 'setting':
                rows = [(r[0],) for r in conn.execute("SELECT value FROM setting WHERE key = 'smtp'").fetchall()]
            else:
                rows = conn.execute(f'SELECT "{column}" FROM "{table}"').fetchall()   # names from SEALED, a constant of this module
        except sqlite3.OperationalError:   # a table made on first use that this file never used
            continue
        for (value,) in rows:
            if table == 'setting':
                try:
                    value = json.loads(value).get('secret')
                except (ValueError, AttributeError):
                    value = None
            if value:
                yield value


def _sealed_counts(conn, keydir) -> dict:
    """{sealed, sealed_readable, sealed_unreadable}: how many sealed values the file holds and, when keydir holds a sources.key, how many that key opens. Counts only."""
    values = list(_sealed_values(conn))
    out = {'sealed': len(values), 'sealed_readable': None, 'sealed_unreadable': None}
    if keydir is not None:
        readable = 0
        for value in values:
            try:
                source_vault.unseal(keydir, value)
                readable += 1
            except Exception:
                pass
        out['sealed_readable'], out['sealed_unreadable'] = readable, len(values) - readable
    return out


@contextlib.contextmanager
def _key_folder(parent: str, key):
    """A private folder under parent holding a copy of the key file (so source_vault can read it), removed after; None when no key was given."""
    if key is None:
        yield None
        return
    data = _read_key(key)
    folder = Path(parent) / '.keycheck'
    folder.mkdir(mode=0o700)
    try:
        fd = os.open(folder / KEY, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            _write_all(fd, data)
        finally:
            os.close(fd)
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _read_key(key) -> bytes:
    """The key file's 32 bytes: a regular file of exactly 32 bytes (the rule of source_vault._master)."""
    try:
        fd = os.open(key, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        raise _err('钥匙文件打不开（它必须是普通文件，不能是链接）。', 'The key file cannot be opened (it must be a regular file, not a link).') from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size != 32:
            raise _err('钥匙文件必须是恰好 32 个字节的普通文件。', 'The key file must be a regular file of exactly 32 bytes.')
        data = os.read(fd, 33)
    finally:
        os.close(fd)
    if len(data) != 32:
        raise _err('钥匙文件必须是恰好 32 个字节的普通文件。', 'The key file must be a regular file of exactly 32 bytes.')
    return data


# --- verify-backup -------------------------------------------------------------------------------------------------------------------------------------------

def verify(folder, key=None) -> dict:
    """Checks a backup by restoring it into a private temp folder under its own backup root and opening it through the store; the report holds counts only."""
    if key is not None:
        _read_key(key)
    with _Checked(folder, key) as checked:
        report = dict(checked.report)
    report['manifest_format'] = FORMAT
    return report


# --- backup --------------------------------------------------------------------------------------------------------------------------------------------------

def _open_root(to, data_dir) -> tuple[int, str]:
    """The backup root, made (0700) when absent and opened once; (descriptor, its real path). Refuses a link, a folder that is not ours or is writable by others,
    and one inside the data folder."""
    path = os.path.abspath(str(to))
    if _inside(path, str(data_dir)):
        raise _err('备份文件夹不能放在数据文件夹里面（也不能通过链接指进去）。没有做任何改动。', 'The backup folder cannot be inside the data folder (nor through a link into it). Nothing was changed.')
    if not os.path.lexists(path):
        try:
            os.mkdir(path, 0o700)
        except FileNotFoundError:
            raise _err('备份文件夹的上一级不存在。', 'The parent of the backup folder does not exist.', UsageError) from None
    fd = _open_user_dir(path)
    try:
        _check_dir_fd(fd, '备份文件夹', 'backup folder')
        real = os.path.realpath(path)
        if _identity(os.stat(real)) != _identity(os.fstat(fd)):
            raise _err('备份文件夹在打开时被换掉了。', 'The backup folder was replaced while it was opened.')
        if _inside(real, str(data_dir)):
            raise _err('备份文件夹不能放在数据文件夹里面（也不能通过链接指进去）。没有做任何改动。', 'The backup folder cannot be inside the data folder (nor through a link into it). Nothing was changed.')
    except BaseException:
        os.close(fd)
        raise
    return fd, real


def _copy_run_files(data_fd: int, files_fd: int, manifest_files: dict, warnings: list, skipped: list) -> None:
    entries = {e.name: e for e in os.scandir(data_fd)}
    bundles = sorted(n for n in entries if RUN_FILE.match(n) and n.endswith('.bundle.json'))
    runs = sorted(n for n in entries if RUN_FILE.match(n) and not n.endswith('.bundle.json'))
    for name in bundles + runs:   # the bundle first, then the run file: a pair caught between two renames is a bundle without its run, which is harmless
        _copy_one(data_fd, files_fd, name, f'files/{name}', manifest_files, warnings)
    for name in RUN_DIRS:
        if name not in entries:
            continue
        info = os.lstat(name, dir_fd=data_fd)
        if not stat.S_ISDIR(info.st_mode):
            warnings.append(tr(f'{name} 不是文件夹（是链接或别的东西），没有备份它。', f'{name} is not a folder (a link or something else) and was not backed up.'))
            continue
        sub_fd = _open_dir(name, data_fd)
        out_fd = _mkdir(files_fd, name)
        try:
            for inner in sorted(os.listdir(sub_fd)):
                if not DIR_FILE.match(inner):
                    warnings.append(tr(f'{name}/ 里有一个名字不认识的文件，没有备份它。', f'{name}/ holds a file with a name that is not known; it was not backed up.'))
                    continue
                _copy_one(sub_fd, out_fd, inner, f'files/{name}/{inner}', manifest_files, warnings)
        finally:
            os.close(sub_fd)
            os.close(out_fd)
    for name in sorted(entries):
        kind = classify(name)
        if kind == 'unknown':
            skipped.append(_shown(name))
            warnings.append(tr(f'数据文件夹里有不认识的名字“{_shown(name)}”，没有备份它。', f'The data folder holds a name that is not known, "{_shown(name)}"; it was not backed up.'))


def _copy_one(src_fd, dst_fd, name, manifest_name, manifest_files, warnings) -> None:
    try:
        size, digest = _put(dst_fd, name, _read_file(src_fd, name))
    except BackupError:   # a link or a special file at a name the server writes: skipped, said
        warnings.append(tr('有一个运行文件是链接或特殊文件，没有备份它。', 'A run file is a link or a special file and was not backed up.'))
        return
    manifest_files[manifest_name] = {'size': size, 'sha256': digest}


def _self_check(temp_fd: int, temp_path: str, version: int, source_version: int, manifest: dict) -> list:
    """The copy is read back before it is called a backup: hashes, integrity, the audit chain (for a file at this build's version) and the version."""
    warnings = []
    for name, entry in manifest['files'].items():
        if _digest(temp_fd, name) != (entry['size'], entry['sha256']):
            raise _err('备份写出后读回来和写入时不一致，没有留下这份备份。', 'The backup read back differs from what was written; it was not kept.')
    with contextlib.closing(_ro(os.path.join(temp_path, DB))) as conn:
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise _err('备份出来的数据库没有通过完整性检查，没有留下这份备份。', 'The copied database failed its integrity check; the backup was not kept.')
        if schema_version.read(conn) != source_version:
            raise _err('备份出来的数据库的结构版本和原文件不同，没有留下这份备份。', 'The copied database has another schema version than the source; the backup was not kept.')
        if version == schema_version.current():
            result = audit_log.verify(conn)
            if result['first_break'] is not None:
                raise _err('工作区的审计日志哈希链是断的（备份前就断了），没有留下这份备份。请先查清原因。', 'The workspace\'s audit log chain is broken (it was before the backup), so no backup was kept. Find out why first.')
        bad, _ = schema_problems(conn)
        if bad:
            warnings.append(tr('原数据库里有本版本不会建立的内容：这份备份可以保存，但 verify-backup 和 restore 会拒绝它。',
                               'The source database holds objects this build never makes: the backup is kept, but verify-backup and restore will refuse it.'))
    return warnings


def _retention(root_fd: int, keep: int, new_name: str, warnings: list) -> list[str]:
    candidates = sorted((n for n in os.listdir(root_fd) if BACKUP_NAME.match(n) and n != new_name), reverse=True)
    older = candidates[max(keep - 1, 0):]   # the new backup counts as one of the N newest
    removed = []
    for name in older:
        try:
            info = os.lstat(name, dir_fd=root_fd)
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or info.st_uid != _owner():
                raise ValueError
            fd = _open_dir(name, root_fd)
            try:
                _read_manifest(fd)
            finally:
                os.close(fd)
        except (OSError, ValueError, BackupError):
            warnings.append(tr('备份文件夹里有一个名字像备份但不是我们的备份（链接、别人的或没有清单），没有删除它。', 'The backup folder holds a name that looks like a backup but is not one of ours (a link, someone else\'s, or no manifest); it was not removed.'))
            continue
        _remove_tree(root_fd, name)
        try:
            os.lstat(name, dir_fd=root_fd)   # swapped for a link (or otherwise not removable) after the check: it is still there, and is said so
            warnings.append(tr('有一份旧备份在检查之后被换掉或删不掉，没有删除它。', 'An old backup was swapped or could not be removed after it was checked; it was not removed.'))
        except FileNotFoundError:
            removed.append(name)
    return removed


def backup(data_dir, to, keep: int | None = None, rehearse: bool = False) -> dict:
    """One backup of data_dir into a new folder under to. Returns {name, size, files, warnings, removed, unclassified, ...}; raises BackupError (or SchemaTooNew)."""
    _refuse_root()
    if keep is not None and (not isinstance(keep, int) or keep < 1):
        raise _err('--keep 要写 1 或更大的整数。', '--keep must be a whole number of 1 or more.', UsageError)
    data_dir = Path(data_dir)
    db = data_dir / DB
    data_fd = _open_user_dir(str(data_dir))   # a link as the data folder is refused (exit 4), as every other link is
    try:
        if not stat.S_ISREG(os.lstat(DB, dir_fd=data_fd).st_mode):
            raise FileNotFoundError
    except OSError:
        os.close(data_fd)
        raise _err('数据文件夹里没有 workspace.sqlite。', 'There is no workspace.sqlite in the data folder.') from None
    try:
        root_fd, root_path = _open_root(to, data_dir)
    except BaseException:
        os.close(data_fd)
        raise
    try:
        warnings: list = []
        if os.fstat(root_fd).st_dev == os.stat(data_dir).st_dev:
            warnings.append(tr('备份和数据在同一块磁盘上：同一块磁盘不是备份。请把备份复制到别处。', 'The backup is on the same disk as the data: the same disk is not a backup. Copy it elsewhere.'))
        temp = f'.tmp-{secrets.token_hex(8)}'
        try:
            os.mkdir(temp, 0o700, dir_fd=root_fd)
        except FileExistsError:
            raise _err('临时文件夹的名字被占用了，请再试一次。没有做任何改动。', 'The temp folder name is taken; try again. Nothing was changed.') from None
        temp_fd = None
        try:
            temp_fd = _open_dir(temp, root_fd)
            os.fchmod(temp_fd, 0o700)
            temp_path = os.path.join(root_path, temp)
            if _identity(os.stat(temp_path)) != _identity(os.fstat(temp_fd)):
                raise _err('备份文件夹在做备份时被换掉了。', 'The backup folder was replaced while the backup was made.')
            with _Source(db) as source:
                version = schema_version.read(source)
                schema_version.refuse_if_newer(version)
                if os.stat(db).st_size * 2 + (1 << 20) > _free_bytes(root_fd):
                    raise _err('备份文件夹所在的磁盘空间不够。没有做任何改动。', 'There is not enough free space where the backup folder is. Nothing was changed.')
                os.close(_create(temp_fd, DB))
                _sqlite_copy(str(db), os.path.join(temp_path, DB))
            fd = os.open(DB, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=temp_fd)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            with contextlib.closing(_ro(os.path.join(temp_path, DB))) as conn:
                copied_version = schema_version.read(conn)
                tables = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]
                lines = conn.execute('SELECT COUNT(*) FROM log').fetchone()[0] if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'log'").fetchone() else 0
            files: dict = {}
            skipped: list = []
            files_fd = _mkdir(temp_fd, 'files')
            try:
                _copy_run_files(data_fd, files_fd, files, warnings, skipped)
            finally:
                os.close(files_fd)
            manifest = {'format': FORMAT, 'created': _now(), 'app_version': __version__, 'schema_version': copied_version, 'files': {DB: None, **files},
                        'counts': {'tables': tables, 'log_lines': lines, 'files': len(files)},
                        'skipped': skipped[:200], 'key_included': False}
            size, digest = _digest(temp_fd, DB)
            manifest['files'][DB] = {'size': size, 'sha256': digest}
            _put(temp_fd, MANIFEST, iter([json.dumps(manifest, sort_keys=True, indent=1).encode('utf-8')]))
            warnings += _self_check(temp_fd, temp_path, copied_version, version, manifest)
            _fsync_dir(temp_fd)
            name = f'{PREFIX}{_stamp()}-{secrets.token_hex(2)}'
            try:
                os.lstat(name, dir_fd=root_fd)
                raise _err('这个备份的名字已被占用，不会覆盖它，请再试一次。', 'This backup name is taken and is never overwritten; try again.')
            except FileNotFoundError:
                pass
            os.rename(temp, name, src_dir_fd=root_fd, dst_dir_fd=root_fd)
            temp = None
            _fsync_dir(root_fd)
        finally:
            if temp_fd is not None:
                os.close(temp_fd)
            if temp is not None:
                _remove_tree(root_fd, temp)
        removed = _retention(root_fd, keep, name, warnings) if keep else []
        report = {'name': name, 'size': sum(e['size'] for e in manifest['files'].values()), 'files': len(files), 'schema_version': copied_version, 'warnings': warnings,
                  'removed': removed, 'unclassified': skipped}
        if rehearse:
            report['verify'] = verify(Path(root_path) / name)
        return report
    finally:
        os.close(root_fd)
        os.close(data_fd)


# --- restore -------------------------------------------------------------------------------------------------------------------------------------------------

def _after_place(target: Path) -> None:
    """Where tests stop a restore after the files are placed and before the database is opened. Does nothing here."""


def _held(target_fd: int) -> bool:
    for name in os.listdir(target_fd):
        if name in (DB, DB + '-wal', DB + '-shm', KEY) or RUN_FILE.match(name) or name in RUN_DIRS:
            return True
    return False


def restore(folder, target, key=None) -> dict:
    """The backup into target: absent (made, 0700) or a folder of ours that holds no workspace, key or run files. No overwrite and no --force: to replace an install,
    move the old folder aside. The files are placed from the checked copy, and a failure afterwards removes what this run made, so the folder is as it was."""
    _refuse_root()
    target = Path(os.path.abspath(str(target)))
    key_bytes = _read_key(key) if key is not None else None
    with _Checked(folder, key) as checked:
        report = dict(checked.report)
        made = False
        if not os.path.lexists(target):
            if not target.parent.is_dir():
                raise _err('要恢复到的文件夹的上一级不存在。', 'The parent of the folder to restore into does not exist.')
            os.mkdir(target, 0o700)
            made = True
        started = False
        try:
            try:
                target_fd = _open_dir(str(target))
            except OSError:
                raise _err('要恢复到的位置是链接或不是文件夹，不使用它。没有做任何改动。', 'The place to restore into is a link or not a folder; it is not used. Nothing was changed.') from None
            try:
                _check_dir_fd(target_fd, '要恢复到的文件夹', 'folder to restore into')
                if _held(target_fd):
                    raise _err('要恢复到的文件夹里已经有工作区、钥匙或运行文件（也可能有服务正在用它）。恢复不会覆盖：请把旧文件夹移开，再恢复到一个空的位置。没有做任何改动。',
                               'The folder to restore into already holds a workspace, a key or run files (or a service is using it). Restore never overwrites: move the old folder aside and '
                               'restore into an empty place. Nothing was changed.')
                if sum(checked.manifest['files'][n]['size'] for n in checked.names) * 2 + (1 << 20) > _free_bytes(target_fd):
                    raise _err('要恢复到的磁盘空间不够。没有做任何改动。', 'There is not enough free space where the folder is to restore into. Nothing was changed.')
                started = True
                _copy_files(checked.temp_fd, checked.names, checked.manifest, target_fd, drop_files=True)
                _after_place(target)
                _finish(checked, target, target_fd, report, key_bytes)
            except BaseException:
                if started:
                    _undo(target_fd)
                raise
            finally:
                os.close(target_fd)
        except BaseException:
            if made:
                try:
                    os.rmdir(target)
                except OSError:
                    pass
            raise
    return report


def _undo(target_fd: int) -> None:
    """Deletes what this run made in the target: it held none of these names when the run began, so any now are ours (and the upgrade's own copy)."""
    for name in os.listdir(target_fd):
        if name in (DB, DB + '-wal', DB + '-shm', KEY) or RUN_FILE.match(name) or name in RUN_DIRS or schema_version.UPGRADE_COPY.match(name):
            if stat.S_ISDIR(os.lstat(name, dir_fd=target_fd).st_mode):
                _remove_tree(target_fd, name)
            else:
                try:
                    os.unlink(name, dir_fd=target_fd)
                except OSError:
                    pass


def _finish(checked: _Checked, target: Path, target_fd: int, report: dict, key_bytes: bytes | None) -> None:
    db_path = str(target / DB)
    with contextlib.closing(_ro(db_path)) as conn:   # the placed bytes are looked at again before the store opens them
        version = schema_version.read(conn)
        bad, run_views = schema_problems(conn)
    if bad:
        raise _problem_error(bad)
    report['run_views_dropped'] = len(run_views)
    if run_views:
        _drop_views(db_path, run_views)
    conn = _open_checked(db_path)
    try:
        report['upgraded'] = version != schema_version.current()
        conn.execute('BEGIN IMMEDIATE')
        try:
            sessions = conn.execute('DELETE FROM session').rowcount
            tokens = conn.execute('SELECT COUNT(*) FROM api_token').fetchone()[0]
            detail = {'backup_made': checked.manifest.get('created'), 'backup_schema': checked.manifest.get('schema_version'), 'schema': schema_version.current(),
                      'version': __version__, 'files': report.get('files', 0)}
            log_chain.append(conn, _now(), schema_version.ACTOR, log_chain.AUDIT_ELEMENT, 'restore', None, json.dumps(detail), None, via_token=None, token=None, ip=None)
            conn.execute('COMMIT')
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK')
            raise
        report['sessions_removed'], report['tokens_kept'] = sessions, tokens
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise _err('恢复后的数据库没有通过完整性检查，已撤销。', 'The restored database failed its integrity check; the restore was undone.')
        result = audit_log.verify(conn)
        report['audit_lines'], report['audit_breaks'] = result['lines'], result['breaks']
        if result['first_break'] is not None:
            raise _err('恢复后审计日志的哈希链是断的，已撤销。', 'The audit log chain is broken after the restore; it was undone.')
        if key_bytes is not None:
            fd = _create(target_fd, KEY)
            try:
                _write_all(fd, key_bytes)
                os.fsync(fd)
            finally:
                os.close(fd)
        counts = _sealed_counts(conn, target if key_bytes is not None else None)
        report.update(sealed=counts['sealed'], sealed_readable=counts['sealed_readable'], sealed_need_entering=counts['sealed'] - (counts['sealed_readable'] or 0))
    finally:
        conn.close()
    _fsync_dir(target_fd)


# --- the command line ----------------------------------------------------------------------------------------------------------------------------------------

def _keep(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError('--keep must be a whole number of 1 or more') from None
    if value < 1:
        raise argparse.ArgumentTypeError('--keep must be a whole number of 1 or more')
    return value


def _data_dir_default() -> Path:
    if os.environ.get('ONTOPOC_DATA_DIR'):
        return Path(os.environ['ONTOPOC_DATA_DIR'])
    from ontology_poc_generator.ontology_server import ROOT
    return ROOT / 'output/ontology-runs'


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='ontopoc', description='Back up, check and restore the workspace folder (run as the user that runs the service, never root).')
    parser.add_argument('--lang', choices=('en', 'zh'), help="the language of the answers (default: the terminal's locale)")
    sub = parser.add_subparsers(dest='command', required=True)
    lang_flag = argparse.ArgumentParser(add_help=False)   # --lang is also accepted after the command
    lang_flag.add_argument('--lang', choices=('en', 'zh'), default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    b = sub.add_parser('backup', parents=[lang_flag], help='one consistent online backup into a new folder under --to')
    b.add_argument('--data-dir', type=Path, help='the folder the service keeps its data in (default: ONTOPOC_DATA_DIR, else the service default)')
    b.add_argument('--to', type=Path, required=True, help='the backup root: a folder this user owns, not writable by others, outside the data folder')
    b.add_argument('--keep', type=_keep, help='keep the N newest backups in all (N >= 1); older ones of ours are removed after a good backup')
    b.add_argument('--verify', action='store_true', help='check the new backup by opening it in a temp folder (the rehearsal)')
    v = sub.add_parser('verify-backup', parents=[lang_flag], help='check a backup by opening a copy of it; prints counts only')
    v.add_argument('backup', type=Path)
    v.add_argument('--key', type=Path, help='the 32-byte key file: also count the sealed values it opens')
    v.add_argument('--json', action='store_true')
    r = sub.add_parser('restore', parents=[lang_flag], help='restore a backup into an absent or empty-of-workspace folder')
    r.add_argument('backup', type=Path)
    r.add_argument('--data-dir', type=Path, help='the folder to restore into (default as backup)')
    r.add_argument('--key', type=Path, help='the 32-byte key file to place beside the restored workspace')
    return parser


def _print_report(command: str, report: dict, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(report, sort_keys=True))
        return
    for warning in report.get('warnings', []):
        print(tr('提示：', 'Warning: ') + warning, file=sys.stderr)
    if command == 'backup':
        print(tr(f'备份完成：{report["name"]}（{report["size"]} 字节，{report["files"]} 个文件）', f'Backup done: {report["name"]} ({report["size"]} bytes, {report["files"]} files)'))
        if report['removed']:
            print(tr(f'按 --keep 删除了 {len(report["removed"])} 份旧备份。', f'Removed {len(report["removed"])} older backups (--keep).'))
        return
    print(tr('检查通过。', 'The check passed.'))
    for field in ('schema_before', 'schema_after', 'datasets', 'object_types', 'accounts', 'tokens', 'sessions', 'audit_lines', 'audit_breaks', 'files', 'sealed', 'sealed_readable',
                  'sealed_unreadable', 'sealed_need_entering', 'sessions_removed', 'tokens_kept', 'run_views_dropped'):
        if report.get(field) is not None:
            print(f'  {field}: {report[field]}')
    if report.get('upgraded'):
        print(tr('  这份备份比当前版本旧，已在副本里升级。', '  The backup was older than this build and was brought up to date.'))


def main(argv=None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else list(argv))
    from ontology_poc_generator.accounts import terminal_language
    with lang.speaking(args.lang or terminal_language()):
        try:
            if args.command == 'backup':
                report = backup(args.data_dir or _data_dir_default(), args.to, keep=args.keep, rehearse=args.verify)
                _print_report('backup', report)
                if args.verify:
                    _print_report('verify', report['verify'])
            elif args.command == 'verify-backup':
                report = verify(args.backup, key=args.key)
                _print_report('verify', report, args.json)
            else:
                report = restore(args.backup, args.data_dir or _data_dir_default(), key=args.key)
                print(tr('已恢复。所有人都需要重新登录。', 'Restored. Everyone has to sign in again.'))
                _print_report('restore', report)
            return 0
        except SchemaTooNew as exc:
            print(str(exc), file=sys.stderr)
            return 3
        except BackupError as exc:
            print(str(exc), file=sys.stderr)
            return exc.code
        except SchemaError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        except OSError as exc:   # a disk, a permission: one line, not a traceback
            print(tr(f'出错了：{exc.strerror or type(exc).__name__}。', f'Failed: {exc.strerror or type(exc).__name__}.'), file=sys.stderr)
            return 1


if __name__ == '__main__':
    raise SystemExit(main())
