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


if __name__ == '__main__':
    unittest.main()
