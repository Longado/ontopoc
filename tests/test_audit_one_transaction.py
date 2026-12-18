"""A security-relevant change and its audit line are saved together or not at all.

Each site below makes the log append fail (the way a lock wait timeout or a crash would: `database is locked`) and asserts that the change did not persist,
that the error reaches the caller, and that the normal path still writes both. A caller that already holds a transaction keeps it: the function joins it and
leaves commit and rollback to the caller.

Sites: accounts (set_role, revoke_any_token, create_token, set_disabled, create_user, reset_password), workspace_sources (create, update, delete, REST create and
update). The approval of an object action is checked as well: it already was one write, and stays one."""
import shutil
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from ontology_poc_generator import accounts, log_chain, object_actions, source_connect, workspace_sources
from ontology_poc_generator.accounts import AccountError
from ontology_poc_generator.workspace_store import current_dataset, import_records, open_workspace, records_sha256
from tests import test_action_chains as chains
from tests.test_accounts import GOOD, AccountTestCase
from tests.test_derived_properties import DerivedTestCase
from tests.test_pipeline_output_contract import ContractCase, rows_of, spec_of
from tests.test_sources import COLUMNS, FakeDb, orders

LOCKED = sqlite3.OperationalError('database is locked')


def failing_append(only: str | None = None):
    """The log's append raises 'database is locked' (for the lines of one change, or for every line)."""
    real = log_chain.append

    def append(conn, time, who, element_id, change, *rest, **more):
        if only is None or change == only:
            raise LOCKED
        return real(conn, time, who, element_id, change, *rest, **more)
    return mock.patch.object(log_chain, 'append', side_effect=append)


def lines(conn, change: str) -> int:
    return conn.execute('SELECT COUNT(*) FROM log WHERE change = ?', (change,)).fetchone()[0]


class AccountSites(AccountTestCase):
    def setUp(self):
        super().setUp()
        self.bob = self.make('bob', 'builder', must_change=False)

    def role(self):
        return self.conn.execute('SELECT role FROM user WHERE id = ?', (self.bob['id'],)).fetchone()[0]

    def test_set_role_and_its_line_are_one_write(self):
        session = accounts.start_session(self.conn, self.bob['id'])
        _, token = accounts.create_token(self.conn, self.bob, 'ci')
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            accounts.set_role(self.conn, self.admin, self.bob['id'], 'viewer')
        self.assertEqual(self.role(), 'builder')
        self.assertEqual(lines(self.conn, 'role_changed'), 0)
        self.assertFalse(self.conn.in_transaction)
        self.assertIsNotNone(accounts.session_user(self.conn, session))   # nothing ended with the role that did not change
        self.assertIsNotNone(accounts.token_user(self.conn, token))

    def test_set_role_normal_path_writes_both(self):
        self.assertEqual(accounts.set_role(self.conn, self.admin, self.bob['id'], 'viewer')['role'], 'viewer')
        self.assertEqual((self.role(), lines(self.conn, 'role_changed')), ('viewer', 1))

    def test_revoke_any_token_and_its_line_are_one_write(self):
        record, token = accounts.create_token(self.conn, self.bob, 'ci')
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            accounts.revoke_any_token(self.conn, self.admin, record['id'])
        self.assertIsNotNone(accounts.token_user(self.conn, token))
        self.assertEqual(lines(self.conn, 'token_revoked'), 0)

    def test_revoke_any_token_normal_path_writes_both(self):
        record, token = accounts.create_token(self.conn, self.bob, 'ci')
        accounts.revoke_any_token(self.conn, self.admin, record['id'])
        self.assertIsNone(accounts.token_user(self.conn, token))
        self.assertEqual(lines(self.conn, 'token_revoked'), 1)

    def test_revoke_any_token_of_none_is_still_404_and_leaves_nothing_open(self):
        with self.assertRaises(AccountError) as caught:
            accounts.revoke_any_token(self.conn, self.admin, 999)
        self.assertEqual(caught.exception.status, 404)
        self.assertFalse(self.conn.in_transaction)

    def test_create_token_and_its_line_are_one_write(self):
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            accounts.create_token(self.conn, self.bob, 'ci')
        self.assertEqual(accounts.list_tokens(self.conn, self.bob['id']), [])
        self.assertEqual(lines(self.conn, 'token_created'), 0)

    def test_create_token_normal_path_writes_both(self):
        accounts.create_token(self.conn, self.bob, 'ci')
        self.assertEqual((len(accounts.list_tokens(self.conn, self.bob['id'])), lines(self.conn, 'token_created')), (1, 1))

    def test_set_disabled_and_its_line_are_one_write(self):
        session = accounts.start_session(self.conn, self.bob['id'])
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            accounts.set_disabled(self.conn, self.admin, self.bob['id'], True)
        self.assertFalse(accounts.get_user(self.conn, self.bob['id'])['disabled'])
        self.assertEqual(lines(self.conn, 'user_disabled'), 0)
        self.assertIsNotNone(accounts.session_user(self.conn, session))

    def test_set_disabled_normal_path_writes_both(self):
        self.assertTrue(accounts.set_disabled(self.conn, self.admin, self.bob['id'], True)['disabled'])
        self.assertEqual(lines(self.conn, 'user_disabled'), 1)

    def test_create_user_and_its_line_are_one_write(self):
        before = lines(self.conn, 'user_created')
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            self.make('carol')
        self.assertIsNone(self.conn.execute("SELECT id FROM user WHERE username = 'carol'").fetchone())
        self.assertEqual(lines(self.conn, 'user_created'), before)

    def test_create_user_normal_path_writes_both(self):
        carol = self.make('carol')
        self.assertEqual(carol['username'], 'carol')
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM log WHERE change = 'user_created' AND element_id = ?", (f'user:{carol["id"]}',)).fetchone()[0], 1)

    def test_a_taken_username_is_still_409_and_leaves_nothing_open(self):
        with self.assertRaises(AccountError) as caught:
            self.make('bob')
        self.assertEqual(caught.exception.status, 409)
        self.assertFalse(self.conn.in_transaction)

    def test_reset_password_and_its_line_are_one_write(self):
        before = self.conn.execute('SELECT password_hash, must_change FROM user WHERE id = ?', (self.bob['id'],)).fetchone()
        session = accounts.start_session(self.conn, self.bob['id'])
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            accounts.reset_password(self.conn, 'root', self.bob['id'], 'another long password')
        self.assertEqual(self.conn.execute('SELECT password_hash, must_change FROM user WHERE id = ?', (self.bob['id'],)).fetchone(), before)
        self.assertEqual(lines(self.conn, 'password_reset'), 0)
        self.assertIsNotNone(accounts.session_user(self.conn, session))

    def test_reset_password_normal_path_writes_both(self):
        accounts.reset_password(self.conn, 'root', self.bob['id'], 'another long password')
        self.assertEqual(lines(self.conn, 'password_reset'), 1)
        self.assertTrue(accounts.verify_password('another long password', self.conn.execute('SELECT password_hash FROM user WHERE id = ?', (self.bob['id'],)).fetchone()[0]))

    def test_set_attrs_and_its_line_are_one_write(self):
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            accounts.set_attrs(self.conn, self.admin, self.bob['id'], {'region': 'east'})
        self.assertEqual(accounts.get_user(self.conn, self.bob['id'])['attrs'], {})
        self.assertEqual(lines(self.conn, 'user_attrs_changed'), 0)

    def test_set_attrs_normal_path_writes_both(self):
        self.assertEqual(accounts.set_attrs(self.conn, self.admin, self.bob['id'], {'region': 'east'}) and accounts.get_user(self.conn, self.bob['id'])['attrs'], {'region': 'east'})
        self.assertEqual(lines(self.conn, 'user_attrs_changed'), 1)

    def test_set_two_person_and_its_line_are_one_write(self):
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            accounts.set_two_person(self.conn, False, 'root')
        self.assertTrue(accounts.two_person(self.conn)['enabled'])
        self.assertEqual(lines(self.conn, 'setting_changed'), 0)

    def test_set_two_person_normal_path_writes_both(self):
        self.assertFalse(accounts.set_two_person(self.conn, False, 'root')['enabled'])
        self.assertEqual(lines(self.conn, 'setting_changed'), 1)

    def test_set_display_name_and_its_line_are_one_write(self):
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            accounts.set_display_name(self.conn, self.admin, self.bob['id'], 'Bobby')
        self.assertEqual(accounts.get_user(self.conn, self.bob['id'])['display_name'], 'bob')
        self.assertEqual(lines(self.conn, 'display_name_changed'), 0)

    def test_set_display_name_normal_path_writes_both(self):
        self.assertEqual(accounts.set_display_name(self.conn, self.admin, self.bob['id'], 'Bobby')['display_name'], 'Bobby')
        self.assertEqual(lines(self.conn, 'display_name_changed'), 1)

    def test_a_sign_in_whose_line_cannot_be_written_leaves_no_trace_of_the_sign_in(self):
        with failing_append('login'), self.assertRaises(sqlite3.OperationalError):
            self.sign_in('bob')
        self.assertIsNone(self.conn.execute('SELECT last_login_at FROM user WHERE id = ?', (self.bob['id'],)).fetchone()[0])
        self.assertFalse(self.conn.in_transaction)
        self.sign_in('bob')
        self.assertEqual((self.conn.execute('SELECT last_login_at IS NOT NULL FROM user WHERE id = ?', (self.bob['id'],)).fetchone()[0], lines(self.conn, 'login')), (1, 1))

    def test_a_sign_in_that_makes_a_stronger_hash_writes_it_with_its_line(self):
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 11):   # the hash on file is cheaper than the cost now asked
            self.sign_in('bob')
        self.assertEqual(lines(self.conn, 'login'), 1)
        self.assertRegex(self.conn.execute('SELECT password_hash FROM user WHERE id = ?', (self.bob['id'],)).fetchone()[0], r'^scrypt\$2048\$')

    def test_a_function_in_the_callers_transaction_joins_it_and_leaves_commit_and_rollback_to_the_caller(self):
        self.conn.execute('BEGIN IMMEDIATE')
        accounts.set_role(self.conn, self.admin, self.bob['id'], 'viewer')
        self.assertTrue(self.conn.in_transaction)   # not committed by the function
        self.conn.execute('ROLLBACK')
        self.assertEqual((self.role(), lines(self.conn, 'role_changed')), ('builder', 0))   # the change and its line went together
        self.conn.execute('BEGIN IMMEDIATE')
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            accounts.set_role(self.conn, self.admin, self.bob['id'], 'viewer')
        self.assertTrue(self.conn.in_transaction)   # the function did not roll the caller's transaction back either
        self.conn.execute('ROLLBACK')
        self.assertEqual(self.role(), 'builder')

    def test_a_lock_held_by_another_connection_gives_no_change_and_no_line(self):
        """The reproduction of the report: another connection holds BEGIN IMMEDIATE, so neither the change nor its line can be written."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        conn = open_workspace(tmp / 'workspace.sqlite')
        self.addCleanup(conn.close)
        admin = accounts.create_user(conn, 'root', 'root', 'admin', GOOD, 'host', must_change=False)
        bob = accounts.create_user(conn, 'bob', 'bob', 'builder', GOOD, 'root', must_change=False)
        conn.execute('PRAGMA busy_timeout = 100')
        other = sqlite3.connect(str(tmp / 'workspace.sqlite'), isolation_level=None)
        self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE')
        try:
            with self.assertRaises(sqlite3.OperationalError):
                accounts.set_role(conn, admin, bob['id'], 'viewer')
        finally:
            other.execute('ROLLBACK')
        self.assertEqual(conn.execute('SELECT role FROM user WHERE id = ?', (bob['id'],)).fetchone()[0], 'builder')
        self.assertEqual(lines(conn, 'role_changed'), 0)


class SourceSites(unittest.TestCase):
    CONFIG = {'url': 'https://example.org/orders', 'auth': 'bearer', 'records_path': 'data', 'paging': {'mode': 'page'}, 'max_pages': 10, 'on_cap': 'error',
              'timeout_seconds': 1, 'deadline_seconds': 30, 'max_bytes': 1000, 'max_total_bytes': 5000}
    PG = {'name': 'shop', 'kind': 'postgresql', 'host': 'localhost', 'port': 15432, 'database': 'd', 'username': 'u', 'password': 'pw-one'}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conn = open_workspace(self.tmp / 'workspace.sqlite')
        self.addCleanup(self.conn.close)
        db = FakeDb({'orders': (COLUMNS, orders())})
        for patcher in (mock.patch.dict(source_connect.OPENERS, {'postgresql': lambda *a, **k: db}), mock.patch.dict(source_connect.DRIVERS, {'postgresql': ('json', 'pg8000')}),
                        mock.patch.object(workspace_sources, '_rest_fields', return_value=(dict(self.CONFIG), ('https', 'example.org', 443)))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def source(self, name='shop'):
        return self.conn.execute('SELECT host, secret, status, rest_json FROM data_source WHERE name = ?', (name,)).fetchone()

    def test_create_source_and_its_line_are_one_write(self):
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            workspace_sources.create_source(self.conn, self.PG, 'admin')
        self.assertIsNone(self.source())
        self.assertEqual(lines(self.conn, 'created'), 0)
        self.assertFalse(self.conn.in_transaction)

    def test_create_source_normal_path_writes_both(self):
        workspace_sources.create_source(self.conn, self.PG, 'admin')
        self.assertIsNotNone(self.source())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM log WHERE change = 'created' AND element_id = 'source:shop'").fetchone()[0], 1)

    def test_a_taken_source_name_is_still_a_refusal_and_leaves_nothing_open(self):
        workspace_sources.create_source(self.conn, self.PG, 'admin')
        with self.assertRaises(ValueError):
            workspace_sources.create_source(self.conn, self.PG, 'admin')
        self.assertFalse(self.conn.in_transaction)

    def test_update_source_and_its_line_are_one_write(self):
        workspace_sources.create_source(self.conn, self.PG, 'admin')
        before = self.source()
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            workspace_sources.update_source(self.conn, {'name': 'shop', 'host': 'db2.internal', 'password': 'pw-two'}, 'admin')
        self.assertEqual(self.source(), before)   # neither the host nor the sealed password moved
        self.assertEqual(lines(self.conn, 'updated'), 0)

    def test_update_source_normal_path_writes_both(self):
        workspace_sources.create_source(self.conn, self.PG, 'admin')
        before = self.source()
        workspace_sources.update_source(self.conn, {'name': 'shop', 'host': 'db2.internal', 'password': 'pw-two'}, 'admin')
        after = self.source()
        self.assertEqual(after[0], 'db2.internal')
        self.assertNotEqual(after[1], before[1])
        self.assertEqual(lines(self.conn, 'updated'), 1)

    def test_delete_source_and_its_line_are_one_write(self):
        workspace_sources.create_source(self.conn, self.PG, 'admin')
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            workspace_sources.delete_source(self.conn, 'shop', 'admin')
        self.assertIsNotNone(self.source())
        self.assertEqual(lines(self.conn, 'deleted'), 0)

    def test_delete_source_normal_path_writes_both(self):
        workspace_sources.create_source(self.conn, self.PG, 'admin')
        self.assertEqual(workspace_sources.delete_source(self.conn, 'shop', 'admin')['name'], 'shop')
        self.assertIsNone(self.source())
        self.assertEqual(lines(self.conn, 'deleted'), 1)

    def test_a_rest_source_is_one_write_with_its_line_on_create_and_on_update(self):
        rest = {'name': 'api', 'kind': 'rest', 'secret': 'token-one-0123456789'}
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            workspace_sources.create_source(self.conn, rest, 'admin')
        self.assertIsNone(self.source('api'))
        workspace_sources.create_source(self.conn, rest, 'admin')
        before = self.source('api')
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            workspace_sources.update_source(self.conn, {'name': 'api', 'secret': 'token-two-0123456789'}, 'admin')
        self.assertEqual(self.source('api'), before)
        self.assertEqual(lines(self.conn, 'updated'), 0)
        workspace_sources.update_source(self.conn, {'name': 'api', 'secret': 'token-two-0123456789'}, 'admin')
        self.assertNotEqual(self.source('api')[1], before[1])
        self.assertEqual(lines(self.conn, 'updated'), 1)

    def test_a_test_of_a_source_and_its_line_are_one_write(self):
        workspace_sources.create_source(self.conn, self.PG, 'admin')
        before = self.source()
        with failing_append('tested'), self.assertRaises(sqlite3.OperationalError):
            workspace_sources.test_source(self.conn, 'shop', 'admin')
        self.assertEqual(self.source(), before)   # the status the test found is not kept without its line
        self.assertEqual(lines(self.conn, 'tested'), 0)
        self.assertFalse(self.conn.in_transaction)
        workspace_sources.test_source(self.conn, 'shop', 'admin')
        self.assertNotEqual(self.source()[2], before[2])
        self.assertEqual(lines(self.conn, 'tested'), 1)

    def test_a_test_of_a_rest_source_and_its_line_are_one_write(self):
        workspace_sources.create_source(self.conn, {'name': 'api', 'kind': 'rest', 'secret': 'token-one-0123456789'}, 'admin')
        before = self.source('api')
        fake = mock.MagicMock()
        fake.__enter__.return_value.first_page.return_value = {'columns': [], 'records': 0, 'arrays': {}}
        fake.__enter__.return_value.tables.return_value = []
        with mock.patch.object(workspace_sources, '_open', return_value=fake):
            with failing_append('tested'), self.assertRaises(sqlite3.OperationalError):
                workspace_sources.test_source(self.conn, 'api', 'admin')
            self.assertEqual(self.source('api'), before)
            self.assertEqual(lines(self.conn, 'tested'), 0)
            self.assertFalse(self.conn.in_transaction)
            workspace_sources.test_source(self.conn, 'api', 'admin')
        self.assertEqual(lines(self.conn, 'tested'), 1)
        self.assertNotEqual(self.source('api')[2], before[2])


class CurrentVersionSite(unittest.TestCase):
    def setUp(self):
        self.conn = open_workspace(':memory:')
        self.addCleanup(self.conn.close)

    def store(self, rows):
        return import_records(self.conn, 'src', rows, 't', records_sha256(rows), 'ann')

    def test_making_an_earlier_version_current_again_and_its_line_are_one_write(self):
        first = self.store(rows_of(3))
        second = self.store(rows_of(4))
        self.assertEqual(current_dataset(self.conn, 'src')['id'], second['id'])
        with failing_append(), self.assertRaises(sqlite3.OperationalError):
            self.store(rows_of(3))   # the content of the first version: it would become current again
        self.assertEqual(current_dataset(self.conn, 'src')['id'], second['id'])
        self.assertFalse(self.conn.in_transaction)
        self.store(rows_of(3))
        self.assertEqual(current_dataset(self.conn, 'src')['id'], first['id'])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM log WHERE change LIKE '%is current again'").fetchone()[0], 1)


class PipelineRunSites(ContractCase):
    def last_status(self):
        return self.conn.execute('SELECT status FROM pipeline_run ORDER BY id DESC LIMIT 1').fetchone()[0]

    def test_a_run_and_its_line_are_one_write(self):
        self.make(spec_of())
        with failing_append('run'), self.assertRaises(sqlite3.OperationalError):
            self.go()
        self.assertNotEqual(self.last_status(), 'success')   # no record of a success without its line
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(self.go()['status'], 'success')
        self.assertEqual(lines(self.conn, 'run'), 1)

    def test_a_failed_run_and_its_line_are_one_write(self):
        self.source([{'id': 'a', 'name': 'x', 'qty': '1'}, {'id': 'a', 'name': 'y', 'qty': '2'}])   # a key that repeats
        self.make(spec_of())
        with failing_append('run_failed'), self.assertRaises(sqlite3.OperationalError):
            self.go()
        self.assertNotEqual(self.last_status(), 'failed')
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(self.go()['status'], 'failed')
        self.assertEqual(lines(self.conn, 'run_failed'), 1)


class ApprovalSite(DerivedTestCase):
    """The approval of an object action: the new version, the record's state and its line are one write (already so; this keeps it so)."""
    ready, run_chain, state, user = chains.ChainTests.ready, chains.ChainTests.run_chain, chains.ChainTests.state, chains.ChainTests.user

    def test_an_approval_whose_line_cannot_be_written_changes_nothing(self):
        with self.service() as (base, out):
            team = self.ready(base)
            record = self.run_chain(team['ann'])[1]['record']
            before = self.state(out)
            bob = self.user(out, 'bob')
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                with failing_append('action_approved'), self.assertRaises(sqlite3.OperationalError):
                    object_actions.decide(conn, {'id': record, 'decision': 'approve'}, 'Bob', bob)
                self.assertFalse(conn.in_transaction)
                self.assertEqual(conn.execute('SELECT state FROM action_record WHERE id = ?', (record,)).fetchone()[0], 'pending')
                self.assertEqual(lines(conn, 'action_approved'), 0)
            finally:
                conn.close()
            self.assertEqual(self.state(out), before)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                self.assertEqual(object_actions.decide(conn, {'id': record, 'decision': 'approve'}, 'Bob', bob)['state'], 'approved')
                self.assertEqual(lines(conn, 'action_approved'), 1)
            finally:
                conn.close()


def load_tests(loader, standard, pattern):
    suite = unittest.TestSuite()
    for case in (AccountSites, SourceSites, CurrentVersionSite, PipelineRunSites, ApprovalSite):
        suite.addTests(loader.loadTestsFromTestCase(case))
    return suite


if __name__ == '__main__':
    unittest.main()
