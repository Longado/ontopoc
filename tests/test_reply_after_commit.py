"""An account change (/api/users/update, /disable, /reset-password) is committed before its reply goes out, so the next request, on any connection,
sees it. A reply written inside the transaction reached the client before COMMIT; a client that acted on it at once could still be let in as before."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from ontology_poc_generator import accounts, auth_http
from ontology_poc_generator.workspace_store import open_workspace

GOOD = 'correct horse battery'


class FakeRequest:
    """What Gate._route needs of a request. At the moment of its reply it reads the workspace from a connection of its own, as the next request would."""
    def __init__(self, path, user, token):
        self.db, self.user, self.session_token, self.client_address, self.headers = path, user, token, ('127.0.0.1', 0), {}
        self.status, self.seen = None, None

    def reply(self, status, payload, headers=None):
        other = sqlite3.connect(str(self.db), timeout=5, isolation_level=None)
        try:
            self.status = status
            self.seen = {'users': {u: (role, disabled) for u, role, disabled in other.execute('SELECT username, role, disabled FROM user')},
                         'sessions': {u: n for u, n in other.execute('SELECT u.username, COUNT(s.token_hash) FROM user u LEFT JOIN session s ON s.user_id = u.id GROUP BY u.id')}}
        finally:
            other.close()


class ReplyAfterCommitTests(unittest.TestCase):
    """The flaky test_access cases (test_disabling_and_demoting_take_effect_on_the_next_request): the reply to /api/users/update, /disable and
    /reset-password was written inside the transaction, before COMMIT, so a client that acted on it at once could still be let in as before."""
    def setUp(self):
        patcher = mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10)
        patcher.start()
        self.addCleanup(patcher.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'workspace.sqlite'
        conn = open_workspace(self.path)
        self.admin = accounts.create_user(conn, 'root', 'Admin', 'admin', GOOD, 'host', must_change=False)
        self.builder = accounts.create_user(conn, 'builder', 'Builder', 'builder', GOOD, 'root', must_change=False)
        self.admin_token = accounts.start_session(conn, self.admin['id'])
        accounts.start_session(conn, self.builder['id'])
        conn.close()
        self.gate = auth_http.Gate(self.path, 0)

    def route(self, path, payload):
        h = FakeRequest(self.path, self.admin, self.admin_token)
        conn = self.gate.connect()
        try:
            self.gate._route(h, conn, 'POST', path, payload)
        finally:
            conn.close()
        self.assertEqual(h.status, 200)
        return h.seen

    def test_a_role_change_is_committed_when_its_reply_goes_out(self):
        seen = self.route('/api/users/update', {'id': self.builder['id'], 'role': 'viewer'})
        self.assertEqual((seen['users']['builder'][0], seen['sessions']['builder']), ('viewer', 0))

    def test_disabling_is_committed_when_its_reply_goes_out(self):
        seen = self.route('/api/users/disable', {'id': self.builder['id'], 'disabled': True})
        self.assertEqual((seen['users']['builder'][1], seen['sessions']['builder']), (1, 0))

    def test_a_password_reset_is_committed_when_its_reply_goes_out(self):
        seen = self.route('/api/users/reset-password', {'id': self.builder['id'], 'password': 'a brand new password'})
        self.assertEqual(seen['sessions']['builder'], 0)



if __name__ == '__main__':
    unittest.main()
