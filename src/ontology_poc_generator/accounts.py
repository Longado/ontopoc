"""Accounts of the workspace: people, passwords, sessions, API tokens and three roles (viewer, builder, admin).

Passwords are hashed with scrypt from the standard library. A session is a random token in a cookie; only its SHA-256 is stored, so
the table cannot be replayed and a row can be deleted to sign someone out at once. API tokens (for scripts and the MCP server) work the
same way and never exceed their owner's role; the service's gate also keeps confirming, approving and checked numbers for the person (access.PERSON_ONLY_POSTS). The first admin is made on the host with `python -m ontology_poc_generator.accounts
create-admin`, or from the page with the one-time setup code the service writes to its log and data folder while no account exists (auth_http): there is no
default account.

Everything here takes a workspace connection and returns plain dicts; HTTP lives in auth_http.py.
"""
from __future__ import annotations

from ontology_poc_generator.lang import TrMap, tr
from ontology_poc_generator import log_chain
from ontology_poc_generator.actor import current_actor
from ontology_poc_generator.name_text import refusal, refused_in_name, stored_form, twin
import argparse
import getpass
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROLES = ('viewer', 'builder', 'admin')
RANK = {role: i for i, role in enumerate(ROLES, 1)}
ROLE_LABEL = TrMap({'viewer': ('查看者', 'Viewer'), 'builder': ('建设者', 'Builder'), 'admin': ('管理员', 'Admin')})

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 3   # stored with each hash (OWASP's minimum for scrypt); a hash made with lower ones is made again at the next sign-in
HASHING_AT_ONCE, HASHING_WAIT = 3, 3.0   # one hash takes 32 MiB, so only this many run together; another waits this many seconds, then is told the service is busy
MIN_PASSWORD, MAX_PASSWORD = 12, 1024   # the cap keeps a huge "password" from being used to burn the host's CPU
IDLE, ABSOLUTE = timedelta(hours=8), timedelta(days=14)
MAX_SESSIONS = 10   # signed in at once per person
TOUCH_EVERY = timedelta(seconds=60)   # last-seen is written at most this often, not on every request
TOUCH_WAIT = 0.1   # seconds the sign-in check's own bookkeeping writes may wait for the write lock before they are skipped
GENERIC = '账号或密码不对'   # what the tests and the Chinese page read

def generic_failure() -> str:
    return tr(GENERIC, 'Wrong username or password')
def disabled_failure() -> str:
    return tr('这个账号已停用，找管理员', 'This account is disabled. Ask an admin')   # said only after the password was verified
USERNAME = re.compile(r'[\w.@+-]{1,64}')


def fold(name: str) -> str:
    """An account name as it is stored and looked up: compatibility forms and case folded the same way everywhere (the Kelvin sign is a k)."""
    return unicodedata.normalize('NFKC', name).strip().casefold()

SCHEMA = '''
CREATE TABLE IF NOT EXISTS sign_in_limit (key TEXT PRIMARY KEY, failures INTEGER NOT NULL, since REAL NOT NULL, locked_until REAL NOT NULL, last REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sign_in_limit_last ON sign_in_limit(last);
CREATE TABLE IF NOT EXISTS user (
    id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE COLLATE NOCASE, display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('viewer', 'builder', 'admin')), password_hash TEXT, disabled INTEGER NOT NULL DEFAULT 0,
    must_change INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, last_login_at TEXT, provider TEXT NOT NULL DEFAULT 'local', attrs_json TEXT);
CREATE TABLE IF NOT EXISTS session (
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES user(id), created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_token (
    id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL REFERENCES user(id), label TEXT NOT NULL,
    created_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT, scope TEXT, expires_at TEXT);
'''

_USER_KEYS = ('id', 'username', 'display_name', 'role', 'disabled', 'must_change', 'created_at', 'last_login_at', 'provider', 'attrs_json')
# the person with their custom role (rights: its id, name and capabilities), read in the same statement, so the capabilities a request acts with are the person's
# own of that moment; every query reads `user u` (session and api_token have columns of the same names)
_USER_COLUMNS = ', '.join(f'u.{k}' for k in _USER_KEYS) + ', r.id, r.name, r.caps_json'
_JOINED = _USER_COLUMNS
_CUSTOM = 'LEFT JOIN role_def r ON r.id = u.custom_role_id'
_USER_FROM = f'user u {_CUSTOM}'


class AccountError(ValueError):
    """A refusal in plain Chinese, with the HTTP status it should be sent with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@contextmanager
def transaction(conn):
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec='seconds')


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# passwords

class Busy(AccountError):
    """Too many passwords are being hashed at once to take another now."""


_hashing = threading.BoundedSemaphore(HASHING_AT_ONCE)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    if not _hashing.acquire(timeout=HASHING_WAIT):   # scrypt lets go of the GIL: unlimited parallel hashes would use all the memory before anyone is signed in
        raise Busy(tr('服务现在很忙，请稍后再试', 'The service is busy. Try again in a moment'), 503)
    try:
        return hashlib.scrypt(unicodedata.normalize('NFC', password).encode(), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=256 * n * r * p)
    finally:
        _hashing.release()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f'scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${_scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P).hex()}'


def _parts(stored: str) -> tuple[bytes, int, int, int, bytes] | None:
    try:
        scheme, n, r, p, salt, expected = stored.split('$')
        return (bytes.fromhex(salt), int(n), int(r), int(p), bytes.fromhex(expected)) if scheme == 'scrypt' else None
    except ValueError:
        return None


def verify_password(password: str, stored: str) -> bool:
    parts = _parts(stored)
    if parts is None:
        return False
    salt, n, r, p, expected = parts
    try:
        found = _scrypt(password, salt, n, r, p)
    except Busy:
        raise
    except (ValueError, MemoryError):
        return False
    return hmac.compare_digest(found, expected)


def needs_rehash(stored: str) -> bool:
    """Whether a stored hash was made with less cost than the current one."""
    parts = _parts(stored)
    return parts is not None and parts[1:4] != (SCRYPT_N, SCRYPT_R, SCRYPT_P)


_dummy_hashes: dict[tuple, str] = {}


def dummy_hash() -> str:
    """A hash of nothing anyone knows, made with the current cost: checked when the account does not exist, so that a wrong name and a wrong
    password take the same time. Made once per cost; Gate makes it at start so the first stranger does not pay for it."""
    key = (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    if key not in _dummy_hashes:
        _dummy_hashes[key] = hash_password(secrets.token_urlsafe(16))
    return _dummy_hashes[key]


COMMON_PASSWORDS = frozenset(('password1234', 'password12345', 'password123456', 'qwertyuiop12', 'qwertyuiop123', 'iloveyou1234', 'welcome12345',
                              'administrator', '123456789012', '1234567890123', '0123456789ab', 'letmein12345'))


def password_problem(password, username: str = '') -> str | None:
    if not isinstance(password, str):
        return tr('密码要写成文字', 'The password must be text')
    if len(password) < MIN_PASSWORD or len(password.strip()) < MIN_PASSWORD:
        return tr(f'密码至少 {MIN_PASSWORD} 个字符，不算头尾的空格', f'The password must be at least {MIN_PASSWORD} characters, not counting spaces at either end')
    if len(password) > MAX_PASSWORD:
        return tr(f'密码最多 {MAX_PASSWORD} 个字符', f'The password must be at most {MAX_PASSWORD} characters')
    if username and password.strip().lower() == username.strip().lower():
        return tr('密码不能和账号一样', 'The password cannot be the same as the username')
    if password.strip().lower() in COMMON_PASSWORDS or len(set(password)) == 1:
        return tr('这个密码太常见了，换一个', 'That password is too common. Pick another')
    return None


# sign-in limits

class LoginLimiter:
    """Wrong passwords are counted three ways, in the workspace file: by account and address together (five tries, then a wait that doubles
    from a minute to fifteen), by account alone (a high ceiling, so guessing spread over many addresses still stops) and by address alone
    (20 in ten minutes). A try is counted when it starts and given back if the password turns out right, so a burst of parallel tries cannot
    all pass a check made before any of them was counted. In the file so that the host's reset-password can clear a lock. An unknown account
    name is counted the same way, so the limit says nothing about which names exist."""

    PAIR_FREE, ACCOUNT_CEILING, ACCOUNT_LOCK = 4, 50, 900
    CLIENT_MAX, CLIENT_WINDOW, FORGET = 20, 600, 3600

    def __init__(self, clock=time.time):
        self._clock = clock

    @staticmethod
    def _keys(name: str, client: str) -> tuple[str, str, str]:
        return f'pair:{name}|{client}', f'account:{name}', f'client:{client}'

    def _rows(self, conn, name: str, client: str, now: float) -> list[list]:
        """[failures, window start, locked until] of the pair, the account and the address; a row whose window is over counts as empty."""
        out = []
        for key, window in zip(self._keys(name, client), (self.FORGET, self.FORGET, self.CLIENT_WINDOW)):
            row = conn.execute('SELECT failures, since, locked_until FROM sign_in_limit WHERE key = ?', (key,)).fetchone()
            out.append([0, now, 0.0] if row is None or now - row[1] >= window else list(row))
        return out

    def _wait(self, rows: list[list], now: float) -> int:
        pair, account, client = rows
        over = client[1] + self.CLIENT_WINDOW - now if client[0] >= self.CLIENT_MAX else 0
        return max(0, math.ceil(max(pair[2] - now, account[2] - now, over)))

    def wait(self, conn, name: str, client: str) -> int:
        """Seconds the person must wait before a try may be checked; 0 when it may. Counts nothing."""
        now = self._clock()
        return self._wait(self._rows(conn, name, client, now), now)

    def begin(self, conn, name: str, client: str) -> int:
        """Seconds to wait (the try is refused and not counted), or 0: the try is allowed and counted as a failure until refund() says it was not."""
        now = self._clock()
        conn.execute('BEGIN IMMEDIATE')   # the check and the count are one step: nothing else counts between them
        try:
            conn.execute('DELETE FROM sign_in_limit WHERE last < ?', (now - self.FORGET,))
            rows = self._rows(conn, name, client, now)
            seconds = self._wait(rows, now)
            if not seconds:
                pair, account, client_row = rows
                pair[0] += 1
                if pair[0] > self.PAIR_FREE:
                    pair[2] = now + min(60 * 2 ** (pair[0] - self.PAIR_FREE - 1), 900)
                account[0] += 1
                if account[0] >= self.ACCOUNT_CEILING:
                    account[2] = now + self.ACCOUNT_LOCK
                client_row[0] += 1
                for key, row in zip(self._keys(name, client), rows):
                    conn.execute('INSERT OR REPLACE INTO sign_in_limit(key, failures, since, locked_until, last) VALUES (?, ?, ?, ?, ?)', (key, *row, now))
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        return seconds

    def refund(self, conn, name: str, client: str) -> None:
        """The try that begin() counted was not a failure (the password was right, or it could not be checked). The pair starts clean; the account
        and the address each get that one try back and keep the failures of others."""
        pair, account, address = self._keys(name, client)
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute('DELETE FROM sign_in_limit WHERE key = ?', (pair,))
            conn.execute('UPDATE sign_in_limit SET failures = MAX(failures - 1, 0) WHERE key IN (?, ?)', (account, address))
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise

    @staticmethod
    def forget(conn, name: str) -> None:
        """Clear every lock on an account (a new password was set for it)."""
        prefix = f'pair:{name}|'
        conn.execute('DELETE FROM sign_in_limit WHERE key = ? OR substr(key, 1, ?) = ?', (f'account:{name}', len(prefix), prefix))


# users

def _public(row: sqlite3.Row | tuple) -> dict:
    user = dict(zip(_USER_KEYS, row))
    custom = tuple(row[len(_USER_KEYS):len(_USER_KEYS) + 3])
    if custom and custom[0] is not None:   # only a person who holds one carries it: every other answer stays what it was
        try:
            caps = json.loads(custom[2] or '[]')
        except ValueError:
            caps = []
        user['custom_role'] = {'id': custom[0], 'name': custom[1], 'caps': caps if isinstance(caps, list) else []}
    try:
        attrs = json.loads(user.pop('attrs_json') or '{}')
    except ValueError:   # a value damaged by hand must not lock the person out; they get no attribute, so no row from an attribute rule
        attrs = {}
    attrs = attrs if isinstance(attrs, dict) else {}
    return {**user, 'disabled': bool(user['disabled']), 'must_change': bool(user['must_change']), 'attrs': attrs}


def _printable(text: str) -> str:
    return ''.join(c for c in text if c.isprintable())


_ACTOR = object()


def _log(conn, who: str, element: str, change: str, detail: dict | None = None, user_id=_ACTOR, ip=log_chain.FROM_ACTOR) -> None:
    """A line of the workspace log about an account, chained like every other (log_chain). user_id: the account that did it, by default the actor's (an admin
    at the users page; None on the host, where nobody signed in); a sign-in names its own, and its address (ip)."""
    if user_id is _ACTOR:
        actor = current_actor()
        user_id = actor['id'] if actor else None
    log_chain.append(conn, _stamp(_now()), who[:64], element, change, None, json.dumps(detail, ensure_ascii=False) if detail else None, user_id, ip=ip)


def get_user(conn, user_id: int) -> dict | None:
    row = conn.execute(f'SELECT {_USER_COLUMNS} FROM {_USER_FROM} WHERE u.id = ?', (user_id,)).fetchone()
    return _public(row) if row else None


def list_users(conn) -> list[dict]:
    return [_public(r) for r in conn.execute(f'SELECT {_USER_COLUMNS} FROM {_USER_FROM} ORDER BY u.id')]


def user_count(conn) -> int:
    return conn.execute('SELECT COUNT(*) FROM user').fetchone()[0]


def _active_admins(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM user WHERE role = 'admin' AND disabled = 0").fetchone()[0]


MAX_DISPLAY = 40   # what a signature may be anywhere a name is kept (a client's answer, a confirmer)
RESERVED_NAMES = ('system', '本机', '未署名', 'host', 'local', 'unsigned')   # signatures the service writes itself


def _name(value, what: str, limit: int = 64) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AccountError(tr(f'要写{what}', f'{what} is required'))
    value = value.strip()
    if len(value) > limit or not value.isprintable():
        raise AccountError(tr(f'{what}最多 {limit} 个字，不能有换行和控制字符', f'{what} must be at most {limit} characters, with no line breaks or control characters'))
    return value


def _filtered(name: str, what: str) -> str:
    """A name as it is stored: through the name filter (name_text.refused_in_name: no invisible, spacer or direction character, no unassigned one, no word of two
    look-alike scripts) and in its stored form. AccountError (400) names the character and the field."""
    if (code := refused_in_name(name)):
        raise AccountError(refusal(what, code))
    return stored_form(name)


def _display_name(conn, value, owner: int | None) -> str:
    """A display name is what every signature shows, so it must name one person: not another's (case aside, or in any spelling that reads the same: name_text.twin) and
    not one the service signs with. One a person already has, sent back unchanged, is not asked again."""
    name = _name(value, tr('显示名', 'The display name'), MAX_DISPLAY)
    mine = conn.execute('SELECT display_name FROM user WHERE id = ?', (owner,)).fetchone() if owner is not None else None
    if mine is not None and mine[0] == name:   # the display name the person already has, sent back unchanged, is not asked again: not filtered, not compared with its twins
        return name
    name = _filtered(name, tr('显示名', 'The display name'))
    others = [r[0] for r in conn.execute('SELECT display_name FROM user WHERE id IS NOT ?', (owner,))]
    taken = [fold(n) for n in others] + [fold(n) for n in RESERVED_NAMES]
    if fold(name) in taken or twin(name, [*others, *RESERVED_NAMES]) is not None:
        raise AccountError(tr(f'“{name}”已经是别人的显示名，或是服务自己用的名字，换一个', f'"{name}" is already someone else\'s display name, or a name the service signs with. Pick another'), 409)
    return name


def create_user(conn, username, display_name, role, password, by: str, must_change: bool = True, provider: str = 'local') -> dict:
    username = fold(_name(username, tr('账号', 'The username')))
    if not USERNAME.fullmatch(username):
        raise AccountError(tr('账号只能用字母、数字、汉字和 . _ @ + -', 'A username may use only letters, digits, Chinese characters and . _ @ + -'))
    display_name = _display_name(conn, display_name or username, None)
    if role not in ROLES:
        raise AccountError(tr('角色要从 查看者、建设者、管理员 里选', 'The role must be viewer, builder or admin'))
    if provider == 'local':
        problem = password_problem(password, username)
        if problem:
            raise AccountError(problem)
    hashed = hash_password(password) if provider == 'local' else None   # the slow part, before the write lock is taken
    with log_chain.atomic(conn):   # the account and its line: both or neither
        try:
            cursor = conn.execute('INSERT INTO user(username, display_name, role, password_hash, must_change, created_at, provider) VALUES (?, ?, ?, ?, ?, ?, ?)',
                                  (username, display_name, role, hashed, int(must_change), _stamp(_now()), provider))
        except sqlite3.IntegrityError:
            raise AccountError(tr(f'已经有叫“{username}”的账号', f'There is already an account named "{username}"'), 409) from None
        _log(conn, by, f'user:{cursor.lastrowid}', 'user_created', {'username': username, 'role': role})
    return get_user(conn, cursor.lastrowid)


def authenticate(conn, limiter: LoginLimiter, username, password, client: str) -> dict:
    """The user for a right name and password. A wrong name, a wrong password, a disabled account and an account without a password all
    answer the same words after the same work; too many tries answer how long to wait. The try is counted before the password is checked."""
    return _sign_in(conn, limiter, username, password, client, False, None)[0]


def sign_in(conn, limiter: LoginLimiter, username, password, client: str, ending: str | None = None) -> tuple[dict, str]:
    """(the user, a new session's token): authenticate, and the session is made in the same write as the sign-in line, so a password reset cannot fall between them
    and leave a session made with the old password. `ending`: the session this browser already had, ended with it."""
    return _sign_in(conn, limiter, username, password, client, True, ending)


def _sign_in(conn, limiter: LoginLimiter, username, password, client: str, with_session: bool, ending: str | None) -> tuple[dict, str | None]:
    name = fold(username)[:64] if isinstance(username, str) else ''
    typed = name
    if not USERNAME.fullmatch(name):
        name = '(invalid)'   # counted, but under a key no real account or limiter key can have (pw:<id> has a colon, which a name cannot)
    client = client[:64]
    if not isinstance(password, str) or len(password) > MAX_PASSWORD:
        raise AccountError(generic_failure(), 401)
    seconds = limiter.begin(conn, name, client)
    if seconds:
        raise AccountError(tr(f'试得太多了，请 {seconds} 秒后再试', f'Too many tries. Try again in {seconds} seconds'), 429)
    try:
        row = conn.execute(f'SELECT {_USER_COLUMNS}, u.password_hash FROM {_USER_FROM} WHERE u.username = ?', (name,)).fetchone()
        stored = row[-1] if row and row[-1] else None
        good = verify_password(password, stored or dummy_hash())
    except Busy:
        limiter.refund(conn, name, client)   # nothing was checked, so nothing failed
        raise
    if row and good and stored and not row[4]:
        refused = None
        for attempt in (0, 1):   # a second only when the stored hash moved (another sign-in upgraded it) and the typed password still fits the new one
            rehashed = hash_password(password) if needs_rehash(stored) else None   # the slow part, before the write lock is taken
            token = None
            with log_chain.atomic(conn):   # the sign-in line, the time, a stronger hash and the session: all or none
                now = conn.execute('SELECT password_hash, disabled FROM user WHERE id = ?', (row[0],)).fetchone()
                if now is not None and now[1]:
                    refused = 'disabled'   # disabled since it was read
                elif now == (stored, 0):
                    _log(conn, row[1], f'user:{row[0]}', 'login', user_id=row[0], ip=_printable(client))
                    conn.execute('UPDATE user SET last_login_at = ? WHERE id = ?', (_stamp(_now()), row[0]))
                    if rehashed:
                        conn.execute('UPDATE user SET password_hash = ? WHERE id = ? AND password_hash = ?', (rehashed, row[0], stored))
                    if with_session:
                        end_session(conn, ending)   # signing in again ends the session this browser already had
                        token = start_session(conn, row[0])
                    refused = None
                else:
                    refused = now[0] if now and now[0] else 'changed'
            if token is not None or (refused is None and not with_session):
                limiter.refund(conn, name, client)   # once, whichever look it took
                return _public(row[:-1]), token
            if refused == 'disabled':
                break
            if attempt == 0 and refused != 'changed':
                try:
                    again = verify_password(password, refused)   # against the hash that is stored now, outside the lock
                except Busy:
                    limiter.refund(conn, name, client)
                    raise
                if again:
                    stored = refused
                    continue
            refused = 'changed'
            break
        if refused == 'disabled':
            limiter.refund(conn, name, client)   # the password was right: not a failed try, and the person is told why they cannot come in
            raise AccountError(disabled_failure(), 403)
        # the password was changed under this sign-in: what was typed is not the password any more, so it fails as a wrong one (and stays counted)
    elif row and good and stored and row[4]:
        limiter.refund(conn, name, client)   # the password was right: not a failed try, and the person is told why they cannot come in
        raise AccountError(disabled_failure(), 403)
    _log(conn, '(sign-in)', 'login', 'login_failed', {'name': _printable(typed) if row else '(unknown name)'}, user_id=None, ip=_printable(client))   # what a stranger typed is data, not a signature; a name no account has is not kept: it may be a password typed into the wrong box; the address in its own column, which retention reaches (audit_log)
    raise AccountError(generic_failure(), 401)


def change_password(conn, user: dict, current, new, keep_token: str | None = None, limiter: LoginLimiter | None = None, client: str = '') -> None:
    """The current password is always asked for, and wrong guesses are limited like sign-in. Other sessions end and every API token is revoked."""
    key = f'pw:{user["id"]}'   # a colon cannot be in an account name, so this never meets one
    if limiter:
        seconds = limiter.begin(conn, key, client[:64])
        if seconds:
            raise AccountError(tr(f'试得太多了，请 {seconds} 秒后再试', f'Too many tries. Try again in {seconds} seconds'), 429)
    row = conn.execute('SELECT password_hash FROM user WHERE id = ?', (user['id'],)).fetchone()
    try:
        right = bool(row and row[0] and isinstance(current, str) and len(current) <= MAX_PASSWORD and verify_password(current, row[0]))
    except Busy:
        if limiter:
            limiter.refund(conn, key, client[:64])
        raise
    if not right:
        raise AccountError(tr('现在的密码不对', 'The current password is wrong'), 403)
    if limiter:
        limiter.refund(conn, key, client[:64])
    problem = password_problem(new, user['username'])
    if problem:
        raise AccountError(problem)
    hashed = hash_password(new)
    with transaction(conn):   # not the caller's: the count the limiter kept above must stay when this is refused
        conn.execute('UPDATE user SET password_hash = ?, must_change = 0 WHERE id = ?', (hashed, user['id']))
        end_sessions(conn, user['id'], except_token=keep_token)
        revoke_tokens(conn, user['id'])
        _log(conn, user['username'], f'user:{user["id"]}', 'password_changed')


def _target(conn, user_id) -> dict:
    target = get_user(conn, user_id) if isinstance(user_id, int) and not isinstance(user_id, bool) else None
    if target is None:
        raise AccountError(tr('没有这个账号', 'There is no such account'), 404)
    return target


def set_role(conn, actor: dict, user_id, role) -> dict:
    target = _target(conn, user_id)
    if role not in ROLES:
        raise AccountError(tr('角色要从 查看者、建设者、管理员 里选', 'The role must be viewer, builder or admin'))
    if target['id'] == actor['id']:
        raise AccountError(tr('不能改自己的角色，请另一位管理员来改', 'You cannot change your own role. Ask another admin'))
    with log_chain.atomic(conn):   # the last-admin check, the role, what it ends and its lines: all or none (the check under the write lock, or two admins could demote each other)
        target = _target(conn, user_id)   # read again under the lock: what the check sees is what is written over
        if target['role'] == 'admin' and role != 'admin' and not target['disabled'] and _active_admins(conn) <= 1:
            raise AccountError(tr('至少要留一位启用的管理员', 'At least one admin must stay enabled'))
        conn.execute('UPDATE user SET role = ? WHERE id = ?', (role, target['id']))
        if role != target['role'] and target.get('custom_role'):   # a custom role narrows the role it was made from: another role leaves it behind (rights.assign gives a new one after)
            conn.execute('UPDATE user SET custom_role_id = NULL WHERE id = ?', (target['id'],))
            _log(conn, actor['username'], f'user:{target["id"]}', 'custom_role_assigned', {'from': target['custom_role']['name'], 'to': None})
        end_sessions(conn, target['id'])   # the person signs in again, and tokens are made again: nothing issued under the old role survives
        revoke_tokens(conn, target['id'])
        _log(conn, actor['username'], f'user:{target["id"]}', 'role_changed', {'from': target['role'], 'to': role})
    return get_user(conn, target['id'])


def set_display_name(conn, actor: dict, user_id, display_name) -> dict:
    target = _target(conn, user_id)
    name = _display_name(conn, display_name, target['id'])
    with log_chain.atomic(conn):   # the name and its line: both or neither
        conn.execute('UPDATE user SET display_name = ? WHERE id = ?', (name, target['id']))
        _log(conn, actor['username'], f'user:{target["id"]}', 'display_name_changed', {'from': target['display_name'], 'to': name})   # past signatures keep the old name
    return get_user(conn, target['id'])


def set_disabled(conn, actor: dict, user_id, disabled) -> dict:
    target = _target(conn, user_id)
    if not isinstance(disabled, bool):
        raise AccountError(tr('要写明停用还是启用（true 或 false）', 'Say whether to disable or enable (true or false)'))
    if disabled and target['id'] == actor['id']:
        raise AccountError(tr('不能停用自己', 'You cannot disable yourself'))
    with log_chain.atomic(conn):   # the last-admin check, the flag, the sessions and tokens it ends and its line: all or none (the check under the write lock)
        target = _target(conn, user_id)   # read again under the lock: what the check sees is what is written over
        if disabled and target['role'] == 'admin' and not target['disabled'] and _active_admins(conn) <= 1:
            raise AccountError(tr('至少要留一位启用的管理员', 'At least one admin must stay enabled'))
        conn.execute('UPDATE user SET disabled = ? WHERE id = ?', (int(disabled), target['id']))
        if disabled:
            end_sessions(conn, target['id'])
            revoke_tokens(conn, target['id'])
        _log(conn, actor['username'], f'user:{target["id"]}', 'user_disabled' if disabled else 'user_enabled')
    return get_user(conn, target['id'])


MAX_ATTRS, MAX_ATTR_NAME, MAX_ATTR_VALUE = 5, 20, 100


def clean_attrs(attrs) -> dict:
    """A person's attributes as stored: {name: value}, at most MAX_ATTRS, names and values printable on one line; an empty value drops the name."""
    if not isinstance(attrs, dict):
        raise AccountError(tr('属性要写成 {名字: 值}', 'Attributes must be written as {name: value}'))
    out = {}
    for name, value in attrs.items():
        name = name.strip() if isinstance(name, str) else ''
        if not name or len(name) > MAX_ATTR_NAME or not name.isprintable():
            raise AccountError(tr(f'属性名要写 1 到 {MAX_ATTR_NAME} 个字，不能有换行和控制字符', f'An attribute name must be 1 to {MAX_ATTR_NAME} characters, with no line breaks or control characters'))
        if value is None:
            continue
        if not isinstance(value, str) or len(value.strip()) > MAX_ATTR_VALUE or not value.strip().isprintable():
            raise AccountError(tr(f'“{name}”的值最多 {MAX_ATTR_VALUE} 个字，不能有换行和控制字符', f'The value of "{name}" must be at most {MAX_ATTR_VALUE} characters, with no line breaks or control characters'))
        if value.strip():
            out[name] = value.strip()
    if len(out) > MAX_ATTRS:
        raise AccountError(tr(f'一个人最多 {MAX_ATTRS} 个属性', f'A person can have at most {MAX_ATTRS} attributes'))
    return dict(sorted(out.items()))


def set_attrs(conn, actor: dict, user_id, attrs) -> dict:
    """Replace a person's attributes (部门、岗位…). A row rule may compare a property with them, so a change can move rows into or out of their view: it is logged."""
    target = _target(conn, user_id)
    clean = clean_attrs(attrs)
    if clean == target['attrs']:
        return target
    with log_chain.atomic(conn):   # the attributes and its line: both or neither
        conn.execute('UPDATE user SET attrs_json = ? WHERE id = ?', (json.dumps(clean, ensure_ascii=False) if clean else None, target['id']))
        _log(conn, actor['username'], f'user:{target["id"]}', 'user_attrs_changed', {'from': target['attrs'], 'to': clean})
    return get_user(conn, target['id'])


def reset_password(conn, actor_name: str, user_id: int, password, must_change: bool = True) -> dict:
    target = _target(conn, user_id)
    problem = password_problem(password, target['username'])
    if problem:
        raise AccountError(problem)
    hashed = hash_password(password)   # the slow part, before the write lock is taken
    with log_chain.atomic(conn):   # the new password, what it ends and its line: all or none
        conn.execute('UPDATE user SET password_hash = ?, must_change = ? WHERE id = ?', (hashed, int(must_change), user_id))
        end_sessions(conn, user_id)
        revoke_tokens(conn, user_id)
        LoginLimiter.forget(conn, fold(target['username']))   # a locked-out person who was given a new password is let in
        LoginLimiter.forget(conn, f'pw:{user_id}')   # and may change it at once
        _log(conn, actor_name, f'user:{user_id}', 'password_reset')
    return get_user(conn, user_id)


# sessions

def start_session(conn, user_id: int, now: datetime | None = None) -> str:
    now = now or _now()
    conn.execute('DELETE FROM session WHERE expires_at < ?', (_stamp(now),))
    token = secrets.token_urlsafe(32)   # 256 bits; a fresh one at every sign-in
    conn.execute('INSERT INTO session(token_hash, user_id, created_at, last_seen_at, expires_at) VALUES (?, ?, ?, ?, ?)',
                 (_digest(token), user_id, _stamp(now), _stamp(now), _stamp(now + ABSOLUTE)))
    conn.execute('DELETE FROM session WHERE user_id = ? AND rowid NOT IN (SELECT rowid FROM session WHERE user_id = ? ORDER BY rowid DESC LIMIT ?)',
                 (user_id, user_id, MAX_SESSIONS))   # the newest few stay
    return token


def _bookkeeping(conn, sql: str, params: tuple, record: bool = False) -> bool:
    """A write the sign-in check makes on the side (a session's last-seen time, a token's last use, an ended session's removal), made only when it
    costs the request nothing. It runs on its own, never inside a caller's transaction (it would turn the caller's reads into a write that holds
    the lock until the caller commits, and would be kept or taken back with the caller's work). It waits at most TOUCH_WAIT for the write lock,
    with this connection's busy wait set back afterwards; when another connection is writing it is skipped and the request goes on. On a
    connection that opens transactions itself (an isolation level other than None) the one it opens for this write is committed. Nothing is left
    half done: no transaction stays open. True when it was written.

    With `record` (a token's first use: the admin's agent page calls a token with none "unused") it is not bookkeeping: it waits the
    connection's own busy wait, as it always did, and raises when it still cannot be written, so a token is never let in with no trace of its
    use. Inside a caller's transaction it is written there, as it always was."""
    if conn.in_transaction:
        if record:
            conn.execute(sql, params)
            return True
        return False
    before = int(conn.execute('PRAGMA busy_timeout').fetchone()[0])
    if not record:
        conn.execute(f'PRAGMA busy_timeout = {int(TOUCH_WAIT * 1000)}')
    try:
        conn.execute(sql, params)
        if conn.in_transaction:   # opened for this write by the connection itself: it is this write's own
            conn.execute('COMMIT')
        return True
    except sqlite3.OperationalError as exc:
        code = getattr(exc, 'sqlite_errorcode', None)
        if record or (code & 0xff if code is not None else None) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
        return False
    finally:
        try:
            if conn.in_transaction:   # a write or COMMIT that failed inside a transaction the connection opened for it
                conn.execute('ROLLBACK')
        finally:
            conn.execute(f'PRAGMA busy_timeout = {before}')


def session_user(conn, token: str | None, now: datetime | None = None) -> dict | None:
    """The user a session token belongs to, if it is still good: not idle for 8 hours, not older than 14 days, user not disabled. All three are
    checked on every call. Writing last-seen and removing an ended session are bookkeeping (_bookkeeping): skipped while another connection
    writes. A skipped removal still refuses the session (it is tried again the next time the token comes). A skipped touch leaves last-seen older
    than it would be, so the session can only look idle earlier, never later."""
    if not token:
        return None
    now = now or _now()
    row = conn.execute(f'SELECT s.last_seen_at, s.expires_at, {_JOINED} FROM session s JOIN user u ON u.id = s.user_id {_CUSTOM} WHERE s.token_hash = ?',
                       (_digest(token),)).fetchone()
    if row is None:
        return None
    seen, expires = datetime.fromisoformat(row[0]), datetime.fromisoformat(row[1])
    user = _public(row[2:])
    if user['disabled'] or now >= expires or now - seen >= IDLE:
        _bookkeeping(conn, 'DELETE FROM session WHERE token_hash = ?', (_digest(token),))   # refused whether or not this can be written now
        return None
    if now - seen >= TOUCH_EVERY:
        _bookkeeping(conn, 'UPDATE session SET last_seen_at = ? WHERE token_hash = ?', (_stamp(now), _digest(token)))
    return user


def end_session(conn, token: str | None) -> None:
    if token:
        conn.execute('DELETE FROM session WHERE token_hash = ?', (_digest(token),))


def end_sessions(conn, user_id: int, except_token: str | None = None) -> None:
    conn.execute('DELETE FROM session WHERE user_id = ? AND token_hash != ?', (user_id, _digest(except_token) if except_token else ''))


# settings

def two_person(conn) -> dict:
    """{'enabled': the switch, 'builders': people who can confirm, 'active': whether a confirmer must differ from the proposer now}. The rule
    switches itself off while the workspace has one person who can confirm: two people cannot check each other when there is one."""
    row = conn.execute("SELECT value FROM setting WHERE key = 'two_person'").fetchone()
    enabled = row is None or row[0] != 'off'   # on unless someone turned it off
    builders = conn.execute("SELECT COUNT(*) FROM user WHERE disabled = 0 AND role IN ('builder', 'admin')").fetchone()[0]
    return {'enabled': enabled, 'builders': builders, 'active': enabled and builders >= 2}


def set_two_person(conn, enabled, by: str) -> dict:
    if not isinstance(enabled, bool):
        raise AccountError(tr('two_person 要写 true 或 false', 'two_person must be true or false'))
    with log_chain.atomic(conn):   # the switch and its line: both or neither
        conn.execute("INSERT OR REPLACE INTO setting(key, value) VALUES ('two_person', ?)", ('on' if enabled else 'off',))
        _log(conn, by, 'setting:two_person', 'setting_changed', {'two_person': enabled})
    return two_person(conn)


# API tokens

TOKEN_PREFIX = 'otp_'
TOKEN_SCOPES = ('read', 'all')   # read: what the service lets a token do besides reading is decided in access.py (read_token_allows); a token made before scopes (no value) is a full pass, as it was
EXPIRY_DAYS = (7, 30, 90, 365)   # what an admin may choose for a token made on the agent page; 90 when not said
MAX_TOKENS = 20   # working tokens (not revoked, not ended) one person may hold, however made: each is a pass, and /api/v1 charges them all to the person's rate


def _scope(value) -> str:
    if value not in TOKEN_SCOPES:
        raise AccountError(tr('令牌的权限要写 read（只读）或 all（全部）', 'A token scope must be read (read only) or all (everything)'))
    return value


def revoke_tokens(conn, user_id: int) -> None:
    conn.execute('UPDATE api_token SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL', (_stamp(_now()), user_id))


def create_token(conn, user: dict, label, now: datetime | None = None, by: dict | None = None, scope='all', days: int | None = None) -> tuple[dict, str]:
    """(the token's record, the token itself). The token is shown once; only its hash is kept. `by` is the admin who made it for `user` (the log says so). `scope` is
    what it may do (read or all), `days` how long it works (None: no end)."""
    label, scope = _filtered(_name(label, tr('用途说明', 'The purpose note')), tr('用途说明', 'The purpose note')), _scope(scope)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    made = now or _now()
    working = conn.execute('SELECT COUNT(*) FROM api_token WHERE user_id = ? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > ?)',
                           (user['id'], _stamp(made))).fetchone()[0]
    if working >= MAX_TOKENS:
        raise AccountError(tr(f'这个账号已经有 {MAX_TOKENS} 个在用的令牌：先撤销一个不用的', f'This account already has {MAX_TOKENS} working tokens: revoke one that is not used first'), 409)
    expires = None if days is None else _stamp(made + timedelta(days=days))
    with log_chain.atomic(conn):   # the token and its line: both or neither
        cursor = conn.execute('INSERT INTO api_token(token_hash, user_id, label, created_at, scope, expires_at) VALUES (?, ?, ?, ?, ?, ?)',
                              (_digest(token), user['id'], label, _stamp(made), scope, expires))
        _log(conn, (by or user)['username'], f'user:{user["id"]}', 'token_created', {'label': label, 'scope': scope, 'expires_at': expires, **({'for': user['username']} if by else {})})
    return {'id': cursor.lastrowid, 'label': label, 'scope': scope, 'expires_at': expires}, token


def issue_token(conn, admin: dict, target_id, label, scope='read', days=90) -> tuple[dict, str]:
    """An admin makes a token that acts as another person (the agent page): it sees what they see and, with scope 'read' (the default), may only read and ask. It ends
    after `days`. Not for a disabled account and not for an admin's: a leaked token would then be the whole service."""
    target = get_user(conn, target_id) if isinstance(target_id, int) and not isinstance(target_id, bool) else None
    if target is None or target['disabled']:
        raise AccountError(tr('没有这个在用的账号', 'There is no such active account'), 404)
    if target['role'] == 'admin':
        raise AccountError(tr('管理员的账号不发给智能体用的令牌：给它一个建设者或查看者的账号', 'An admin account is not given an agent token: give it a builder or viewer account'), 400)
    if days not in EXPIRY_DAYS or isinstance(days, bool):
        raise AccountError(tr(f'有效期要选 {tr("、", ", ").join(map(str, EXPIRY_DAYS))} 天之一', f'The expiry must be one of {", ".join(map(str, EXPIRY_DAYS))} days'))
    record, token = create_token(conn, target, label, by=admin, scope=scope, days=days)
    return {**record, 'user_id': target['id'], 'username': target['username'], 'display_name': target['display_name'], 'role': target['role']}, token


def list_all_tokens(conn) -> list[dict]:
    """Every token with whose it is, newest first (never the token: only its hash is kept)."""
    now = _stamp(_now())
    return [{'id': i, 'label': label, 'user_id': uid, 'username': username, 'display_name': display, 'role': role, 'created_at': created, 'last_used_at': used, 'revoked': revoked is not None,
             'scope': scope or 'all', 'expires_at': expires, 'expired': bool(expires) and expires <= now}
            for i, label, uid, username, display, role, created, used, revoked, scope, expires in conn.execute(
                'SELECT t.id, t.label, u.id, u.username, u.display_name, u.role, t.created_at, t.last_used_at, t.revoked_at, t.scope, t.expires_at FROM api_token t JOIN user u ON u.id = t.user_id ORDER BY t.id DESC')]


def revoke_any_token(conn, admin: dict, token_id) -> None:
    with log_chain.atomic(conn):   # the revocation and its line: both or neither
        done = conn.execute('UPDATE api_token SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL', (_stamp(_now()), token_id))
        if not done.rowcount:
            raise AccountError(tr('没有这个令牌', 'There is no such token'), 404)
        _log(conn, admin['username'], f'token:{token_id}', 'token_revoked')


def token_user(conn, token: str | None, now: datetime | None = None) -> dict | None:
    """The owner of an API token, if it is not revoked, has not ended and the owner is not disabled. The token has the owner's role, whatever it is now; the person
    comes back with the token's own `token_scope`, `token_id` and `token_label`: the gate reads the first two, the log the label (a write made with a token says so).
    Writing its last use is bookkeeping (_bookkeeping): skipped while another connection writes; its first use is not, and waits to be written (or
    the request fails). Revocation and the end are checked on every call."""
    if not token or not token.startswith(TOKEN_PREFIX):
        return None
    now = now or _now()
    row = conn.execute(f'SELECT t.id, t.last_used_at, t.scope, t.expires_at, t.label, {_JOINED} FROM api_token t JOIN user u ON u.id = t.user_id {_CUSTOM} '
                       'WHERE t.token_hash = ? AND t.revoked_at IS NULL AND u.disabled = 0', (_digest(token),)).fetchone()
    if row is None or (row[3] and now >= datetime.fromisoformat(row[3])):
        return None
    if row[1] is None or now - datetime.fromisoformat(row[1]) >= TOUCH_EVERY:
        _bookkeeping(conn, 'UPDATE api_token SET last_used_at = ? WHERE id = ?', (_stamp(now), row[0]), record=row[1] is None)
    return {**_public(row[5:]), 'token_id': row[0], 'token_scope': row[2] or 'all', 'token_label': row[4] or ''}


def list_tokens(conn, user_id: int) -> list[dict]:
    return [{'id': i, 'label': label, 'created_at': created, 'last_used_at': used, 'revoked': revoked is not None, 'scope': scope or 'all', 'expires_at': expires}
            for i, label, created, used, revoked, scope, expires in conn.execute('SELECT id, label, created_at, last_used_at, revoked_at, scope, expires_at FROM api_token WHERE user_id = ? ORDER BY id', (user_id,))]


def revoke_token(conn, user: dict, token_id) -> None:
    done = conn.execute('UPDATE api_token SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL', (_stamp(_now()), token_id, user['id']))
    if not done.rowcount:
        raise AccountError(tr('没有这个令牌', 'There is no such token'), 404)


# on the host

def _prompt_password(name: str) -> str:
    while True:
        first = getpass.getpass(tr(f'{name} 的密码（至少 {MIN_PASSWORD} 个字符）：', f'Password for {name} (at least {MIN_PASSWORD} characters): '))
        problem = password_problem(first, name)
        if problem:
            print(problem, file=sys.stderr)
        elif first == getpass.getpass(tr('再输一次：', 'Type it again: ')):
            return first
        else:
            print(tr('两次不一样', 'The two are not the same'), file=sys.stderr)


def terminal_language(environ=None) -> str:
    """The language of the terminal, read the way a page's Accept-Language is (lang.from_header): 'en' when its locale is English, else 'zh'."""
    from ontology_poc_generator import lang
    environ = os.environ if environ is None else environ
    locale = next((environ.get(k) for k in ('LC_ALL', 'LC_MESSAGES', 'LANG') if environ.get(k)), '')
    return lang.from_header(locale.replace('_', '-'))


def main(argv=None) -> int:
    from ontology_poc_generator import lang
    parser = argparse.ArgumentParser(description='Accounts of the workspace, managed on the machine that holds its data.')
    parser.add_argument('command', choices=('create-admin', 'reset-password', 'list'))
    parser.add_argument('username', nargs='?', help='the account (asked for when left out)')
    parser.add_argument('--data-dir', type=Path, help='the folder the service keeps its data in (default: the service default)')
    parser.add_argument('--lang', choices=('en', 'zh'), help="the language of the prompts and answers (default: the terminal's locale, English when it is English, else Chinese)")
    args = parser.parse_args(argv)
    with lang.speaking(args.lang or terminal_language()):   # for this command only: a test or a caller in the same thread keeps its own language
        return _host_command(args)


def _host_command(args) -> int:
    from ontology_poc_generator.ontology_server import ROOT
    from ontology_poc_generator.workspace_store import open_workspace
    data_dir = args.data_dir or ROOT / 'output/ontology-runs'
    conn = open_workspace(data_dir / 'workspace.sqlite')
    try:
        if args.command == 'list':
            for u in list_users(conn):
                print(f'{u["id"]:>3}  {u["username"]:<20} {u["role"]:<8} {tr("停用", "disabled") if u["disabled"] else tr("启用", "active")}  {u["display_name"]}')
            return 0
        name = args.username or input(tr('账号：', 'Username: ')).strip()
        if args.command == 'create-admin':
            user = create_user(conn, name, name, 'admin', _prompt_password(name), 'host', must_change=False)
            (data_dir / 'first-admin-code').unlink(missing_ok=True)   # the page's one-time setup code (auth_http.SETUP_FILE) ends once an account exists
            print(tr(f'已建好管理员“{user["username"]}”。', f'Made the admin "{user["username"]}".'))
        else:
            found = conn.execute('SELECT id FROM user WHERE username = ?', (fold(name),)).fetchone()
            if not found:
                print(tr(f'没有叫“{name}”的账号', f'There is no account named "{name}"'), file=sys.stderr)
                return 1
            reset_password(conn, 'host', found[0], _prompt_password(name), must_change=False)
            print(tr('密码已重置，这个账号的登录都已退出。', 'The password is reset, and every session of this account is signed out.'))
    except AccountError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
