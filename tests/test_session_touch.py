"""The sign-in check's bookkeeping writes (a session's last-seen time, a token's last use, the removal of an ended session) are best effort: while another
connection holds the workspace's write lock they wait only briefly and are then skipped, and the request goes on with the same answer. The expiry rules
are still checked on every request. The waits are patched down (the workspace's own busy wait stands in for its 30 s), so nothing here sleeps for long."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock

from ontology_poc_generator import accounts, auth_http, ontology_server, workspace_store
from ontology_poc_generator.workspace_store import open_workspace

GOOD = 'correct horse battery'
T0 = datetime(2026, 11, 14, 9, 0, 0, tzinfo=timezone.utc)
OWN_WAIT_MS = 1000   # stands in for the workspace's 30 s busy wait: a touch that waits this long has waited too long
MODES = ('delete', 'wal')   # the rollback journal the workspace uses now, and WAL


def _stamp(moment):
    return moment.isoformat(timespec='seconds')


@contextmanager
def write_lock(path):
    """Another connection holds the workspace's write lock (BEGIN IMMEDIATE) until the block ends."""
    holder = sqlite3.connect(str(path), timeout=0, isolation_level=None)
    holder.execute('BEGIN IMMEDIATE')
    try:
        yield holder
    finally:
        holder.execute('ROLLBACK')
        holder.close()


def can_take_write_lock(path) -> bool:
    other = sqlite3.connect(str(path), timeout=0, isolation_level=None)
    try:
        other.execute('BEGIN IMMEDIATE')
        other.execute('ROLLBACK')
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        other.close()


class TouchTestCase(unittest.TestCase):
    """A workspace file in the given journal mode, an admin, and a connection whose own busy wait is OWN_WAIT_MS."""
    def setUp(self):
        patcher = mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10)
        patcher.start()
        self.addCleanup(patcher.stop)
        wait = mock.patch.object(accounts, 'TOUCH_WAIT', 0.05, create=True)   # the touch's own short wait, made shorter still
        wait.start()
        self.addCleanup(wait.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def workspace(self, mode):
        path = self.folder / f'{mode}.sqlite'
        conn = open_workspace(path)
        self.assertEqual(conn.execute(f'PRAGMA journal_mode = {mode}').fetchone()[0], mode)
        conn.execute(f'PRAGMA busy_timeout = {OWN_WAIT_MS}')
        self.addCleanup(conn.close)
        admin = accounts.create_user(conn, 'root', 'Admin', 'admin', GOOD, 'host', must_change=False)
        return path, conn, admin

    def seen(self, conn, token):
        return conn.execute('SELECT last_seen_at FROM session WHERE token_hash = ?', (accounts._digest(token),)).fetchone()

    def after_touch(self, conn):
        """What every skipped (or done) touch leaves behind: no transaction, the connection's own busy wait back as it was."""
        self.assertFalse(conn.in_transaction)
        self.assertEqual(conn.execute('PRAGMA busy_timeout').fetchone()[0], OWN_WAIT_MS)


class SessionTouchTests(TouchTestCase):
    def test_a_session_due_a_touch_is_let_in_while_another_connection_writes(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                token = accounts.start_session(conn, admin['id'], T0)
                later = T0 + timedelta(minutes=5)   # due a touch
                with write_lock(path):
                    started = time.monotonic()
                    user = accounts.session_user(conn, token, later)
                    waited = time.monotonic() - started
                    self.assertEqual(user['username'], 'root')
                    self.assertLess(waited, OWN_WAIT_MS / 1000 * 0.8)   # a short wait, not the connection's own
                    self.after_touch(conn)
                self.assertEqual(self.seen(conn, token), (_stamp(T0),))   # skipped: the session only looks idle for longer, never for less
                self.assertEqual(accounts.session_user(conn, token, later)['username'], 'root')
                self.assertEqual(self.seen(conn, token), (_stamp(later),))   # the lock is gone: the next request touches it
                self.after_touch(conn)

    def test_a_token_due_a_touch_is_let_in_while_another_connection_writes(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                _, token = accounts.create_token(conn, admin, 'script', T0)
                accounts.token_user(conn, token, T0)   # its first use, recorded
                later = T0 + timedelta(minutes=5)   # due a touch
                with write_lock(path):
                    user = accounts.token_user(conn, token, later)
                    self.assertEqual((user['username'], user['token_label']), ('root', 'script'))
                    self.after_touch(conn)
                self.assertEqual(conn.execute('SELECT last_used_at FROM api_token').fetchone()[0], _stamp(T0))
                accounts.token_user(conn, token, later)
                self.assertEqual(conn.execute('SELECT last_used_at FROM api_token').fetchone()[0], _stamp(later))

    def test_an_ended_session_is_refused_even_when_its_removal_cannot_be_written(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                idle, old = (accounts.start_session(conn, admin['id'], T0) for _ in range(2))
                conn.execute('UPDATE session SET expires_at = ? WHERE token_hash = ?', (_stamp(T0 + timedelta(hours=1)), accounts._digest(old)))
                other = accounts.create_user(conn, 'xiaoli', 'xiaoli', 'builder', GOOD, 'root', must_change=False)
                gone = accounts.start_session(conn, other['id'], T0)
                conn.execute('UPDATE user SET disabled = 1 WHERE id = ?', (other['id'],))
                with write_lock(path):
                    self.assertIsNone(accounts.session_user(conn, idle, T0 + timedelta(hours=8)))   # idle for 8 hours
                    self.assertIsNone(accounts.session_user(conn, old, T0 + timedelta(hours=2)))    # past its absolute end
                    self.assertIsNone(accounts.session_user(conn, gone, T0))                       # its person is disabled
                    self.after_touch(conn)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM session').fetchone()[0], 3)   # the removals were skipped, the refusals were not
                self.assertIsNone(accounts.session_user(conn, idle, T0 + timedelta(hours=8)))
                self.assertIsNone(accounts.session_user(conn, idle, T0 + timedelta(hours=8)))
                self.assertIsNone(self.seen(conn, idle))   # and with the lock gone it is removed

    def test_a_revoked_or_ended_token_is_refused_while_another_connection_writes(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                record, revoked = accounts.create_token(conn, admin, 'old', T0)
                accounts.revoke_token(conn, admin, record['id'])
                _, ended = accounts.create_token(conn, admin, 'week', T0, days=7)
                with write_lock(path):
                    self.assertIsNone(accounts.token_user(conn, revoked, T0))
                    self.assertIsNone(accounts.token_user(conn, ended, T0 + timedelta(days=7)))
                    self.after_touch(conn)

    def test_the_touch_never_turns_a_callers_read_into_a_write(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                token = accounts.start_session(conn, admin['id'], T0)
                _, script = accounts.create_token(conn, admin, 'script', T0)
                accounts.token_user(conn, script, T0)   # its first use, recorded
                conn.execute('BEGIN')   # a caller's read transaction
                conn.execute('SELECT COUNT(*) FROM user').fetchone()
                self.assertEqual(accounts.session_user(conn, token, T0 + timedelta(minutes=5))['username'], 'root')
                self.assertEqual(accounts.token_user(conn, script, T0 + timedelta(minutes=5))['username'], 'root')
                self.assertTrue(conn.in_transaction)   # the caller's transaction is left as it was
                self.assertTrue(can_take_write_lock(path))   # and it holds no write lock
                conn.execute('COMMIT')
                self.assertEqual(self.seen(conn, token), (_stamp(T0),))


    def test_a_tokens_first_use_waits_to_be_recorded(self):
        """The admin's agent page calls a token with no last use "unused": the first use is a record, not bookkeeping. It waits the
        connection's own busy wait, as before, and is never let in unrecorded."""
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                _, token = accounts.create_token(conn, admin, 'script', T0)
                holder = sqlite3.connect(str(path), timeout=0, isolation_level=None, check_same_thread=False)
                holder.execute('BEGIN IMMEDIATE')
                release = threading.Timer(0.3, lambda: holder.execute('ROLLBACK'))   # longer than the touch's wait, shorter than the connection's own
                release.start()
                try:
                    self.assertEqual(accounts.token_user(conn, token, T0)['username'], 'root')
                finally:
                    release.join()
                    holder.close()
                self.assertEqual(conn.execute('SELECT last_used_at FROM api_token').fetchone()[0], _stamp(T0))
                self.after_touch(conn)

    def test_a_tokens_first_use_that_cannot_be_recorded_is_not_let_in(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                _, token = accounts.create_token(conn, admin, 'script', T0)
                with write_lock(path), self.assertRaises(sqlite3.OperationalError):
                    accounts.token_user(conn, token, T0)
                self.assertFalse(conn.in_transaction)
                self.assertIsNone(conn.execute('SELECT last_used_at FROM api_token').fetchone()[0])

    def test_the_touch_is_kept_on_a_connection_that_opens_its_own_transactions(self):
        """Python's default isolation level opens a transaction before the write: the touch commits it, and leaves none open."""
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                token = accounts.start_session(conn, admin['id'], T0)
                _, script = accounts.create_token(conn, admin, 'script', T0)
                legacy = sqlite3.connect(str(path), timeout=OWN_WAIT_MS / 1000)   # isolation_level ''
                self.addCleanup(legacy.close)
                later = T0 + timedelta(minutes=5)
                self.assertEqual(accounts.session_user(legacy, token, later)['username'], 'root')
                self.assertEqual(accounts.token_user(legacy, script, later)['username'], 'root')
                self.after_touch(legacy)
                self.assertEqual(self.seen(conn, token), (_stamp(later),))
                self.assertEqual(conn.execute('SELECT last_used_at FROM api_token').fetchone()[0], _stamp(later))


    def test_an_error_other_than_busy_is_raised_and_leaves_the_connection_as_it_was(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                token = accounts.start_session(conn, admin['id'], T0)
                read_only = sqlite3.connect(f'file:{path}?mode=ro', uri=True, isolation_level=None)
                self.addCleanup(read_only.close)
                read_only.execute(f'PRAGMA busy_timeout = {OWN_WAIT_MS}')
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    accounts.session_user(read_only, token, T0 + timedelta(minutes=5))
                self.assertEqual(caught.exception.sqlite_errorcode & 0xff, sqlite3.SQLITE_READONLY)
                self.after_touch(read_only)

    def test_a_touch_that_fails_inside_a_transaction_the_connection_opened_for_it_is_taken_back(self):
        """Python's default isolation level opens a transaction before the write; a busy write leaves it open, and the touch rolls it back."""
        for mode in MODES:
            with self.subTest(mode=mode):
                path, conn, admin = self.workspace(mode)
                token = accounts.start_session(conn, admin['id'], T0)
                legacy = sqlite3.connect(str(path), timeout=OWN_WAIT_MS / 1000)   # isolation_level ''
                self.addCleanup(legacy.close)
                with write_lock(path):
                    self.assertEqual(accounts.session_user(legacy, token, T0 + timedelta(minutes=5))['username'], 'root')
                    self.after_touch(legacy)
                self.assertTrue(can_take_write_lock(path))
                self.assertEqual(self.seen(conn, token), (_stamp(T0),))

    def test_a_session_always_has_a_last_seen_time(self):
        """Unlike a token's last use, there is no first touch to record: start_session sets last-seen and the column cannot be empty."""
        path, conn, admin = self.workspace('delete')
        token = accounts.start_session(conn, admin['id'], T0)
        self.assertEqual(self.seen(conn, token), (_stamp(T0),))
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute('UPDATE session SET last_seen_at = NULL')


class Raw:
    """A request whose dropped connection is an answer (None), not an exception."""
    def __init__(self, port):
        self.port = port

    def call(self, method, path, body=None, cookie=None, bearer=None, origin=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        head = {'Content-Type': 'application/json'}
        if cookie:
            head['Cookie'] = f'{auth_http.COOKIE}={cookie}'
        if bearer:
            head['Authorization'] = f'Bearer {bearer}'
        if origin:
            head['Origin'] = origin
        try:
            conn.request(method, path, json.dumps(body).encode() if body is not None else None, head)
            response = conn.getresponse()
            return response.status, json.loads(response.read() or b'{}'), response.getheader('Set-Cookie')
        except (http.client.RemoteDisconnected, ConnectionError):
            return None, None, None
        finally:
            conn.close()


class ServiceTouchTests(TouchTestCase):
    @contextmanager
    def service(self, mode):
        class FastSqlite:
            """sqlite3 as workspace_store sees it, with the workspace's own busy wait patched down from 30 s; nothing else in the process is changed."""
            def __getattr__(self, name):
                return getattr(sqlite3, name)

            @staticmethod
            def connect(*args, **kwargs):
                kwargs['timeout'] = OWN_WAIT_MS / 1000
                return sqlite3.connect(*args, **kwargs)
        out = self.folder / mode
        out.mkdir()
        path = out / 'workspace.sqlite'
        conn = open_workspace(path)
        self.assertEqual(conn.execute(f'PRAGMA journal_mode = {mode}').fetchone()[0], mode)
        accounts.create_user(conn, 'root', 'Admin', 'admin', GOOD, 'host', must_change=False)
        conn.close()
        with mock.patch.object(workspace_store, 'sqlite3', FastSqlite()):
            server = ontology_server.make_server(port=0, output_dir=out)
            thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
            thread.start()
            try:
                yield Raw(server.server_port), path
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_a_signed_in_page_gets_its_answer_while_another_connection_writes(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                with self.service(mode) as (client, path):
                    origin = f'http://127.0.0.1:{client.port}'
                    status, _, cookie = client.call('POST', '/api/auth/login', {'username': 'root', 'password': GOOD}, origin=origin)
                    self.assertEqual(status, 200)
                    cookie = cookie.split(';')[0].split('=', 1)[1]
                    status, made, _ = client.call('POST', '/api/auth/tokens', {'label': 'script'}, cookie=cookie, origin=origin)
                    self.assertEqual(status, 200)
                    ago = _stamp(datetime.now(timezone.utc) - timedelta(minutes=5))   # both due a touch
                    conn = sqlite3.connect(str(path), isolation_level=None)
                    conn.execute('UPDATE session SET last_seen_at = ?', (ago,))
                    conn.execute('UPDATE api_token SET last_used_at = ?', (ago,))
                    with write_lock(path):
                        status, body, _ = client.call('GET', '/api/auth/me', cookie=cookie)
                        self.assertEqual((status, body and body['user']['username']), (200, 'root'))
                        status, body, _ = client.call('GET', '/api/auth/me', bearer=made['token'])
                        self.assertEqual((status, body and body['user']['username']), (200, 'root'))
                    self.assertEqual(conn.execute('SELECT last_seen_at FROM session').fetchone()[0], ago)   # skipped, not waited for
                    self.assertEqual(client.call('GET', '/api/auth/me', cookie=cookie)[0], 200)
                    self.assertGreater(conn.execute('SELECT last_seen_at FROM session').fetchone()[0], ago)   # touched once the lock was gone
                    conn.close()

    def test_an_idle_session_is_told_to_sign_in_while_another_connection_writes(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                with self.service(mode) as (client, path):
                    origin = f'http://127.0.0.1:{client.port}'
                    _, _, cookie = client.call('POST', '/api/auth/login', {'username': 'root', 'password': GOOD}, origin=origin)
                    cookie = cookie.split(';')[0].split('=', 1)[1]
                    conn = sqlite3.connect(str(path), isolation_level=None)
                    conn.execute('UPDATE session SET last_seen_at = ?', (_stamp(datetime.now(timezone.utc) - timedelta(hours=9)),))
                    with write_lock(path):
                        status, body, _ = client.call('GET', '/api/auth/me', cookie=cookie)
                        self.assertEqual((status, body and body.get('login')), (401, True))
                    self.assertEqual(client.call('GET', '/api/auth/me', cookie=cookie)[0], 401)
                    self.assertEqual(conn.execute('SELECT COUNT(*) FROM session').fetchone()[0], 0)
                    conn.close()


if __name__ == '__main__':
    unittest.main()
