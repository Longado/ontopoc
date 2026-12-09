"""The rows of one import held in a staging file in the data directory, so that no import holds a table in Python whole (G6 step 4).

A pull writes each batch the database hands over into `<data>/staged/<random>.sqlite` as it comes (stage_pull), with what the in-memory path worked out from the
whole list counted on the way: the rows, the columns that held bytes (left out, as records_of leaves them out) and the fingerprint records_sha256 gives the same
rows. When the last batch is in, each kept column is described from the staging file in SQL, one GROUP BY per column read a group at a time
(workspace_store.describe_groups gives what _describe gives the whole column). A Staged then stands where the list of records stood: plan_upload counts it,
apply_upload takes its fingerprint, import_records copies it into the new version's table from the attached staging file in one INSERT … SELECT, inside the write
transaction, or, with ONTOPOC_IMPORT_COPY_ROWS set, into a table of its own beforehand in pieces of that many rows, each piece its own short write, renamed to
the version's table in the write that makes the version (precopy).

The staging file is the import's own: one connection, no journal, removed when the import ends either way (close); a file left by a process that is gone is
removed by the next import after KEEP_SECONDS, and a staging table left in the workspace is dropped when the service starts (sweep_tables). Before a pull is
staged, the disk must have room for about HEADROOM times what it may bring (ensure_room); otherwise it is refused in words and nothing is written."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from ontology_poc_generator import import_limits
from ontology_poc_generator.lang import tr
from ontology_poc_generator.source_connect import text_of
from ontology_poc_generator.workspace_store import _quote, _unique_names, describe_groups

STAGED_DIR = 'staged'
KEEP_SECONDS = 3600   # a staging file older than this belongs to no import still running
HEADROOM = 2   # free disk wanted, as a multiple of what an import may bring: the staging file, then the version's table and its write-ahead log
TABLE_PREFIX = 'ontopoc_staged_'   # a table a copy in pieces fills before it becomes a version's table
ATTACHED = 'ontopoc_staged'   # the name the staging file is attached under, for the copy
READ_ROWS = 5000   # rows read back from the staging file at a time


class NoRoom(ValueError):
    """The disk has too little room for this import: the message says how much is free and how much is wanted."""


def directory_of(conn) -> Path:
    """Where staging files go: `staged` beside the workspace file (the same file system as the workspace), or a temporary directory for a workspace in memory."""
    found = conn.execute('PRAGMA database_list').fetchone()[2]
    folder = (Path(found).parent if found else Path(tempfile.gettempdir())) / STAGED_DIR
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


def free_bytes(folder: Path) -> int:
    return shutil.disk_usage(folder).free


def _megabytes(n: int) -> str:
    return f'{max(n, 0) / 1024 / 1024:,.0f}'


def ensure_room(folder: Path, expected: int) -> None:
    """NoRoom, in words, when the disk holding `folder` has less than HEADROOM times `expected` bytes free."""
    free = free_bytes(folder)
    if free < HEADROOM * expected:
        raise NoRoom(tr(f'磁盘空间不够：这次导入最多要写约 {_megabytes(expected)} MB，需要约 {_megabytes(HEADROOM * expected)} MB 空闲，现在只有 {_megabytes(free)} MB。请管理员腾出空间后再试',
                        f'Not enough disk space: this import may write about {_megabytes(expected)} MB and needs about {_megabytes(HEADROOM * expected)} MB free; '
                        f'only {_megabytes(free)} MB is free. Ask an admin to free some space, then try again'))


def _sweep(folder: Path) -> None:
    """Staging files left by a process that is gone."""
    stale = time.time() - KEEP_SECONDS
    for path in folder.glob('*.sqlite*'):
        with contextlib.suppress(OSError):
            if path.stat().st_mtime < stale:
                path.unlink()


def sweep_tables(conn) -> int:
    """Called when the service starts: staging tables a copy in pieces left in the workspace (its process is gone) are dropped. Their names are ours, never a
    person's."""
    found = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND substr(name, 1, ?) = ?", (len(TABLE_PREFIX), TABLE_PREFIX))]
    for name in found:
        conn.execute(f'DROP TABLE IF EXISTS {_quote(name)}')
    return len(found)


def fingerprint(batches) -> str:
    """records_sha256 of the records the batches hold together, worked out a batch at a time: json.dumps of a list is '[' + the items joined by ', ' + ']'."""
    digest, first = hashlib.sha256(b'['), True
    for records in batches:
        if not records:
            continue
        digest.update((('' if first else ', ') + json.dumps(records, ensure_ascii=False, sort_keys=True)[1:-1]).encode())
        first = False
    digest.update(b']')
    return digest.hexdigest()


class Staged:
    """The rows of one import in a staging file. Before finish: add batches of cell tuples (text or None) of `width` cells. After: `columns` (the records'
    keys, in order), `places` (the staging column each key is read from), `names` (the columns the version's table gets, as _unique_names names them),
    len() (the rows), `sha256` and `described` (by position, what _describe says of each column)."""

    staged = True   # what workspace_store looks for: these rows are copied from the file, not inserted from a list

    def __init__(self, folder: Path, width: int):
        _sweep(folder)
        self.path = folder / f'{secrets.token_hex(16)}.sqlite'
        self.db = sqlite3.connect(str(self.path), isolation_level=None)
        os.chmod(self.path, 0o600)
        self.db.execute('PRAGMA journal_mode = OFF')   # the file is thrown away on any failure: no journal to keep
        self.db.execute('PRAGMA synchronous = OFF')
        self.width, self.rows = 0, 0
        self.db.execute('CREATE TABLE rows (n INTEGER PRIMARY KEY)')   # n: the row's place in the file or the table, 1 the first
        self.widen(width)
        self.columns, self.places, self.names, self.sha256, self.described = [], [], [], None, []
        self.copied = None   # the workspace table a copy in pieces filled (precopy)

    def widen(self, width: int) -> None:
        for at in range(self.width, width):
            self.db.execute(f'ALTER TABLE rows ADD COLUMN c{at} TEXT')
        self.width = max(self.width, width)

    def add(self, batch: list) -> None:
        if not batch:
            return
        marks = ', '.join('?' * self.width)
        self.db.execute('BEGIN')
        try:
            self.db.executemany(f'INSERT INTO rows ({", ".join(f"c{i}" for i in range(self.width))}) VALUES ({marks})', batch)
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise
        self.rows += len(batch)

    def finish(self, columns: list[str], places: list[int], sha256: str | None) -> None:
        """The records are {columns[k]: cell places[k]}; sha256 when it was worked out on the way, else it is worked out from the file."""
        self.columns, self.places = list(columns), list(places)
        self.names = _unique_names([dict.fromkeys(self.columns)])
        self.sha256 = sha256 or fingerprint(self._chunks())
        self.described = [describe_groups(self.db.execute(f'SELECT c{p}, COUNT(*), MIN(n) FROM rows WHERE c{p} IS NOT NULL GROUP BY c{p}'), self.rows)
                          for p in self.places]

    def __len__(self) -> int:
        return self.rows

    def _chunks(self):
        listed = ', '.join(f'c{p}' for p in self.places)
        last = 0
        while True:
            got = self.db.execute(f'SELECT n{", " + listed if listed else ""} FROM rows WHERE n > ? ORDER BY n LIMIT {READ_ROWS}', (last,)).fetchall()
            if not got:
                return
            yield [dict(zip(self.columns, r[1:])) for r in got]
            last = got[-1][0]

    def __iter__(self):
        """The records in order, read a chunk at a time."""
        for chunk in self._chunks():
            yield from chunk

    @contextlib.contextmanager
    def attached(self, conn):
        """The staging file attached to the workspace connection, for the copy; outside any transaction (SQLite attaches only there)."""
        conn.execute(f'ATTACH DATABASE ? AS {ATTACHED}', (str(self.path),))
        try:
            yield self
        finally:
            conn.execute(f'DETACH DATABASE {ATTACHED}')

    def _select(self, after: int | None = None, step: int = 0) -> str:
        cells = ', '.join(f'c{p}' for p in self.places)
        where = '' if after is None else f' WHERE n > {int(after)} AND n <= {int(after) + int(step)}'
        return f'SELECT {cells} FROM {ATTACHED}.rows{where} ORDER BY n'

    def precopy(self, conn) -> None:
        """With ONTOPOC_IMPORT_COPY_ROWS set: the rows copied into a table of the workspace of their own, a piece of that many rows per write, so other writes
        get in between. Attached already. import_records renames it to the version's table."""
        step = import_limits.copy_rows()
        if not step:
            return
        self.copied = f'{TABLE_PREFIX}{secrets.token_hex(8)}'
        listed = ', '.join(_quote(n) for n in self.names)
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute(f'CREATE TABLE {_quote(self.copied)} ({", ".join(_quote(n) + " TEXT" for n in self.names)})')
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        for after in range(0, self.rows, step):
            conn.execute('BEGIN IMMEDIATE')
            try:
                conn.execute(f'INSERT INTO main.{_quote(self.copied)} ({listed}) {self._select(after, step)}')
                conn.execute('COMMIT')
            except BaseException:
                conn.execute('ROLLBACK')
                raise

    def fill(self, conn, table: str) -> None:
        """Inside the write that makes the version: its table is the one precopy filled, renamed, or a new one filled now in one INSERT … SELECT."""
        if self.copied:
            conn.execute(f'ALTER TABLE main.{_quote(self.copied)} RENAME TO {_quote(table)}')
            self.copied = None
            return
        conn.execute(f'CREATE TABLE main.{_quote(table)} ({", ".join(_quote(n) + " TEXT" for n in self.names)})')
        conn.execute(f'INSERT INTO main.{_quote(table)} ({", ".join(_quote(n) for n in self.names)}) {self._select()}')

    def close(self, conn=None) -> None:
        """The staging file removed, and a table a copy in pieces left behind (when the import did not make its version) dropped."""
        if self.copied and conn is not None:
            with contextlib.suppress(sqlite3.Error):
                conn.execute(f'DROP TABLE IF EXISTS main.{_quote(self.copied)}')
            self.copied = None
        with contextlib.suppress(sqlite3.Error):
            self.db.close()
        for suffix in ('', '-journal', '-wal', '-shm'):
            with contextlib.suppress(FileNotFoundError):
                Path(str(self.path) + suffix).unlink()


def stage_pull(folder: Path, columns: list[str], batches, cap: int, refused) -> tuple[Staged, list[str]]:
    """The batches of a pull written into a staging file as they come: (the Staged, the columns left out because they held bytes). Past `cap` rows the read
    stops and refused(cap) is raised; the batches are closed either way, and the file is removed on any failure. The records are those records_of makes:
    {column: text_of(cell)} for every column that never held bytes (a later name over an earlier one of the same spelling, as a dict keeps it)."""
    width = len(columns)
    binary: set[int] = set()
    staged = Staged(folder, width)
    hashed = True   # the fingerprint is worked out on the way while no column has held bytes; once one has, from the file at the end
    digest = hashlib.sha256(b'[')
    first = True
    try:
        try:
            for batch in batches:
                if staged.rows + len(batch) > cap:
                    raise refused(cap)
                found = {i for r in batch for i in range(width) if i not in binary and isinstance(r[i], (bytes, bytearray, memoryview))}
                if found:
                    binary |= found
                    hashed = False
                texts = [tuple(None if i in binary else text_of(v) for i, v in enumerate(r)) for r in batch]
                staged.add(texts)
                if hashed and texts:
                    digest.update((('' if first else ', ') + json.dumps([dict(zip(columns, t)) for t in texts], ensure_ascii=False, sort_keys=True)[1:-1]).encode())
                    first = False
        finally:
            batches.close()
        keep = [(i, c) for i, c in enumerate(columns) if i not in binary]
        last = {c: i for i, c in keep}   # a name read twice is the later cell's, as {c: … for i, c in keep} keeps it
        keys = list(dict.fromkeys(c for _, c in keep))
        digest.update(b']')
        staged.finish(keys, [last[c] for c in keys], digest.hexdigest() if hashed else None)
        return staged, [columns[i] for i in sorted(binary)]
    except BaseException:
        staged.close()
        raise
