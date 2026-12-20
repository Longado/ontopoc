"""The workspace file carries a schema version (PRAGMA user_version): an older file is upgraded step by step under one write lock after a private backup, a
newer file is refused before anything is written, and an ordinary open of a current file reads one number and does nothing else.

Every test makes its own folder (0700) and removes it. Races are made deterministic with the module's hooks and a second connection holding the lock,
never with sleeps."""
import hashlib
import http.client
import io
import json
import multiprocessing
import os
import re
import sqlite3
import stat
import tempfile
import threading
import unittest
from contextlib import closing, redirect_stderr
from datetime import datetime
from pathlib import Path
from unittest import mock

from ontology_poc_generator import audit_log, change_preview, lang, ontology_server, schema_version as sv, workspace_store
from ontology_poc_generator.workspace_store import import_records, open_workspace

FIXTURE = Path(__file__).parent / 'fixtures' / 'schema_version' / 'old_shape.sql'
SRC = Path(__file__).resolve().parent.parent / 'src' / 'ontology_poc_generator'


def raw(path, sql=None):
    conn = sqlite3.connect(str(path), isolation_level=None)
    if sql:
        conn.executescript(sql)
    return conn


def version_of(path) -> int:
    with closing(raw(path)) as conn:
        return conn.execute('PRAGMA user_version').fetchone()[0]


def set_version(path, n) -> None:
    with closing(raw(path)) as conn:
        conn.execute(f'PRAGMA user_version = {int(n)}')


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def counts(path, skip=()) -> dict:
    with closing(raw(path)) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in sorted(tables) if t not in skip}


def upgrade_lines(path) -> list:
    with closing(raw(path)) as conn:
        return conn.execute("SELECT who, element_id, change, before_json, after_json, user_id FROM log WHERE change = 'schema_upgrade' ORDER BY rowid").fetchall()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        os.chmod(self.folder, 0o700)
        self.path = self.folder / 'workspace.sqlite'
        self.addCleanup(lang.use, 'zh')

    def v0(self, path=None) -> Path:
        """A file written before versions existed: the old shape and a few invented rows."""
        path = Path(path or self.path)
        raw(path, FIXTURE.read_text()).close()
        os.chmod(path, 0o600)
        return path

    def v1(self, path=None) -> Path:
        """A file at version 1: made by the code as it was before step 2 (these tests stand a hypothetical next step on top of it)."""
        path = Path(path or self.path)
        with mock.patch.object(sv, 'STEPS', sv.STEPS[:1]):
            open_workspace(path).close()
        return path

    def current_file(self, path=None) -> Path:
        """A new file, at this build's version."""
        path = Path(path or self.path)
        open_workspace(path).close()
        return path

    def two_steps(self, ran=None, then=None):
        """STEPS as they will read after the next real change: a second step that adds a table."""
        ran = [] if ran is None else ran

        def step_two(conn):
            ran.append(1)
            if then:
                then()
            conn.execute('CREATE TABLE step_two (x INTEGER)')
        return mock.patch.object(sv, 'STEPS', [sv.STEPS[0], (2, 'add_step_two', step_two)]), ran

    def backups(self):
        return sorted(p.name for p in self.folder.iterdir() if '.before-v' in p.name)


class OldFile(Base):
    def test_a_file_with_no_version_is_stamped_once_with_one_audit_line(self):   # card 1
        path = self.v0()
        before = counts(path, skip=('log', 'current_dataset'))
        open_workspace(path).close()
        self.assertEqual(version_of(path), sv.current())
        after = counts(path, skip=('log', 'current_dataset'))
        self.assertEqual(counts(path)['current_dataset'], 1)   # the one dataset's current-version row, filled in as opening always did
        self.assertEqual({t: after[t] for t in before}, before)   # every row that was there is there (the upgrade adds empty tables)
        self.assertEqual({t for t in after if t not in before and after[t]}, set())
        lines = upgrade_lines(path)
        self.assertEqual(len(lines), len(sv.STEPS))   # one line for each step the file had not had
        self.assertEqual([(json.loads(was), json.loads(now)) for _, _, _, was, now, _ in lines],
                         [({'version': n - 1}, {'version': n, 'step': name}) for n, name, _ in sv.STEPS])
        with closing(open_workspace(path)) as conn:
            self.assertEqual(audit_log.verify(conn)['breaks'], 0)
        self.assertEqual(len(upgrade_lines(path)), len(sv.STEPS))   # reopening writes nothing more

    def test_one_step_behind_runs_that_step_once_after_a_backup(self):   # card 2
        path = self.v1()
        patch, ran = self.two_steps()
        with patch:
            open_workspace(path).close()
            open_workspace(path).close()
        self.assertEqual((ran, version_of(path)), ([1], 2))
        line = upgrade_lines(path)
        self.assertEqual([(json.loads(a), json.loads(b)) for *_, a, b, _ in line], [({'version': 1}, {'version': 2, 'step': 'add_step_two'})])
        self.assertEqual(self.backups(), ['workspace.sqlite.before-v1'])
        backup = self.folder / 'workspace.sqlite.before-v1'
        self.assertEqual(version_of(backup), 1)
        with closing(raw(backup)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'step_two'").fetchone()[0], 0)

    def test_a_failed_step_rolls_everything_back(self):   # card 4
        path = self.v1()
        before = counts(path)

        def boom(conn):
            conn.execute('CREATE TABLE half_done (x INTEGER)')
            raise RuntimeError('step failed')
        with mock.patch.object(sv, 'STEPS', [sv.STEPS[0], (2, 'broken', boom)]):
            with self.assertRaises(Exception) as caught:
                open_workspace(path)
        self.assertIn('broken', str(caught.exception))
        self.assertIn('2', str(caught.exception))
        self.assertEqual(version_of(path), 1)
        self.assertEqual(counts(path), before)   # no table, no audit line
        self.assertEqual(upgrade_lines(path), [])
        self.assertEqual(self.backups(), ['workspace.sqlite.before-v1'])
        patch, ran = self.two_steps()
        with patch:
            open_workspace(path).close()
        self.assertEqual((ran, version_of(path)), ([1], 2))

    def test_fresh_and_upgraded_files_have_the_same_shape(self):   # card 6
        fresh = self.current_file(self.folder / 'fresh.sqlite')
        old = self.v0(self.folder / 'old.sqlite')
        open_workspace(old).close()

        def shape(path):
            with closing(raw(path)) as conn:
                objects = conn.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name NOT LIKE '%_v1' AND name != 'orders_v1' ORDER BY type, name").fetchall()
                tables = {name: sorted(conn.execute(f'PRAGMA table_info("{name}")').fetchall(), key=lambda r: r[1]) for kind, name in objects if kind == 'table'}
                return objects, {n: [(r[1], r[2], r[3], r[4], r[5]) for r in rows] for n, rows in tables.items()}
        self.assertEqual(shape(fresh), shape(old))

    def test_a_new_file_is_stamped_with_a_chain_start_and_no_upgrade_line(self):   # card 7
        self.current_file()
        self.assertEqual(version_of(self.path), sv.current())
        self.assertEqual(upgrade_lines(self.path), [])
        with closing(raw(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM log WHERE change = 'audit_chain_started'").fetchone()[0], 1)
        self.assertEqual(self.backups(), [])

    def test_answers_are_the_same_after_the_upgrade(self):   # card 12
        path = self.v1()
        with closing(open_workspace(path)) as conn:
            import_records(conn, 'orders', [{'id': str(i), 'amount': str(i * 10)} for i in range(5)], 'test', 'sha-1')
            dataset = workspace_store.current_dataset(conn, 'orders') if hasattr(workspace_store, 'current_dataset') else None
            before = self.read_everything(conn)
        set_version(path, 0)   # as a file from before versions: the same tables, no stamp
        with closing(open_workspace(path)) as conn:
            after = self.read_everything(conn)
        self.assertEqual(version_of(path), sv.current())
        self.assertEqual(json.dumps(after, sort_keys=True), json.dumps(before, sort_keys=True))

    @staticmethod
    def read_everything(conn):
        out = {}
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT IN ('log', 'sign_in_limit') ORDER BY name").fetchall():
            out[name] = conn.execute(f'SELECT * FROM "{name}"').fetchall()
        return out


class NewerFile(Base):
    def make_newer(self):
        path = self.v1()
        set_version(path, sv.current() + 1)
        return path

    def test_a_newer_file_is_refused_in_both_languages_and_left_alone(self):   # card 3
        path = self.make_newer()
        before = sha(path)
        for code in ('en', 'zh'):
            lang.use(code)
            with self.assertRaises(sv.SchemaTooNew) as caught:
                open_workspace(path)
            text = str(caught.exception)
            self.assertIn(str(sv.current() + 1), text)
            self.assertIn(str(sv.current()), text)
            self.assertEqual(bool(re.search(r'[\u4e00-\u9fff]', text)), code == 'zh')
        self.assertEqual(sha(path), before)
        self.assertEqual([p.name for p in self.folder.iterdir()], ['workspace.sqlite'])   # no -wal, no -shm, no backup

    def test_a_refused_file_gives_every_caller_one_generic_503_and_the_log_the_detail_once(self):   # card 3, section 11 item 7, security round 2
        path = self.v1()
        set_version(path, 0)
        open_workspace(path).close()
        server = ontology_server.make_server(port=0, output_dir=self.folder)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()

        def ask(url, language):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
            conn.request('GET', url, headers={'Accept-Language': language})
            reply = conn.getresponse()
            body = reply.read().decode('utf-8', 'replace')
            conn.close()
            return reply.status, body
        try:
            set_version(path, sv.current() + 1)   # a newer build opened it under the running service
            errors = io.StringIO()
            with redirect_stderr(errors):
                answers = [ask(url, language) for url in ('/', '/api/me', '/api/v1/objects') for language in ('en', 'zh')]
            for status, body in answers:
                self.assertEqual(status, 503, body)
                for secret in (str(sv.current() + 1), __import__('ontology_poc_generator').__version__, 'understands', str(self.folder), 'sqlite', 'SQLite', 'schema version'):
                    self.assertNotIn(secret, body)
            self.assertEqual(errors.getvalue().count('schema version'), 1)   # the detail is in the log, once
            self.assertIn(str(sv.current() + 1), errors.getvalue())
            # an upgrade that cannot be made at run time (the folder opened to others, the file older) is as plain to the caller and keeps its detail for the log
            set_version(path, 0)
            os.chmod(self.folder, 0o770)
            self.addCleanup(os.chmod, self.folder, 0o700)
            with redirect_stderr(errors):
                status, body = ask('/api/me', 'en')
            self.assertEqual(status, 503)
            for secret in (str(self.folder), 'chmod', 'sqlite', 'SQLite'):
                self.assertNotIn(secret, body)
            self.assertIn(str(self.folder), errors.getvalue())
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_start_up_stops_once_with_both_messages_and_a_non_zero_exit(self):   # section 11 item 7
        path = self.make_newer()
        before = sha(path)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stderr(err), mock.patch('sys.stdout', out), mock.patch.object(ontology_server, 'gateway_from_env', return_value=None), \
                mock.patch.object(ontology_server._WorkspaceHTTPServer, 'serve_forever', side_effect=KeyboardInterrupt):   # a start that goes on would end here
            with self.assertRaises(SystemExit) as stop:
                ontology_server.main(['--data-dir', str(self.folder), '--port', '0'])
        self.assertNotIn(stop.exception.code, (0, None))
        shown = err.getvalue() + out.getvalue()
        self.assertEqual(shown.count('schema version'), 1)
        self.assertRegex(shown, r'[\u4e00-\u9fff]')
        self.assertNotIn('Traceback', shown)
        self.assertEqual(sha(path), before)

    def test_the_read_only_open_applies_the_same_check(self):   # section 11 item 8
        path = self.make_newer()
        with self.assertRaises(sv.SchemaTooNew):
            workspace_store.open_workspace_readonly(path)
        set_version(path, sv.current())
        with closing(workspace_store.open_workspace_readonly(path)) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM dataset').fetchone()[0], 0)
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute('CREATE TABLE nope (x)')


class Races(Base):
    def test_two_threads_open_one_file_and_one_runs_the_step(self):   # card 5
        path = self.v1()
        a_in_step, b_read = threading.Event(), threading.Event()
        ran, results, errors = [], {}, []
        patch, ran = self.two_steps(ran, then=lambda: (a_in_step.set(), self.assertTrue(b_read.wait(20))))

        def hook(name):
            if name == 'before_lock' and threading.current_thread().name == 'B':
                b_read.set()

        def opener(label):
            try:
                with closing(open_workspace(path)) as conn:
                    results[label] = conn.execute('PRAGMA user_version').fetchone()[0]
            except BaseException as exc:
                errors.append(exc)
        with patch, mock.patch.object(sv, '_hook', hook):
            a = threading.Thread(target=opener, args=('A',), name='A')
            a.start()
            self.assertTrue(a_in_step.wait(20))
            b = threading.Thread(target=opener, args=('B',), name='B')
            b.start()
            a.join(30)
            b.join(30)
        self.assertEqual(errors, [])
        self.assertEqual((ran, results), ([1], {'A': 2, 'B': 2}))
        self.assertEqual(len(upgrade_lines(path)), 1)
        self.assertEqual(self.backups(), ['workspace.sqlite.before-v1'])

    def test_an_opener_that_read_version_zero_before_the_other_finished_stamps_nothing_twice(self):   # section 11 item 8: the stamp reads again under the lock
        path = self.v0()
        b_waiting, a_done = threading.Event(), threading.Event()
        errors = []

        def hook(name):
            if name == 'before_lock' and threading.current_thread().name == 'B':
                b_waiting.set()
                self.assertTrue(a_done.wait(20))

        def second():
            try:
                open_workspace(path).close()
            except BaseException as exc:
                errors.append(exc)
        with mock.patch.object(sv, '_hook', hook):
            b = threading.Thread(target=second, name='B')
            b.start()
            self.assertTrue(b_waiting.wait(20))   # B has read version 0
            open_workspace(path).close()   # A does the whole upgrade
            a_done.set()
            b.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(version_of(path), sv.current())
        self.assertEqual(len(upgrade_lines(path)), len(sv.STEPS))
        self.assertEqual(self.backups(), ['workspace.sqlite.before-v0'])   # B, finding the job done under the lock, made no second copy

    def test_two_processes_open_one_file_and_one_runs_the_step(self):   # card 5, second case
        path = self.v1()
        context = multiprocessing.get_context('fork')
        a_in_step, b_read, queue = context.Event(), context.Event(), context.Queue()
        counter = self.folder / 'ran.txt'

        def child(label):
            def step_two(conn):
                with open(counter, 'a') as f:
                    f.write('x')
                a_in_step.set()
                b_read.wait(20)
                conn.execute('CREATE TABLE step_two (x INTEGER)')

            def hook(name):
                if name == 'before_lock' and label == 'B':
                    b_read.set()
            with mock.patch.object(sv, 'STEPS', [sv.STEPS[0], (2, 'add_step_two', step_two)]), mock.patch.object(sv, '_hook', hook):
                try:
                    with closing(open_workspace(path)) as conn:
                        queue.put((label, conn.execute('PRAGMA user_version').fetchone()[0]))
                except BaseException as exc:
                    queue.put((label, repr(exc)))
        a = context.Process(target=child, args=('A',))
        a.start()
        self.assertTrue(a_in_step.wait(20))
        b = context.Process(target=child, args=('B',))
        b.start()
        got = dict(queue.get(timeout=40) for _ in range(2))
        a.join(20)
        b.join(20)
        self.assertEqual(got, {'A': 2, 'B': 2})
        self.assertEqual(counter.read_text(), 'x')
        self.assertEqual(len(upgrade_lines(path)), 1)

    def test_a_lock_held_past_the_timeout_is_read_again_before_giving_up(self):   # card 8, section 11 item 8
        path = self.v1()
        holder = raw(path)
        holder.execute('BEGIN IMMEDIATE')
        holder.execute('CREATE TABLE step_two (x INTEGER)')
        holder.execute('PRAGMA user_version = 2')   # the other opener's job, not yet committed
        patch, ran = self.two_steps()

        def hook(name):
            if name == 'after_busy':
                holder.execute('COMMIT')
        with patch, mock.patch.object(workspace_store, 'BUSY_TIMEOUT', 0.2), mock.patch.object(sv, '_hook', hook):
            with closing(open_workspace(path)) as conn:
                self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 2)
        holder.close()
        self.assertEqual(ran, [])   # it found the job done and ran nothing


class CurrentFile(Base):
    def test_opening_a_current_file_reads_one_number_and_writes_nothing(self):   # card 11
        path = self.current_file()
        watcher = raw(path)
        data_version = watcher.execute('PRAGMA data_version').fetchone()[0]
        mtime, wal = os.stat(path).st_mtime_ns, Path(f'{path}-wal').stat().st_size if Path(f'{path}-wal').exists() else 0
        seen = []
        real = sqlite3.connect

        def spying(*args, **kwargs):
            conn = real(*args, **kwargs)
            conn.set_trace_callback(seen.append)
            return conn
        with mock.patch.object(workspace_store.sqlite3, 'connect', spying):
            open_workspace(path).close()
        self.assertEqual(watcher.execute('PRAGMA data_version').fetchone()[0], data_version)
        self.assertEqual(os.stat(path).st_mtime_ns, mtime)
        self.assertEqual(Path(f'{path}-wal').stat().st_size if Path(f'{path}-wal').exists() else 0, wal)
        self.assertIn('PRAGMA user_version', seen)
        self.assertEqual([s for s in seen if not s.startswith('PRAGMA')], [])   # no DDL, no select, no write
        watcher.close()

    def test_a_backup_copy_and_a_vacuum_keep_the_version(self):   # card 9, section 11 item 9
        path = self.current_file()
        with closing(open_workspace(path)) as conn:
            copy = self.folder / 'copy.sqlite'
            with closing(sqlite3.connect(str(copy))) as target:
                conn.backup(target)
            self.assertEqual(version_of(copy), sv.current())
            conn.execute('VACUUM')
        self.assertEqual(version_of(path), sv.current())
        with closing(raw(path)) as conn:
            conn.execute('VACUUM')
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], sv.current())

    def test_a_preview_copy_opens_at_the_same_version_and_makes_no_backup_or_line(self):   # section 11 item 9
        path = self.current_file()
        with closing(open_workspace(path)) as conn:
            with change_preview.workspace_copy(conn) as copy:
                self.assertEqual(copy.execute('PRAGMA user_version').fetchone()[0], sv.current())
                self.assertEqual(copy.execute("SELECT COUNT(*) FROM log WHERE change = 'schema_upgrade'").fetchone()[0], 0)
        self.assertEqual(self.backups(), [])


class Guards(unittest.TestCase):
    ALTER_ALLOWED = {'workspace_store.py', 'log_chain.py', 'schema_version.py',   # the open-time migrations and the steps
                     'agent_requests.py', 'published_functions.py', 'notice_email.py',   # lazy ALTERs that stay as a safety net (card 3.6)
                     'import_staging.py'}   # a throwaway staging file of its own, never the workspace

    def test_no_alter_table_outside_the_allow_list(self):   # card 10
        found = {p.name for p in SRC.glob('*.py') if re.search(r'ALTER\s+TABLE', p.read_text())}
        self.assertEqual(found - self.ALTER_ALLOWED, set())

    def test_the_version_is_written_only_in_schema_version(self):   # card 10
        found = {p.name for p in SRC.glob('*.py') if re.search(r'user_version\s*=', p.read_text())}
        self.assertEqual(found, {'schema_version.py'})

    def test_the_docstring_says_how_a_step_guards_old_binaries(self):   # section 11 item 6
        text = sv.__doc__ or ''
        for word in ('CHECK', 'trigger', 'old binar', 'new step'):
            self.assertIn(word, text)

    def test_the_deploy_docs_say_stamp_refusal_backup_and_restart(self):   # section 11 item 6, card 8
        for name, words in (('DEPLOY.md', ('user_version', '.before-v', 'restart', 'newer')), ('DEPLOY.zh.md', ('user_version', '.before-v', '重启', '更新'))):
            text = (Path(__file__).resolve().parent.parent / 'docs' / name).read_text()
            for word in words:
                self.assertIn(word, text, f'{name} lacks {word}')


class BackupSafety(Base):
    def test_at_umask_022_the_backup_and_its_temp_file_are_never_wider_than_0600(self):   # section 11 item 1
        path = self.v0()
        old_mask = os.umask(0o022)
        self.addCleanup(os.umask, old_mask)
        modes = []
        real_replace = os.replace

        def spying_replace(src, dst, *a, **k):
            modes.extend((p.name, stat.S_IMODE(p.stat().st_mode)) for p in self.folder.iterdir() if '.before-v' in p.name or p.name.endswith('.tmp'))
            return real_replace(src, dst, *a, **k)
        with mock.patch('os.open', wraps=os.open) as opened, mock.patch('os.replace', spying_replace):
            open_workspace(path).close()
        temp_opens = [c for c in opened.call_args_list if '.before-v' in str(c.args[0])]
        self.assertEqual(len(temp_opens), 1)
        flags, mode = temp_opens[0].args[1], temp_opens[0].args[2]
        for flag in (os.O_CREAT, os.O_EXCL, os.O_WRONLY, os.O_NOFOLLOW):
            self.assertTrue(flags & flag)
        self.assertEqual(mode, 0o600)
        self.assertTrue(modes)
        self.assertEqual([m for m in modes if m[1] & 0o177], [])
        final = self.folder / 'workspace.sqlite.before-v0'
        self.assertEqual(stat.S_IMODE(final.stat().st_mode), 0o600)
        self.assertEqual([p.name for p in self.folder.iterdir() if stat.S_IMODE(p.stat().st_mode) & 0o177 and p.name != 'workspace.sqlite'], [])

    def test_the_temp_file_is_removed_when_the_copy_fails(self):   # section 11 item 1
        path = self.v0()
        with mock.patch.object(sv, '_copy', side_effect=OSError('disk full'), create=True):
            with self.assertRaises(Exception):
                open_workspace(path)
        self.assertEqual(self.backups(), [])
        self.assertEqual([p.name for p in self.folder.iterdir() if p.name.endswith('.tmp')], [])
        self.assertEqual(version_of(path), 0)

    def test_a_planted_link_is_refused_and_its_target_is_untouched(self):   # section 11 item 2
        path = self.v0()
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        victim = Path(elsewhere.name) / 'victim.txt'
        victim.write_text('mine')
        os.symlink(victim, self.folder / 'workspace.sqlite.before-v0')
        with self.assertRaises(sv.SchemaUpgradeError):
            open_workspace(path)
        self.assertEqual(victim.read_text(), 'mine')
        self.assertEqual(version_of(path), 0)

    def test_a_planted_file_is_never_overwritten_the_copy_goes_to_a_stamped_name(self):   # section 11 item 2
        path = self.v0()
        planted = self.folder / 'workspace.sqlite.before-v0'
        planted.write_text('earlier')
        os.chmod(planted, 0o600)
        open_workspace(path).close()
        self.assertEqual(planted.read_text(), 'earlier')
        others = [n for n in self.backups() if n != planted.name]
        self.assertEqual(len(others), 1)
        self.assertRegex(others[0], r'^workspace\.sqlite\.before-v0\.\d{8}T\d{6}')
        self.assertEqual(version_of(self.folder / others[0]), 0)

    def test_a_file_with_two_hard_links_or_a_folder_in_the_way_is_refused(self):   # section 11 item 2
        for how in ('hardlink', 'folder'):
            with self.subTest(how=how), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                os.chmod(folder, 0o700)
                path = self.v0(folder / 'workspace.sqlite')
                target = folder / 'workspace.sqlite.before-v0'
                if how == 'hardlink':
                    target.write_text('x')
                    os.link(target, folder / 'second-name')
                else:
                    target.mkdir()
                with self.assertRaises(sv.SchemaUpgradeError):
                    open_workspace(path)
                self.assertEqual(version_of(path), 0)

    def test_a_planted_file_of_another_owner_is_refused(self):   # section 11 item 2
        path = self.v0()
        (self.folder / 'workspace.sqlite.before-v0').write_text('x')
        with mock.patch('os.geteuid', return_value=os.geteuid() + 1):
            with self.assertRaises(sv.SchemaUpgradeError):
                open_workspace(path)
        self.assertEqual(version_of(path), 0)

    def test_a_folder_others_can_write_or_another_user_owns_stops_the_upgrade(self):   # section 11 item 3
        path = self.v0()
        os.chmod(self.folder, 0o770)
        with self.assertRaises(sv.SchemaUpgradeError) as caught:
            open_workspace(path)
        self.assertIn(str(self.folder), str(caught.exception))
        self.assertIn('chmod', str(caught.exception))
        self.assertEqual(version_of(path), 0)
        self.assertEqual(self.backups(), [])
        os.chmod(self.folder, 0o700)
        with mock.patch('os.geteuid', return_value=os.geteuid() + 1):
            with self.assertRaises(sv.SchemaUpgradeError) as caught:
                open_workspace(path)
        self.assertIn(str(self.folder), str(caught.exception))
        self.assertEqual(version_of(path), 0)
        os.chmod(self.folder, 0o770)
        self.current_file(self.folder / 'current.sqlite')   # a current file needs no backup: its folder is not judged
        open_workspace(self.folder / 'current.sqlite').close()

    def test_the_backup_does_not_hold_the_key_file_and_no_route_serves_it(self):   # section 11 item 4
        path = self.v0()
        (self.folder / 'sources.key').write_bytes(b'KEY-BYTES-' + b'k' * 20)
        os.chmod(self.folder / 'sources.key', 0o600)
        open_workspace(path).close()
        self.assertEqual(self.backups(), ['workspace.sqlite.before-v0'])
        self.assertNotIn(b'KEY-BYTES-', (self.folder / 'workspace.sqlite.before-v0').read_bytes())
        self.assertEqual(sorted(p.name for p in self.folder.iterdir() if 'key' in p.name), ['sources.key'])
        server = ontology_server.make_server(port=0, output_dir=self.folder)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        try:
            for url in ('/workspace.sqlite.before-v0', '/api/workspace.sqlite.before-v0', '/output/workspace.sqlite.before-v0', '/../workspace.sqlite.before-v0',
                        '/api/workspace/backups', '/api/workspace/files'):
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
                conn.request('GET', url)
                reply = conn.getresponse()
                body = reply.read()
                conn.close()
                self.assertIn(reply.status, (400, 401, 403, 404), url)
                self.assertNotIn(b'SQLite format', body, url)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        self.assertEqual([m for m in re.findall(r'\.before-v', ' '.join(p.read_text() for p in SRC.glob('*.py') if p.name not in ('schema_version.py',)))], [])

    def test_the_upgrade_line_is_written_by_ontopoc_not_by_system(self):   # section 11 item 5
        path = self.v0()
        open_workspace(path).close()
        lines = upgrade_lines(path)
        self.assertEqual(len(lines), len(sv.STEPS))
        for who, element, change, was, now, user_id in lines:
            self.assertEqual((who, change, user_id), ('OntoPoc', 'schema_upgrade', None))
            self.assertNotEqual(who, 'system')
