"""The workspace log, hash-chained (log_chain, audit_log): every line is chained to the one before when it is written, through one append that also keeps the
token's id and, for a token's request or a sign-in, the caller's address, salted per line. The check walks every line once and names the first that does not
follow. Invented data only."""
import contextlib
import json
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ontology_poc_generator import accounts, audit_log, demo, log_chain, notice_email
from ontology_poc_generator.actor import set_actor
from ontology_poc_generator.workspace_store import log_line, open_workspace

BODY = ('time', 'who', 'element_id', 'change', 'before_json', 'after_json', 'user_id', 'token_id', 'via_token', 'ip_digest')
TOKEN_ACTOR = {'id': 7, 'display_name': 'Ann', 'token_id': 3, 'token_label': 'desk agent'}


@contextlib.contextmanager
def moving_head(path, moves):
    """While active, every read of the log's head by log_chain is followed by a line another connection writes (up to `moves` times), so the head the reader saw
    is no longer the head when it writes. The other connection does not wait: when the reader holds the write lock it is refused, and the head stays."""
    rival = sqlite3.connect(str(path), timeout=0, isolation_level=None)
    real, moved, busy = log_chain.head, [], []

    def head(conn):
        found = real(conn)
        if len(moved) < moves and not busy:
            busy.append(1)
            try:
                rival.execute('INSERT INTO log(time, who, element_id, change, hash) SELECT ?, ?, ?, ?, ? WHERE coalesce((%s), \'\') = ?' % log_chain._HEAD,
                              ('2026-12-01T00:00:00+00:00', 'rival', 'objtype:r', 'edited', log_chain.link(found or log_chain.GENESIS, ('2026-12-01T00:00:00+00:00', 'rival', 'objtype:r', 'edited', None, None, None, None, None, None)), found))
                moved.append(1)
            except sqlite3.OperationalError:
                pass   # the reader holds the write lock: the head cannot move
            finally:
                busy.clear()
        return found
    try:
        with mock.patch.object(log_chain, 'head', head):
            yield moved
    finally:
        rival.close()


class ChainCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'workspace.sqlite'
        self.conn = open_workspace(self.path)
        self.addCleanup(self.conn.close)
        self.addCleanup(set_actor, None)

    def lines(self, n, start=0):
        for i in range(start, start + n):
            log_line(self.conn, 'Ann', f'objtype:t{i % 3}', 'edited', before={'n': i}, after={'name': f'T {i}'})

    def rowids(self):
        return [r for (r,) in self.conn.execute('SELECT rowid FROM log ORDER BY rowid')]

    def check(self):
        return audit_log.verify(self.conn)


class ChainTests(ChainCase):
    def test_an_untouched_log_verifies_and_names_its_head(self):
        self.lines(6)
        got = self.check()
        self.assertEqual((got['lines'], got['first_break'], got['breaks'], got['sealed_at_upgrade']), (1 + 6, None, 0, 0))   # the file's start line, and six
        self.assertEqual(got['head'], self.conn.execute('SELECT hash FROM log ORDER BY rowid DESC LIMIT 1').fetchone()[0])

    def test_every_line_keeps_the_token_id_and_a_token_calls_address_salted(self):
        set_actor(TOKEN_ACTOR, '203.0.113.9')
        log_line(self.conn, 'Ann', 'objtype:t', 'edited', after={'name': 'T'})
        user_id, token_id, via, ip, salt, digest = self.conn.execute("SELECT user_id, token_id, via_token, ip, ip_salt, ip_digest FROM log WHERE change = 'edited'").fetchone()
        self.assertEqual((user_id, token_id, via, ip), (7, 3, 'desk agent', '203.0.113.9'))
        self.assertEqual(len(salt), 32)
        self.assertEqual(digest, log_chain.address_digest(salt, ip))
        set_actor({'id': 7, 'display_name': 'Ann'}, '203.0.113.9')   # at the page, signed in: no token, and no address kept
        log_line(self.conn, 'Ann', 'objtype:t', 'edited', after={'name': 'T2'})
        self.assertEqual(self.conn.execute('SELECT token_id, ip, ip_salt, ip_digest FROM log ORDER BY rowid DESC LIMIT 1').fetchone(), (None, None, None, None))

    def test_editing_any_field_of_any_line_is_found(self):
        set_actor(TOKEN_ACTOR, '203.0.113.9')
        self.lines(5)
        middle = self.rowids()[2]
        stored = dict(zip(BODY, self.conn.execute(f'SELECT {", ".join(BODY)} FROM log WHERE rowid = ?', (middle,)).fetchone()))
        for field in BODY:
            with self.subTest(field=field):
                value = stored[field]
                changed = value + 1 if isinstance(value, int) else (value or '') + 'x'
                self.conn.execute(f'UPDATE log SET {field} = ? WHERE rowid = ?', (changed, middle))
                got = self.check()
                self.assertEqual((got['first_break'], got['breaks']), (middle, 1))
                self.conn.execute(f'UPDATE log SET {field} = ? WHERE rowid = ?', (value, middle))
                self.assertIsNone(self.check()['first_break'])

    def test_an_edited_address_is_found_though_it_is_not_in_the_body(self):
        set_actor(TOKEN_ACTOR, '203.0.113.9')
        self.lines(3)
        middle = self.rowids()[1]
        self.conn.execute("UPDATE log SET ip = '198.51.100.1' WHERE rowid = ?", (middle,))
        self.assertEqual(self.check()['first_break'], middle)

    def test_a_deleted_middle_line_breaks_the_next(self):
        self.lines(5)
        ids = self.rowids()
        self.conn.execute('DELETE FROM log WHERE rowid = ?', (ids[2],))
        got = self.check()
        self.assertEqual((got['first_break'], got['breaks'], got['lines']), (ids[3], 1, len(ids) - 1))

    def test_later_breaks_are_counted_too(self):
        self.lines(6)
        ids = self.rowids()
        for i in (1, 4):
            self.conn.execute("UPDATE log SET who = 'Mallory' WHERE rowid = ?", (ids[i],))
        got = self.check()
        self.assertEqual((got['first_break'], got['breaks']), (ids[1], 2))

    def test_a_line_inserted_by_hand_is_a_break(self):
        self.lines(2)
        self.conn.execute("INSERT INTO log(time, who, element_id, change) VALUES ('2026-01-01T00:00:00+00:00', 'Mallory', 'objtype:t0', 'confirmed')")
        hand = self.rowids()[-1]
        self.lines(2, start=2)
        got = self.check()
        self.assertEqual((got['first_break'], got['breaks']), (hand, 1))

    def test_two_connections_appending_at_once_never_fork(self):
        failures = []   # a writer thread's exception is collected and fails the test, never swallowed with the thread

        def write(name):
            try:
                conn = open_workspace(self.path)
                try:
                    for i in range(500):
                        log_line(conn, name, f'objtype:{name}', 'edited', after={'i': i})
                finally:
                    conn.close()
            except BaseException as exc:
                failures.append(f'{name}: {type(exc).__name__}: {exc}')
        threads = [threading.Thread(target=write, args=(n,)) for n in ('a', 'b')]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(failures, [])
        got = self.check()
        self.assertEqual((got['lines'], got['first_break']), (1 + 1000, None))
        self.assertEqual(self.conn.execute('SELECT COUNT(DISTINCT hash) FROM log').fetchone()[0], 1 + 1000)

    def test_an_append_inside_the_callers_transaction_commits_nothing_itself(self):
        self.conn.execute('BEGIN IMMEDIATE')
        rowid = log_chain.append(self.conn, '2026-12-01T00:00:00+00:00', 'Ann', 'objtype:t', 'edited', None, None, 7)
        self.assertTrue(self.conn.in_transaction)
        self.conn.execute('ROLLBACK')
        self.assertIsNone(self.conn.execute('SELECT 1 FROM log WHERE rowid = ?', (rowid,)).fetchone())   # the line went with the change
        self.assertIsNone(self.check()['first_break'])

    def test_a_failed_append_outside_a_transaction_leaves_none_open_and_no_line(self):
        before = self.conn.execute('SELECT COUNT(*) FROM log').fetchone()[0]
        with mock.patch.object(log_chain, 'link', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                log_chain.append(self.conn, '2026-12-01T00:00:00+00:00', 'Ann', 'objtype:t', 'edited', None, None, 7)
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM log').fetchone()[0], before)

    def test_an_append_waits_for_another_writers_lock_then_writes(self):
        rival = sqlite3.connect(str(self.path), timeout=0, isolation_level=None, check_same_thread=False)
        self.addCleanup(rival.close)
        rival.execute('BEGIN IMMEDIATE')
        releaser = threading.Timer(0.3, lambda: rival.execute('COMMIT'))
        self.conn.execute('PRAGMA busy_timeout = 10000')
        releaser.start()
        self.addCleanup(releaser.join)
        rowid = log_chain.append(self.conn, '2026-12-01T00:00:00+00:00', 'Ann', 'objtype:t', 'edited', None, None, 7)
        self.assertIsNotNone(self.conn.execute('SELECT 1 FROM log WHERE rowid = ?', (rowid,)).fetchone())

    def test_a_head_that_moves_under_every_read_never_loses_the_line(self):
        """Deterministic, no timing: another connection appends a line right after each read of the head, as a busy writer would, more times than TRIES."""
        with moving_head(self.path, moves=log_chain.TRIES * 3) as moved:
            rowid = log_chain.append(self.conn, '2026-12-01T00:00:00+00:00', 'Ann', 'objtype:t', 'edited', None, None, 7)
        self.assertEqual(self.conn.execute('SELECT who FROM log WHERE rowid = ?', (rowid,)).fetchone(), ('Ann',))
        self.assertEqual(self.check()['first_break'], None)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM log WHERE who = 'rival'").fetchone()[0], len(moved))

    def test_a_setting_that_is_saved_keeps_its_audit_line_when_the_log_is_busy(self):
        """notice_email.set_smtp saves the setting in one autocommit statement and logs it in the next: a log that moves under the line must not leave the setting
        saved without its line."""
        with moving_head(self.path, moves=log_chain.TRIES * 3):
            try:
                notice_email.set_smtp(self.conn, {'host': 'mail.example.com', 'port': 587, 'from_address': 'noreply@example.com', 'tls': 'starttls'}, 'Ann')
                refused = None
            except sqlite3.OperationalError as exc:
                refused = str(exc)
        saved = self.conn.execute("SELECT COUNT(*) FROM setting WHERE key = 'smtp'").fetchone()[0]
        logged = self.conn.execute("SELECT COUNT(*) FROM log WHERE element_id = 'setting:smtp' AND change = 'setting_changed'").fetchone()[0]
        self.assertEqual((saved, logged, refused), (1, 1, None))

    def test_ip_erasure_keeps_the_chain(self):
        old = [log_chain.append(self.conn, '2020-01-01T00:00:00+00:00', 'Ann', 'objtype:t', 'edited', None, None, 7, token=3, ip='203.0.113.9') for _ in range(2)]
        set_actor(TOKEN_ACTOR, '203.0.113.9')
        self.lines(2)
        erased = audit_log.erase_addresses(self.conn, now=datetime(2026, 12, 1, tzinfo=timezone.utc), days=180)
        self.assertEqual(erased, 2)
        self.assertEqual([r for (r,) in self.conn.execute('SELECT ip FROM log WHERE rowid IN (?, ?)', old)], [None, None])
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM log WHERE ip_digest IS NOT NULL AND ip IS NULL').fetchone()[0], 2)
        last = self.conn.execute('SELECT change, after_json FROM log ORDER BY rowid DESC LIMIT 1').fetchone()
        self.assertEqual((last[0], json.loads(last[1])['lines']), ('ips_erased', 2))
        self.assertIsNone(self.check()['first_break'])
        self.conn.execute('UPDATE log SET ip = NULL, ip_salt = NULL WHERE rowid = (SELECT MAX(rowid) FROM log WHERE ip IS NOT NULL)')   # erased by hand, no line says so
        self.assertIsNotNone(self.check()['first_break'])

    def test_an_append_reads_its_own_line_back(self):
        rowid = log_chain.append(self.conn, '2026-12-01T00:00:00+00:00', 'Ann', 'objtype:t', 'edited', None, None, 7)
        self.assertEqual(self.conn.execute('SELECT who FROM log WHERE rowid = ?', (rowid,)).fetchone(), ('Ann',))


class UpgradeTests(unittest.TestCase):
    OLD = ('CREATE TABLE log (time TEXT NOT NULL, who TEXT NOT NULL, element_id TEXT, change TEXT NOT NULL, before_json TEXT, after_json TEXT, user_id INTEGER, via_token TEXT);'
           "INSERT INTO log VALUES ('2026-10-01T00:00:00+00:00', 'Ann', 'objtype:order', 'proposed', NULL, '{\"name\": \"Order\"}', 2, NULL);"
           "INSERT INTO log VALUES ('2026-10-02T00:00:00+00:00', 'Bob', 'objtype:order', 'confirmed', '{\"state\": \"proposed\"}', '{\"state\": \"confirmed\"}', 3, NULL);"
           "INSERT INTO log VALUES ('2026-10-03T00:00:00+00:00', 'root', 'user:3', 'role_changed', NULL, '{\"from\": \"viewer\", \"to\": \"builder\"}', NULL, NULL);")

    def test_lines_from_before_are_sealed_once_and_read_as_before(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'workspace.sqlite'
            old = sqlite3.connect(path)
            old.executescript(self.OLD)
            before = old.execute('SELECT * FROM log ORDER BY rowid').fetchall()
            old.close()
            conn = open_workspace(path)
            try:
                columns = 'time, who, element_id, change, before_json, after_json, user_id, via_token'
                self.assertEqual(conn.execute(f'SELECT {columns} FROM log WHERE rowid <= 3 ORDER BY rowid').fetchall(), before)   # the old lines, byte for byte
                sealed = conn.execute("SELECT element_id, change, after_json FROM log WHERE rowid = 4").fetchone()
                self.assertEqual((sealed[0], sealed[1], json.loads(sealed[2])), ('audit', 'audit_chain_started', {'sealed': 3}))
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM log').fetchone()[0], 4)
                got = audit_log.verify(conn)
                self.assertEqual((got['lines'], got['first_break'], got['sealed_at_upgrade']), (4, None, 3))
            finally:
                conn.close()
            again = open_workspace(path)   # a second open seals nothing more and writes nothing
            try:
                self.assertEqual(again.execute('SELECT COUNT(*) FROM log').fetchone()[0], 4)
                self.assertEqual(again.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'log' ORDER BY name").fetchall(),
                                 [('log_element',), ('log_time',), ('log_token',), ('log_user',)])
            finally:
                again.close()

    def test_a_new_file_starts_its_chain_with_one_line_and_a_second_open_adds_none(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'workspace.sqlite'
            for _ in range(2):
                conn = open_workspace(path)
                try:
                    lines = conn.execute('SELECT element_id, change, after_json FROM log').fetchall()
                    self.assertEqual([(e, c, json.loads(a)) for e, c, a in lines], [('audit', 'audit_chain_started', {'sealed': 0})])
                finally:
                    conn.close()

    def test_nulling_every_hash_is_not_sealed_again_but_found(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'workspace.sqlite'
            conn = open_workspace(path)
            for i in range(3):
                log_line(conn, 'Ann', 'objtype:t', 'edited', after={'name': f'T {i}'})
            first = conn.execute('SELECT MIN(rowid), COUNT(*) FROM log').fetchone()
            conn.execute('UPDATE log SET hash = NULL')
            conn.close()
            conn = open_workspace(path)
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM log WHERE change = 'audit_chain_started'").fetchone()[0], 1)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM log WHERE hash IS NULL').fetchone()[0], first[1])
                got = audit_log.verify(conn)
                self.assertEqual((got['first_break'], got['breaks']), (first[0], first[1]))
            finally:
                conn.close()

    def test_a_second_start_line_is_a_break_though_it_is_chained(self):
        conn = open_workspace(':memory:')
        try:
            log_line(conn, 'Ann', 'objtype:t', 'edited', after={'name': 'T'})
            extra = log_chain.append(conn, '2026-12-01T00:00:00+00:00', 'OntoPoc', 'audit', 'audit_chain_started', None, json.dumps({'sealed': 0}), None,
                                     via_token=None, token=None, ip=None)
            got = audit_log.verify(conn)
            self.assertEqual((got['first_break'], got['breaks']), (extra, 1))
        finally:
            conn.close()

    def test_an_old_failed_sign_in_with_an_empty_or_null_address_is_sealed_as_stored(self):
        for client in ('""', 'null'):
            old = self.OLD + ("INSERT INTO log VALUES ('2026-10-04T00:00:00+00:00', '(sign-in)', 'login', 'login_failed', NULL, "
                              "'" + json.dumps({'name': '(unknown name)'})[:-1] + f', "client": {client}}}' + "', NULL, NULL);")
            with self.subTest(client=client), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'workspace.sqlite'
                raw = sqlite3.connect(path)
                raw.executescript(old)
                raw.close()
                conn = open_workspace(path)
                try:
                    after, ip = conn.execute("SELECT after_json, ip FROM log WHERE change = 'login_failed'").fetchone()
                    self.assertEqual((json.loads(after), ip), ({'name': '(unknown name)'}, None))
                    self.assertEqual(audit_log.verify(conn)['first_break'], None)
                finally:
                    conn.close()

    def test_sealing_reads_the_log_a_chunk_at_a_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'workspace.sqlite'
            raw = sqlite3.connect(path)
            raw.executescript(self.OLD + ''.join(f"INSERT INTO log VALUES ('2026-10-05T00:00:0{i}+00:00', 'Ann', 'objtype:t', 'edited', NULL, NULL, 2, NULL);" for i in range(5)))
            raw.close()
            conn = sqlite3.connect(path, isolation_level=None)
            try:
                log_chain.add_columns(conn)
                said = []
                conn.set_trace_callback(said.append)
                with mock.patch.object(log_chain, 'SEAL_CHUNK', 2):
                    self.assertEqual(log_chain.seal_old_lines(conn, '2026-12-01T00:00:00+00:00'), 8)
                conn.set_trace_callback(None)
                reads = [q for q in said if q.lstrip().upper().startswith('SELECT ROWID')]
                self.assertTrue(reads and all('LIMIT' in q.upper() for q in reads), reads)
                self.assertEqual(len(reads), 5)   # 8 lines, 2 at a time, and the read that finds none left
                self.assertEqual(audit_log.verify(conn)['first_break'], None)
            finally:
                conn.close()

    def test_an_old_failed_sign_ins_address_moves_where_erasure_reaches_it_before_sealing(self):
        old = self.OLD + ("INSERT INTO log VALUES ('2026-10-04T00:00:00+00:00', '(sign-in)', 'login', 'login_failed', NULL, "
                          "'{\"name\": \"(unknown name)\", \"client\": \"198.51.100.23\"}', NULL, NULL);")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'workspace.sqlite'
            raw = sqlite3.connect(path)
            raw.executescript(old)
            raw.close()
            conn = open_workspace(path)
            try:
                after, ip, salt, digest = conn.execute("SELECT after_json, ip, ip_salt, ip_digest FROM log WHERE change = 'login_failed'").fetchone()
                self.assertEqual((json.loads(after), ip), ({'name': '(unknown name)'}, '198.51.100.23'))
                self.assertEqual(digest, log_chain.address_digest(salt, ip))
                self.assertIsNone(audit_log.verify(conn)['first_break'])
                self.assertEqual(audit_log.erase_addresses(conn, now=datetime(2027, 6, 1, tzinfo=timezone.utc), days=180), 1)
                row = conn.execute("SELECT * FROM log WHERE change = 'login_failed'").fetchone()
                self.assertFalse([v for v in row if isinstance(v, str) and '198.51.100.23' in v])
                self.assertIsNone(audit_log.verify(conn)['first_break'])
            finally:
                conn.close()


class WritersTests(ChainCase):
    def test_account_lines_are_chained_and_name_the_actor(self):
        admin = accounts.create_user(self.conn, 'root', 'Root', 'admin', 'correct horse battery', 'host', must_change=False)
        set_actor(admin)
        user = accounts.create_user(self.conn, 'vera', 'Vera', 'viewer', 'correct horse battery', 'root')
        line = self.conn.execute("SELECT user_id, hash FROM log WHERE change = 'user_created' AND element_id = ?", (f'user:{user["id"]}',)).fetchone()
        self.assertEqual(line[0], admin['id'])
        self.assertIsNotNone(line[1])
        self.assertIsNone(self.check()['first_break'])

    def test_a_sign_in_keeps_the_address_in_its_column_and_a_failed_one_not_in_its_text(self):
        accounts.create_user(self.conn, 'root', 'Root', 'admin', 'correct horse battery', 'host', must_change=False)
        limiter = accounts.LoginLimiter()
        user = accounts.authenticate(self.conn, limiter, 'root', 'correct horse battery', '203.0.113.4')
        with self.assertRaises(accounts.AccountError):
            accounts.authenticate(self.conn, limiter, 'root', 'wrong password!!', '203.0.113.5')
        good = self.conn.execute("SELECT user_id, ip FROM log WHERE change = 'login'").fetchone()
        self.assertEqual(good, (user['id'], '203.0.113.4'))
        failed = self.conn.execute("SELECT ip, after_json FROM log WHERE change = 'login_failed'").fetchone()
        self.assertEqual(failed[0], '203.0.113.5')
        self.assertNotIn('client', json.loads(failed[1]))
        self.assertIsNone(self.check()['first_break'])

    def test_guest_cleanup_keeps_lines_and_verifies(self):
        guest = demo.create_guest(self.conn, '203.0.113.7', now=0)
        set_actor(guest)
        log_line(self.conn, guest['display_name'], 'objtype:t', 'edited', after={'name': 'T'})
        set_actor(None)
        self.lines(2)
        before = self.conn.execute('SELECT COUNT(*) FROM log').fetchone()[0]
        self.assertEqual(demo.cleanup(self.conn, now=datetime.now(timezone.utc) + timedelta(days=2)), 1)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM log').fetchone()[0], before)
        self.assertIsNone(self.check()['first_break'])


class TextTests(unittest.TestCase):
    def test_a_detail_with_no_value_is_left_out_of_the_words(self):
        self.assertEqual(audit_log._generic_text('token_created', None, json.dumps({'label': 'desk', 'expires_at': None})), 'label: desk')


if __name__ == '__main__':
    unittest.main()


class AuditCsvFormulaTests(unittest.TestCase):
    """Security review finding 2(b): nothing but a fixed word guarded a cell of the audit export from starting with = + - @; the rule is on every cell and header."""

    def test_every_cell_and_header_goes_through_the_csv_neutraliser(self):
        from ontology_poc_generator import audit_log
        line = {'at': '=2026', 'who': '@who', 'token': {'label': '+tok'}, 'element_id': '-el', 'change': '=chg', 'text': '=HYPERLINK("x")', 'ip': '@1.2.3.4'}
        self.assertEqual(audit_log.csv_row(line, True), ["'=2026", "'@who", "'+tok", "'-el", "'=chg", "'=HYPERLINK(\"x\")", "'@1.2.3.4"])
        with mock.patch.object(audit_log, 'tr', lambda zh, en: '=' + en):   # the header row too
            self.assertEqual(audit_log.csv_header(False), ["'=time", "'=who", "'=token", "'=element", "'=kind", "'=text"])
            self.assertEqual(audit_log.csv_header(True)[-1], "'=ip")
