"""Accounts: passwords, sign-in limits, sessions, API tokens and the safeguards on roles. Counts and times are set by hand."""
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest import mock

from ontology_poc_generator import accounts
from ontology_poc_generator.accounts import AccountError, LoginLimiter
from ontology_poc_generator.workspace_store import open_workspace

GOOD = 'correct horse battery'
T0 = datetime(2026, 11, 14, 9, 0, 0, tzinfo=timezone.utc)


class Clock:
    """The limiter's clock, moved by hand."""
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class AccountTestCase(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10)   # cheap hashes: the cost is stored with each hash, so this only speeds the tests up
        patcher.start()
        self.addCleanup(patcher.stop)
        self.conn = open_workspace(':memory:')
        self.addCleanup(self.conn.close)
        self.limiter = LoginLimiter(Clock())
        self.admin = accounts.create_user(self.conn, 'root', '管理员', 'admin', GOOD, 'host', must_change=False)

    def make(self, username, role='builder', password=GOOD, **more):
        return accounts.create_user(self.conn, username, username, role, password, 'root', **more)

    def sign_in(self, username, password=GOOD, client='10.0.0.1'):
        return accounts.authenticate(self.conn, self.limiter, username, password, client)


class PasswordTests(AccountTestCase):
    def test_a_hash_names_its_cost_and_checks_in_both_directions(self):
        stored = accounts.hash_password(GOOD)
        self.assertRegex(stored, r'^scrypt\$1024\$8\$3\$[0-9a-f]{32}\$[0-9a-f]{64}$')
        self.assertTrue(accounts.verify_password(GOOD, stored))
        self.assertFalse(accounts.verify_password(GOOD + 'x', stored))
        self.assertNotEqual(stored, accounts.hash_password(GOOD))   # a fresh salt each time
        for broken in ('', 'scrypt$x', 'bcrypt$1$1$1$00$00', 'scrypt$1024$8$3$zz$00'):
            self.assertFalse(accounts.verify_password(GOOD, broken), broken)

    def test_a_hash_made_with_other_cost_still_checks(self):
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 11):
            stored = accounts.hash_password(GOOD)
        self.assertTrue(accounts.verify_password(GOOD, stored))

    def test_what_a_password_must_be(self):
        self.assertIsNone(accounts.password_problem(GOOD, 'x'))
        self.assertIn('至少 12', accounts.password_problem('short', 'x'))
        self.assertIn('最多 1024', accounts.password_problem('a' * 1025, 'x'))
        self.assertIn('和账号一样', accounts.password_problem('Longname12345', 'longname12345'))
        self.assertIsNotNone(accounts.password_problem(None, 'x'))
        self.assertIsNone(accounts.password_problem('密码密码密码密码密码密码', 'x'))   # characters, not bytes
        for weak in ('            ', 'Password1234', 'aaaaaaaaaaaaaa', '   short   pw  '):
            self.assertIsNotNone(accounts.password_problem(weak, 'x'), weak)

    def test_a_composed_and_a_decomposed_accent_are_the_same_password(self):
        stored = accounts.hash_password('café-café-café')
        self.assertTrue(accounts.verify_password('café-café-café', stored))


class CreateTests(AccountTestCase):
    def test_a_user_is_made_with_a_hash_and_must_change_it_by_default(self):
        made = self.make('xiaowang')
        self.assertEqual((made['role'], made['must_change'], made['disabled'], made['provider']), ('builder', True, False, 'local'))
        stored = self.conn.execute("SELECT password_hash FROM user WHERE username = 'xiaowang'").fetchone()[0]
        self.assertNotIn(GOOD, stored)

    def test_what_cannot_be_made(self):
        for args, text in ((('Root', 'x', 'viewer', GOOD), '已经有叫“root”的账号'), (('a\nb', 'x', 'viewer', GOOD), '换行'),
                           (('', 'x', 'viewer', GOOD), '要写账号'), (('ok', 'x', 'owner', GOOD), '角色'), (('ok', 'x', 'viewer', 'short'), '至少 12'),
                           (('ok', 'a\nb', 'viewer', GOOD), '显示名')):
            with self.assertRaises(AccountError) as caught:
                accounts.create_user(self.conn, *args, 'root')
            self.assertIn(text, str(caught.exception), args)
        self.assertEqual(len(accounts.list_users(self.conn)), 1)

    def test_a_display_name_names_one_person_and_a_rename_is_logged(self):
        ann = accounts.create_user(self.conn, 'ann', 'Ann', 'builder', GOOD, 'root')
        for name, text in (('ann', '别人的显示名'), ('ANN', '别人的显示名'), ('管理员', '别人的显示名'), ('system', '服务自己用'), ('x' * 41, '最多 40')):
            with self.assertRaises(AccountError) as caught:
                accounts.create_user(self.conn, 'other', name, 'builder', GOOD, 'root')
            self.assertIn(text, str(caught.exception), name)
        accounts.set_display_name(self.conn, self.admin, ann['id'], 'Annie')
        with self.assertRaises(AccountError):
            accounts.set_display_name(self.conn, self.admin, ann['id'], '管理员')
        self.assertEqual(json.loads(self.conn.execute("SELECT after_json FROM log WHERE change = 'display_name_changed'").fetchone()[0]), {'from': 'Ann', 'to': 'Annie'})

    def test_a_company_sign_on_user_has_no_password_and_cannot_sign_in_with_one(self):
        accounts.create_user(self.conn, 'sso-user', 'x', 'viewer', None, 'root', provider='oidc')
        self.assertEqual(self.conn.execute("SELECT password_hash, provider FROM user WHERE username = 'sso-user'").fetchone(), (None, 'oidc'))
        with self.assertRaises(AccountError) as caught:
            self.sign_in('sso-user', '')
        self.assertEqual(caught.exception.status, 401)


class SignInTests(AccountTestCase):
    def test_a_right_name_and_password_signs_in_whatever_the_case_of_the_name(self):
        self.assertEqual(self.sign_in('ROOT')['username'], 'root')
        self.assertIsNotNone(accounts.get_user(self.conn, self.admin['id'])['last_login_at'])

    def test_a_disabled_account_with_the_right_password_is_told_it_is_disabled(self):
        self.make('off', password=GOOD)
        accounts.set_disabled(self.conn, self.admin, accounts.list_users(self.conn)[1]['id'], True)
        with self.assertRaises(AccountError) as caught:
            self.sign_in('off', GOOD)
        self.assertEqual((caught.exception.status, str(caught.exception)), (403, '这个账号已停用，找管理员'))
        with self.assertRaises(AccountError) as caught:
            self.sign_in('off', 'wrong password!')   # a wrong password gets nothing about the account
        self.assertEqual((caught.exception.status, str(caught.exception)), (401, accounts.GENERIC))
        for _ in range(8):   # a right password is not a failed try: it never locks the person out
            with self.assertRaises(AccountError) as caught:
                self.sign_in('off', GOOD)
            self.assertEqual(caught.exception.status, 403)

    def test_every_kind_of_wrong_answer_says_the_same_words_after_the_same_work(self):
        self.make('off', password=GOOD)
        accounts.set_disabled(self.conn, self.admin, accounts.list_users(self.conn)[1]['id'], True)
        calls = []
        real = accounts._scrypt
        with mock.patch.object(accounts, '_scrypt', side_effect=lambda *a: calls.append(1) or real(*a)):
            messages = []
            for name, password in (('nobody', GOOD), ('root', 'wrong password!'), ('off', 'wrong password!'), ('', GOOD)):
                before = len(calls)
                with self.assertRaises(AccountError) as caught:
                    self.sign_in(name, password, client=name or 'blank')
                messages.append((caught.exception.status, str(caught.exception), len(calls) - before))
        self.assertEqual(set(messages), {(401, accounts.GENERIC, 1)})   # one hash computed each, even for a name that does not exist

    def test_the_sixth_wrong_password_waits_and_a_right_one_does_not_get_past_the_wait(self):
        for _ in range(5):
            with self.assertRaises(AccountError) as caught:
                self.sign_in('root', 'wrong password!')
            self.assertEqual(caught.exception.status, 401)
        with self.assertRaises(AccountError) as caught:
            self.sign_in('root', GOOD)
        self.assertEqual((caught.exception.status, str(caught.exception)), (429, '试得太多了，请 60 秒后再试'))
        self.limiter._clock.now += 61
        self.assertEqual(self.sign_in('root')['username'], 'root')   # the wait is over and a good password clears the count

    def test_the_wait_doubles_up_to_fifteen_minutes(self):
        waits = []
        for _ in range(9):
            with self.assertRaises(AccountError):
                self.sign_in('root', 'wrong password!')
            waits.append(self.limiter.wait(self.conn, 'root', '10.0.0.1'))
            self.limiter._clock.now += waits[-1]
        self.assertEqual(waits, [0, 0, 0, 0, 60, 120, 240, 480, 900])

    def test_a_lock_is_on_the_account_and_address_together_so_a_stranger_cannot_lock_the_owner_out(self):
        for _ in range(5):
            with self.assertRaises(AccountError):
                self.sign_in('root', 'wrong password!', client='6.6.6.6')
        with self.assertRaises(AccountError) as caught:
            self.sign_in('root', GOOD, client='6.6.6.6')
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(self.sign_in('root', GOOD, client='10.0.0.1')['username'], 'root')   # the owner, from somewhere else, gets in

    def test_guessing_spread_over_many_addresses_stops_at_a_ceiling_on_the_account(self):
        for i in range(accounts.LoginLimiter.ACCOUNT_CEILING):
            with self.assertRaises(AccountError) as caught:
                self.sign_in('root', 'wrong password!', client=f'10.9.{i // 200}.{i % 200}')
            self.assertEqual(caught.exception.status, 401)
        with self.assertRaises(AccountError) as caught:
            self.sign_in('root', GOOD, client='10.8.8.8')
        self.assertEqual(caught.exception.status, 429)

    def test_the_hosts_password_reset_lifts_the_lock(self):
        for _ in range(5):
            with self.assertRaises(AccountError):
                self.sign_in('root', 'wrong password!')
        accounts.reset_password(self.conn, 'host', self.admin['id'], 'a brand new password')
        self.assertEqual(self.sign_in('root', 'a brand new password')['username'], 'root')

    def test_parallel_tries_cannot_all_pass_the_check_before_any_is_counted(self):
        import tempfile
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as out:
            path = f'{out}/workspace.sqlite'
            open_workspace(path).close()
            limiter = LoginLimiter()

            def attempt(i):
                conn = open_workspace(path)
                try:
                    return limiter.begin(conn, 'root', '1.2.3.4')
                finally:
                    conn.close()
            with ThreadPoolExecutor(40) as pool:
                allowed = sum(1 for seconds in pool.map(attempt, range(40)) if seconds == 0)
        self.assertEqual(allowed, 5)

    def test_a_right_password_gives_its_try_back_and_a_busy_service_does_not_count_either(self):
        for _ in range(4):
            with self.assertRaises(AccountError):
                self.sign_in('root', 'wrong password!')
        for _ in range(10):
            self.sign_in('root')
        with mock.patch.object(accounts, '_scrypt', side_effect=accounts.Busy('busy', 503)), self.assertRaises(accounts.Busy):
            self.sign_in('root')
        with self.assertRaises(AccountError) as caught:
            self.sign_in('root', 'wrong password!')
        self.assertEqual(caught.exception.status, 401)   # four earlier failures and this one: the fifth, not yet locked

    def test_only_a_few_passwords_are_hashed_at_once_and_the_rest_are_told_the_service_is_busy(self):
        held = [accounts._hashing.acquire() for _ in range(accounts.HASHING_AT_ONCE)]
        self.addCleanup(lambda: [accounts._hashing.release() for _ in held])
        with mock.patch.object(accounts, 'HASHING_WAIT', 0.05), self.assertRaises(accounts.Busy) as caught:
            self.sign_in('root')
        self.assertEqual(caught.exception.status, 503)

    def test_a_hash_made_with_less_cost_is_made_again_at_the_next_sign_in(self):
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 9):
            weak = accounts.hash_password(GOOD)
        self.conn.execute('UPDATE user SET password_hash = ? WHERE id = ?', (weak, self.admin['id']))
        self.sign_in('root')
        stored = self.conn.execute('SELECT password_hash FROM user WHERE id = ?', (self.admin['id'],)).fetchone()[0]
        self.assertFalse(accounts.needs_rehash(stored))
        self.assertTrue(accounts.verify_password(GOOD, stored))

    def test_look_alike_forms_of_a_name_are_one_account(self):
        self.make('kelvin')
        with self.assertRaises(AccountError) as caught:
            self.make('\u212aelvin')   # the Kelvin sign
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(self.sign_in('\u212aELVIN')['username'], 'kelvin')

    def test_an_unknown_name_is_limited_like_a_known_one(self):
        for _ in range(5):
            with self.assertRaises(AccountError):
                self.sign_in('ghost', 'wrong password!')
        with self.assertRaises(AccountError) as caught:
            self.sign_in('ghost', 'wrong password!')
        self.assertEqual(caught.exception.status, 429)

    def test_one_client_gets_twenty_wrong_passwords_in_ten_minutes_whatever_names_it_tries(self):
        for i in range(20):
            with self.assertRaises(AccountError) as caught:
                self.sign_in(f'name{i}', 'wrong password!', client='6.6.6.6')
            self.assertEqual(caught.exception.status, 401)
        with self.assertRaises(AccountError) as caught:
            self.sign_in('root', GOOD, client='6.6.6.6')
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(self.sign_in('root', GOOD, client='7.7.7.7')['username'], 'root')   # someone else is not held up
        self.limiter._clock.now += 601
        self.assertEqual(self.sign_in('root', GOOD, client='6.6.6.6')['username'], 'root')

    def test_failures_and_sign_ins_are_logged_with_the_name_kept_as_text(self):
        with self.assertRaises(AccountError):
            self.sign_in('x\nINJECT', 'wrong password!')
        self.sign_in('root')
        rows = self.conn.execute("SELECT who, change FROM log WHERE change IN ('login', 'login_failed') ORDER BY rowid").fetchall()
        self.assertEqual(rows, [('(sign-in)', 'login_failed'), ('root', 'login')])   # a stranger's text is never the signature
        self.assertEqual(json.loads(self.conn.execute("SELECT after_json FROM log WHERE change = 'login_failed'").fetchone()[0])['name'], '(unknown name)')   # a name no account has is not kept (it may be a password typed in the wrong box); a real one is, as text: see tests/test_security_review_2026_11.py

    def test_a_huge_password_is_refused_before_it_is_hashed(self):
        with mock.patch.object(accounts, '_scrypt') as work, self.assertRaises(AccountError):
            self.sign_in('root', 'a' * 5000)
        work.assert_not_called()


class SessionTests(AccountTestCase):
    def test_a_person_keeps_their_newest_ten_sessions(self):
        tokens = [accounts.start_session(self.conn, self.admin['id'], T0) for _ in range(accounts.MAX_SESSIONS + 2)]
        alive = [t for t in tokens if accounts.session_user(self.conn, t, T0)]
        self.assertEqual(alive, tokens[2:])

    def test_only_the_hash_of_a_token_is_stored(self):
        token = accounts.start_session(self.conn, self.admin['id'], T0)
        self.assertGreaterEqual(len(token), 43)   # 256 bits
        stored = self.conn.execute('SELECT token_hash FROM session').fetchone()[0]
        self.assertNotIn(token, stored)
        self.assertEqual(accounts.session_user(self.conn, token, T0)['username'], 'root')
        self.assertNotEqual(token, accounts.start_session(self.conn, self.admin['id'], T0))

    def test_idle_for_eight_hours_ends_it_and_use_keeps_it_going(self):
        token = accounts.start_session(self.conn, self.admin['id'], T0)
        for hours in (7, 14, 21):   # each visit is within 8 hours of the last
            self.assertIsNotNone(accounts.session_user(self.conn, token, T0 + timedelta(hours=hours)))
        self.assertIsNone(accounts.session_user(self.conn, token, T0 + timedelta(hours=30)))
        self.assertIsNone(accounts.session_user(self.conn, token, T0 + timedelta(hours=30)))   # and it is gone, not just late

    def test_fourteen_days_ends_it_however_busy(self):
        token = accounts.start_session(self.conn, self.admin['id'], T0)
        for visit in range(1, 56):   # every 6 hours for 13 days and 18 hours
            self.assertIsNotNone(accounts.session_user(self.conn, token, T0 + timedelta(hours=6 * visit)), visit)
        self.assertIsNone(accounts.session_user(self.conn, token, T0 + timedelta(days=14, minutes=1)))   # busy until a minute ago, and still over

    def test_disabling_a_person_ends_their_sessions_and_tokens_at_once(self):
        other = self.make('xiaoli')
        session = accounts.start_session(self.conn, other['id'], T0)
        _, token = accounts.create_token(self.conn, other, 'script', T0)
        accounts.set_disabled(self.conn, self.admin, other['id'], True)
        self.assertIsNone(accounts.session_user(self.conn, session, T0))
        self.assertIsNone(accounts.token_user(self.conn, token, T0))
        accounts.set_disabled(self.conn, self.admin, other['id'], False)
        self.assertIsNone(accounts.token_user(self.conn, token, T0))   # a revoked token stays revoked
        self.assertIsNone(accounts.session_user(self.conn, session, T0))

    def test_a_password_change_signs_the_other_sessions_out_but_not_this_one(self):
        mine, other = (accounts.start_session(self.conn, self.admin['id'], T0) for _ in range(2))
        _, token = accounts.create_token(self.conn, self.admin, 'script', T0)
        accounts.change_password(self.conn, self.admin, GOOD, 'another long password', keep_token=mine)
        self.assertIsNotNone(accounts.session_user(self.conn, mine, T0))
        self.assertIsNone(accounts.session_user(self.conn, other, T0))
        self.assertIsNone(accounts.token_user(self.conn, token, T0))   # a token stolen with the old password dies with it
        self.assertEqual(self.sign_in('root', 'another long password')['username'], 'root')

    def test_guessing_the_current_password_is_limited_and_does_not_reach_the_sign_in_count(self):
        for _ in range(5):
            with self.assertRaises(AccountError) as caught:
                accounts.change_password(self.conn, self.admin, 'not it at all!', 'another long password', limiter=self.limiter, client='1.1.1.1')
            self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(AccountError) as caught:
            accounts.change_password(self.conn, self.admin, GOOD, 'another long password', limiter=self.limiter, client='1.1.1.1')
        self.assertEqual(caught.exception.status, 429)

    def test_a_sign_in_name_cannot_land_on_the_password_change_count_of_a_person(self):
        for _ in range(8):   # a stranger tries the name pw:1 from many places: it is not a name, so it is counted under a key of its own
            with self.assertRaises(AccountError):
                accounts.authenticate(self.conn, self.limiter, f'pw:{self.admin["id"]}', 'wrong password!', '9.9.9.9')
        self.assertEqual(self.limiter.wait(self.conn, f'pw:{self.admin["id"]}', '1.1.1.1'), 0)
        for _ in range(5):
            with self.assertRaises(AccountError):
                accounts.authenticate(self.conn, self.limiter, 'pw:1', 'wrong password!', f'10.0.0.{_}')
        accounts.change_password(self.conn, self.admin, GOOD, 'another long password', limiter=self.limiter, client='1.1.1.1')   # still allowed

    def test_an_admin_reset_clears_the_password_change_count_too(self):
        for _ in range(5):
            with self.assertRaises(AccountError):
                accounts.change_password(self.conn, self.admin, 'not it at all!', 'another long password', limiter=self.limiter, client='1.1.1.1')
        self.assertGreater(self.limiter.wait(self.conn, f'pw:{self.admin["id"]}', '1.1.1.1') + 1, 0)
        other = accounts.create_user(self.conn, 'other', '另一位', 'admin', GOOD, 'host', must_change=False)
        accounts.reset_password(self.conn, 'other', self.admin['id'], 'a brand new password')
        accounts.change_password(self.conn, self.admin, 'a brand new password', 'yet another password', limiter=self.limiter, client='1.1.1.1')

    def test_a_wrong_current_password_changes_nothing(self):
        with self.assertRaises(AccountError) as caught:
            accounts.change_password(self.conn, self.admin, 'not it at all!', 'another long password')
        self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(AccountError):
            accounts.change_password(self.conn, self.admin, GOOD, 'short')
        self.assertEqual(self.sign_in('root')['username'], 'root')

    def test_an_admin_reset_signs_the_person_out_and_asks_for_a_new_password(self):
        other = self.make('xiaoli', must_change=False)
        session = accounts.start_session(self.conn, other['id'], T0)
        _, token = accounts.create_token(self.conn, other, 'script', T0)
        reset = accounts.reset_password(self.conn, 'root', other['id'], 'a temporary password')
        self.assertTrue(reset['must_change'])
        self.assertIsNone(accounts.session_user(self.conn, session, T0))
        self.assertIsNone(accounts.token_user(self.conn, token, T0))
        self.assertEqual(self.sign_in('xiaoli', 'a temporary password')['username'], 'xiaoli')
        with self.assertRaises(AccountError):
            self.sign_in('xiaoli', GOOD)


class TokenTests(AccountTestCase):
    def test_a_token_is_shown_once_and_has_its_owners_role_as_it_is_now(self):
        other = self.make('xiaoli')
        record, token = accounts.create_token(self.conn, other, '脚本', T0)
        self.assertTrue(token.startswith('otp_'))
        self.assertNotIn(token, str(self.conn.execute('SELECT * FROM api_token').fetchall()))
        self.assertEqual(accounts.token_user(self.conn, token, T0)['role'], 'builder')
        self.assertEqual([(t['label'], t['revoked']) for t in accounts.list_tokens(self.conn, other['id'])], [('脚本', False)])
        accounts.revoke_token(self.conn, other, record['id'])
        self.assertIsNone(accounts.token_user(self.conn, token, T0))

    def test_a_role_change_ends_the_sessions_and_revokes_the_tokens(self):
        other = self.make('xiaoli')
        session = accounts.start_session(self.conn, other['id'], T0)
        _, token = accounts.create_token(self.conn, other, 'script', T0)
        accounts.set_role(self.conn, self.admin, other['id'], 'viewer')
        self.assertIsNone(accounts.session_user(self.conn, session, T0))
        self.assertIsNone(accounts.token_user(self.conn, token, T0))

    def test_a_token_is_not_a_session_and_a_session_is_not_a_token(self):
        session = accounts.start_session(self.conn, self.admin['id'], T0)
        _, token = accounts.create_token(self.conn, self.admin, 'x', T0)
        self.assertIsNone(accounts.token_user(self.conn, session, T0))
        self.assertIsNone(accounts.session_user(self.conn, token, T0))
        self.assertIsNone(accounts.token_user(self.conn, 'otp_' + 'x' * 43, T0))

    def test_a_person_holds_at_most_max_tokens_working_ones_and_a_revoked_or_ended_one_frees_its_place(self):
        other = self.make('xiaoli')
        made = [accounts.create_token(self.conn, other, f'script {i}', T0)[0] for i in range(accounts.MAX_TOKENS)]
        with self.assertRaises(AccountError) as no:
            accounts.create_token(self.conn, other, 'one more', T0)
        self.assertEqual(no.exception.status, 409)
        with self.assertRaises(AccountError):
            accounts.issue_token(self.conn, self.admin, other['id'], 'from the admin')   # the admin's page counts the same tokens
        accounts.create_token(self.conn, self.admin, 'the admin has places of their own', T0)
        accounts.revoke_token(self.conn, other, made[0]['id'])
        accounts.create_token(self.conn, other, 'in the revoked one\'s place', T0)
        accounts.revoke_token(self.conn, other, made[1]['id'])
        accounts.create_token(self.conn, other, 'for a day', T0, days=1)
        with self.assertRaises(AccountError):
            accounts.create_token(self.conn, other, 'full again', T0)
        later = T0 + timedelta(days=2)   # the one-day token has ended
        accounts.create_token(self.conn, other, 'in the ended one\'s place', later)
        with self.assertRaises(AccountError):
            accounts.create_token(self.conn, other, 'and no more', later)

    def test_nobody_revokes_someone_elses_token(self):
        other = self.make('xiaoli')
        record, _ = accounts.create_token(self.conn, other, 'x', T0)
        with self.assertRaises(AccountError):
            accounts.revoke_token(self.conn, self.admin, record['id'])


class RoleSafeguardTests(AccountTestCase):
    def test_nobody_changes_their_own_role_or_disables_themselves(self):
        for call in (lambda: accounts.set_role(self.conn, self.admin, self.admin['id'], 'viewer'), lambda: accounts.set_disabled(self.conn, self.admin, self.admin['id'], True)):
            with self.assertRaises(AccountError):
                call()
        self.assertEqual(accounts.get_user(self.conn, self.admin['id'])['role'], 'admin')

    def test_the_last_active_admin_stays(self):
        stranger = {'id': 999, 'username': 'x'}   # whoever acts, the one enabled admin cannot be removed
        for call in (lambda: accounts.set_role(self.conn, stranger, self.admin['id'], 'builder'), lambda: accounts.set_disabled(self.conn, stranger, self.admin['id'], True)):
            with self.assertRaises(AccountError) as caught:
                call()
            self.assertIn('至少要留一位', str(caught.exception))
        second = self.make('second', 'admin')
        self.assertEqual(accounts.set_role(self.conn, self.admin, second['id'], 'builder')['role'], 'builder')   # fine while another admin stays

    def test_a_bad_id_or_role_is_refused_in_words(self):
        for bad in (None, 'x', 99, True, [1]):
            with self.assertRaises(AccountError):
                accounts.set_role(self.conn, self.admin, bad, 'viewer')
        other = self.make('xiaoli')
        for bad in ('owner', None, 5):
            with self.assertRaises(AccountError):
                accounts.set_role(self.conn, self.admin, other['id'], bad)
        with self.assertRaises(AccountError):
            accounts.set_disabled(self.conn, self.admin, other['id'], 'yes')

    def test_each_change_is_logged_by_whom(self):
        other = self.make('xiaoli')
        accounts.set_role(self.conn, self.admin, other['id'], 'viewer')
        accounts.set_disabled(self.conn, self.admin, other['id'], True)
        self.assertEqual(self.conn.execute("SELECT who, change FROM log WHERE element_id = ? ORDER BY rowid", (f'user:{other["id"]}',)).fetchall(),
                         [('root', 'user_created'), ('root', 'role_changed'), ('root', 'user_disabled')])


class HostToolTests(unittest.TestCase):
    """create-admin and reset-password, the only way the first account comes to exist."""

    def run_tool(self, folder, *argv, passwords=(GOOD, GOOD)):
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10), mock.patch('getpass.getpass', side_effect=list(passwords)):
            return accounts.main([*argv, '--data-dir', folder])

    def test_the_first_admin_is_made_on_the_host_with_a_typed_password_and_can_sign_in(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.run_tool(folder, 'create-admin', 'alice'), 0)
            conn = open_workspace(f'{folder}/workspace.sqlite')
            [alice] = accounts.list_users(conn)
            self.assertEqual((alice['username'], alice['role'], alice['must_change']), ('alice', 'admin', False))
            with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10):
                self.assertEqual(accounts.authenticate(conn, LoginLimiter(), 'alice', GOOD, 'host')['id'], alice['id'])
            token = accounts.start_session(conn, alice['id'])
            self.assertEqual(self.run_tool(folder, 'reset-password', 'alice', passwords=('a brand new password', 'a brand new password')), 0)
            self.assertIsNone(accounts.session_user(conn, token))   # a reset signs everyone out
            self.assertEqual(self.run_tool(folder, 'reset-password', 'nobody'), 1)
            self.assertEqual(self.run_tool(folder, 'create-admin', 'alice'), 1)   # taken
            conn.close()


if __name__ == '__main__':
    unittest.main()


class AttributeTests(unittest.TestCase):
    def test_a_file_made_before_attributes_existed_opens_and_people_start_with_none(self):
        import os
        import sqlite3
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'old.sqlite')
            old = sqlite3.connect(path)
            old.executescript('''CREATE TABLE user (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, display_name TEXT NOT NULL,
                role TEXT NOT NULL, password_hash TEXT, disabled INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
                last_login_at TEXT, provider TEXT NOT NULL DEFAULT 'local');
                INSERT INTO user(username, display_name, role, created_at) VALUES ('ann', 'Ann', 'viewer', '2026-01-01');
                CREATE TABLE row_rule (id INTEGER PRIMARY KEY AUTOINCREMENT, type_id TEXT NOT NULL, column_name TEXT NOT NULL, value TEXT NOT NULL, user_ids_json TEXT NOT NULL);
                INSERT INTO row_rule(type_id, column_name, value, user_ids_json) VALUES ('objtype:order', '客户编号', 'KH001', '[1]');''')
            old.commit()
            old.close()
            conn = open_workspace(path)
            self.assertEqual(accounts.get_user(conn, 1)['attrs'], {})
            from ontology_poc_generator.row_rules import rules_of
            self.assertEqual(rules_of(conn, 'objtype:order'), [{'id': 1, 'column': '客户编号', 'value': 'KH001', 'user_ids': [1], 'user_attr': None}])
            conn.close()

    def test_attributes_are_trimmed_sorted_capped_and_an_empty_value_drops_one(self):
        self.assertEqual(accounts.clean_attrs({' 部门 ': ' 华南 ', '岗位': '', 'a': None}), {'部门': '华南'})
        self.assertEqual(list(accounts.clean_attrs({'b': '1', 'a': '2'})), ['a', 'b'])
        for bad in ({'a': 1}, {'a\nb': 'x'}, {f'k{i}': 'v' for i in range(6)}, 'x', {'a': 'x' * 101}):
            with self.assertRaises(AccountError):
                accounts.clean_attrs(bad)
