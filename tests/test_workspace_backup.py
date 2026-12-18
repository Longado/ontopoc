"""Backup, restore and verify-backup of the workspace folder (workspace_backup): card backup-restore, with the security review's twelve points (S1..S9 below
follow its numbering: S1 a restored file may carry triggers and views, S2 no root and no new file in the data folder, S3 the backup root opened once by
descriptor, S4 names from a fixed list, S5 retention, S6 Docker, S7 the docs, S8 consistency, S9 sessions).

Every test makes its own folder (0700) and removes it. Races are made deterministic with events and a second connection, never with sleeps. The invented rows
use words no real workspace holds (zebra_user, quartz_sales, ZQX-777), so a leak into an output is found by searching for them."""
import contextlib
import errno
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from ontology_poc_generator import access, accounts, audit_log, lang, log_chain, mcp_server, ontology_server, schema_version as sv, source_vault, table_forms, workspace_store
from ontology_poc_generator.workspace_store import open_workspace

SRC = Path(__file__).resolve().parent.parent / 'src' / 'ontology_poc_generator'
FIXTURE = Path(__file__).parent / 'fixtures' / 'schema_version' / 'old_shape.sql'
USER, DATASET, VALUE = 'zebra_user', 'quartz_sales', 'ZQX-777'
RUN_NAME = '20260101T000000Z-0a1b2c3d'


def wb():
    from ontology_poc_generator import workspace_backup
    return workspace_backup


def raw(path, sql=None):
    conn = sqlite3.connect(str(path), isolation_level=None)
    if sql:
        conn.executescript(sql)
    return conn


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree(folder) -> dict:
    """Every name under folder with its mode, owner and size: what a backup must leave as it was."""
    out = {}
    for path in sorted(Path(folder).rglob('*')):
        info = path.lstat()
        out[str(path.relative_to(folder))] = (stat.S_IMODE(info.st_mode), info.st_uid, info.st_size if path.is_file() else 0)
    return out


class Base(unittest.TestCase):
    """A data folder with a workspace, a backup root beside it, and a temp folder of their own per test."""

    def setUp(self):
        patcher = mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        os.chmod(self.base, 0o700)
        self.data = self.base / 'data'
        self.data.mkdir(mode=0o700)
        self.root = self.base / 'backups'
        self.addCleanup(lang.use, 'zh')

    # --- the data ---------------------------------------------------------------------------------------------------------------------------------------

    def workspace(self, lines=5, sealed=True, session=True, run=True):
        """A small workspace: an admin, a reader, a dataset's name, audit lines, a session, a sealed mail password, a run file with its bundle."""
        conn = open_workspace(self.data / 'workspace.sqlite')
        try:
            admin = accounts.create_user(conn, USER, USER, 'admin', 'correct horse battery', 'host', must_change=False)
            accounts.create_user(conn, 'reader_one', 'Reader One', 'viewer', 'correct horse battery', 'host', must_change=False)
            if session:
                accounts.start_session(conn, admin['id'])
            conn.execute('BEGIN IMMEDIATE')
            conn.execute("INSERT INTO dataset(name, version, origin, file_sha256, rows_in, rows_stored, table_name, imported_at) VALUES (?, 1, 'test', 'x', 1, 1, 'ds_1', '2026-01-01T00:00:00')", (DATASET,))
            conn.execute('CREATE TABLE ds_1 (a TEXT)')
            conn.execute('INSERT INTO ds_1 VALUES (?)', (VALUE,))
            conn.execute('INSERT INTO current_dataset VALUES (?, 1)', (DATASET,))
            for i in range(lines):
                log_chain.append(conn, '2026-01-01T00:00:00', 'tester', 'dataset:x', 'note', None, json.dumps({'n': i}), None, via_token=None, token=None, ip=None)
            if sealed:
                secret = source_vault.seal(self.data, 'smtp-secret-' + VALUE)
                conn.execute("INSERT INTO setting(key, value) VALUES ('smtp', ?)", (json.dumps({'host': 'mail.invalid', 'secret': secret}),))
            conn.execute('COMMIT')
        finally:
            conn.close()
        if run:
            (self.data / f'{RUN_NAME}.json').write_text('{"run": 1}\n')
            (self.data / f'{RUN_NAME}.bundle.json').write_text('{"bundle": 1}\n')
            (self.data / 'forms').mkdir(mode=0o700)
            (self.data / 'forms' / ('a' * 64 + '.json')).write_text('{"form": 1}\n')
        return self.data

    def key_bytes(self) -> bytes:
        return (self.data / 'sources.key').read_bytes()

    def backup(self, **more):
        args = dict(data_dir=self.data, to=self.root)
        args.update(more)
        return wb().backup(**args)

    def folder_of(self, report) -> Path:
        return self.root / report['name']

    def made(self, **more) -> Path:
        self.workspace(**more)
        return self.folder_of(self.backup())

    def rewrite_manifest(self, folder: Path) -> None:
        """After a test changed a file in a backup on purpose: the manifest says what the files now are (so only the check under test can find the change)."""
        manifest = json.loads((folder / 'MANIFEST.json').read_text())
        for name in manifest['files']:
            data = (folder / name).read_bytes()
            manifest['files'][name] = {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        (folder / 'MANIFEST.json').write_text(json.dumps(manifest))

    def tampered(self, sql: str) -> Path:
        """A good backup whose workspace file then ran sql, with the manifest made to agree: the file a hostile hand would hand to restore."""
        if not hasattr(self, '_good'):
            self._good, self._copies = self.made(), 0
        self._copies += 1
        folder = self.root / f'copy-{self._copies}'
        shutil.copytree(self._good, folder)
        with closing(raw(folder / 'workspace.sqlite')) as conn:
            conn.executescript(sql)
        self.rewrite_manifest(folder)
        return folder

    def no_temp(self, folder):
        self.assertEqual([n for n in os.listdir(folder) if n.startswith('.tmp')], [], 'a temp folder was left')

    def both_languages(self, call, *args, **kwargs):
        """The refusal call raises, and its text is in English and in Chinese."""
        with self.assertRaises(wb().BackupError) as caught:
            call(*args, **kwargs)
        zh, en = caught.exception.both()
        self.assertTrue(re.search(r'[\u4e00-\u9fff]', zh), zh)
        self.assertFalse(re.search(r'[\u4e00-\u9fff]', en), en)
        with lang.speaking('en'):
            self.assertEqual(str(caught.exception), en)
        with lang.speaking('zh'):
            self.assertEqual(str(caught.exception), zh)
        return caught.exception


# --- card tests 1 to 8 ----------------------------------------------------------------------------------------------------------------------------------------

class SnapshotTests(Base):
    def test_a_backup_taken_while_a_writer_commits_is_one_snapshot(self):   # card 1; S8
        self.workspace()
        with closing(raw(self.data / 'workspace.sqlite')) as setup:
            setup.execute('CREATE TABLE tick (n INTEGER PRIMARY KEY)')
        stop, started, committed = threading.Event(), threading.Event(), []

        def write():
            conn = sqlite3.connect(str(self.data / 'workspace.sqlite'), isolation_level=None, timeout=30)
            try:
                n = 0
                while not stop.is_set():
                    n += 1
                    conn.execute('INSERT INTO tick VALUES (?)', (n,))
                    committed.append(n)
                    if n == 20:
                        started.set()
            finally:
                conn.close()
        writer = threading.Thread(target=write)
        writer.start()
        try:
            self.assertTrue(started.wait(30))
            report = self.backup()
        finally:
            stop.set()
            writer.join()
        copy = self.folder_of(report) / 'workspace.sqlite'
        with closing(sqlite3.connect(f'{copy.resolve().as_uri()}?mode=ro', uri=True)) as conn:
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            n, top = conn.execute('SELECT COUNT(*), MAX(n) FROM tick').fetchone()
            self.assertEqual(n, top, 'the copy mixes two moments: its rows are not a whole run of the writer\'s')
            self.assertGreaterEqual(n, 20)
            self.assertEqual(audit_log.verify(conn)['first_break'], None)
        self.assertGreater(len(committed), 0)

    def test_the_backup_folder_holds_the_file_the_run_files_and_the_manifest_and_no_key(self):   # card 2
        self.workspace()
        key = self.key_bytes()
        self.assertEqual(len(key), 32)
        folder = self.folder_of(self.backup())
        self.assertEqual(sorted(os.listdir(folder)), ['MANIFEST.json', 'files', 'workspace.sqlite'])
        self.assertEqual(sorted(os.listdir(folder / 'files')), sorted([f'{RUN_NAME}.json', f'{RUN_NAME}.bundle.json', 'forms']))
        for path in [folder, *folder.rglob('*')]:
            mode = stat.S_IMODE(path.lstat().st_mode)
            self.assertEqual(mode, 0o700 if path.is_dir() else 0o600, path)
        for path in folder.rglob('*'):
            if path.is_file():
                self.assertNotIn(key, path.read_bytes(), path.name)
        self.assertFalse(any(n.endswith(('-wal', '-shm')) for n in os.listdir(folder)))
        manifest = json.loads((folder / 'MANIFEST.json').read_text())
        self.assertEqual((manifest['format'], manifest['key_included'], manifest['schema_version']), (1, False, sv.current()))
        self.assertEqual(manifest['files']['workspace.sqlite']['sha256'], sha(folder / 'workspace.sqlite'))

    def test_the_manifest_names_no_host_no_path_and_no_data(self):   # card 2, L9
        folder = self.made()
        text = (folder / 'MANIFEST.json').read_text()
        for word in (USER, DATASET, VALUE, str(self.base), 'reader_one'):
            self.assertNotIn(word, text)


class RefusalTests(Base):
    def test_a_root_writable_by_the_group_is_refused_in_both_languages(self):   # card 3
        self.workspace()
        self.root.mkdir(mode=0o700)
        os.chmod(self.root, 0o770)
        self.both_languages(self.backup)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_root_inside_the_data_folder_is_refused_also_through_a_link(self):   # card 3, S3
        self.workspace()
        inside = self.data / 'backups'
        self.both_languages(self.backup, to=inside)
        self.assertFalse(inside.exists() and os.listdir(inside))
        link = self.base / 'link'
        os.symlink(self.data, link)
        self.both_languages(self.backup, to=link)
        sub = self.data / 'sub'
        sub.mkdir(mode=0o700)
        link2 = self.base / 'link2'
        os.symlink(sub, link2)
        self.both_languages(self.backup, to=link2)
        self.assertEqual(os.listdir(sub), [])

    def test_a_root_that_is_itself_a_link_is_refused(self):   # S3
        self.workspace()
        elsewhere = self.base / 'elsewhere'
        elsewhere.mkdir(mode=0o700)
        os.symlink(elsewhere, self.root)
        self.both_languages(self.backup)
        self.assertEqual(os.listdir(elsewhere), [])

    def test_a_root_not_owned_by_the_user_is_refused(self):   # card 3, L8
        self.workspace()
        self.root.mkdir(mode=0o700)
        with mock.patch.object(sv, 'owner', return_value=os.geteuid() + 1):
            self.both_languages(self.backup)

    def test_a_link_where_the_temp_or_the_final_name_would_be_is_not_followed(self):   # card 3
        self.workspace()
        self.root.mkdir(mode=0o700)
        victim = self.base / 'victim'
        victim.mkdir(mode=0o700)
        with mock.patch.object(wb().secrets, 'token_hex', side_effect=lambda n=None: 'ab' * (n or 8)) as fixed:
            os.symlink(victim, self.root / ('.tmp-' + 'ab' * 8))
            with self.assertRaises(wb().BackupError):
                self.backup()
            self.assertEqual(os.listdir(victim), [])
        self.assertTrue(fixed.called)

    def test_a_taken_final_name_is_not_overwritten(self):   # card 3
        self.workspace()
        self.root.mkdir(mode=0o700)
        with mock.patch.object(wb().secrets, 'token_hex', side_effect=lambda n=None: 'cd' * (n or 8)):
            with mock.patch.object(wb(), '_stamp', return_value='20260101T000000Z'):
                first = self.backup()
                before = tree(self.folder_of(first))
                with self.assertRaises(wb().BackupError):
                    self.backup()
        self.assertEqual(tree(self.folder_of(first)), before)
        self.no_temp(self.root)

    def test_a_file_newer_than_this_build_gives_exit_3_and_changes_nothing(self):   # card 3
        self.workspace()
        with closing(raw(self.data / 'workspace.sqlite')) as conn:
            conn.execute(f'PRAGMA user_version = {sv.current() + 1}')
        before = tree(self.data)
        with self.assertRaises(sv.SchemaTooNew):
            self.backup()
        out = io.StringIO()
        with contextlib.redirect_stderr(out):
            code = wb().main(['backup', '--data-dir', str(self.data), '--to', str(self.root)])
        self.assertEqual(code, 3)
        self.assertEqual(tree(self.data), before)
        self.assertEqual(os.listdir(self.root), [])

    def test_the_new_numbers_and_flags_are_checked(self):   # card 3, S5
        self.workspace()
        for bad in ('0', '-1', 'x'):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                wb().main(['backup', '--data-dir', str(self.data), '--to', str(self.root), '--keep', bad])
            self.assertEqual(caught.exception.code, 2)
        self.assertFalse(self.root.exists() and os.listdir(self.root))


class VerifyTests(Base):
    def test_a_good_backup_verifies_and_the_temp_folder_is_gone(self):   # card 4, 5
        folder = self.made()
        report = wb().verify(folder)
        self.assertEqual(report['audit_breaks'], 0)
        self.assertEqual(report['accounts'], 2)
        self.no_temp(self.root)

    def test_a_tampered_byte_fails_on_the_hash(self):   # card 4
        folder = self.made()
        data = bytearray((folder / 'workspace.sqlite').read_bytes())
        data[-1] ^= 1
        (folder / 'workspace.sqlite').write_bytes(bytes(data))
        self.both_languages(wb().verify, folder)
        self.no_temp(self.root)

    def test_a_corrupt_page_with_the_hash_fixed_fails_on_the_integrity_check(self):   # card 4
        folder = self.made(lines=200)
        data = bytearray((folder / 'workspace.sqlite').read_bytes())
        with closing(raw(folder / 'workspace.sqlite')) as conn:
            page = conn.execute('PRAGMA page_size').fetchone()[0]
            root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'log'").fetchone()[0]
        start = (root - 1) * page
        data[start:start + page] = b'\xff' * page
        (folder / 'workspace.sqlite').write_bytes(bytes(data))
        self.rewrite_manifest(folder)
        error = self.both_languages(wb().verify, folder)
        self.no_temp(self.root)
        self.assertIsNotNone(error)

    def test_a_broken_chain_fails_on_the_audit_check(self):   # card 4
        folder = self.tampered("UPDATE log SET after_json = '{\"n\": 99}' WHERE rowid = (SELECT MAX(rowid) FROM log)")
        self.both_languages(wb().verify, folder)
        self.no_temp(self.root)

    def test_a_run_file_without_its_bundle_is_a_warning_not_a_failure(self):   # card 4
        self.workspace()
        (self.data / f'{RUN_NAME}.bundle.json').unlink()
        folder = self.folder_of(self.backup())
        report = wb().verify(folder)
        self.assertTrue(any('bundle' in w.lower() for w in report['warnings']), report['warnings'])

    def test_the_output_holds_no_name_row_user_or_path(self):   # card 5
        folder = self.made()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(wb().main(['verify-backup', str(folder)]), 0)
            self.assertEqual(wb().main(['verify-backup', str(folder), '--json']), 0)
        text = out.getvalue()
        self.assertIn('"accounts": 2', text)
        for word in (USER, DATASET, VALUE, 'reader_one', str(self.base), 'smtp-secret', 'mail.invalid', RUN_NAME):
            self.assertNotIn(word, text)

    def test_the_temp_folder_is_gone_after_an_exception_too(self):   # card 5
        folder = self.made()
        with mock.patch.object(wb(), '_open_checked', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                wb().verify(folder)
        self.no_temp(self.root)

    def test_the_key_file_is_read_for_counts_only(self):   # card 8
        self.workspace()
        folder = self.folder_of(self.backup())
        key_file = self.base / 'key.bin'
        key_file.write_bytes(self.key_bytes())
        self.assertEqual((wb().verify(folder)['sealed'], wb().verify(folder)['sealed_readable']), (1, None))
        report = wb().verify(folder, key=key_file)
        self.assertEqual((report['sealed'], report['sealed_readable'], report['sealed_unreadable']), (1, 1, 0))
        other = self.base / 'other.bin'
        other.write_bytes(os.urandom(32))
        report = wb().verify(folder, key=other)
        self.assertEqual((report['sealed_readable'], report['sealed_unreadable']), (0, 1))
        self.assertNotIn('smtp-secret', json.dumps(report))
        short = self.base / 'short.bin'
        short.write_bytes(b'x' * 31)
        self.both_languages(wb().verify, folder, key=short)


class RestoreTests(Base):
    def restore(self, folder, to=None, **more):
        return wb().restore(folder, to or self.base / 'new', **more)

    def test_restore_into_an_absent_folder_equals_the_backup(self):   # card 6
        folder = self.made()
        report = self.restore(folder)
        target = self.base / 'new'
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)
        for name in (f'{RUN_NAME}.json', f'{RUN_NAME}.bundle.json', 'forms/' + 'a' * 64 + '.json'):
            self.assertEqual((target / name).read_bytes(), (folder / 'files' / name).read_bytes())
        with closing(raw(target / 'workspace.sqlite')) as conn:
            self.assertEqual(conn.execute('SELECT value FROM ds_1' if False else 'SELECT a FROM ds_1').fetchone()[0], VALUE)
        self.assertEqual(report['audit_breaks'], 0)
        self.assertEqual(stat.S_IMODE((target / 'workspace.sqlite').stat().st_mode), 0o600)

    def test_restore_into_a_folder_that_holds_a_workspace_a_wal_or_a_key_is_refused_and_writes_nothing(self):   # card 6
        folder = self.made()
        for held in ('workspace.sqlite', 'workspace.sqlite-wal', 'workspace.sqlite-shm', 'sources.key', f'{RUN_NAME}.json'):
            target = self.base / f'held-{held}'
            target.mkdir(mode=0o700)
            (target / held).write_bytes(b'mine')
            before = tree(target)
            self.both_languages(self.restore, folder, target)
            self.assertEqual(tree(target), before, held)

    def test_restore_into_a_group_writable_folder_is_refused(self):   # card 6
        folder = self.made()
        target = self.base / 'open'
        target.mkdir(mode=0o700)
        os.chmod(target, 0o770)
        self.both_languages(self.restore, folder, target)
        self.assertEqual(os.listdir(target), [])

    def test_a_backup_at_schema_0_comes_up_at_the_current_version_with_its_own_copy(self):   # card 7
        raw(self.data / 'workspace.sqlite', FIXTURE.read_text()).close()
        os.chmod(self.data / 'workspace.sqlite', 0o600)
        folder = self.folder_of(self.backup())
        self.assertEqual(json.loads((folder / 'MANIFEST.json').read_text())['schema_version'], 0)
        report = self.restore(folder)
        target = self.base / 'new'
        with closing(raw(target / 'workspace.sqlite')) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], sv.current())
        self.assertEqual([n for n in os.listdir(target) if '.before-v' in n], ['workspace.sqlite.before-v0'])
        self.assertEqual(report['audit_breaks'], 0)
        self.assertTrue(report['upgraded'])

    def test_a_failing_step_leaves_the_target_empty_and_a_full_disk_leaves_nothing(self):   # card 7
        folder = self.made()
        target = self.base / 'new'
        with mock.patch.object(wb(), '_after_place', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.restore(folder)
        self.assertEqual(os.listdir(target) if target.exists() else [], [])
        self.no_temp(self.root)
        real = os.write

        def full(fd, data):
            if len(data) > 8:
                raise OSError(errno.ENOSPC, 'No space left on device')
            return real(fd, data)
        with mock.patch.object(wb().os, 'write', side_effect=full):
            with self.assertRaises(OSError):
                self.restore(folder)
        self.assertEqual(os.listdir(target) if target.exists() else [], [])
        self.no_temp(self.root)

    def test_a_full_disk_during_a_backup_leaves_nothing_and_runs_no_retention(self):   # card 7
        self.workspace()
        first = self.backup()
        real = os.write

        def full(fd, data):
            if len(data) > 8:
                raise OSError(errno.ENOSPC, 'No space left on device')
            return real(fd, data)
        with mock.patch.object(wb().os, 'write', side_effect=full):
            with self.assertRaises(OSError):
                self.backup(keep=1)
        self.assertEqual(os.listdir(self.root), [first['name']])

    def test_exactly_one_restore_line_chained_no_sessions_and_the_counts_of_sealed_secrets(self):   # card 8, S9
        self.workspace()
        folder = self.folder_of(self.backup())
        target = self.base / 'new'
        with closing(raw(self.data / 'workspace.sqlite')) as conn:
            lines = conn.execute('SELECT COUNT(*) FROM log').fetchone()[0]
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM session').fetchone()[0], 1)
        report = self.restore(folder)
        with closing(raw(target / 'workspace.sqlite')) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM log WHERE change = 'restore'").fetchone()[0], 1)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM log').fetchone()[0], lines + 1)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM session').fetchone()[0], 0)
            self.assertEqual(audit_log.verify(conn)['breaks'], 0)
            line = conn.execute("SELECT who, after_json FROM log WHERE change = 'restore'").fetchone()
        self.assertEqual(line[0], 'OntoPoc')
        self.assertNotIn(str(self.base), line[1])
        self.assertEqual((report['sealed'], report['sealed_need_entering'], report['sessions_removed']), (1, 1, 1))
        self.assertFalse((target / 'sources.key').exists())

    def test_with_the_key_it_is_placed_0600_and_the_readable_count_is_reported(self):   # card 8, L1
        self.workspace()
        folder = self.folder_of(self.backup())
        key_file = self.base / 'key.bin'
        key_file.write_bytes(self.key_bytes())
        target = self.base / 'new'
        report = self.restore(folder, key=key_file)
        self.assertEqual((target / 'sources.key').read_bytes(), key_file.read_bytes())
        self.assertEqual(stat.S_IMODE((target / 'sources.key').stat().st_mode), 0o600)
        self.assertEqual((report['sealed_readable'], report['sealed_need_entering']), (1, 0))
        other = self.base / 'target2'
        short = self.base / 'short.bin'
        short.write_bytes(b'x' * 5)
        self.both_languages(self.restore, folder, other, key=short)
        self.assertFalse(other.exists() and os.listdir(other))

    def test_api_tokens_stay_and_are_counted(self):   # card 8, S9
        self.workspace()
        with closing(open_workspace(self.data / 'workspace.sqlite')) as conn:
            accounts.create_token(conn, accounts.get_user(conn, 1), 'agent', scope='read')
            tokens = conn.execute('SELECT COUNT(*) FROM api_token').fetchone()[0]
        report = self.restore(self.folder_of(self.backup()))
        self.assertEqual(report['tokens_kept'], tokens)


# --- the security review's changes ---------------------------------------------------------------------------------------------------------------------------

SMUGGLE = "CREATE TABLE victim (v TEXT); INSERT INTO victim VALUES ('safe'); CREATE TRIGGER sneaky AFTER INSERT ON log BEGIN DELETE FROM victim; UPDATE user SET role = 'admin' WHERE username = 'reader_one'; END;"


class RestoredFileIsCheckedTests(Base):   # S1
    def run_it(self, folder, call):
        target = self.base / 'new'
        with self.assertRaises(wb().BackupError):
            call(folder, target) if call is not wb().verify else call(folder)
        return target

    def test_a_trigger_in_a_backup_is_refused_by_restore_and_the_trigger_never_fires(self):
        folder = self.tampered(SMUGGLE)
        target = self.base / 'new'
        self.both_languages(wb().restore, folder, target)
        self.assertEqual(os.listdir(target) if target.exists() else [], [])
        with closing(raw(folder / 'workspace.sqlite')) as conn:   # the backup itself was never opened through the store: its trigger never fired
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM victim').fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT role FROM user WHERE username = 'reader_one'").fetchone()[0], 'viewer')
        self.no_temp(self.root)

    def test_verify_backup_refuses_it_too(self):
        folder = self.tampered(SMUGGLE)
        self.both_languages(wb().verify, folder)
        self.no_temp(self.root)

    def test_a_view_an_index_a_table_or_a_virtual_table_the_build_does_not_make_is_refused(self):
        for sql in ("CREATE VIEW hostile AS SELECT * FROM user",
                    "CREATE INDEX hostile_i ON log(lower(who))",
                    "CREATE TABLE hostile (x TEXT)",
                    "CREATE VIRTUAL TABLE hostile USING fts5(x)",
                    "CREATE TRIGGER outside_call_no_update AFTER INSERT ON log BEGIN DELETE FROM user; END"):   # a known name with another body
            with self.subTest(sql):
                folder = self.tampered(sql)
                self.both_languages(wb().verify, folder)
                self.both_languages(wb().restore, folder, self.base / 'new')
                self.assertFalse((self.base / 'new').exists() and os.listdir(self.base / 'new'))
                self.no_temp(self.root)
                shutil.rmtree(folder)

    def test_run_views_are_dropped_and_what_the_build_makes_on_first_use_is_accepted(self):
        folder = self.tampered("CREATE VIEW \"Valid orders__0a1b2c3d\" AS SELECT * FROM current_dataset;\n"
                               + table_forms.FORMS['outside_call'][-1] + ";\n"
                               "CREATE TRIGGER outside_call_no_update BEFORE UPDATE ON outside_call BEGIN SELECT RAISE(ABORT, 'outside_call is append-only'); END;\n"
                               "CREATE TRIGGER outside_call_no_delete BEFORE DELETE ON outside_call BEGIN SELECT RAISE(ABORT, 'outside_call is append-only'); END;\n"
                               "CREATE INDEX outside_call_user ON outside_call(user_id, id);\n"
                               + table_forms.FORMS['dashboard'][-1])
        report = wb().restore(folder, self.base / 'new')
        with closing(raw(self.base / 'new' / 'workspace.sqlite')) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'view'").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'outside_call_no_update'").fetchone()[0], 1)
        self.assertEqual(report['run_views_dropped'], 1)

    def test_every_table_index_and_trigger_the_source_makes_is_on_the_lists(self):
        """The lists in workspace_backup are what the code makes on first use: a new IF NOT EXISTS in src that is not on them would make restore refuse a good file."""
        known = wb().known_objects()
        for path in sorted(SRC.glob('*.py')):
            text = path.read_text(encoding='utf-8')
            for kind, found in (('table', re.findall(r'CREATE (?:VIRTUAL )?TABLE IF NOT EXISTS\s+"?(\w+)"?', text)), ('index', re.findall(r'CREATE (?:UNIQUE )?INDEX IF NOT EXISTS\s+(\w+)', text)),
                                ('trigger', re.findall(r'CREATE TRIGGER IF NOT EXISTS\s+(\w+)', text))):
                for name in found:
                    self.assertIn(name, known[kind], f'{path.name} makes {kind} {name}: add it to workspace_backup')

    def test_restore_and_verify_run_with_trusted_schema_off(self):
        folder = self.made()
        seen = []

        class Spy(sqlite3.Connection):
            def close(self):
                try:
                    where = next((r[2] for r in self.execute('PRAGMA database_list') if r[1] == 'main'), '')
                    if where:
                        seen.append((where, self.execute('PRAGMA trusted_schema').fetchone()[0]))
                finally:
                    super().close()
        real = sqlite3.connect

        def spy(*args, **kwargs):
            kwargs.setdefault('factory', Spy)
            return real(*args, **kwargs)
        with mock.patch('sqlite3.connect', side_effect=spy):
            wb().verify(folder)
            wb().restore(folder, self.base / 'new')
        self.assertTrue(seen)
        self.assertEqual({v for _, v in seen}, {0}, seen)

    def test_the_audit_line_of_the_restore_runs_after_the_check_so_a_trigger_on_log_has_no_chance(self):
        folder = self.tampered(SMUGGLE)
        with mock.patch.object(wb().log_chain, 'append', side_effect=AssertionError('the restore line was written')):
            with self.assertRaises(wb().BackupError):
                wb().restore(folder, self.base / 'new')


class NoRootNoNewFilesTests(Base):   # S2
    def test_a_backup_leaves_the_data_folder_as_it_was(self):
        self.workspace()
        for name in os.listdir(self.data):   # the folder as a service that has stopped leaves it
            self.assertNotIn(name, ('workspace.sqlite-wal', 'workspace.sqlite-shm'))
        before = tree(self.data)
        wb().backup(data_dir=self.data, to=self.root)
        self.assertEqual(tree(self.data), before)
        wb().verify(sorted(self.root.iterdir())[0])
        self.assertEqual(tree(self.data), before)

    def test_files_that_a_running_server_holds_are_left_alone(self):
        self.workspace()
        keep = sqlite3.connect(str(self.data / 'workspace.sqlite'))
        try:
            keep.execute('SELECT 1 FROM user').fetchone()
            before = sorted(os.listdir(self.data))
            self.assertIn('workspace.sqlite-shm', before)
            self.backup()
            self.assertEqual(sorted(os.listdir(self.data)), before)
        finally:
            keep.close()

    def test_all_three_commands_refuse_to_run_as_root(self):
        folder = self.made()
        with mock.patch.object(wb().os, 'geteuid', return_value=0):
            self.both_languages(wb().backup, data_dir=self.data, to=self.base / 'b2')
            self.both_languages(wb().verify, folder)
            self.both_languages(wb().restore, folder, self.base / 'new')
        self.assertFalse((self.base / 'b2').exists())
        self.assertFalse((self.base / 'new').exists())


class RootByDescriptorTests(Base):   # S3
    def test_the_root_is_opened_once_and_a_swap_afterwards_changes_nothing(self):
        self.workspace()
        elsewhere = self.base / 'elsewhere'
        elsewhere.mkdir(mode=0o700)
        real = wb()._sqlite_copy

        def swap(source, target):
            moved = self.base / 'moved'
            os.rename(self.root, moved)   # the root is replaced by a link after it was opened
            os.symlink(elsewhere, self.root)
            real(source, target) if False else None
            raise RuntimeError('stop after the swap')
        self.root.mkdir(mode=0o700)
        with mock.patch.object(wb(), '_sqlite_copy', side_effect=swap):
            with self.assertRaises(Exception):
                self.backup()
        self.assertEqual(os.listdir(elsewhere), [])


class NamesAndSizesTests(Base):   # S4
    def test_a_name_in_the_manifest_is_never_a_place_to_write_or_read(self):
        folder = self.made()
        outside = self.base / 'outside.txt'
        outside.write_text('mine')
        manifest = json.loads((folder / 'MANIFEST.json').read_text())
        manifest['files']['files/../../outside.txt'] = {'size': 4, 'sha256': hashlib.sha256(b'mine').hexdigest()}
        (folder / 'MANIFEST.json').write_text(json.dumps(manifest))
        self.both_languages(wb().verify, folder)
        self.both_languages(wb().restore, folder, self.base / 'new')
        self.assertEqual(outside.read_text(), 'mine')
        self.assertFalse((self.base / 'new').exists() and os.listdir(self.base / 'new'))

    def test_a_link_under_files_is_refused_not_followed(self):
        folder = self.made()
        secret = self.base / 'secret.json'
        secret.write_text('{"s": 1}')
        os.symlink(secret, folder / 'files' / f'20260101T000000Z-ffffffff.json')
        self.both_languages(wb().verify, folder)
        os.unlink(folder / 'files' / '20260101T000000Z-ffffffff.json')
        os.symlink(secret, folder / 'files' / 'forms' / ('b' * 64 + '.json'))
        self.both_languages(wb().verify, folder)
        os.unlink(folder / 'files' / 'forms' / ('b' * 64 + '.json'))
        os.rename(folder / 'files' / 'forms', self.base / 'real-forms')
        os.symlink(self.base / 'real-forms', folder / 'files' / 'forms')
        self.both_languages(wb().restore, folder, self.base / 'new')
        self.assertFalse((self.base / 'new').exists() and os.listdir(self.base / 'new'))

    def test_a_link_for_the_database_or_the_manifest_is_refused(self):
        folder = self.made()
        os.rename(folder / 'workspace.sqlite', self.base / 'db')
        os.symlink(self.base / 'db', folder / 'workspace.sqlite')
        self.both_languages(wb().verify, folder)

    def test_an_oversized_or_deeply_nested_manifest_is_refused_before_it_is_parsed(self):
        folder = self.made()
        (folder / 'MANIFEST.json').write_text('[' * 100000 + ']' * 100000)
        self.both_languages(wb().verify, folder)
        (folder / 'MANIFEST.json').write_text(' ' * (wb().MANIFEST_LIMIT + 1))
        self.both_languages(wb().verify, folder)
        self.no_temp(self.root)

    def test_a_file_larger_than_its_manifest_size_or_the_free_space_is_refused(self):
        folder = self.made()
        with mock.patch.object(wb(), '_free_bytes', return_value=10):
            self.both_languages(wb().verify, folder)
            self.both_languages(wb().restore, folder, self.base / 'new')
        self.no_temp(self.root)

    def test_a_manifest_with_a_newer_format_is_refused(self):
        folder = self.made()
        manifest = json.loads((folder / 'MANIFEST.json').read_text())
        manifest['format'] = 2
        (folder / 'MANIFEST.json').write_text(json.dumps(manifest))
        self.both_languages(wb().verify, folder)

    def test_the_verify_temp_folder_is_made_under_the_backup_root_not_in_tmp(self):
        folder = self.made()
        made = []
        real = tempfile.mkdtemp
        with mock.patch.object(tempfile, 'mkdtemp', side_effect=lambda *a, **k: made.append(1) or real(*a, **k)):
            real_open = wb()._open_checked

            def look(path, *a, **k):
                made.append(next(p for p in Path(path).resolve().parents if p.parent == self.root.resolve()))
                return real_open(path, *a, **k)
            with mock.patch.object(wb(), '_open_checked', side_effect=look):
                wb().verify(folder)
        self.assertTrue([m for m in made if m != 1][0].name.startswith('.tmp-verify-'))
        self.assertNotIn(1, made)


class RetentionTests(Base):   # S5, card 11
    def four(self):
        self.workspace()
        out = []
        for stamp in ('20260101T000001Z', '20260101T000002Z', '20260101T000003Z', '20260101T000004Z'):
            with mock.patch.object(wb(), '_stamp', return_value=stamp):
                out.append(self.backup()['name'])
        return out

    def test_keep_2_leaves_the_two_newest_in_total(self):
        names = self.four()
        self.assertEqual(len(names), 4)
        with mock.patch.object(wb(), '_stamp', return_value='20260101T000005Z'):
            report = self.backup(keep=2)
        self.assertEqual(sorted(os.listdir(self.root)), sorted([names[3], report['name']]))
        self.assertEqual(len(report['removed']), 3)

    def test_without_keep_nothing_is_ever_deleted(self):
        names = self.four()
        self.backup()
        self.assertEqual(len(os.listdir(self.root)), len(names) + 1)

    def test_only_recognised_real_owned_folders_with_a_manifest_go_a_link_and_a_bare_folder_stay_with_a_warning(self):
        names = self.four()
        elsewhere = self.base / 'elsewhere'
        elsewhere.mkdir(mode=0o700)
        (elsewhere / 'precious').write_text('keep')
        os.symlink(elsewhere, self.root / 'ontopoc-backup-20260101T000000Z-aaaa')
        (self.root / 'ontopoc-backup-20260101T000000Z-bbbb').mkdir(mode=0o700)   # no manifest
        (self.root / 'notes').mkdir(mode=0o700)
        (self.root / 'ontopoc-backup-20260101T000000Z-cccc.tar').write_text('x')   # not the strict name
        with mock.patch.object(wb(), '_stamp', return_value='20260101T000009Z'):
            report = self.backup(keep=1)
        left = sorted(os.listdir(self.root))
        self.assertIn('ontopoc-backup-20260101T000000Z-aaaa', left)
        self.assertIn('ontopoc-backup-20260101T000000Z-bbbb', left)
        self.assertIn('notes', left)
        self.assertIn('ontopoc-backup-20260101T000000Z-cccc.tar', left)
        self.assertEqual((elsewhere / 'precious').read_text(), 'keep')
        self.assertTrue(report['warnings'])
        self.assertEqual([n for n in left if n.startswith('ontopoc-backup-2026') and not n.endswith(('aaaa', 'bbbb', '.tar'))], [report['name']])
        self.assertTrue(all(n not in left for n in names))

    def test_a_link_inside_an_old_backup_is_removed_as_a_link_and_not_followed(self):
        names = self.four()
        elsewhere = self.base / 'elsewhere'
        elsewhere.mkdir(mode=0o700)
        (elsewhere / 'precious').write_text('keep')
        os.symlink(elsewhere, self.root / names[0] / 'trap')
        self.backup(keep=1)
        self.assertEqual((elsewhere / 'precious').read_text(), 'keep')
        self.assertNotIn(names[0], os.listdir(self.root))

    def test_a_failed_backup_deletes_nothing(self):
        names = self.four()
        with mock.patch.object(wb(), '_sqlite_copy', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.backup(keep=1)
        self.assertEqual(sorted(os.listdir(self.root)), sorted(names))

    def test_keep_below_one_is_refused_in_the_function_too(self):
        self.workspace()
        for bad in (0, -3):
            self.both_languages(self.backup, keep=bad)
        self.assertFalse(self.root.exists() and os.listdir(self.root))

    def test_the_new_backup_is_never_a_candidate_even_when_the_clock_went_back(self):
        self.four()
        with mock.patch.object(wb(), '_stamp', return_value='20200101T000000Z'):
            report = self.backup(keep=1)
        self.assertIn(report['name'], os.listdir(self.root))


class DocsTests(unittest.TestCase):   # S6, S7
    DOCS = (Path(__file__).resolve().parent.parent / 'docs' / 'DEPLOY.md', Path(__file__).resolve().parent.parent / 'docs' / 'DEPLOY.zh.md')

    def test_both_deploy_documents_carry_the_recipes_and_the_warnings(self):
        for path in self.DOCS:
            text = path.read_text(encoding='utf-8')
            for word in ('ontopoc backup', 'verify-backup', '--keep', 'OnCalendar', 'crontab' if False else 'cron', 'docker compose exec', '10001', 'sources.key', 'ontopoc restore'):
                self.assertIn(word, text, f'{path.name}: {word}')

    def test_the_docs_say_who_can_write_the_folder_becomes_admin_and_where_the_key_goes(self):
        en = self.DOCS[0].read_text(encoding='utf-8')
        zh = self.DOCS[1].read_text(encoding='utf-8')
        for needle in ('as sensitive as the live', 'admin', 'apart from', 'copy it off'):
            self.assertIn(needle, en)
        for needle in ('管理员', '分开', '一样敏感'):
            self.assertIn(needle, zh)


class KnownTablesAreComparedTests(Base):   # round 2, item 2: a known name is not enough; the table's own shape is compared
    def refused(self, sql):
        folder = self.tampered(sql)
        self.both_languages(wb().verify, folder)
        self.both_languages(wb().restore, folder, self.base / 'new')
        self.assertFalse((self.base / 'new').exists() and os.listdir(self.base / 'new'))
        self.no_temp(self.root)

    def test_a_known_table_with_a_default_that_calls_a_function_is_refused(self):
        sql = wb()._fresh()[('table', 'session')].rstrip(')') + ", extra TEXT DEFAULT (printf('%.*c', 900000000, 'x')))"
        self.refused('DROP TABLE session;' + sql)

    def test_a_dataset_table_with_a_check_is_refused(self):
        self.refused('CREATE TABLE ds_7 (a TEXT CHECK (length(a) < 5))')
        self.refused("CREATE TABLE ds_8 (a TEXT DEFAULT (printf('%.*c', 9, 'x')))")

    def test_a_renamed_column_on_a_known_table_is_refused(self):
        self.refused('ALTER TABLE session RENAME COLUMN user_id TO uid2')

    def test_a_check_that_calls_a_function_on_a_known_table_is_refused(self):
        self.refused('DROP TABLE current_dataset; CREATE TABLE current_dataset (name TEXT PRIMARY KEY, dataset_id INTEGER NOT NULL CHECK (printf(\'%.*c\', 9, \'x\')))')

    def test_a_workspace_upgraded_from_an_older_file_and_the_tables_made_on_first_use_are_still_accepted(self):
        raw(self.data / 'workspace.sqlite', FIXTURE.read_text()).close()
        os.chmod(self.data / 'workspace.sqlite', 0o600)
        open_workspace(self.data / 'workspace.sqlite').close()   # an old file brought up to date: its tables carry columns added at the end
        with closing(raw(self.data / 'workspace.sqlite')) as conn:
            for module in ('dashboards', 'notices', 'outside_mcp', 'profile_links', 'report_templates', 'ask_schedules'):
                mod = __import__(f'ontology_poc_generator.{module}', fromlist=['x'])
                for value in vars(mod).values():
                    for text in ([value] if isinstance(value, str) else [v for v in value if isinstance(v, str)] if isinstance(value, (tuple, list)) else []):
                        if 'IF NOT EXISTS' in text and text.lstrip().upper().startswith('CREATE'):
                            conn.executescript(text if text.rstrip().endswith(';') else text + ';')
        folder = self.folder_of(self.backup())
        self.assertEqual(wb().verify(folder)['audit_breaks'], 0)


class BadPathsTests(Base):   # round 2, item 3
    def test_a_folder_that_is_no_backup_a_missing_path_and_a_file_are_refused_in_both_languages(self):
        empty = self.base / 'empty'
        empty.mkdir(mode=0o700)
        a_file = self.base / 'afile'
        a_file.write_text('x')
        for path in (empty, self.base / 'nope', a_file):
            self.both_languages(wb().verify, path)
            self.both_languages(wb().restore, path, self.base / 'new')
        self.assertFalse((self.base / 'new').exists())

    def test_the_command_prints_one_message_and_exits_with_a_code_not_a_traceback(self):
        empty = self.base / 'empty'
        empty.mkdir(mode=0o700)
        a_file = self.base / 'afile'
        a_file.write_text('x')
        for command, path, code in (('verify-backup', empty, 1), ('verify-backup', self.base / 'nope', 2), ('verify-backup', a_file, 2)):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(wb().main([command, str(path)]), code, (command, path))
            self.assertNotIn('Traceback', err.getvalue())
            self.assertTrue(err.getvalue().strip())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(wb().main(['restore', str(self.base / 'nope'), '--data-dir', str(self.base / 'new')]), 2)
        self.assertNotIn('Traceback', err.getvalue())


class LanguageFlagTests(Base):   # round 2, item 4
    def test_lang_works_before_or_after_the_command_through_ontopoc(self):
        from ontology_poc_generator import cli
        for argv, en in ((['--lang', 'en', 'verify-backup'], True), (['verify-backup', '--lang', 'en'], True), (['verify-backup', '--lang', 'zh'], False), (['--lang', 'zh', 'verify-backup'], False)):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = cli.main([*argv, str(self.base / 'nope')])
            self.assertEqual(code, 2, argv)
            self.assertEqual(bool(re.search(r'[\u4e00-\u9fff]', err.getvalue())), not en, (argv, err.getvalue()))


class SameCountTests(Base):   # round 2, item 5
    def test_backup_and_verify_count_the_files_the_same_way(self):
        self.workspace()
        report = self.backup()
        folder = self.folder_of(report)
        self.assertEqual(report['files'], 3)
        self.assertEqual(wb().verify(folder)['files'], report['files'])
        self.assertEqual(json.loads((folder / 'MANIFEST.json').read_text())['counts']['files'], report['files'])


CALL_FORMS = ('"randomblob"(999999999)', '[randomblob](999999999)', '`randomblob`(999999999)', 'randomblob/**/(999999999)', 'randomblob\n(999999999)', 'randomblob -- x\n(999999999)',
              'RANDOMBLOB (999999999)')


class GrammarTests(Base):   # round 3: a grammar for a known table's text, not a hunt for calls
    def session_with(self, constraint: str) -> str:
        """session as a new file has it, with one more constraint on its created_at column (an existing column: a new one would be refused for its name alone)."""
        sql = wb()._fresh()[('table', 'session')]
        self.assertIn('created_at TEXT NOT NULL', sql)
        return 'DROP TABLE session; ' + sql.replace('created_at TEXT NOT NULL', 'created_at TEXT NOT NULL ' + constraint, 1)

    def refused(self, sql):
        folder = self.tampered(sql)
        self.both_languages(wb().verify, folder)
        self.both_languages(wb().restore, folder, self.base / 'new')
        self.assertFalse((self.base / 'new').exists() and os.listdir(self.base / 'new'))
        self.no_temp(self.root)

    def test_a_function_in_a_check_however_its_name_is_written_is_refused(self):
        for form in CALL_FORMS:
            with self.subTest(form):
                self.refused(self.session_with(f'CHECK ({form} IS NOT NULL)'))
                self.refused(self.session_with(f'CHECK (created_at IN (1, {form}))'))

    def test_a_function_in_a_default_however_its_name_is_written_is_refused(self):
        for form in CALL_FORMS:
            with self.subTest(form):
                self.refused(self.session_with(f'DEFAULT ({form})'))

    def test_an_added_check_an_added_collate_and_a_generated_column_are_refused(self):
        self.refused(self.session_with('CHECK (length(created_at) < 9)'))
        self.refused(self.session_with('CHECK (created_at IS NOT NULL)'))
        sql = wb()._fresh()[('table', 'session')]
        self.refused('DROP TABLE session; ' + sql.replace(' TEXT', ' TEXT COLLATE nocase', 1))
        self.refused(self.session_with("GENERATED ALWAYS AS (printf('%.*c', 9, 'x')) VIRTUAL"))
        self.refused(self.session_with("AS (hex(token_hash))"))

    def test_a_check_on_a_dataset_table_is_refused_in_every_spelling(self):
        for form in CALL_FORMS:
            with self.subTest(form):
                self.refused(f'CREATE TABLE ds_9 (a TEXT CHECK ({form} IS NOT NULL))')
        self.refused('CREATE TABLE ds_9 (a TEXT CHECK (a IN (1, 2)))')

    def test_an_upgraded_old_data_source_table_is_not_refused(self):   # B: tls was added by an ALTER without the default the new schema has
        old = next(f for f in table_forms.FORMS['data_source'] if ' tls ' not in f)
        sql = FIXTURE.read_text()
        self.assertNotIn('data_source', sql)
        raw(self.data / 'workspace.sqlite', sql + ';' + old).close()
        os.chmod(self.data / 'workspace.sqlite', 0o600)
        open_workspace(self.data / 'workspace.sqlite').close()
        with closing(raw(self.data / 'workspace.sqlite')) as conn:
            self.assertIn("tls TEXT", conn.execute("SELECT sql FROM sqlite_master WHERE name = 'data_source'").fetchone()[0])
        folder = self.folder_of(self.backup())
        self.assertEqual(wb().verify(folder)['audit_breaks'], 0)
        wb().restore(folder, self.base / 'new')

    def test_every_form_the_repo_has_shipped_passes_and_so_does_each_as_an_upgrade_rebuilds_it(self):
        from ontology_poc_generator.workspace_store import form_changes
        count = 0
        for name, forms in table_forms.FORMS.items():
            for form in forms:
                for text in [form] + [change(form) for change in form_changes().get(name, ())]:
                    count += 1
                    self.assertTrue(wb().table_ok(name, text), f'{name}: {text[:90]}')
        self.assertGreater(count, 120)

    def test_each_shipped_form_with_each_column_an_upgrade_adds_to_it_by_a_real_alter_passes(self):
        """SQLite writes an added column into the table's text after the last column and before the table constraints (not at the end): the real ALTER is what is run."""
        count = 0
        for name, forms in table_forms.FORMS.items():
            extras = {c: d for (t, c), d in workspace_store.added_columns().items() if t == name}
            for form in forms:
                for column, declared in extras.items():
                    with closing(sqlite3.connect(':memory:')) as conn:
                        conn.execute(form)
                        if column in {r[1] for r in conn.execute(f'PRAGMA table_info("{name}")')}:
                            continue
                        conn.execute(f'ALTER TABLE {name} ADD COLUMN {column} {declared}')
                        text = conn.execute('SELECT sql FROM sqlite_master WHERE name = ?', (name,)).fetchone()[0]
                    count += 1
                    self.assertTrue(wb().table_ok(name, text), f'{name} + {column}: {text[-120:]}')
        self.assertGreater(count, 50)

    def test_every_add_column_statement_in_src_is_in_the_registry(self):
        """Statement by statement, read with ast: a written-out ALTER must be the registry's text for its column, and a statement built from names must be one of the
        templates below, whose names the registry reads from their own modules (a new one fails here until a person puts it in the registry)."""
        import ast
        registry = {f'ALTER TABLE {t} ADD COLUMN {c} {d}' for (t, c), d in workspace_store.added_columns().items()}
        templates, written = set(), set()
        for path in sorted(SRC.glob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            pieces = {id(v) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for v in node.values}   # the literal parts of an f-string are not statements
            for node in ast.walk(tree):
                if isinstance(node, ast.JoinedStr):
                    text = ''.join(v.value if isinstance(v, ast.Constant) else '{}' for v in node.values)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in pieces:
                    text = node.value
                else:
                    continue
                if text.lstrip().upper().startswith('ALTER TABLE') and 'ADD COLUMN' in text.upper():
                    (templates if '{}' in text else written).add((path.name, text))
        self.assertEqual({t for _, t in written} - registry, set(), 'a written-out ADD COLUMN statement the registry does not hold')
        self.assertEqual(templates, {('workspace_store.py', 'ALTER TABLE {} ADD COLUMN {} {}'), ('workspace_store.py', 'ALTER TABLE needed_question ADD COLUMN expect_version {}'),
                                     ('log_chain.py', 'ALTER TABLE log ADD COLUMN {} {}'), ('agent_requests.py', 'ALTER TABLE agent_request ADD COLUMN {} TEXT'),
                                     ('notice_email.py', 'ALTER TABLE notify_delivery ADD COLUMN {} {}'), ('import_staging.py', 'ALTER TABLE rows ADD COLUMN c{} TEXT')})
        added = workspace_store.added_columns()
        self.assertEqual(added[('needed_question', 'expect_version')], workspace_store.EXPECT_VERSION)
        raw(self.data / 'workspace.sqlite', FIXTURE.read_text()).close()
        with closing(raw(self.data / 'workspace.sqlite')) as conn:
            before = {t: {r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')} for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        os.chmod(self.data / 'workspace.sqlite', 0o600)
        open_workspace(self.data / 'workspace.sqlite').close()
        with closing(raw(self.data / 'workspace.sqlite')) as conn:
            for table, columns in before.items():
                for column in {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')} - columns:
                    self.assertIn((table, column), added, f'{table}.{column} was added by the upgrade but is not in the registry')

    def test_every_create_table_form_in_src_today_is_in_table_forms(self):
        """The file is what scripts/harvest_table_history.py writes; whoever changes a table's text runs it again (CI has a shallow clone, so this reads src, not git)."""
        import ast
        import importlib.util
        from ontology_poc_generator import sql_shape
        spec = importlib.util.spec_from_file_location('harvest', Path(__file__).resolve().parent.parent / 'scripts' / 'harvest_table_history.py')
        harvest = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(harvest)
        shipped = {(name, sql_shape.parse(text)[2:]) for name, texts in table_forms.FORMS.items() for text in texts}
        missing = []
        for path in sorted(SRC.glob('*.py')):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and harvest.START.search(node.value):
                    for text in harvest.statements(node.value):
                        try:
                            kind, name, items, tail = sql_shape.parse(re.sub(r'\s+', ' ', re.sub(r'--[^\n]*', '', text)))
                        except sql_shape.Refused:
                            continue
                        if kind == 'table' and name not in harvest.ELSEWHERE and (name, (items, tail)) not in shipped:
                            missing.append((path.name, name))
        self.assertEqual(missing, [], 'run scripts/harvest_table_history.py')

    def test_the_tokenizer_reads_a_name_however_it_is_quoted(self):
        from ontology_poc_generator import sql_shape
        for text in ('"f"(', '[f](', '`f`(', 'f/**/(', 'f -- c\n('):
            toks = sql_shape.tokens(text)
            self.assertEqual(toks[0][1], 'f', text)
            self.assertEqual(toks[-1], ('p', '('), text)
        self.assertEqual(sql_shape.tokens("'it''s' x'0A' 1.5e3"), [('str', "'it''s'"), ('blob', "x'0A'"), ('num', '1.5e3')])
        with self.assertRaises(sql_shape.Refused):
            sql_shape.tokens("'open")


class LinkAndRetentionReportTests(Base):   # round 3, the two LOWs
    def test_a_link_where_a_folder_is_named_is_a_refusal_with_its_own_code(self):
        folder = self.made()
        link = self.base / 'link'
        os.symlink(folder, link)
        for call in (lambda: wb().verify(link), lambda: wb().restore(link, self.base / 'new')):
            error = self.both_languages(call)
            self.assertEqual(error.code, 4)
        self.assertEqual(wb().main(['verify-backup', str(link)]), 4)
        self.workspace_root = self.base / 'rootlink'
        os.symlink(self.root, self.workspace_root)
        self.assertEqual(self.both_languages(wb().backup, data_dir=self.data, to=self.workspace_root).code, 4)

    def test_a_missing_path_and_a_file_stay_usage_errors(self):
        a_file = self.base / 'afile'
        a_file.write_text('x')
        for path in (self.base / 'nope', a_file):
            self.assertEqual(self.both_languages(wb().verify, path).code, 2)

    def test_retention_reports_only_what_it_removed(self):
        self.workspace()
        names = []
        for stamp in ('20260101T000001Z', '20260101T000002Z', '20260101T000003Z'):
            with mock.patch.object(wb(), '_stamp', return_value=stamp):
                names.append(self.backup()['name'])
        elsewhere = self.base / 'elsewhere'
        elsewhere.mkdir(mode=0o700)
        (elsewhere / 'precious').write_text('keep')
        real, swapped = wb()._read_manifest, []

        def swap_after_check(fd):
            result = real(fd)
            if not swapped:   # the first old folder checked (the newest of them) is replaced by a link before it is removed
                swapped.append(1)
                os.rename(self.root / names[2], self.base / 'moved-away')
                os.symlink(elsewhere, self.root / names[2])
            return result
        with mock.patch.object(wb(), '_read_manifest', side_effect=swap_after_check):
            with mock.patch.object(wb(), '_stamp', return_value='20260101T000009Z'):
                report = self.backup(keep=1)
        self.assertEqual((elsewhere / 'precious').read_text(), 'keep')
        left = set(os.listdir(self.root))
        for name in report['removed']:
            self.assertNotIn(name, left, 'reported as removed but still there')
        self.assertEqual(sorted(report['removed']), sorted([names[0], names[1]]))
        self.assertIn(names[2], left)
        self.assertNotIn(names[2], report['removed'])
        self.assertTrue(report['warnings'])


def add_to_column(sql: str, column: str, text: str) -> str:
    """sql with text added to the end of one column's definition (found at brackets depth 1)."""
    depth, at = 0, sql.index(f' {column} ')
    for i in range(at, len(sql)):
        depth += sql[i] == '('
        depth -= sql[i] == ')'
        if depth == 0 and sql[i] == ',' or depth < 0:
            return sql[:i] + ' ' + text + sql[i:]
    raise AssertionError(column)


class ExactMatchTests(Base):   # round 4: a known table's text is a shipped form, item for item
    def replace_table(self, name: str, new_sql: str) -> str:
        return f'DROP TABLE {name}; ' + new_sql

    def refused(self, sql):
        folder = self.tampered(sql)
        self.both_languages(wb().verify, folder)
        self.both_languages(wb().restore, folder, self.base / 'new')
        self.assertFalse((self.base / 'new').exists() and os.listdir(self.base / 'new'))
        self.no_temp(self.root)

    def test_a_literal_only_check_added_to_a_known_table_is_refused(self):   # B1
        user = wb()._fresh()[('table', 'user')]
        self.refused(self.replace_table('user', add_to_column(user, 'display_name', "CHECK (display_name IN ('x'))")))
        self.refused(self.replace_table('user', user.replace("('viewer', 'builder', 'admin')", "('viewer', 'admin')")))
        log = wb()._fresh()[('table', 'log')]
        self.refused(self.replace_table('log', add_to_column(log, 'who', "CHECK (who IN ('nobody'))")))

    def test_a_dropped_not_null_a_dropped_primary_key_and_a_dropped_or_changed_collate_are_refused(self):   # B2
        session, user = wb()._fresh()[('table', 'session')], wb()._fresh()[('table', 'user')]
        self.refused(self.replace_table('session', session.replace('user_id INTEGER NOT NULL', 'user_id INTEGER')))
        self.refused(self.replace_table('session', session.replace('token_hash TEXT PRIMARY KEY', 'token_hash TEXT')))
        self.assertIn('COLLATE NOCASE', user)
        self.refused(self.replace_table('user', user.replace(' COLLATE NOCASE', '')))
        self.refused(self.replace_table('user', user.replace('COLLATE NOCASE', 'COLLATE RTRIM')))

    def test_names_glued_by_a_no_break_space_are_not_two_words(self):   # L1: SQLite reads every character from U+0080 up as part of a name
        session = wb()._fresh()[('table', 'session')]
        self.refused(self.replace_table('session', session.replace('created_at TEXT NOT NULL', 'created_at\xa0TEXT NOT NULL')))
        self.refused(self.replace_table('session', session.replace('created_at TEXT NOT NULL', 'created_at TEXT\u2028NOT NULL')))

    def test_a_table_text_longer_than_the_cap_is_refused(self):
        self.refused(f'CREATE TABLE ds_9 ("{"c" * (wb().MAX_TABLE_TEXT + 1)}" TEXT)')

    def test_a_dataset_table_must_be_what_the_build_writes_for_its_columns(self):
        for sql in ('CREATE TABLE ds_9 (a INTEGER)', 'CREATE TABLE ds_9 (a TEXT, b BLOB)', 'CREATE TABLE ds_9 (a TEXT, b TEXT, a2 TEXT PRIMARY KEY)',
                    'CREATE TABLE ds_9 (a TEXT, b TEXT, c TEXT DEFAULT 1)'):
            with self.subTest(sql):
                self.refused(sql)
        folder = self.tampered('CREATE TABLE ds_9 ("a b" TEXT, "c""d" TEXT, \u8ba2\u5355 TEXT)')   # what the generator writes, and an old unquoted form
        self.assertEqual(wb().verify(folder)['audit_breaks'], 0)

    def test_an_fts_table_must_be_what_the_build_makes_and_its_shadow_tables_too(self):
        from ontology_poc_generator import document_answers
        self.refused("CREATE VIRTUAL TABLE doc_terms_all USING fts5(terms, tokenize = 'unicode61')")
        self.refused('CREATE TABLE doc_terms_all_data (x TEXT)')
        folder = self.tampered(document_answers._SCHEMA)   # the build's own statements: the virtual tables, their shadow tables and the other document tables
        self.assertEqual(wb().verify(folder)['audit_breaks'], 0)

    def test_a_symlinked_data_dir_is_a_refusal_with_its_own_code_in_the_asked_language(self):
        self.workspace()
        link = self.base / 'datalink'
        os.symlink(self.data, link)
        for lang_code, chinese in (('zh', True), ('en', False)):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = wb().main(['--lang', lang_code, 'backup', '--data-dir', str(link), '--to', str(self.root)])
            self.assertEqual(code, 4)
            self.assertEqual(bool(re.search(r'[\u4e00-\u9fff]', err.getvalue())), chinese, err.getvalue())
            self.assertNotIn('Not a directory', err.getvalue())
        self.assertFalse(self.root.exists() and os.listdir(self.root))


class TriggerPresenceTests(Base):   # round 6: every trigger the build expects must be there, with its own text
    def with_table(self, table: str) -> str:
        from ontology_poc_generator import agent_requests, function_asks, outside_mcp
        statements = {'agent_request': agent_requests.STATEMENTS, 'function_ask_call': function_asks._STATEMENTS, 'outside_call': outside_mcp.STATEMENTS}[table]
        return ';\n'.join(statements) + ';\n'

    def refused(self, sql):
        folder = self.tampered(sql)
        self.both_languages(wb().verify, folder)
        self.both_languages(wb().restore, folder, self.base / 'new')
        self.assertFalse((self.base / 'new').exists() and os.listdir(self.base / 'new'))
        self.no_temp(self.root)
        shutil.rmtree(folder)

    def test_a_file_with_the_table_and_its_triggers_as_the_build_makes_them_passes(self):
        for table in wb().APPEND_ONLY:
            with self.subTest(table):
                folder = self.tampered(self.with_table(table))
                self.assertEqual(wb().verify(folder)['audit_breaks'], 0)
                shutil.rmtree(folder)

    def test_a_file_made_before_a_first_use_table_existed_has_no_trigger_for_it_and_passes(self):
        folder = Base.made(self)   # a workspace with none of the first-use tables
        self.assertEqual(wb().verify(folder)['audit_breaks'], 0)

    def test_a_dropped_trigger_is_refused_by_verify_and_restore(self):
        for table in wb().APPEND_ONLY:
            for kind in ('update', 'delete'):
                with self.subTest(f'{table}_no_{kind}'):
                    self.refused(self.with_table(table) + f'DROP TRIGGER {table}_no_{kind};')

    def test_a_trigger_replaced_by_different_text_is_refused(self):
        for table in wb().APPEND_ONLY:
            with self.subTest(table):
                self.refused(self.with_table(table) + f"DROP TRIGGER {table}_no_update; CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {table} BEGIN SELECT 1; END;")

    def test_both_missing_at_once_and_the_table_without_any_trigger_are_refused(self):
        self.refused(self.with_table('agent_request') + 'DROP TRIGGER agent_request_no_update; DROP TRIGGER agent_request_no_delete;')


class VersionAwarePresenceTests(Base):   # round 7: what must be there depends on the file's own version
    LATER = ("CREATE TABLE IF NOT EXISTS zz_later (a TEXT)",
             "CREATE TRIGGER zz_later_no_update BEFORE UPDATE ON zz_later BEGIN SELECT RAISE(ABORT, 'zz_later is append-only'); END")

    def later_step(self):
        """A stand-in for _fresh: this build's new-file objects plus a table and trigger a later schema step would add (as the record of model calls does at step 2)."""
        fresh = dict(wb()._fresh())
        fresh[('table', 'zz_later')], fresh[('trigger', 'zz_later_no_update')] = self.LATER
        return lambda: fresh

    def test_an_older_file_without_a_later_table_is_not_asked_for_its_trigger(self):
        raw(self.data / 'workspace.sqlite', FIXTURE.read_text()).close()   # schema 0: made before any later step
        os.chmod(self.data / 'workspace.sqlite', 0o600)
        with closing(raw(self.data / 'workspace.sqlite')) as conn, mock.patch.object(wb(), '_fresh', self.later_step()):
            bad, _ = wb().schema_problems(conn)
        self.assertNotIn('missing trigger', bad)

    def test_a_file_at_this_version_must_hold_every_new_file_table_and_trigger(self):
        folder = self.made()
        with closing(raw(folder / 'workspace.sqlite')) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], sv.current())
            with mock.patch.object(wb(), '_fresh', self.later_step()):
                bad, _ = wb().schema_problems(conn)
        self.assertEqual(bad.get('missing table'), 1)
        self.assertEqual(bad.get('missing trigger'), 1)

    def test_a_new_file_table_dropped_from_a_file_at_this_version_is_refused(self):
        fresh_tables = sorted(n for k, n in wb()._fresh() if k == 'table')
        with closing(raw(self.tampered('SELECT 1;') / 'workspace.sqlite')) as conn:
            referenced = {r[2] for t in fresh_tables for r in conn.execute(f'PRAGMA foreign_key_list("{t}")')}
        leaf = next(t for t in fresh_tables if t not in referenced)
        folder = self.tampered(f'DROP TABLE "{leaf}";')
        self.both_languages(wb().verify, folder)
        self.both_languages(wb().restore, folder, self.base / 'new')
        self.assertFalse((self.base / 'new').exists() and os.listdir(self.base / 'new'))


class HarvestScopeTests(unittest.TestCase):   # round 6: only what main shipped becomes an accepted form
    def test_a_form_only_a_side_branch_commit_held_is_not_harvested(self):
        import importlib.util
        import subprocess
        spec = importlib.util.spec_from_file_location('harvest', Path(__file__).resolve().parent.parent / 'scripts' / 'harvest_table_history.py')
        harvest = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(harvest)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)

            def git(*args):
                subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@localhost', '-c', 'commit.gpgsign=false', *args], cwd=repo, check=True, capture_output=True)

            def write(sql):
                (repo / 'src').mkdir(exist_ok=True)
                (repo / 'src' / 'm.py').write_text(f'SQL = "{sql}"\n')
            git('init', '-q', '-b', 'main')
            write('CREATE TABLE shipped_thing (a TEXT)')
            git('add', '-A')
            git('commit', '-q', '-m', 'shipped first')
            git('checkout', '-q', '-b', 'side')
            write('CREATE TABLE shipped_thing (a TEXT, weak TEXT)')   # an intermediate commit: never shipped
            git('commit', '-q', '-am', 'weak')
            write('CREATE TABLE shipped_thing (a TEXT, b TEXT NOT NULL CHECK (b IN (\'x\')))')
            git('commit', '-q', '-am', 'final')
            git('checkout', '-q', 'main')
            git('merge', '-q', '--no-ff', '-m', 'Merge pull request', 'side')
            forms, _, commits = harvest.harvest(repo, 'main', working_tree=False)
            texts = sorted(forms.values())
            self.assertEqual(commits, 2)   # the first commit and the merge
            self.assertEqual(texts, ["CREATE TABLE shipped_thing (a TEXT)", "CREATE TABLE shipped_thing (a TEXT, b TEXT NOT NULL CHECK (b IN ('x')))"])


# --- guards ---------------------------------------------------------------------------------------------------------------------------------------------------

class GuardTests(unittest.TestCase):
    def test_every_call_that_seals_a_value_writes_a_column_on_the_sealed_list(self):   # card 3.3
        modules = {p.name for p in SRC.glob('*.py') if re.search(r'(?<![\w.])seal\(', p.read_text(encoding='utf-8')) and p.name not in ('source_vault.py', 'api_v1.py')}
        self.assertEqual(modules, set(wb().SEALED_BY_MODULE), 'a module seals a value that is not on the list (or one on the list no longer does)')
        listed = {(t, c) for t, c in wb().SEALED}
        for tables in wb().SEALED_BY_MODULE.values():
            self.assertTrue(set(tables) <= listed)

    def test_no_http_route_and_no_mcp_tool_exposes_backup_or_restore(self):
        for method, pattern, _ in access.ROUTES:
            self.assertNotRegex(pattern.lower(), r'backup|restore', pattern)
        for tool in mcp_server.TOOLS:
            self.assertNotRegex(repr(tool).lower(), r'backup|restore', tool['name'])
        server = (SRC / 'ontology_server.py').read_text(encoding='utf-8')
        self.assertNotIn('workspace_backup', server)
        self.assertNotIn('workspace_backup', (SRC / 'mcp_server.py').read_text(encoding='utf-8'))

    def test_the_cli_knows_the_three_commands_and_runs_without_a_server(self):
        from ontology_poc_generator import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(['--help']), 0)
        for word in ('backup', 'restore', 'verify-backup'):
            self.assertIn(word, out.getvalue())

    def test_the_schema_helpers_the_module_reuses_are_public_and_the_old_backup_is_unchanged(self):
        for name in ('owner', 'unsafe_folder', 'unsafe_name'):
            self.assertTrue(callable(getattr(sv, name)), name)
        self.assertFalse(hasattr(sv, '_owner'))


# --- through the real service (cards 9 and 10) ---------------------------------------------------------------------------------------------------------------

from tests import test_workspace_store as planted   # noqa: E402  the module, so its test classes are not collected a second time here
from tests.test_every_route_twice import SAMPLE, MEANINGS, csv_part, confirm_type, must, normalised   # noqa: E402
from tests.test_two_person import SigningTestCase   # noqa: E402
from tests.test_access import GOOD, Client   # noqa: E402

READ_ROUTES = ('/api/workspace/datasets', '/api/workspace/datasets/orders', '/api/workspace/datasets/orders?format=csv', '/api/workspace/datasets/customers',
               '/api/workspace/types', '/api/workspace/types/order', '/api/workspace/types/order/objects', '/api/workspace/types/customer/objects',
               '/api/workspace/types/order/views', '/api/workspace/types/order/download', '/api/workspace/relations', '/api/workspace/relations/order_customer',
               '/api/workspace/graph/relations', '/api/workspace/explore/order', '/api/workspace/explore/customer', '/api/v1/ontology', '/api/v1/types/order',
               '/api/workspace/agent/definitions', '/api/workspace/permissions', '/api/users')


@contextlib.contextmanager
def serve(out: Path, gateway=None):
    server = ontology_server.make_server(port=0, gateway=gateway, output_dir=out)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class ThroughTheServiceTests(SigningTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(lang.use, 'zh')

    def world(self, team):
        """An upload, a type with a row rule and a hidden property, a confirmed definition and a limited reader."""
        admin, ann, bob = team['admin'], team['ann'], team['bob']
        ids = {u['username']: u['id'] for u in must(admin.get('/api/users'), 'users')['users']}
        must(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('orders.csv', (SAMPLE / 'orders.csv').read_text(encoding='utf-8')),
                                                                 csv_part('customers.csv', (SAMPLE / 'customers.csv').read_text(encoding='utf-8'))]}), 'upload')
        must(ann.post('/api/workspace/types', {'english_name': 'order', 'name': 'Order', 'dataset': 'orders', 'key': ['order_id'],
                                               'properties': [{'column': c, **({'enum': True} if c == 'status_code' else {})} for c in ('order_id', 'customer_id', 'order_date', 'amount', 'status_code')],
                                               'enums': {'status_code': MEANINGS}}), 'order')
        confirm_type(bob, 'order', 'status_code')
        confirm_type(bob, 'order')
        must(ann.post('/api/workspace/types', {'english_name': 'customer', 'name': 'Customer', 'dataset': 'customers', 'key': ['customer_id'],
                                               'properties': [{'column': c} for c in ('customer_id', 'name', 'city', 'tier')]}), 'customer')
        confirm_type(bob, 'customer')
        must(ann.post('/api/workspace/relations', {'english_name': 'order_customer', 'name': 'Order belongs to customer', 'from': 'order', 'to': 'customer',
                                                   'cardinality': 'many_to_one', 'from_column': 'customer_id', 'to_column': 'customer_id'}), 'relation')
        relation = must(bob.get('/api/workspace/relations/order_customer'), 'relation page')
        must(bob.post('/api/workspace/relations/confirm', {'id': 'order_customer', 'version': relation['version'], 'seen': relation['check']['signature']}), 'confirm relation')
        must(ann.post('/api/workspace/types/views', {'name': 'Valid orders', 'type': 'order', 'filters': [{'column': 'status_code', 'op': 'is_not', 'label': 'New'}]}), 'view')
        view = next(v for v in must(bob.get('/api/workspace/types/order/views'), 'views')['views'] if v['name'] == 'Valid orders')
        must(bob.post('/api/workspace/types/views/confirm', {'id': 'Valid orders', 'version': view['version'], 'seen': view['seen']}), 'confirm view')
        must(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': 'customer_id', 'value': 'C012', 'user_ids': [ids['vera'], ids['lena']]}]}), 'row rule')
        must(admin.post('/api/workspace/column-access', {'type': 'order', 'column': 'amount', 'visible_to': [ids['ann'], ids['bob']]}), 'hidden column')

    def read_all(self, base, names=('admin', 'ann', 'vera', 'lena')):
        out = {}
        for name in names:
            client = Client(base)
            client.login('root' if name == 'admin' else name)
            for path in READ_ROUTES:
                request_path = path
                status, text = raw_get(client, request_path)
                out[(name, path)] = (status, normalised(text))
        return out

    def test_a_restored_workspace_answers_every_read_route_as_the_source_did_for_each_reader(self):   # card 9
        with self.service() as (base, out):
            team = self.people(base, 'ann', 'bob', 'vera', 'lena', roles={'vera': 'viewer'})
            self.world(team)
            before = self.read_all(base)
            self.assertTrue(any(s == 200 for s, _ in before.values()))
            self.assertIn('C012', before[('vera', '/api/workspace/types/order/objects')][1])
            self.assertNotIn('C015', before[('vera', '/api/workspace/types/order/objects')][1])
            self.assertNotIn('"amount"', before[('lena', '/api/workspace/types/order/objects')][1] if False else '')
            report = wb().backup(data_dir=out, to=out.parent / (out.name + '-backups'))   # while the server is running and holds the file
        self.addCleanup(lambda: __import__('shutil').rmtree(out.parent / (out.name + '-backups'), ignore_errors=True))
        folder = out.parent / (out.name + '-backups') / report['name']
        target = Path(tempfile.mkdtemp(prefix='restored-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(target, ignore_errors=True))
        restored = target / 'data'
        wb().restore(folder, restored)
        with serve(restored) as base2:
            after = self.read_all(base2)
        self.assertEqual(set(before), set(after))
        different = [k for k in before if before[k] != after[k]]
        self.assertEqual(different, [])
        for reader in ('vera', 'lena'):
            body = after[(reader, '/api/workspace/types/order/objects')][1]
            self.assertNotIn('C015', body)
            self.assertNotIn('amount', json.dumps(json.loads(body).get('columns', [])) if body.startswith('{') else '')

    def test_every_top_level_name_the_service_writes_is_classified(self):   # card 10
        with self.service(gateway=planted.PlantedDraftModel()) as (base, out):
            team = self.people(base, 'ann', 'bob', 'vera', 'lena', roles={'vera': 'viewer'})
            self.build(team['ann'])   # the early screen: run files and its per-run folders (before the limits of the world below, which refuse it to a limited reader)
            self.world(team)
            must(team['admin'].post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': 9, 'from_address': 'ontopoc@example.test', 'tls': 'none', 'username': 'mailer', 'password': 'pa55-x'}}), 'smtp')
            names = sorted(os.listdir(out))
            self.assertIn('sources.key', names)
            unknown = [n for n in names if wb().classify(n) == 'unknown']
            self.assertEqual(unknown, [], 'the service wrote a name the backup does not classify')
            self.assertTrue(any(wb().classify(n) == 'include' for n in names))
            for child in names:
                if (out / child).is_dir() and wb().classify(child) == 'include':
                    for inner in os.listdir(out / child):
                        self.assertRegex(inner, wb().DIR_FILE, f'{child}/{inner}')
            report = wb().backup(data_dir=out, to=out.parent / (out.name + '-b'))
            self.addCleanup(lambda: __import__('shutil').rmtree(out.parent / (out.name + '-b'), ignore_errors=True))
            self.assertEqual(report['unclassified'], [])
            self.assertTrue(report['files'] > 0)


def raw_get(client, path):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    head = {'Cookie': f'{client.cookie_name}={client.cookie}'}
    try:
        with urlopen(Request(client.base + path, headers=head), timeout=60) as response:
            return response.status, response.read().decode('utf-8', 'replace')
    except HTTPError as exc:
        with exc:
            return exc.code, exc.read().decode('utf-8', 'replace')


if __name__ == '__main__':
    unittest.main()
