"""The one append to the workspace log, hash-chained (V6). Every writer of `log` comes here: workspace_store._log (and through it log_line and log_write),
accounts._log and the dataset delete. Each line's hash is sha256 of the line before's hash and the line's own body, so a line edited, removed or inserted
later in the file makes the check (audit_log.verify) name the first line that no longer follows.

    body   = canonical JSON [time, who, element_id, change, before_json, after_json, user_id, token_id, via_token, ip_digest]
    hash_i = sha256(hash_{i-1} || body_i),  hash_0 = sha256("ontopoc-log-v1")
    ip_digest = sha256(ip_salt || ip), the salt 16 random bytes per line; all three NULL when no address is kept

The address is outside the body and salted per line, so it can be erased later (audit_log.erase_addresses) without breaking the chain: the digest stays.

No fork: outside a transaction the append opens its own BEGIN IMMEDIATE, so it waits for the write lock (the connection's busy timeout) and the head cannot move
between its read and its insert; the line is read back before the COMMIT, and any error rolls back. Inside a caller's transaction the insert is one statement that
compares the head it read with the head at the moment it writes (the head is the hash of the newest chained line), tried again at most TRIES times; in a
transaction that read an older snapshot the write fails with SQLITE_BUSY, as any write there would.

A file made before the chain has its lines sealed once, in rowid order, at the first open that finds no start line (seal_old_lines), under one BEGIN
IMMEDIATE, followed by one line `audit_chain_started {sealed: N}`: those N lines were sealed at the upgrade, not when they were written. A new file gets the
start line alone. A file with a start line is never sealed again, so hashes taken away later are breaks, not a fresh seal. This module reads only the
standard library and actor, so accounts (which workspace_store imports) can use it."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from contextlib import contextmanager

from ontology_poc_generator.actor import token_address, token_id, token_mark

GENESIS = hashlib.sha256(b'ontopoc-log-v1').hexdigest()
TRIES = 5
BODY = ('time', 'who', 'element_id', 'change', 'before_json', 'after_json', 'user_id', 'token_id', 'via_token', 'ip_digest')
COLUMNS = (('token_id', 'INTEGER'), ('ip', 'TEXT'), ('ip_salt', 'TEXT'), ('ip_digest', 'TEXT'), ('hash', 'TEXT'))
INDEXES = ('CREATE INDEX IF NOT EXISTS log_element ON log(element_id)', 'CREATE INDEX IF NOT EXISTS log_user ON log(user_id)',
           'CREATE INDEX IF NOT EXISTS log_token ON log(token_id)', 'CREATE INDEX IF NOT EXISTS log_time ON log(time)')
AUDIT_ELEMENT = 'audit'   # the element of the log's own lines (the chain started, addresses erased): no element page reads it, admins read it at the audit page
CHAIN_STARTED = 'audit_chain_started'
FROM_ACTOR = object()   # a token's label, id or address as the request that writes the line carries it (actor)
SEAL_CHUNK = 5000   # lines the upgrade's sealing reads at a time
_HEAD = 'SELECT hash FROM log WHERE hash IS NOT NULL ORDER BY rowid DESC LIMIT 1'


def body(values) -> bytes:
    """The bytes a line's hash covers, from its ten BODY values in order."""
    return json.dumps(list(values), ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def link(previous: str, values) -> str:
    return hashlib.sha256(previous.encode('ascii') + body(values)).hexdigest()


def address_digest(salt: str, address: str) -> str:
    return hashlib.sha256((salt + address).encode('utf-8')).hexdigest()


def head(conn) -> str:
    """The hash of the newest chained line, '' when none is."""
    found = conn.execute(_HEAD).fetchone()
    return found[0] if found else ''


def append(conn, time: str, who: str, element_id: str | None, change: str, before_json: str | None, after_json: str | None, user_id: int | None,
           via_token=FROM_ACTOR, token=FROM_ACTOR, ip=FROM_ACTOR) -> int:
    """Writes one chained line and returns its row number. via_token and token: the label and id of the token the request carries (actor); ip: the caller's
    address, kept for a token's request (actor.token_address). Each may be given instead (a sign-in names its own address; None keeps none)."""
    via_token = token_mark() if via_token is FROM_ACTOR else via_token
    token = token_id() if token is FROM_ACTOR else token
    ip = token_address() if ip is FROM_ACTOR else ip or None
    salt = secrets.token_hex(16) if ip else None
    digest = address_digest(salt, ip) if ip else None
    values = (time, who, element_id, change, before_json, after_json, user_id, token, via_token, digest)
    if conn.in_transaction:   # the caller's transaction: see _chain_line
        return _chain_line(conn, values, ip, salt)
    conn.execute('BEGIN IMMEDIATE')   # outside a transaction the append takes the write lock itself and waits for it (the busy timeout) instead of racing for the head
    try:
        rowid = _chain_line(conn, values, ip, salt)
        conn.execute('COMMIT')
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise
    return rowid


@contextmanager
def atomic(conn):
    """A change and its log line as one write. Outside a transaction it takes BEGIN IMMEDIATE, commits when the block ends and rolls back on any error (the
    error goes on to the caller); inside a caller's transaction it joins it and leaves commit and rollback to the caller. Anything outside SQLite (a notice, a
    message, a cache) belongs after the block, once the commit has happened."""
    outer = conn.in_transaction
    if not outer:
        conn.execute('BEGIN IMMEDIATE')   # the write lock now: the change and its line wait for it together instead of the line alone
    try:
        yield
        if not outer:
            conn.execute('COMMIT')
    except BaseException:
        if not outer and conn.in_transaction:
            conn.execute('ROLLBACK')
        raise


def _chain_line(conn, values, ip, salt) -> int:
    """Reads the head, writes the line chained to it, reads it back. Under a held write lock (BEGIN IMMEDIATE, or a transaction that has already written) the
    head cannot move, so the first try holds; in a deferred transaction that has only read, the insert either takes the lock at the snapshot it read (the head
    is then the current one) or fails at once with SQLITE_BUSY, and the compare-and-insert stays as the guard, tried again up to TRIES times."""
    for _ in range(TRIES):
        previous = head(conn)
        line = link(previous or GENESIS, values)
        cursor = conn.execute(f'INSERT INTO log({", ".join(BODY)}, ip, ip_salt, hash) SELECT {", ".join("?" * (len(BODY) + 3))} '
                              f'WHERE coalesce(({_HEAD}), \'\') = ?', (*values, ip, salt, line, previous))
        if cursor.rowcount == 1:
            rowid = cursor.lastrowid
            if conn.execute('SELECT hash FROM log WHERE rowid = ?', (rowid,)).fetchone() != (line,):   # D-3: what was written is read back
                raise sqlite3.DatabaseError('the log line just written does not read back as written')
            return rowid
    raise sqlite3.OperationalError(f'the log moved under {TRIES} tries to append a line')


def add_columns(conn) -> None:
    """The chain's columns and the log's indexes, on a file made before them. Only a missing column takes the write lock (as the other migrations); the
    indexes are IF NOT EXISTS."""
    have = {r[1] for r in conn.execute('PRAGMA table_info(log)')}
    missing = [(c, d) for c, d in COLUMNS if c not in have]
    if missing:
        conn.execute('BEGIN IMMEDIATE')
        try:
            have = {r[1] for r in conn.execute('PRAGMA table_info(log)')}   # another opener may have added them meanwhile
            for column, declared in missing:
                if column not in have:
                    conn.execute(f'ALTER TABLE log ADD COLUMN {column} {declared}')   # names of this module, never user text
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
    if conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'index' AND tbl_name = 'log' AND name IN ('log_element', 'log_user', 'log_token', 'log_time')").fetchone()[0] < len(INDEXES):
        for sql in INDEXES:
            conn.execute(sql)


_STARTED = 'SELECT 1 FROM log WHERE element_id = ? AND change = ? LIMIT 1'   # log_element indexed


def started(conn) -> bool:
    return conn.execute(_STARTED, (AUDIT_ELEMENT, CHAIN_STARTED)).fetchone() is not None


def _moved_address(after_json: str | None) -> tuple[str | None, str | None]:
    """An old failed sign-in kept the caller's address in its details ({"client": ...}), where erasure cannot reach it: (the details without it, the
    address), or (after_json, None) for any other line."""
    try:
        detail = json.loads(after_json) if after_json else None
    except ValueError:
        return after_json, None
    if not isinstance(detail, dict) or 'client' not in detail:
        return after_json, None
    address = detail.pop('client')
    return json.dumps(detail, ensure_ascii=False), str(address) if address else None


def seal_old_lines(conn, now: str) -> int:
    """At the first open of a file whose log has no start line (audit_chain_started), under one BEGIN IMMEDIATE: an old failed sign-in's address moved out
    of its details into the erasable columns (ip, ip_salt, ip_digest), then every line hashed in rowid order, then the start line {sealed: N}. A new file
    gets the start line alone ({sealed: 0}). Once a start line is there nothing is sealed again: a line whose hash was taken away later stays without one,
    and the check counts it as a break. Opening a started file is one indexed read. Returns how many lines were sealed."""
    if started(conn):
        return 0
    conn.execute('BEGIN IMMEDIATE')
    try:
        if started(conn):   # another opener started it while this one waited
            conn.execute('COMMIT')
            return 0
        previous, sealed, after = GENESIS, 0, 0
        while True:   # SEAL_CHUNK lines at a time, so a big log is never all in memory
            rows = conn.execute(f'SELECT rowid, {", ".join(BODY)} FROM log WHERE rowid > ? ORDER BY rowid LIMIT ?', (after, SEAL_CHUNK)).fetchall()
            if not rows:
                break
            for row in rows:
                values = list(row[1:])
                if values[3] == 'login_failed' and values[9] is None:
                    details, moved = _moved_address(values[5])
                    if details != values[5] or moved:   # what is hashed is exactly what is stored
                        salt = secrets.token_hex(16) if moved else None
                        values[5], values[9] = details, address_digest(salt, moved) if moved else None
                        conn.execute('UPDATE log SET after_json = ?, ip = ?, ip_salt = ?, ip_digest = ? WHERE rowid = ?', (details, moved, salt, values[9], row[0]))
                previous = link(previous, values)
                conn.execute('UPDATE log SET hash = ? WHERE rowid = ?', (previous, row[0]))
                sealed += 1
            after = rows[-1][0]
        append(conn, now, 'OntoPoc', AUDIT_ELEMENT, CHAIN_STARTED, None, json.dumps({'sealed': sealed}), None, via_token=None, token=None, ip=None)
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return sealed
