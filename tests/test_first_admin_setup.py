"""The first admin made from the page with a one-time setup code.

On a fresh service (no account yet) the service makes a random code of at least 128 bits at start, writes it to the file first-admin-code in the data folder
(this account only) and to its own log, and never serves it. The page asks for the code, a name and a password; the right code makes the admin and signs them
in. The code ends when the first admin exists (from the page or from the terminal), when the service restarts (a new one is made) and after SETUP_TTL. Tries are
counted like sign-in tries, the code is compared in constant time, and once any account exists the route answers like a route that is not there.
The terminal command (accounts create-admin) stays, in English or Chinese."""
import base64
import io
import json
import os
import re
import stat
import tempfile
import threading
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from ontology_poc_generator import accounts, auth_http, demo, ontology_server
from ontology_poc_generator.workspace_store import open_workspace

GOOD = 'correct horse battery'
SETUP = '/api/auth/setup'
CODE_FILE = 'first-admin-code'


def plain(code):
    return re.sub(r'[\s-]', '', code).upper()


@contextmanager
def started(out: Path, **more):
    server = ontology_server.make_server(port=0, gateway=None, output_dir=out, **more)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    try:
        yield server, f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class Browser:
    """One browser: keeps its cookie, sends the site's Origin on a POST, and keeps every raw answer (headers and body) it was sent."""

    def __init__(self, base, lang='en'):
        self.base, self.lang, self.cookie, self.seen = base, lang, None, []

    def call(self, method, path, payload=None, origin=True):
        head = {'Content-Type': 'application/json', 'Accept-Language': self.lang}
        if origin and method == 'POST':
            head['Origin'] = self.base
        if self.cookie:
            head['Cookie'] = f'{auth_http.COOKIE}={self.cookie}'
        data = json.dumps(payload or {}).encode() if method == 'POST' else None
        try:
            with urlopen(Request(self.base + path, data=data, headers=head, method=method), timeout=30) as response:
                status, raw, headers = response.status, response.read(), response.headers
        except HTTPError as exc:
            status, raw, headers = exc.code, exc.read(), exc.headers
        self.seen.append(str(headers).encode() + b'\n' + raw)
        cookie = headers.get('Set-Cookie')
        if cookie:
            self.cookie = cookie.split(';')[0].split('=', 1)[1] or None
        try:
            body = json.loads(raw)
        except ValueError:
            body = raw
        return status, body

    def setup(self, code, username='alice', password=GOOD):
        return self.call('POST', SETUP, {'code': code, 'username': username, 'password': password})


class FirstAdminSetupTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10)
        patcher.start()
        self.addCleanup(patcher.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)

    def code(self):
        return (self.out / CODE_FILE).read_text(encoding='utf-8').strip()

    def users(self):
        conn = open_workspace(self.out / 'workspace.sqlite')
        try:
            return accounts.list_users(conn)
        finally:
            conn.close()

    def test_a_fresh_service_writes_a_long_random_code_that_only_its_own_account_can_read(self):
        with started(self.out) as (server, _):
            path = self.out / CODE_FILE
            self.assertTrue(path.is_file())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            code = self.code()
            raw = base64.b32decode(plain(code))
            self.assertGreaterEqual(len(raw) * 8, 128)
            self.assertEqual(plain(server.gate.setup_code), plain(code))

    def test_a_wrong_code_is_refused_and_makes_no_account(self):
        with started(self.out) as (_, base):
            page = Browser(base)
            right = self.code()
            wrong = right[:-1] + ('A' if right[-1] != 'A' else 'B')
            for code in (wrong, '', None, 12345, ['x']):
                status, body = page.setup(code)
                self.assertEqual(status, 403, (code, body))
                self.assertEqual(body['error'], 'The setup code is not right')
            self.assertEqual(self.users(), [])
            self.assertTrue((self.out / CODE_FILE).is_file())   # a wrong guess does not end the code

    def test_the_right_code_makes_the_admin_signs_them_in_and_ends_the_code(self):
        with started(self.out) as (server, base):
            page = Browser(base)
            code = self.code()
            status, body = page.setup(code.lower().replace('-', ' '))   # copied with spaces or in small letters: the same code
            self.assertEqual(status, 200, body)
            self.assertEqual((body['user']['username'], body['user']['role'], body['user']['must_change']), ('alice', 'admin', False))
            self.assertEqual(page.call('GET', '/api/auth/me')[1]['user']['username'], 'alice')   # signed in by the setup itself
            self.assertFalse((self.out / CODE_FILE).exists())
            self.assertIsNone(server.gate.setup_code)
            conn = open_workspace(self.out / 'workspace.sqlite')
            try:
                self.assertEqual(conn.execute("SELECT who, change FROM log WHERE element_id = 'user:1'").fetchall(), [('(setup code)', 'user_created')])
            finally:
                conn.close()
            self.assertEqual(Browser(base).call('POST', '/api/auth/login', {'username': 'alice', 'password': GOOD})[0], 200)

    def test_a_bad_password_with_the_right_code_keeps_the_code_for_the_next_try(self):
        with started(self.out) as (_, base):
            page = Browser(base)
            code = self.code()
            status, body = page.setup(code, password='short')
            self.assertEqual(status, 400, body)
            self.assertIn('at least 12 characters', body['error'])
            self.assertEqual(page.setup(code)[0], 200)

    def test_a_used_code_cannot_be_used_again(self):
        with started(self.out) as (_, base):
            code = self.code()
            self.assertEqual(Browser(base).setup(code)[0], 200)
            status, body = Browser(base).setup(code, username='mallory')
            self.assertEqual((status, body), (404, {'error': 'There is no such endpoint'}))
            self.assertEqual([u['username'] for u in self.users()], ['alice'])

    def test_once_an_account_exists_the_route_answers_like_one_that_is_not_there(self):
        with started(self.out) as (server, base):
            code = self.code()
            conn = open_workspace(self.out / 'workspace.sqlite')
            accounts.create_user(conn, 'root', 'Root', 'admin', GOOD, 'host', must_change=False)   # made at the terminal while the service runs
            conn.close()
            stranger = Browser(base)
            right, wrong = stranger.setup(code, username='mallory'), stranger.setup('AAAA-BBBB')
            self.assertEqual(right, (404, {'error': 'There is no such endpoint'}))
            self.assertEqual(wrong, right)   # nothing says whether the code was right
            self.assertEqual(stranger.call('GET', SETUP)[0], 401)   # only a POST is open to a stranger, and only before the first account
            self.assertEqual([u['username'] for u in self.users()], ['root'])
        with started(self.out) as (server, base):   # started again with an account: no code is made, and none is left on disk
            self.assertIsNone(server.gate.setup_code)
            self.assertFalse((self.out / CODE_FILE).exists())
            self.assertEqual(Browser(base).setup(code)[0], 404)

    def test_a_stale_code_file_is_removed_when_the_service_starts_with_an_account(self):
        (self.out / CODE_FILE).write_text('AAAA-BBBB-CCCC-DDDD\n', encoding='utf-8')
        conn = open_workspace(self.out / 'workspace.sqlite')
        accounts.create_user(conn, 'root', 'Root', 'admin', GOOD, 'host', must_change=False)
        conn.close()
        with started(self.out) as (server, _):
            self.assertIsNone(server.gate.setup_code)
            self.assertFalse((self.out / CODE_FILE).exists())

    def test_two_setups_at_once_make_one_admin(self):
        with started(self.out) as (_, base):
            code, results = self.code(), []
            together = threading.Barrier(2)

            def one(name):
                together.wait()
                results.append(Browser(base).setup(code, username=name)[0])
            threads = [threading.Thread(target=one, args=(name,)) for name in ('alice', 'bob')]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(sorted(results), [200, 404])
            self.assertEqual(len(self.users()), 1)
            self.assertEqual(self.users()[0]['role'], 'admin')

    def test_the_check_and_the_create_are_one_immediate_transaction(self):
        """Without BEGIN IMMEDIATE around "no account yet" and the insert, two setups that both passed the code check could both make an admin."""
        source = Path(auth_http.__file__).read_text(encoding='utf-8')
        setup = source[source.index('def _setup('):]
        setup = setup[:setup.index('\n    def ', 10)]
        self.assertRegex(setup, r'with transaction\(conn\):\n\s+if accounts\.user_count\(conn\)')

    def test_the_code_is_never_served_over_http(self):
        with started(self.out) as (_, base):
            code = self.code()
            page, other = Browser(base), Browser(base, lang='zh-CN')
            for browser in (page, other):
                browser.call('GET', '/api/ontology/health')
                browser.call('GET', '/api/auth/me')
                browser.call('GET', '/api/workspace/datasets')
                browser.call('GET', '/api/workspace/readiness')
                browser.call('POST', '/api/auth/login', {'username': 'alice', 'password': GOOD})
                browser.call('GET', '/api/nothing')
                browser.call('GET', SETUP)
                browser.setup('AAAA-BBBB-CCCC-DDDD')
                browser.setup(code, password='short')   # the right code with a refused password: the refusal must not echo it
            self.assertEqual(page.setup(code)[0], 200)
            for path in ('/api/auth/me', '/api/users', '/api/settings', '/api/workspace/readiness', '/api/ontology/health', '/api/workspace/datasets'):
                page.call('GET', path)
            page.setup(code)
            seen = b'\n'.join(page.seen + other.seen)
            for form in {code, plain(code), code.lower(), plain(code).lower()}:
                self.assertNotIn(form.encode(), seen)
            self.assertNotIn(plain(code).encode(), (self.out / 'workspace.sqlite').read_bytes().upper())   # not kept in the workspace (its log, the sign-in limits) either

    def test_setup_tries_are_rate_limited_even_with_the_right_code_after(self):
        with started(self.out) as (_, base):
            page, code = Browser(base), self.code()
            for _ in range(5):
                self.assertEqual(page.setup('AAAA-BBBB-CCCC-DDDD')[0], 403)
            status, body = page.setup(code)
            self.assertEqual(status, 429, body)
            self.assertRegex(body['error'], r'Too many tries\. Try again in \d+ seconds')
            self.assertEqual(self.users(), [])

    def test_the_rate_limit_says_a_restart_does_not_clear_it_and_the_terminal_still_works(self):
        with started(self.out) as (_, base):
            for lang, words in (('en', ('Too many tries', 'restart does not clear', 'create-admin')), ('zh-CN', ('试得太多了', '重启服务也不会解除', 'create-admin'))):
                page = Browser(base, lang=lang)
                for _ in range(5):
                    page.setup('AAAA-BBBB-CCCC-DDDD')
                status, body = page.setup('AAAA-BBBB-CCCC-DDDD')
                self.assertEqual(status, 429, body)
                for word in words:
                    self.assertIn(word, body['error'], (lang, body))
        with started(self.out) as (_, base):   # the count is kept in the workspace: a restart gives a new code, not new tries
            self.assertEqual(Browser(base).setup(self.code())[0], 429)

    def test_a_restart_issues_a_new_code_and_the_old_one_stops_working(self):
        with started(self.out):
            first = self.code()
        with started(self.out) as (_, base):
            second = self.code()
            self.assertNotEqual(plain(first), plain(second))
            self.assertEqual(Browser(base).setup(first)[0], 403)
            self.assertEqual(Browser(base).setup(second)[0], 200)

    def test_the_code_expires_after_a_short_time(self):
        self.assertLessEqual(auth_http.SETUP_TTL, 3600)
        with started(self.out) as (server, base):
            code, now = self.code(), server.gate.clock()
            server.gate.clock = lambda: now + auth_http.SETUP_TTL + 1
            status, body = Browser(base).setup(code)
            self.assertEqual(status, 410, body)
            self.assertIn('Restart the service', body['error'])
            self.assertIn('create-admin', body['error'])
            self.assertEqual(self.users(), [])
            self.assertFalse((self.out / CODE_FILE).exists())

    def test_a_setup_post_must_come_from_this_site(self):
        with started(self.out) as (_, base):
            status, _ = Browser(base).call('POST', SETUP, {'code': self.code(), 'username': 'alice', 'password': GOOD}, origin=False)
            self.assertEqual(status, 403)
            self.assertEqual(self.users(), [])

    def test_the_page_is_told_a_code_is_needed_and_where_it_is(self):
        with started(self.out) as (_, base):
            status, body = Browser(base).call('GET', '/api/auth/me')
            self.assertEqual((status, body['setup']), (503, True))
            self.assertIn(CODE_FILE, body['error'])
            self.assertIn('create-admin', body['error'])
            status, body = Browser(base, lang='zh-CN').call('GET', '/api/auth/me')
            self.assertIn('设置码', body['error'])

    def test_a_service_without_sign_in_makes_no_code(self):
        with mock.patch.dict(os.environ, {'ONTOPOC_DEV': '1'}):
            with started(self.out, no_auth=True) as (server, _):
                self.assertIsNone(server.gate.setup_code)
                self.assertFalse((self.out / CODE_FILE).exists())

    def test_the_public_demo_makes_its_admin_first_so_setup_is_never_offered(self):
        target = self.out / 'demo'
        with redirect_stdout(io.StringIO()):
            demo.seed(target)
        with started(target, demo=True) as (server, base):
            self.assertIsNone(server.gate.setup_code)
            self.assertFalse((target / CODE_FILE).exists())
            self.assertEqual(Browser(base).setup('AAAA-BBBB-CCCC-DDDD')[0], 404)


class TerminalLanguageTests(unittest.TestCase):
    """create-admin, the terminal way that stays: its prompts and answers in English or Chinese (--lang, else the terminal's locale)."""

    def run_tool(self, folder, *argv, passwords=(GOOD, GOOD), env=None):
        prompts, out = [], io.StringIO()

        def typed(prompt=''):
            prompts.append(prompt)
            return passwords[len(prompts) - 1]
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10), mock.patch('getpass.getpass', side_effect=typed), \
                mock.patch.dict(os.environ, env or {}), redirect_stdout(out):
            code = accounts.main([*argv, '--data-dir', folder])
        return code, prompts, out.getvalue()

    def test_create_admin_asks_in_english(self):
        with tempfile.TemporaryDirectory() as folder:
            code, prompts, said = self.run_tool(folder, 'create-admin', 'alice', '--lang', 'en')
            self.assertEqual(code, 0)
            self.assertEqual(prompts, ['Password for alice (at least 12 characters): ', 'Type it again: '])
            self.assertEqual(said.strip(), 'Made the admin "alice".')

    def test_create_admin_asks_in_chinese(self):
        with tempfile.TemporaryDirectory() as folder:
            code, prompts, said = self.run_tool(folder, 'create-admin', 'alice', '--lang', 'zh')
            self.assertEqual(code, 0)
            self.assertEqual(prompts, ['alice 的密码（至少 12 个字符）：', '再输一次：'])
            self.assertEqual(said.strip(), '已建好管理员“alice”。')

    def test_without_lang_the_terminal_locale_decides(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {'LC_ALL': '', 'LC_MESSAGES': '', 'LANG': 'en_US.UTF-8'}
            self.assertEqual(self.run_tool(folder, 'create-admin', 'alice', env=env)[2].strip(), 'Made the admin "alice".')
        with tempfile.TemporaryDirectory() as folder:
            env = {'LC_ALL': '', 'LC_MESSAGES': '', 'LANG': 'zh_CN.UTF-8'}
            self.assertEqual(self.run_tool(folder, 'create-admin', 'alice', env=env)[2].strip(), '已建好管理员“alice”。')

    def test_an_admin_made_at_the_terminal_ends_the_setup_code(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / CODE_FILE).write_text('AAAA-BBBB\n', encoding='utf-8')
            self.assertEqual(self.run_tool(folder, 'create-admin', 'alice', '--lang', 'en')[0], 0)
            self.assertFalse((Path(folder) / CODE_FILE).exists())


if __name__ == '__main__':
    unittest.main()
