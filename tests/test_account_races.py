"""Two requests at the same moment must not undo each other's guarantees.

Each race is made without sleeps: a function the code under test calls is wrapped, and right after the real call returns, the other request's change is run on
a second connection to the same file (the way a second request would run between the first one's read and its write). A second connection that must wait for the
write lock gives up at once (timeout 0) and the test records that it was held out; one that is let in has changed the data under the first request.

  1. The last active admin: two admins who demote or disable each other leave one active admin, not none.
  2. A password reset that lands between a sign-in's check and its hash upgrade is not overwritten by the upgrade, and the sign-in then fails like a wrong password."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ontology_poc_generator import accounts
from ontology_poc_generator.accounts import AccountError, LoginLimiter
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_accounts import GOOD, Clock

OTHER = 'a-different-passphrase-7'


class RaceCase(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / 'workspace.sqlite'
        self.conn = open_workspace(self.path)   # the first request's connection
        self.addCleanup(self.conn.close)
        self.other = open_workspace(self.path)   # the second request's
        self.other.execute('PRAGMA busy_timeout = 0')   # it does not wait for a lock the first request holds
        self.addCleanup(self.other.close)
        self.limiter = LoginLimiter(Clock())

    def make(self, username, role='admin'):
        return accounts.create_user(self.conn, username, username, role, GOOD, 'host', must_change=False)

    def active_admins(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM user WHERE role = 'admin' AND disabled = 0").fetchone()[0]

    def meanwhile(self, module, name, run):
        """Wrap module.name: once the real call has returned, run() is run once (the other request, between the first one's read and its write)."""
        real, seen = getattr(module, name), {'done': False}

        def wrapped(*args, **kwargs):
            result = real(*args, **kwargs)
            if not seen['done']:
                seen['done'] = True
                try:
                    seen['result'] = run()
                except sqlite3.OperationalError as exc:
                    seen['held_out'] = exc   # the write lock was the first request's
                except AccountError as exc:
                    seen['refused'] = exc
            return result
        patcher = mock.patch.object(module, name, side_effect=wrapped)
        patcher.start()
        self.addCleanup(patcher.stop)
        return seen


class LastAdmin(RaceCase):
    def setUp(self):
        super().setUp()
        self.ann = self.make('ann')
        self.ben = self.make('ben')
        self.root = self.conn.execute("SELECT id FROM user WHERE username = 'ann'").fetchone()[0]
        self.conn.execute("UPDATE user SET role = 'builder' WHERE username NOT IN ('ann', 'ben')")   # exactly these two are admins

    def other_user(self, user):
        return accounts.get_user(self.other, user['id'])

    def test_two_admins_who_demote_each_other_leave_one(self):
        self.assertEqual(self.active_admins(), 2)
        seen = self.meanwhile(accounts, '_active_admins', lambda: accounts.set_role(self.other, self.other_user(self.ben), self.ann['id'], 'viewer'))
        accounts.set_role(self.conn, self.ann, self.ben['id'], 'viewer')   # ann demotes ben; meanwhile ben demotes ann
        self.assertEqual(self.active_admins(), 1)
        self.assertNotIn('result', seen)   # the second one did not get through while the first held the lock
        with self.assertRaises(AccountError):   # and tried again after, it is told it would be the last
            accounts.set_role(self.other, self.other_user(self.ben), self.ann['id'], 'viewer')

    def test_two_admins_who_disable_each_other_leave_one(self):
        seen = self.meanwhile(accounts, '_active_admins', lambda: accounts.set_disabled(self.other, self.other_user(self.ben), self.ann['id'], True))
        accounts.set_disabled(self.conn, self.ann, self.ben['id'], True)
        self.assertEqual(self.active_admins(), 1)
        self.assertNotIn('result', seen)

    def test_one_who_demotes_while_the_other_disables_leaves_one(self):
        seen = self.meanwhile(accounts, '_active_admins', lambda: accounts.set_disabled(self.other, self.other_user(self.ben), self.ann['id'], True))
        accounts.set_role(self.conn, self.ann, self.ben['id'], 'viewer')
        self.assertEqual(self.active_admins(), 1)
        self.assertNotIn('result', seen)


class SignInUpgrade(RaceCase):
    def setUp(self):
        super().setUp()
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 9):   # made with a weaker cost than the sign-in's: the sign-in upgrades it
            self.user = self.make('cat', 'builder')
        self.old = self.conn.execute('SELECT password_hash FROM user WHERE id = ?', (self.user['id'],)).fetchone()[0]
        self.assertTrue(accounts.needs_rehash(self.old))

    def stored(self):
        return self.conn.execute('SELECT password_hash FROM user WHERE id = ?', (self.user['id'],)).fetchone()[0]

    def count(self, change):
        return self.conn.execute('SELECT COUNT(*) FROM log WHERE change = ?', (change,)).fetchone()[0]

    def reset(self):
        return accounts.reset_password(self.other, 'ann', self.user['id'], OTHER, must_change=False)

    def test_a_reset_between_the_check_and_the_upgrade_is_not_overwritten(self):
        self.meanwhile(accounts, 'hash_password', self.reset)   # the reset lands while the stronger hash is being made
        with self.assertRaises(AccountError) as refused:
            accounts.authenticate(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1')
        self.assertEqual(refused.exception.status, 401)
        self.assertEqual(str(refused.exception), accounts.generic_failure())   # the same words as a wrong password
        self.assertTrue(accounts.verify_password(OTHER, self.stored()))   # the reset password stands
        self.assertFalse(accounts.verify_password(GOOD, self.stored()))   # the old one does not work
        self.assertEqual(self.count('login'), 0)
        self.assertEqual(self.count('login_failed'), 1)
        self.assertIsNone(self.conn.execute('SELECT last_login_at FROM user WHERE id = ?', (self.user['id'],)).fetchone()[0])
        self.assertFalse(self.conn.in_transaction)

    def test_a_reset_between_the_check_and_a_sign_in_that_needs_no_upgrade_also_refuses_it(self):
        accounts.reset_password(self.conn, 'ann', self.user['id'], GOOD, must_change=False)   # a current hash: nothing to upgrade
        self.meanwhile(accounts, 'verify_password', self.reset)
        with self.assertRaises(AccountError):
            accounts.authenticate(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1')
        self.assertTrue(accounts.verify_password(OTHER, self.stored()))
        self.assertEqual(self.count('login'), 0)

    def test_without_a_reset_the_sign_in_upgrades_the_hash_and_logs_in(self):
        user = accounts.authenticate(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1')
        self.assertEqual(user['username'], 'cat')
        self.assertFalse(accounts.needs_rehash(self.stored()))
        self.assertTrue(accounts.verify_password(GOOD, self.stored()))
        self.assertEqual(self.count('login'), 1)

    def test_the_slow_hash_is_made_before_the_write_lock_is_taken(self):
        held = []
        real = accounts.hash_password
        accounts.hash_password = lambda p: (held.append(self.conn.in_transaction), real(p))[1]
        self.addCleanup(setattr, accounts, 'hash_password', real)
        accounts.authenticate(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1')
        self.assertEqual(held, [False])


    def failures(self) -> int:
        return self.conn.execute('SELECT COALESCE(SUM(failures), 0) FROM sign_in_limit').fetchone()[0]

    def test_two_sign_ins_of_one_user_who_needs_an_upgrade_both_get_in(self):
        """B checked the old hash; A (a second sign-in) upgrades it before B takes the lock. B's password is still right: it is checked against the new hash
        outside the lock and B gets in without an upgrade of its own. Both tries are given back, once each."""
        rival = LoginLimiter(Clock())
        real, state = accounts.hash_password, {'hooked': False, 'inside': False}

        def wrapped(password):
            hashed = real(password)
            if not state['hooked']:
                state['hooked'] = True
                state['inside'] = True
                try:
                    state['a'] = accounts.authenticate(self.other, rival, 'cat', GOOD, '10.0.0.2')
                finally:
                    state['inside'] = False
            return hashed
        with mock.patch.object(accounts, 'hash_password', side_effect=wrapped):
            user = accounts.authenticate(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1')
        self.assertEqual(user['username'], 'cat')
        self.assertEqual(state['a']['username'], 'cat')
        self.assertEqual(self.count('login'), 2)
        self.assertEqual(self.count('login_failed'), 0)
        self.assertTrue(accounts.verify_password(GOOD, self.stored()))
        self.assertFalse(accounts.needs_rehash(self.stored()))
        self.assertEqual(self.failures(), 0)   # each try was given back, and no more than once
        self.assertFalse(self.conn.in_transaction)

    def test_a_password_that_changed_again_during_the_second_look_is_a_wrong_password(self):
        rival = LoginLimiter(Clock())
        real_hash, real_verify, state = accounts.hash_password, accounts.verify_password, {'hooked': False, 'inside': False, 'mine': 0}

        def hashing(password):
            hashed = real_hash(password)
            if not state['hooked']:
                state['hooked'] = True
                state['inside'] = True
                try:
                    accounts.authenticate(self.other, rival, 'cat', GOOD, '10.0.0.2')
                finally:
                    state['inside'] = False
            return hashed

        def verifying(password, stored):
            found = real_verify(password, stored)
            if not state['inside']:
                state['mine'] += 1
                if state['mine'] == 2:   # B's second look, outside the lock: a reset lands now
                    self.reset()
            return found
        with mock.patch.object(accounts, 'hash_password', side_effect=hashing), mock.patch.object(accounts, 'verify_password', side_effect=verifying):
            with self.assertRaises(AccountError) as refused:
                accounts.authenticate(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1')
        self.assertEqual(refused.exception.status, 401)
        self.assertTrue(accounts.verify_password(OTHER, self.stored()))
        self.assertEqual(self.count('login_failed'), 1)

    def test_no_scrypt_runs_inside_the_write_lock(self):
        held = []
        real_hash, real_verify = accounts.hash_password, accounts.verify_password
        rival = LoginLimiter(Clock())
        state = {'hooked': False}

        def hashing(password):
            held.append(self.conn.in_transaction)
            hashed = real_hash(password)
            if not state['hooked']:
                state['hooked'] = True
                accounts.authenticate(self.other, rival, 'cat', GOOD, '10.0.0.2')
            return hashed

        def verifying(password, stored):
            held.append(self.conn.in_transaction)
            return real_verify(password, stored)
        with mock.patch.object(accounts, 'hash_password', side_effect=hashing), mock.patch.object(accounts, 'verify_password', side_effect=verifying):
            accounts.authenticate(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1')
        self.assertNotIn(True, held)

    def test_an_account_disabled_in_the_gap_is_refused_like_a_disabled_one(self):
        self.meanwhile(accounts, 'verify_password', lambda: self.other.execute('UPDATE user SET disabled = 1 WHERE id = ?', (self.user['id'],)))
        with self.assertRaises(AccountError) as refused:
            accounts.authenticate(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1')
        self.assertEqual(refused.exception.status, 403)
        self.assertEqual(str(refused.exception), accounts.disabled_failure())
        self.assertEqual(self.count('login'), 0)
        self.assertEqual(self.failures(), 0)   # the password was right: not a failed try, as for a disabled account today


class SessionWithSignIn(RaceCase):
    def setUp(self):
        super().setUp()
        self.user = self.make('cat', 'builder')

    def test_a_reset_cannot_land_between_the_sign_in_and_its_session(self):
        seen = self.meanwhile(accounts, 'start_session', lambda: accounts.reset_password(self.other, 'ann', self.user['id'], OTHER, must_change=False))
        user, token = accounts.sign_in(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1')
        self.assertIn('held_out', seen)   # the sign-in and its session were one write: the reset had to wait for it
        self.assertEqual(user['username'], 'cat')
        self.assertIsNotNone(accounts.session_user(self.conn, token))
        accounts.reset_password(self.conn, 'ann', self.user['id'], OTHER, must_change=False)   # the reset, after: it ends that session
        self.assertIsNone(accounts.session_user(self.conn, token))

    def test_the_session_the_browser_had_ends_with_the_new_one(self):
        old = accounts.start_session(self.conn, self.user['id'])
        _, token = accounts.sign_in(self.conn, self.limiter, 'cat', GOOD, '10.0.0.1', ending=old)
        self.assertIsNone(accounts.session_user(self.conn, old))
        self.assertIsNotNone(accounts.session_user(self.conn, token))

    def test_a_wrong_password_makes_no_session(self):
        with self.assertRaises(AccountError):
            accounts.sign_in(self.conn, self.limiter, 'cat', 'not the password', '10.0.0.1')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM session').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
