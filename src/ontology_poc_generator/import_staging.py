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

import codecs
import contextlib
import csv
import hashlib
import io
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from ontology_poc_generator import company_sources, import_limits
from ontology_poc_generator.lang import tr
from ontology_poc_generator.source_connect import text_of
from ontology_poc_generator.workspace_store import _plain_rename, _quote, _unique_names, describe_groups

STAGED_DIR = 'staged'
KEEP_SECONDS = 3600   # a staging file older than this belongs to no import still running
HEADROOM = 2   # free disk wanted, as a multiple of what an import may bring: the staging file, then the version's table and its write-ahead log
TABLE_PREFIX = 'ontopoc_staged_'   # a table a copy in pieces fills before it becomes a version's table
ATTACHED = 'ontopoc_staged'   # the name the staging file is attached under, for the copy
READ_ROWS = 5000   # rows read back from the staging file at a time


class NoRoom(ValueError):
    """The disk has too little room for this import: the message says how much is free and how much is wanted."""


class TooWide(ValueError):
    """More columns than one SQLite table holds, less the two the staging table keeps for itself: the message says how many (`columns`, `most`)."""

    def __init__(self, columns: int, most: int):
        super().__init__(too_wide_text(columns, most))
        self.columns, self.most = columns, most


GROWTH_FLOOR = 1024 * 1024   # a staging file is checked against the free disk each time it doubles past this
ROW_BYTES = 256   # what a counted row is taken to need on disk before it is read, for the first check of a pull


def too_wide_text(columns: int, most: int) -> str:
    return tr(f'这个文件有 {columns:,} 列，超过一张表能存的 {most:,} 列：请只留要用的列',
              f'This file has {columns:,} columns, more than the {most:,} one table can store: keep only the columns you need')


def too_wide_table_text(table: str, columns: int, most: int) -> str:
    return tr(f'“{table}”有 {columns:,} 列，超过一张表能存的 {most:,} 列：请在数据源里建一个只留要用的列的视图，再拉取它',
              f'"{table}" has {columns:,} columns, more than the {most:,} one table can store: make a view in the source with only the columns you need, and pull that')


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


def ensure_room(folder: Path, expected: int, reserve: bool = False) -> None:
    """NoRoom, in words, when the disk holding `folder` has less than HEADROOM times `expected` bytes free; with `reserve` (an import above the old caps), also
    when writing them would leave less than ONTOPOC_DISK_RESERVE_BYTES free, whoever imports. At or below the old caps an import needs no more than it did."""
    from ontology_poc_generator import import_limits
    free = free_bytes(folder)
    needed = max(HEADROOM * expected, expected + import_limits.disk_reserve_bytes()) if reserve else HEADROOM * expected
    if free < needed:
        raise NoRoom(tr(f'磁盘空间不够：这次导入最多要写约 {_megabytes(expected)} MB，需要约 {_megabytes(needed)} MB 空闲，现在只有 {_megabytes(free)} MB。请管理员腾出空间后再试',
                        f'Not enough disk space: this import may write about {_megabytes(expected)} MB and needs about {_megabytes(needed)} MB free; '
                        f'only {_megabytes(free)} MB is free. Ask an admin to free some space, then try again'))


_LIVE: set[Path] = set()   # the staging files of imports of this process that have not closed them (a pull's query may run longer than KEEP_SECONDS before it writes)


def _rollback(db) -> None:
    """ROLLBACK of a write that failed, unless SQLite rolled it back itself (a full disk): a second one would hide the error that is being raised."""
    if db.in_transaction:
        db.execute('ROLLBACK')


def _sweep(folder: Path) -> None:
    """Staging files left by a process that is gone."""
    stale = time.time() - KEEP_SECONDS
    for path in folder.iterdir():
        with contextlib.suppress(OSError):
            if path.stat().st_mtime < stale and path not in _LIVE:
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

    def __init__(self, folder: Path, width: int, above=None):
        """`above`: whether the import is above the old caps by now (a function, asked as the file grows): then its checks of the disk keep the reserve."""
        _sweep(folder)
        self.above = above or (lambda: False)
        self.path = folder / f'{secrets.token_hex(16)}.sqlite'
        _LIVE.add(self.path)
        self.db = None
        self.folder, self.checked = folder, GROWTH_FLOOR
        self.width, self.rows = 0, 0
        self.copied = None   # the workspace table a copy in pieces filled (precopy)
        try:
            self.db = sqlite3.connect(str(self.path), isolation_level=None)
            os.chmod(self.path, 0o600)
            self.db.execute('PRAGMA journal_mode = OFF')   # the file is thrown away on any failure: no journal to keep
            self.db.execute('PRAGMA synchronous = OFF')
            self.most = self.db.getlimit(sqlite3.SQLITE_LIMIT_COLUMN) - 2   # n and place take two of the table's columns
            self.db.execute('CREATE TABLE rows (n INTEGER PRIMARY KEY, place INTEGER)')   # n: the row's order, 1 the first; place: its row in the file (a CSV)
            self.widen(width)
        except BaseException:
            self.close()
            raise
        self.columns, self.places, self.names, self.sha256, self.described = [], [], [], None, []
        self.cells = 0   # cells read from the file, as the cell cap counts them (a CSV)

    def widen(self, width: int) -> None:
        """TooWide, in words, past the columns a table holds (the version's table could not hold them either)."""
        if width > self.most:
            raise TooWide(width, self.most)
        for at in range(self.width, width):
            self.db.execute(f'ALTER TABLE rows ADD COLUMN c{at} TEXT')
        self.width = max(self.width, width)

    def add(self, batch: list, places: list | None = None) -> None:
        """Rows of cells, each padded with NULL to the width; `places`: each row's row in the file."""
        if not batch:
            return
        width = self.width
        marks = ', '.join('?' * (width + 2))
        first = self.rows + 1
        rows = ((first + k, None if places is None else places[k], *r, *((None,) * (width - len(r)))) for k, r in enumerate(batch))
        self.db.execute('BEGIN')
        try:
            self.db.executemany(f'INSERT INTO rows (n, place{"".join(f", c{i}" for i in range(width))}) VALUES ({marks})', rows)
            self.db.execute('COMMIT')
        except BaseException:
            _rollback(self.db)
            raise
        self.rows += len(batch)
        size = self.path.stat().st_size
        if size > self.checked:   # what was read so far is on disk: the copy into the workspace needs as much again
            ensure_room(self.folder, size, reserve=self.above())
            self.checked = 2 * size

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

    def file_rows(self) -> list[int]:
        """Each row's row in the file, in order (a CSV's; read whole, only for a file below the old caps)."""
        return [p for (p,) in self.db.execute('SELECT place FROM rows ORDER BY n')]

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
        get in between. Attached already. import_records renames it to the version's table. Row numbers: the table is new, has no INTEGER PRIMARY KEY or
        AUTOINCREMENT, no other code knows its name, rows are only ever appended in staging order (ORDER BY n) and never deleted or replaced, so each piece
        takes the numbers after the last; a piece that fails is rolled back and then the whole table dropped, so a gap can never reach a version (1..n)."""
        step = import_limits.copy_rows()
        if not step:
            return
        table = f'{TABLE_PREFIX}{secrets.token_hex(8)}'
        listed = ', '.join(_quote(n) for n in self.names)
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute(f'CREATE TABLE {_quote(table)} ({", ".join(_quote(n) + " TEXT" for n in self.names)})')
            conn.execute('COMMIT')
        except BaseException:
            _rollback(conn)
            raise
        self.copied = table   # only a table we created belongs to this import
        try:
            for after in range(0, self.rows, step):
                conn.execute('BEGIN IMMEDIATE')
                try:
                    conn.execute(f'INSERT INTO main.{_quote(self.copied)} ({listed}) {self._select(after, step)}')
                    conn.execute('COMMIT')
                except BaseException:
                    _rollback(conn)
                    raise
        except BaseException:   # a piece failed: the table is half filled and never becomes a version, whoever called
            self.drop_copied(conn)
            raise

    def drop_copied(self, conn) -> None:
        """The table a copy in pieces filled dropped, when it did not become a version's table (a failed write, or an upload whose content a version holds
        already). Its own write when none is open."""
        if self.copied:
            with contextlib.suppress(sqlite3.Error):
                if conn.in_transaction:
                    conn.execute(f'DROP TABLE IF EXISTS main.{_quote(self.copied)}')
                else:
                    conn.execute('BEGIN IMMEDIATE')
                    try:
                        conn.execute(f'DROP TABLE IF EXISTS main.{_quote(self.copied)}')
                        conn.execute('COMMIT')
                    except BaseException:
                        _rollback(conn)
                        raise
            self.copied = None

    def fill(self, conn, table: str) -> None:
        """Inside the write that makes the version: its table is the one precopy filled, renamed, or a new one filled now in one INSERT … SELECT."""
        if self.copied:
            # A rollback restores the old name. Keep it for cleanup until the caller commits the version.
            with _plain_rename(conn):
                conn.execute(f'ALTER TABLE main.{_quote(self.copied)} RENAME TO {_quote(table)}')
            return
        conn.execute(f'CREATE TABLE main.{_quote(table)} ({", ".join(_quote(n) + " TEXT" for n in self.names)})')
        conn.execute(f'INSERT INTO main.{_quote(table)} ({", ".join(_quote(n) for n in self.names)}) {self._select()}')

    def close(self, conn=None) -> None:
        """The staging file removed, and a table a copy in pieces left behind (when the import did not make its version) dropped."""
        if conn is not None:
            self.drop_copied(conn)
        with contextlib.suppress(sqlite3.Error):
            if self.db is not None:
                self.db.close()
        _LIVE.discard(self.path)
        for suffix in ('', '-journal', '-wal', '-shm'):
            with contextlib.suppress(FileNotFoundError):
                Path(str(self.path) + suffix).unlink()


def stage_pull(folder: Path, columns: list[str], batches, cap: int, refused, names: list[str] | None = None) -> tuple[Staged, list[str]]:
    """The batches of a pull written into a staging file as they come: (the Staged, the columns left out because they held bytes). Past `cap` rows the read
    stops and refused(cap) is raised; the batches are closed either way, and the file is removed on any failure. The records are those records_of makes:
    {column: text_of(cell)} for every column that never held bytes (a later name over an earlier one of the same spelling, as a dict keeps it). `names`: the names the
    columns are stored under when they are not their own (company_sources.pulled_names: NFC, and a suffix on a spelling that reads like an earlier one); the
    fingerprint is still worked out on the columns as the source wrote them."""
    from ontology_poc_generator import source_connect
    width = len(columns)
    binary: set[int] = set()
    staged = Staged(folder, width, above=lambda: staged.rows > source_connect.MAX_PULL_ROWS)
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
        keep = [(i, c) for i, c in enumerate(names or columns) if i not in binary]
        last = {c: i for i, c in keep}   # a name read twice is the later cell's, as {c: … for i, c in keep} keeps it
        keys = list(dict.fromkeys(c for _, c in keep))
        digest.update(b']')
        staged.finish(keys, [last[c] for c in keys], digest.hexdigest() if hashed else None)
        return staged, [columns[i] for i in sorted(binary)]
    except BaseException:
        staged.close()
        raise


def _encoding(path: Path) -> str:
    """The encoding company_sources._decode would decode the whole file with (utf-8-sig, else gb18030), found a chunk at a time."""
    for encoding in ('utf-8-sig', 'gb18030'):
        decoder = codecs.getincrementaldecoder(encoding)()
        try:
            with open(path, 'rb') as f:
                while chunk := f.read(1 << 20):
                    decoder.decode(chunk)
            decoder.decode(b'', final=True)
            return encoding
        except UnicodeDecodeError:
            continue
    raise company_sources.SourceFileError(company_sources.not_utf8_text())


def _spellings(db, at: int) -> tuple[str, list[str]] | None:
    """read_changes' trimmed_together for staging column `at`: the first value (by where it first appears) that the file wrote in more than one way once
    trimmed, and its spellings in the order they first appear. A trimmed cell is in `trims` (its raw text); one written as stored has no line there."""
    spelled = (f'WITH t AS (SELECT r.c{at} AS s, x.raw AS raw, MIN(x.n) AS first FROM trims x JOIN rows r ON r.n = x.n WHERE x.col = {at} GROUP BY r.c{at}, x.raw), '
               f'p AS (SELECT r.c{at} AS s, r.c{at} AS raw, MIN(r.n) AS first FROM rows r WHERE r.c{at} IN (SELECT s FROM t) '
               f'AND NOT EXISTS (SELECT 1 FROM trims x WHERE x.col = {at} AND x.n = r.n) GROUP BY r.c{at}), '
               'a AS (SELECT s, raw, first FROM t UNION ALL SELECT s, raw, first FROM p) ')
    found = db.execute(spelled + 'SELECT s FROM a GROUP BY s HAVING COUNT(*) > 1 ORDER BY MIN(first) LIMIT 1').fetchone()
    if found is None:
        return None
    return found[0], [raw for (raw,) in db.execute(spelled + 'SELECT raw FROM a WHERE s = ? ORDER BY first', (found[0],))]


def stage_csv(folder: Path, path: Path, cap: int, big_file: bool = False) -> tuple[Staged | None, dict]:
    """A CSV file read a row at a time into a staging file: (the Staged, what company_sources._records says it read) — the same records, info and refusals
    (SourceFileError) as company_sources._sheets gives the whole file, past `cap` cells below the header refused (company_sources.data_cells: the header and
    the lines above it not counted; Staged.cells counts every line, as _capped does, for what is above the old caps). The Staged is None when the file holds no
    data row (the caller refuses it as load_table_file does). info has no 'row_numbers': Staged.file_rows() reads them when they are wanted."""
    from ontology_poc_generator.company_sources import SourceFileError, _cell, _headers, _start, _width, csv_error_text, read_changes, too_many_cells_text
    encoding = _encoding(path)
    staged = None
    try:
        with open(path, 'rb') as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding=encoding, newline='\n'))   # as io.StringIO(text) splits it: at \n only
            cells, index, blank, above_data = 0, -1, 0, None   # above_data: the cells of the header and every line above it, once the header is known

            def rows():
                nonlocal cells, index
                for r in reader:
                    index += 1
                    cells += max(len(r), 1)   # an empty line costs a row
                    if above_data is not None and cells - above_data > cap:
                        raise SourceFileError(too_many_cells_text(cap))
                    yield index, r, cells
            try:
                stream, kept = rows(), []
                for at, r, upto in stream:
                    if _width(r) > 0:
                        kept.append((at, r, upto))   # (row index, row, cells read up to it) of the first rows that are not blank, up to ten
                        if len(kept) == 10:
                            break
                    else:
                        blank += 1
                # kept: fewer than ten only when the whole file is read
                if not kept:
                    return None, {}
                start = _start([r for _, r, _ in kept])
                header_row = kept[start][1]
                above_data = kept[start][2]
                if cells - above_data > cap:   # the rows read past the header to find it
                    raise SourceFileError(too_many_cells_text(cap))
                skipped = [' '.join(str(_cell(c)) for c in r if _cell(c) is not None) for _, r, _ in kept[:start]]
                from ontology_poc_generator.company_sources import MAX_CELLS
                staged = Staged(folder, len(header_row), above=lambda: big_file or cells > MAX_CELLS)
                width, filled, trimmed, trims = len(header_row), set(), {}, []
                batch, places = [], []

                def take(at: int, r: list) -> None:
                    nonlocal width
                    if len(r) > staged.width:
                        end = len(r)
                        while end > staged.width and not r[end - 1].strip():   # empty cells past the widest row so far are stored as NULL either way
                            end -= 1
                        r = r[:end]
                        if end > staged.width:
                            staged.widen(end)
                    width = max(width, len(r))
                    row = []
                    n = staged.rows + len(batch) + 1
                    for i, c in enumerate(r):
                        stored = c.strip() or None
                        row.append(stored)
                        if stored is not None:
                            filled.add(i)
                            if stored != c:
                                trimmed[i] = trimmed.get(i, 0) + 1
                                trims.append((i, n, c))
                    batch.append(row)
                    places.append(at + 1)

                def flush() -> None:
                    staged.add(batch, places)
                    if trims:
                        staged.db.execute('BEGIN')
                        staged.db.executemany('INSERT INTO trims (col, n, raw) VALUES (?, ?, ?)', trims)
                        staged.db.execute('COMMIT')
                    batch.clear(), places.clear(), trims.clear()
                staged.db.execute('CREATE TABLE trims (col INTEGER, n INTEGER, raw TEXT)')
                for at, r, _ in kept[start + 1:]:
                    take(at, r)
                for at, r, _ in stream:
                    if _width(r) == 0:
                        blank += 1
                        continue
                    take(at, r)
                    if len(batch) >= READ_ROWS:
                        flush()
                flush()
            except csv.Error as exc:   # a cell longer than the reader allows, a stray quote that runs to the end of the file
                raise SourceFileError(csv_error_text(exc)) from None
            except TooWide as exc:
                raise SourceFileError(str(exc)) from None
        total = index + 1
        if not staged.rows:
            staged.close()
            return None, {}
        keep = [i for i in range(width) if (i < len(header_row) and _cell(header_row[i]) is not None) or i in filled]
        labels = [header_row[i] if i < len(header_row) else None for i in keep]
        header = _headers(labels)
        last = dict(zip(header, keep))   # a name twice is the later cell's, as the dict of a record keeps it
        columns = list(dict.fromkeys(header))
        changes = read_changes(labels, header, [])
        if trimmed:
            staged.db.execute('CREATE INDEX trims_at ON trims (col, n)')
        for i, name in zip(keep, header):
            if not trimmed.get(i):
                continue
            changes.setdefault('trimmed_cells', {})[name] = trimmed[i]
            together = _spellings(staged.db, i)
            if together is not None:
                changes.setdefault('trimmed_together', []).append({'column': name, 'stored': together[0], 'written': together[1]})
        staged.finish(columns, [last[c] for c in columns], None)
        staged.cells = cells
        dropped = {'blank': blank, 'title': len(skipped)}
        return staged, {'rows_read': total - 1, **({'dropped_rows': {k: n for k, n in dropped.items() if n}} if any(dropped.values()) else {}),
                        **({'skipped_rows': skipped} if skipped else {}), **({'read_changes': changes} if changes else {})}
    except BaseException:
        if staged is not None:
            staged.close()
        raise
