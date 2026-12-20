"""The schema version of the workspace file, kept in the file header (PRAGMA user_version), and the one road a file takes from an older version to this one.

What a version means. A file at version N has had steps 1..N of STEPS applied, in order. This build writes STEPS[-1] as the number (current()). A file
made before versions existed reads 0: step 1 (legacy_open, the whole of what opening a workspace did before this module) is the one step run as it always
ran, with its own short transactions, because every part of it looks again under the write lock and is safe to repeat.

Opening (workspace_store.open_workspace):
- the same as current(): one PRAGMA user_version read and nothing more (no DDL, no write, no lock);
- newer than current(): SchemaTooNew, before the file is written to in any way; nothing is changed;
- 0 and no dataset table: a new file; the schema is made, the log's chain started, and it is stamped current() with no upgrade line;
- older: a private copy of the file first (<file>.before-v<N>, see backup), then under ONE write lock (BEGIN IMMEDIATE, the version read again once the lock
  is held) every step after the file's version runs, each writing one audit line, and the version is set in the same transaction: all of it or none of it.
  Any error rolls back, leaves the file at the version it had, and raises SchemaUpgradeError naming the step.

Rules for whoever adds a schema change (a table, a column, a constraint, a rebuild):
1. Add a new step at the end of STEPS: (n, 'name', fn(conn)). Never edit step 1, and never edit a step that has shipped. The function runs inside the
   upgrade's transaction: it must not begin, commit or roll back, and must not set the version (the runner does).
2. Change SCHEMA (and ACCOUNTS_SCHEMA, RIGHTS_SCHEMA) so a new file has the new shape at once. A new file skips the steps: a test compares the shape of a new
   file with that of an upgraded old one.
3. A constraint must be in the file itself, as a CHECK or a trigger, never only in this build's Python: an old binary that is still running on the file
   (it checked the version when it opened, before the upgrade) goes on writing, and only a CHECK or a trigger stops it writing past the new rule. Restarting
   old processes after an upgrade is the other half (docs/DEPLOY.md).
4. A table made on first use (CREATE ... IF NOT EXISTS) needs no step. Anything that alters, renames or drops a table needs one: tests/test_schema_version.py
   fails on an ALTER TABLE in a module that is not on its list.
5. This module is the only place that writes the version.

The backup: one copy of the file a step is about to change, because a step that finished cleanly can still be wrong. It holds the same password hashes and
sealed secrets as the file, and so is made as private as the file: the data folder must belong to this user and be writable by no one else (else the
upgrade stops and says what to change); the copy is made in a new file made O_EXCL | O_NOFOLLOW at mode 0600 under a random name in that folder, written by
SQLite's online backup (the -wal file is included), fsynced and renamed to <file>.before-v<N>. A name that is taken is never overwritten: a link, a
folder, a file of someone else or one with more than one name stops the upgrade, and an ordinary file earlier made for the same version makes the new copy go
to <file>.before-v<N>.<UTC time>. The key file (sources.key) is not copied. OntoPoc never deletes a backup; the operator may."""
import json
import os
import re
import secrets
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path

from ontology_poc_generator import __version__, log_chain, model_ledger
from ontology_poc_generator.lang import tr, use, _LANG

ACTOR = 'OntoPoc'   # as the log's own other lines (log_chain.seal_old_lines); never 'system', a name the accounts reserve for watches and expiry
CHANGE = 'schema_upgrade'


class SchemaError(RuntimeError):
    """A refusal to open or upgrade the file. str() is in the asker's language (lang); zh and en hold both."""

    def __init__(self, zh: str, en: str):
        super().__init__(en)
        self.zh, self.en = zh, en

    def __str__(self) -> str:
        return tr(self.zh, self.en)

    def both(self) -> tuple[str, str]:
        return self.zh, self.en


class SchemaTooNew(SchemaError):
    """The file was written by a newer OntoPoc than this one."""

    def __init__(self, file_version: int, code_version: int):
        self.file_version, self.code_version = file_version, code_version
        super().__init__(f'这个工作区文件的结构版本是 {file_version}，当前的 OntoPoc（{__version__}）最高只认到 {code_version}。请用更新的 OntoPoc 打开它。没有做任何改动。',
                         f'This workspace file is schema version {file_version}; this OntoPoc ({__version__}) understands up to {code_version}. '
                         'Open it with a newer OntoPoc. Nothing was changed.')


class SchemaUpgradeError(SchemaError):
    """The file could not be upgraded; it is as it was."""


def _legacy(conn) -> None:
    from ontology_poc_generator import workspace_store   # the body of open_workspace as it was before versions (workspace_store imports this module)
    workspace_store.legacy_open(conn)


STEPS = [(1, 'legacy_open', _legacy), (2, 'model_ledger', model_ledger.step_two)]   # (number, name, fn(conn)); append only (rule 1)


def current() -> int:
    return STEPS[-1][0]


def read(conn) -> int:
    return conn.execute('PRAGMA user_version').fetchone()[0]


def refuse_if_newer(version: int) -> None:
    if version > current():
        raise SchemaTooNew(version, current())


def message_in(exc: SchemaError, language: str) -> str:
    token = use(language)
    try:
        return str(exc)
    finally:
        _LANG.reset(token)


def _hook(name: str) -> None:
    """Where tests stop a thread at a known point (before_lock: the version has been read, the lock not yet asked for; after_busy: the lock could not be
    had in time). Does nothing here."""


def _file_of(conn) -> str:
    return next((row[2] for row in conn.execute('PRAGMA database_list') if row[1] == 'main'), '')


def prepare(conn, version: int) -> None:
    """Called by open_workspace when the file's version (already read, and not newer) is not current()."""
    if version == 0 and conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dataset'").fetchone() is None:   # no dataset table: a new file
        STEPS[0][2](conn)
        _stamp_new(conn)
        return
    _upgrade(conn)


def _begin(conn) -> bool:
    """The write lock. False when it could not be had in time but the version, read again, shows another opener finished the job."""
    try:
        conn.execute('BEGIN IMMEDIATE')
        return True
    except sqlite3.OperationalError as exc:
        if 'lock' not in str(exc) and 'busy' not in str(exc):
            raise
        _hook('after_busy')
        version = read(conn)
        refuse_if_newer(version)
        if version >= current():
            return False
        raise


def _stamp_new(conn) -> None:
    if not _begin(conn):
        return
    try:
        version = read(conn)
        refuse_if_newer(version)
        if version == 0:
            conn.execute(f'PRAGMA user_version = {int(current())}')
        conn.execute('COMMIT')
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise


def _upgrade(conn) -> None:
    _hook('before_lock')
    if not _begin(conn):
        return
    path = _file_of(conn)
    try:
        version = read(conn)   # again, now that no one else can change it
        refuse_if_newer(version)
        if version >= current():
            conn.execute('COMMIT')
            return
        if path:
            backup(path, version)
        if version == 0:
            conn.execute('COMMIT')   # step 1 takes its own locks, as it always did
            STEPS[0][2](conn)
            if not _begin(conn):
                return
            version = read(conn)   # the stamp reads again under the lock: another opener may have stamped
            refuse_if_newer(version)
        for number, name, step in STEPS:
            if number <= version:
                continue
            if number > 1:
                try:
                    step(conn)
                except SchemaError:
                    raise
                except Exception as exc:
                    raise SchemaUpgradeError(f'结构升级的第 {number} 步（{name}）没有完成，文件保持原样：{exc}',
                                             f'Schema upgrade step {number} ({name}) did not finish; the file is as it was: {exc}') from exc
            log_chain.append(conn, datetime.now(timezone.utc).isoformat(timespec='seconds'), ACTOR, log_chain.AUDIT_ELEMENT, CHANGE,
                             json.dumps({'version': number - 1}), json.dumps({'version': number, 'step': name}), None, via_token=None, token=None, ip=None)
            conn.execute(f'PRAGMA user_version = {int(number)}')   # a number of this module, never text from outside
        conn.execute('COMMIT')
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise


# --- the backup ---------------------------------------------------------------------------------------------------------------------------------------------

UPGRADE_COPY = re.compile(r'^workspace\.sqlite\.before-v\d+(\.\d{8}T\d{12}Z)?$')   # the names backup() gives (workspace_backup leaves them out of a backup and removes the one a failed restore made)


def owner() -> int | None:
    return os.geteuid() if hasattr(os, 'geteuid') else None


def unsafe_folder(info) -> bool:
    """True for a folder (its stat) that does not belong to this user or is writable by its group or others. Also what workspace_backup asks of a backup root."""
    me = owner()
    return bool((me is not None and info.st_uid != me) or info.st_mode & 0o022)


def unsafe_name(info) -> bool:
    """True for what is at a name (its lstat) that must not be written near: a link, a folder or special file, someone else's file, one with more than one name."""
    me = owner()
    return bool(stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or (me is not None and info.st_uid != me) or info.st_nlink > 1)


def _check_folder(folder: str) -> None:
    if unsafe_folder(os.stat(folder)):
        raise SchemaUpgradeError(f'数据文件夹 {folder} 不属于运行服务的用户，或组、其他人可写，所以不能备份，也就不升级。请先改：chmod 700 {folder}（并确认它属于运行服务的用户）。文件保持原样。',
                                 f'The data folder {folder} is not owned by the user running the service, or is writable by its group or others, so no backup can be made '
                                 f'and the file is not upgraded. Fix it first: chmod 700 {folder} (and make sure that user owns it). The file is as it was.')


def _free(name: str) -> bool:
    """True when nothing is at name; False when an ordinary file of ours is (never overwritten); raises when what is there is not safe to be near."""
    try:
        info = os.lstat(name)
    except FileNotFoundError:
        return True
    if unsafe_name(info):
        raise SchemaUpgradeError(f'备份用的名字 {name} 已被占用，而且它是链接、文件夹、别人的文件或有多个名字的文件，所以不升级。请把它移走。文件保持原样。',
                                 f'The backup name {name} is taken by a link, a folder, someone else\'s file or a file with more than one name, so the file is not '
                                 'upgraded. Move it away. The file is as it was.')
    return False


def _copy(path: str, target: str) -> None:
    """SQLite's online backup of the file into target (the -wal file is included). Read through a connection of its own: the opener's holds the write lock
    (nothing is written yet, so the copy is the file as it is), and a backup read through the connection that holds it would wait on itself."""
    source = sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro', uri=True)
    try:
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()


def backup(path: str, version: int) -> str:
    """<file>.before-v<version> (or with the UTC time after it when that name holds an earlier copy); returns its name. See the module's docstring."""
    folder = os.path.dirname(os.path.abspath(path))
    _check_folder(folder)
    final = f'{os.path.abspath(path)}.before-v{version}'
    if not _free(final):
        final = f'{final}.{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")}'
        if not _free(final):
            raise SchemaUpgradeError(f'备份用的名字 {final} 已被占用，所以不升级。文件保持原样。', f'The backup name {final} is taken, so the file is not upgraded. The file is as it was.')
    temp = os.path.join(folder, f'.before-v{version}.{secrets.token_hex(8)}.tmp')
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        try:
            _copy(path, temp)
        except SchemaError:
            raise
        except Exception as exc:
            raise SchemaUpgradeError(f'升级前的备份没有做成，所以不升级：{exc}', f'The backup before the upgrade could not be made, so the file is not upgraded: {exc}') from exc
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(temp, final)
        directory = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        temp = ''
    finally:
        if fd >= 0:
            os.close(fd)
        if temp:
            for leftover in (temp, f'{temp}-journal', f'{temp}-wal', f'{temp}-shm'):
                try:
                    os.unlink(leftover)
                except FileNotFoundError:
                    pass
    return final
