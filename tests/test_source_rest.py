"""A REST API source (A2): an admin points a source at a JSON endpoint on a host the operator put on the allow list (ONTOPOC_REST_HOSTS), and a pull reads every
page of records into a new dataset version, through the same door and recheck as a database pull.

The API is a small HTTP server on 127.0.0.1 started by each test (no outside network); 127.0.0.1 is on the allow list only because the test names it. The fixtures
are invented: an order list with a status code, a nested customer and a list of labels."""
import base64
import io
import json
import sqlite3
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, quote, urlsplit

from ontology_poc_generator.workspace_store import current_dataset, dataset_records, open_workspace
from tests.test_access import Client
from tests.test_sources import ORDER_TYPE, SourceCase
from tests.test_token_no_confirm import bearer

TOKEN = 'tok-Rest-7f3a9c21e5'
ENV = 'ONTOPOC_REST_HOSTS'


def forms(secret: str) -> list[str]:
    """The token as a server might echo it: plain, and base64 of it and of the header that carried it."""
    out = [secret]
    for text in (secret, f'Bearer {secret}'):
        for encoded in (base64.b64encode(text.encode()).decode(), base64.urlsafe_b64encode(text.encode()).decode()):
            out += [encoded, encoded.rstrip('=')]
    return out


def order(i: int, code: int) -> dict:
    return {'订单号': f'R{i:03d}', '金额': f'{200 + i}.25', '状态码': code, '客户': {'名称': f'客户{i % 3}', '城市': ['东城', '西城', '南城'][i % 3]},
            '标签': ['急件', '大客户'] if i % 2 else ['普通']}


class FakeApi:
    """The JSON API under test. `orders` is what it serves; `fail` = (page, how) makes one page answer 500, slowly, or with HTML; `slow` delays every page."""

    def __init__(self):
        self.orders = [order(i, i % 3) for i in range(12)]
        self.fail, self.slow, self.seen = None, 0.0, []
        handler = self._handler()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        self.server.daemon_threads = True
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def paths(self) -> list[str]:
        return [s['path'] for s in self.seen]

    def _handler(self):
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, status, body, kind='application/json', headers=()):
                data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(data)))
                for k, v in headers:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                parts = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                api.seen.append({'path': parts.path, 'query': query, 'headers': dict(self.headers.items())})
                auth = self.headers.get('Authorization') or self.headers.get('X-Api-Key') or query.get('api_key') or ''
                if api.slow:
                    time.sleep(api.slow)
                if parts.path in ('/drip-headers', '/drip-body'):   # a listed server that never finishes: a line or a byte every 0.3 s
                    try:
                        if parts.path == '/drip-headers':
                            self.wfile.write(b'HTTP/1.1 200 OK\r\n')
                            for _ in range(30):
                                self.wfile.write(b'X-Wait: 1\r\n')
                                self.wfile.flush()
                                time.sleep(0.3)
                        else:
                            self.wfile.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100000\r\n\r\n[')
                            for _ in range(30):
                                self.wfile.write(b' ')
                                self.wfile.flush()
                                time.sleep(0.3)
                    except OSError:
                        pass
                    self.close_connection = True
                    return None
                if parts.path == '/moved':
                    return self.send(302, {}, headers=[('Location', '/orders')])
                if parts.path == '/away':   # a redirect to a name that is not on the list, though it is this same machine
                    return self.send(302, {}, headers=[('Location', f'http://localhost:{api.port}/orders')])
                if parts.path == '/orders':
                    number, size = int(query.get('page', 1)), int(query.get('per_page', 100))
                    if api.fail and api.fail[0] == number:
                        how = api.fail[1]
                        if how == 'slow':
                            time.sleep(2.5)
                        elif how == 'html':
                            return self.send(200, f'<html>maintenance {auth}</html>'.encode(), kind='text/html')
                        else:
                            return self.send(500, {'error': f'boom for {auth}'})
                    items = api.orders[(number - 1) * size:number * size]
                    return self.send(200, {'data': {'items': items}, 'meta': {'page': number}})
                if parts.path == '/offset':
                    start, limit = int(query.get('offset', 0)), int(query.get('limit', 100))
                    return self.send(200, {'items': api.orders[start:start + limit]})
                if parts.path == '/cursor':
                    at = int(query.get('cursor', 0))
                    nxt = f'/cursor?cursor={at + 5}' if at + 5 < len(api.orders) else None
                    return self.send(200, {'items': api.orders[at:at + 5], 'links': {'next': nxt}})
                if parts.path == '/echo':   # a server that writes the credential it was sent back into what it answers
                    if api.fail and api.fail[1] == 'echo-500':
                        return self.send(500, {'error': f'bad credential {auth}', 'b64': base64.b64encode(auth.encode()).decode()},
                                         headers=[('X-Echo', auth)])
                    if api.fail and api.fail[1] == 'echo-html':
                        return self.send(200, f'<p>{auth}</p>'.encode(), kind='text/html')
                    plain = auth.split(' ', 1)[-1]
                    rows = [{'id': f'E{i}', 'seen': auth, 'b64': base64.b64encode(auth.encode()).decode(), 'b64_token': base64.b64encode(plain.encode()).decode(),
                             'url': quote(plain, safe=''), 'nested': {'raw': plain, 'list': [plain, 'x']}, plain: 'as a key'} for i in range(3)]
                    return self.send(200, rows, headers=[('X-Echo', auth)])
                return self.send(404, {'error': 'no such path'})

        return Handler


class RestCase(SourceCase):
    def setUp(self):
        super().setUp()
        self.api = FakeApi()
        self.addCleanup(self.api.close)
        env = mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{self.api.port}'})
        env.start()
        self.addCleanup(env.stop)

    def rest(self, path='/orders', **more):
        fields = {'name': '订单接口', 'kind': 'rest', 'url': self.api.base + path, 'auth': 'bearer', 'secret': TOKEN, 'records_path': 'data.items',
                  'paging': {'mode': 'page', 'page_param': 'page', 'start': 1, 'size_param': 'per_page', 'size': 4},
                  'max_pages': 10, 'on_cap': 'error', 'timeout_seconds': 1, 'deadline_seconds': 30, 'max_bytes': 1_000_000, 'max_total_bytes': 5_000_000}
        return {**fields, **more}

    def rest_team(self, base, **more):
        team = self.people(base, 'ann', 'bob', 'vera', roles={'vera': 'viewer'})
        status, body = self.ask(team['admin'], 'post', '/api/workspace/sources', self.rest(**more))
        self.assertEqual(status, 200, body)
        return team

    def pull_rest(self, client, name='订单', **more):
        status, body = self.ask(client, 'post', '/api/workspace/sources/pull', {'source': '订单接口', 'table': 'records', 'name': name, **more})
        self.assertEqual(status, 200, body)
        return body['run']

    def refresh(self, client, dataset='订单'):
        status, body = self.ask(client, 'post', '/api/workspace/sources/refresh', {'dataset': dataset})
        self.assertEqual(status, 200, body)
        return body['run']

    @contextmanager
    def stored(self, out):
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            yield conn
        finally:
            conn.close()

    def held(self, out, name='订单'):
        """(the current version number, every row of it, how many versions there are)."""
        with self.stored(out) as conn:
            found = current_dataset(conn, name)
            if found is None:
                return None, [], 0
            return found['version'], dataset_records(conn, found), conn.execute('SELECT COUNT(*) FROM dataset WHERE name = ?', (name,)).fetchone()[0]


class AllowListTests(RestCase):
    def test_an_unlisted_host_is_refused_when_saved_and_with_no_list_nothing_is_allowed(self):
        with self.service() as (base, out):
            admin = self.people(base)['admin']
            status, body = self.ask(admin, 'post', '/api/workspace/sources', self.rest(url=f'http://localhost:{self.api.port}/orders'))
            self.assertEqual(status, 400, body)
            self.assertIn(ENV, body['error'])
            with mock.patch.dict('os.environ', {ENV: ''}):
                self.assertEqual(self.ask(admin, 'post', '/api/workspace/sources', self.rest())[0], 400)
            self.assertEqual(self.ask(admin, 'get', '/api/workspace/sources')[1]['sources'], [])
            self.assertEqual(self.api.seen, [])   # nothing was asked of the API while saving

    def test_a_redirect_off_the_list_is_refused_and_the_other_host_is_never_asked(self):
        with self.service() as (base, out):
            team = self.rest_team(base, url=self.api.base + '/away', paging={'mode': 'none'})
            admin = team['admin']
            status, tested = self.ask(admin, 'post', '/api/workspace/sources/test', {'name': '订单接口'})
            self.assertEqual((status, tested['status']), (200, 'failed'))
            self.assertIn('redirect_off_list', tested['note'])
            run = self.pull_rest(admin)
            self.assertEqual(run['status'], 'failed')
            self.assertEqual((run['detail']['failed_page'], run['detail']['reason']), (1, 'redirect_off_list'))
            self.assertEqual(self.api.paths(), ['/away', '/away'])   # localhost:<port>/orders was never requested
            self.assertEqual(self.held(out)[0], None)

    def test_a_redirect_that_stays_on_the_list_is_followed(self):
        with self.service() as (base, out):
            admin = self.rest_team(base, url=self.api.base + '/moved', paging={'mode': 'none'})['admin']
            run = self.pull_rest(admin)
            self.assertEqual((run['status'], run['rows']), ('success', 12), run)

    def test_a_listed_name_that_resolves_to_a_private_address_is_refused_unless_the_address_is_listed_too(self):
        from ontology_poc_generator import source_rest
        with self.service() as (base, out):
            admin = self.people(base)['admin']
            fields = self.rest(url='https://api.example.test/orders')
            with mock.patch.dict('os.environ', {ENV: 'api.example.test'}), mock.patch.object(source_rest, 'lookup', return_value=['10.0.0.5']):
                status, body = self.ask(admin, 'post', '/api/workspace/sources', fields)
                self.assertEqual(status, 400, body)
                self.assertIn('private_address', body['error'])
                with self.assertRaises(source_rest.RestError) as caught:
                    source_rest.RestSource(self.rest(url='https://api.example.test/orders'), TOKEN).first_page()
                self.assertEqual(caught.exception.code, 'private_address')
            with mock.patch.dict('os.environ', {ENV: 'api.example.test, 10.0.0.5'}), mock.patch.object(source_rest, 'lookup', return_value=['10.0.0.5']):
                self.assertEqual(self.ask(admin, 'post', '/api/workspace/sources', fields)[0], 200)
            with mock.patch.dict('os.environ', {ENV: 'api.example.test, 169.254.169.254'}), mock.patch.object(source_rest, 'lookup', return_value=['169.254.169.254']):
                status, body = self.ask(admin, 'post', '/api/workspace/sources', {**fields, 'name': 'meta'})
                self.assertEqual(status, 400, body)   # the metadata service stays refused even when someone lists it


class PortAndQueryTests(RestCase):
    def test_an_entry_without_a_port_allows_only_80_and_443_and_an_unlisted_port_is_refused(self):
        from ontology_poc_generator import source_rest
        with self.service() as (base, out):
            admin = self.people(base)['admin']
            for listed in ('127.0.0.1', f'127.0.0.1:{self.api.port + 1}'):
                with mock.patch.dict('os.environ', {ENV: listed}):
                    status, body = self.ask(admin, 'post', '/api/workspace/sources', self.rest())
                    self.assertEqual(status, 400, (listed, body))
                    self.assertIn('not_listed', body['error'])
            with mock.patch.dict('os.environ', {ENV: 'api.example.test'}), mock.patch.object(source_rest, 'lookup', return_value=['93.184.216.34']):
                source_rest.screen_url('https://api.example.test/orders')   # 443: allowed by a bare entry
                source_rest.screen_url('http://api.example.test/orders')    # 80 too
                with self.assertRaises(source_rest.RestError) as caught:
                    source_rest.screen_url('https://api.example.test:8443/orders')
                self.assertEqual(caught.exception.code, 'not_listed')
            with mock.patch.dict('os.environ', {ENV: 'api.example.test:8443'}), mock.patch.object(source_rest, 'lookup', return_value=['93.184.216.34']):
                source_rest.screen_url('https://api.example.test:8443/orders')
                with self.assertRaises(source_rest.RestError):
                    source_rest.screen_url('https://api.example.test/orders')
            self.assertEqual(self.api.seen, [])

    def test_a_key_in_the_query_string_is_refused_and_the_query_option_seals_it(self):
        with self.service() as (base, out):
            admin = self.people(base, 'ann')['admin']
            for name in ('api_key', 'Token', 'access_token', 'SIG', 'secret', 'password', 'key', 'X-Api-Key', 'appkey', 'app_key', 'AppKey', 'sessionid', 'session', 'jwt',
                         'auth', 'signature', 'mytoken', 'clientSecret', 'apikeyv2'):
                status, body = self.ask(admin, 'post', '/api/workspace/sources', self.rest(url=f'{self.api.base}/orders?{name}={TOKEN}&a=1', auth='none'))
                self.assertEqual(status, 400, (name, body))
                self.assertIn('query', body['error'])
            status, body = self.ask(admin, 'post', '/api/workspace/sources', self.rest(url=f'{self.api.base}/orders?sort=id&format=json', auth='query', query_param='api_key', paging={'mode': 'none'}))
            self.assertEqual(status, 200, body)
            self.assertEqual((body['auth'], body['query_param'], body['has_secret']), ('query', 'api_key', True))
            run = self.pull_rest(admin)
            self.assertEqual(run['status'], 'success', run)
            self.assertEqual(self.api.seen[-1]['query'].get('api_key'), TOKEN)
            self.ask(admin, 'get', '/api/workspace/sources')
            self.ask(admin, 'get', '/api/workspace/sources/%E8%AE%A2%E5%8D%95%E6%8E%A5%E5%8F%A3')
            self.assertNotIn(TOKEN, ' '.join(self.said))
            self.assertNotIn(TOKEN.encode(), self.dump(out))


class StallTests(RestCase):
    def test_a_server_that_drips_headers_or_body_is_cut_off_at_the_time_limit_and_the_run_says_timeout_on_page_1(self):
        with self.service() as (base, out):
            admin = self.rest_team(base, url=self.api.base + '/drip-headers', paging={'mode': 'none'}, timeout_seconds=1, deadline_seconds=30)['admin']
            for path in ('/drip-headers', '/drip-body'):
                self.assertEqual(self.ask(admin, 'post', '/api/workspace/sources/update', {'name': '订单接口', 'url': self.api.base + path})[0], 200)
                began = time.monotonic()
                run = self.pull_rest(admin)
                took = time.monotonic() - began
                self.assertEqual((run['status'], run['detail']['reason'], run['detail']['failed_page']), ('failed', 'timeout', 1), (path, run))
                self.assertLess(took, 3, path)
            self.assertEqual(self.ask(admin, 'post', '/api/workspace/sources/update', {'name': '订单接口', 'timeout_seconds': 5, 'deadline_seconds': 1})[0], 200)
            began = time.monotonic()
            run = self.pull_rest(admin)
            self.assertEqual((run['status'], run['detail']['reason']), ('failed', 'deadline'), run)
            self.assertLess(time.monotonic() - began, 3)


class TotalSizeTests(RestCase):
    def test_the_total_size_cap_is_50_mb_by_default_and_is_reported_or_stops_the_pull_as_configured(self):
        from ontology_poc_generator import source_rest
        self.assertEqual(source_rest.clean_config({'url': 'https://api.example.com/x'})['max_total_bytes'], 50 * 1024 * 1024)
        page = lambda n: len(json.dumps({'data': {'items': self.api.orders[(n - 1) * 8:n * 8]}, 'meta': {'page': n}}, ensure_ascii=False).encode())
        cap = page(1) + page(2) // 2   # page 2 would cross it (and the cap stays above the lowest allowed, 1024)
        with self.service() as (base, out):
            admin = self.rest_team(base, max_total_bytes=cap, on_cap='report', paging={'mode': 'page', 'size_param': 'per_page', 'size': 8})['admin']
            run = self.pull_rest(admin)
            self.assertEqual((run['status'], run['rows']), ('success', 8), run)
            self.assertEqual((run['detail']['fetch']['size_cap_reached'], run['detail']['fetch']['pages']), (True, 1))
            before = self.held(out)
            self.assertEqual(self.ask(admin, 'post', '/api/workspace/sources/update', {'name': '订单接口', 'on_cap': 'error'})[0], 200)
            run = self.refresh(admin)
            self.assertEqual((run['status'], run['detail']['reason'], run['detail']['failed_page']), ('failed', 'size_cap', 2), run)
            self.assertEqual(self.held(out), before)


class PageFailureTests(RestCase):
    def test_a_page_error_on_page_3_keeps_the_last_version_whole(self):
        with self.service() as (base, out):
            ann = self.rest_team(base)['ann']
            run = self.pull_rest(ann)
            self.assertEqual((run['status'], run['rows'], run['version']), ('success', 12, 1), run)
            before = self.held(out)
            self.api.orders = [order(i, (i + 1) % 3) for i in range(12)]   # the data moved, and page 3 now fails
            for how, reason in (('500', 'http_status'), ('html', 'not_json'), ('slow', 'timeout')):
                self.api.fail = (3, how)
                run = self.refresh(ann)
                self.assertEqual(run['status'], 'failed', run)
                self.assertEqual((run['detail']['failed_page'], run['detail']['reason']), (3, reason), run)
                self.assertIn('3', run['error'])
                self.assertEqual(self.held(out), before)   # the same version, the same rows, no new version
            self.api.fail = None
            self.assertEqual(self.refresh(ann)['version'], 2)

    def test_the_deadline_and_the_size_cap_stop_a_pull(self):
        with self.service() as (base, out):
            admin = self.rest_team(base, max_bytes=1024, paging={'mode': 'none'})['admin']
            run = self.pull_rest(admin)
            self.assertEqual((run['status'], run['detail']['reason']), ('failed', 'too_large'), run)
            self.assertEqual(self.ask(admin, 'post', '/api/workspace/sources/update', {'name': '订单接口', 'deadline_seconds': 1, 'max_bytes': 1_000_000,
                                                                                         'paging': {'mode': 'page', 'size_param': 'per_page', 'size': 4}})[0], 200)
            self.api.slow = 0.6
            run = self.pull_rest(admin)
            self.assertEqual((run['status'], run['detail']['reason']), ('failed', 'deadline'), run)
            self.assertEqual(self.held(out)[0], None)


class VersionAndRecheckTests(RestCase):
    def test_a_pull_is_a_new_version_and_a_moved_code_sends_its_meanings_back(self):
        with self.service() as (base, out):
            team = self.rest_team(base)
            ann, bob = team['ann'], team['bob']
            run = self.pull_rest(ann)
            self.assertEqual((run['status'], run['version'], run['changed']), ('success', 1, True), run)
            self.assertEqual(run['detail']['fetch']['pages'], 4)   # three full pages and the empty one that ends it
            self.assertEqual(run['detail']['fetch']['arrays'], {'标签': 12})
            page = self.ask(ann, 'get', '/api/workspace/datasets/%E8%AE%A2%E5%8D%95')[1]
            self.assertEqual(page['origin'], 'source:订单接口/records')
            self.assertEqual([c['name'] for c in page['columns']], ['订单号', '金额', '状态码', '客户.名称', '客户.城市', '标签'])
            rows = self.held(out)[1]
            self.assertEqual(json.loads(rows[1]['标签']), ['急件', '大客户'])
            self.assertEqual(self.ask(ann, 'post', '/api/workspace/types', ORDER_TYPE)[0], 200)
            for column in ('状态码', None):
                status, body = self.confirm(bob, column)
                self.assertEqual(status, 200, body)
            self.assertEqual(self.meanings(self.detail(bob))['state'], 'confirmed')
            self.api.orders = [order(i, i % 3 + 1) for i in range(12)]   # 0 is gone, 3 is new
            run = self.refresh(ann)
            self.assertEqual((run['status'], run['version'], run['changed']), ('success', 2, True), run)
            self.assertEqual(run['detail']['flagged_count'], 2)
            detail = self.detail(bob)
            self.assertEqual((self.meanings(detail)['state'], detail['state']), ('needs_look', 'needs_look'))
            self.assertIn('新出现 3', self.meanings(detail)['reason'])

    def test_offset_and_next_link_paging_read_every_record(self):
        with self.service() as (base, out):
            admin = self.rest_team(base, url=self.api.base + '/offset', records_path='items',
                                   paging={'mode': 'offset', 'offset_param': 'offset', 'limit_param': 'limit', 'limit': 5})['admin']
            run = self.pull_rest(admin, name='按偏移')
            self.assertEqual((run['status'], run['rows'], run['detail']['fetch']['pages']), ('success', 12, 3), run)
            status, body = self.ask(admin, 'post', '/api/workspace/sources', {**self.rest(url=self.api.base + '/cursor', records_path='$.items',
                                                                                            paging={'mode': 'next', 'next_field': 'links.next'}), 'name': '游标接口'})
            self.assertEqual(status, 200, body)
            status, body = self.ask(admin, 'post', '/api/workspace/sources/pull', {'source': '游标接口', 'table': 'records', 'name': '按游标'})
            self.assertEqual((status, body['run']['status'], body['run']['rows']), (200, 'success', 12), body)


class SecretTests(RestCase):
    def test_the_token_is_in_no_response_log_or_record_even_when_the_server_echoes_it(self):
        with self.service() as (base, out), mock.patch('sys.stderr', new_callable=io.StringIO) as err:
            team = self.rest_team(base, url=self.api.base + '/echo', records_path='', paging={'mode': 'none'})
            admin, ann = team['admin'], team['ann']
            tested = self.ask(admin, 'post', '/api/workspace/sources/test', {'name': '订单接口'})[1]
            self.assertEqual(tested['status'], 'ok', tested)
            self.assertIn('nested.raw', tested['columns'])
            run = self.pull_rest(ann, name='回声')
            self.assertEqual(run['status'], 'success', run)
            self.assertGreater(run['detail']['fetch']['redacted'], 0)
            self.assertEqual(self.api.seen[-1]['headers'].get('Authorization'), f'Bearer {TOKEN}')   # the token did go to the API
            for how in ('echo-500', 'echo-html'):
                self.api.fail = (1, how)
                self.assertEqual(self.refresh(ann, '回声')['status'], 'failed')
                self.assertEqual(self.ask(admin, 'post', '/api/workspace/sources/test', {'name': '订单接口'})[1]['status'], 'failed')
            self.api.fail = None
            self.ask(admin, 'get', '/api/workspace/sources')
            self.ask(admin, 'get', '/api/workspace/sources/%E8%AE%A2%E5%8D%95%E6%8E%A5%E5%8F%A3')
            self.ask(admin, 'get', '/api/workspace/sources/%E8%AE%A2%E5%8D%95%E6%8E%A5%E5%8F%A3/runs')
            self.ask(ann, 'get', '/api/workspace/sources/%E8%AE%A2%E5%8D%95%E6%8E%A5%E5%8F%A3/runs')
            self.ask(admin, 'get', '/api/workspace/datasets/%E5%9B%9E%E5%A3%B0')
            self.ask(admin, 'post', '/api/workspace/sources/update', {'name': '订单接口', 'secret': TOKEN + 'x'})
            said, stored, logged = ' '.join(self.said), self.dump(out), err.getvalue()
            for form in forms(TOKEN) + forms(TOKEN + 'x'):
                self.assertNotIn(form, said, form)
                self.assertNotIn(form.encode(), stored, form)
                self.assertNotIn(form, logged, form)
            self.assertIn('***', json.dumps(self.held(out, '回声')[1], ensure_ascii=False))

    def test_a_header_key_with_a_space_is_masked_when_the_server_echoes_only_its_bare_token(self):
        bare = 'tok/Rest+7f3a=9c21e5'   # what follows the space: echoed alone, plain, base64 and URL-encoded
        with self.service() as (base, out):
            admin = self.rest_team(base, url=self.api.base + '/echo', records_path='', paging={'mode': 'none'}, auth='header', header_name='X-Api-Key',
                                   secret=f'Token {bare}')['admin']
            run = self.pull_rest(admin, name='回声')
            self.assertEqual(run['status'], 'success', run)
            self.assertEqual(self.api.seen[-1]['headers'].get('X-Api-Key'), f'Token {bare}')
            self.ask(admin, 'get', '/api/workspace/datasets/%E5%9B%9E%E5%A3%B0')
            said, stored = ' '.join(self.said), self.dump(out)
            for form in [bare, quote(bare, safe=''), base64.b64encode(bare.encode()).decode(), base64.b64encode(bare.encode()).decode().rstrip('=')]:
                self.assertNotIn(form, said, form)
                self.assertNotIn(form.encode(), stored, form)

    def test_a_header_key_goes_in_its_own_header(self):
        with self.service() as (base, out):
            admin = self.rest_team(base, auth='header', header_name='X-Api-Key', paging={'mode': 'none'})['admin']
            self.assertEqual(self.pull_rest(admin)['status'], 'success')
            self.assertEqual(self.api.seen[-1]['headers'].get('X-Api-Key'), TOKEN)
            self.assertNotIn('Authorization', self.api.seen[-1]['headers'])
            source = self.ask(admin, 'get', '/api/workspace/sources')[1]['sources'][0]
            self.assertEqual((source['auth'], source['header_name'], source['has_secret']), ('header', 'X-Api-Key', True))
            self.assertNotIn('secret', source)


class PageCapTests(RestCase):
    def test_reaching_the_page_cap_is_reported_or_stops_the_pull_as_configured(self):
        with self.service() as (base, out):
            admin = self.rest_team(base, max_pages=2, on_cap='report')['admin']
            run = self.pull_rest(admin)
            self.assertEqual((run['status'], run['rows']), ('success', 8), run)
            self.assertEqual((run['detail']['fetch']['pages'], run['detail']['fetch']['page_cap_reached']), (2, True))
            self.assertEqual(self.ask(admin, 'post', '/api/workspace/sources/update', {'name': '订单接口', 'on_cap': 'error'})[0], 200)
            before = self.held(out)
            run = self.refresh(admin)
            self.assertEqual((run['status'], run['detail']['reason'], run['detail']['failed_page']), ('failed', 'page_cap', 2), run)
            self.assertEqual(self.held(out), before)


class TokenTests(RestCase):
    def test_an_api_token_cannot_configure_or_pull_a_source(self):
        with self.service() as (base, out):
            team = self.rest_team(base)
            admin, ann = team['admin'], team['ann']
            self.assertEqual(self.pull_rest(ann)['status'], 'success')   # a builder at the page may pull
            admin_token = admin.post('/api/auth/tokens', {'label': 'admin agent', 'scope': 'all'})[1]['token']
            ann_token = ann.post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]['token']
            agent = Client(base)
            for token in (admin_token, ann_token):
                for path, payload in (('/api/workspace/sources', {**self.rest(), 'name': '另一个'}), ('/api/workspace/sources/update', {'name': '订单接口', 'max_pages': 3}),
                                      ('/api/workspace/sources/test', {'name': '订单接口'}), ('/api/workspace/sources/delete', {'name': '订单接口'}),
                                      ('/api/workspace/sources/pull', {'source': '订单接口', 'table': 'records', 'name': '代理拉的'}),
                                      ('/api/workspace/sources/refresh', {'dataset': '订单'})):
                    status, body = agent.post(path, payload, **bearer(token))
                    self.assertEqual(status, 403, (path, body))
                    if token == admin_token or path.endswith(('/pull', '/refresh')):   # a builder's token on an admin's route is refused for the role first
                        self.assertTrue(body.get('needs_person'), (path, body))
            self.assertEqual(len(self.ask(admin, 'get', '/api/workspace/sources')[1]['sources']), 1)
            self.assertEqual(self.held(out)[2], 1)   # no version from a token
            schedule = {'name': '代理的调度', 'kind': 'source', 'target': '订单接口', 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC'}
            for token in (admin_token, ann_token):   # a schedule is a pull later: a token cannot make one for a source, or change one
                status, body = agent.post('/api/workspace/schedules', schedule, **bearer(token))
                self.assertEqual((status, body.get('needs_person')), (403, True), body)
            status, made = self.ask(ann, 'post', '/api/workspace/schedules', {**schedule, 'name': '人设的调度'})
            self.assertEqual(status, 200, made)
            self.assertEqual(self.ask(ann, 'post', '/api/workspace/schedules/update', {'id': made['id'], 'enabled': False})[0], 200)   # paused by its maker
            for token in (admin_token, ann_token):
                status, body = agent.post('/api/workspace/schedules/update', {'id': made['id'], 'enabled': True}, **bearer(token))
                self.assertEqual((status, body.get('needs_person')), (403, True), body)
                status, body = agent.post('/api/workspace/schedules/update', {'id': made['id'], 'minute': 5}, **bearer(token))
                self.assertEqual((status, body.get('needs_person')), (403, True), body)
                for spelled in (str(made['id']), float(made['id']), f' {made["id"]}'):   # an id spelled another way finds no other door
                    for change in ({'enabled': True}, {'minute': 7}):
                        status, body = agent.post('/api/workspace/schedules/update', {'id': spelled, **change}, **bearer(token))
                        self.assertIn(status, (400, 403), (spelled, change, body))
                status, body = ann.post('/api/workspace/schedules/update', {'id': str(made['id']), 'enabled': True})
                self.assertEqual(status, 400, body)   # a person's request with an id that is not a whole number is refused too
            listed = self.ask(admin, 'get', '/api/workspace/schedules')[1]['schedules'][0]
            self.assertEqual((listed['enabled'], listed['minute']), (False, 0))
            self.assertEqual(self.ask(ann, 'post', '/api/workspace/schedules/update', {'id': made['id'], 'enabled': True})[0], 200)
            self.api.orders = [order(i, (i + 2) % 3) for i in range(12)]
            self.server.run_schedules(datetime.now(timezone.utc) + timedelta(hours=2))   # the person's schedule runs; nothing a token made does
            self.assertEqual(self.held(out)[2], 2)
            self.assertEqual([s['name'] for s in self.ask(admin, 'get', '/api/workspace/schedules')[1]['schedules']], ['人设的调度'])
            self.assertEqual(agent.get('/api/workspace/sources', **bearer(ann_token))[0], 200)   # reading stays open


class OldFileTests(unittest.TestCase):
    def test_a_file_made_before_rest_sources_opens_with_its_sources_kept_and_takes_a_rest_one(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as out:
            path = Path(out) / 'workspace.sqlite'
            conn = open_workspace(path)
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'data_source'").fetchone()[0]
            conn.executescript('PRAGMA legacy_alter_table = ON; DROP TABLE data_source;' + sql.replace(", 'rest'", '').replace(', rest_json TEXT', '') + ';')
            for i, name in ((3, '旧库'), (7, '另一个'), (9, '删掉的')):
                conn.execute("INSERT INTO data_source(id, name, kind, host, port, database, username, secret, created_at, updated_at) VALUES (?, ?, 'mysql', 'db', 3306, 'd', 'u', 's', 't', 't')", (i, name))
            conn.execute('DELETE FROM data_source WHERE id = 9')   # the highest id was given out once: it is never given out again
            conn.execute('PRAGMA user_version = 0')   # a file from before versions: opening it runs the old steps
            conn.close()
            conn = open_workspace(path)
            try:
                self.assertEqual(conn.execute('SELECT id, name, kind FROM data_source ORDER BY id').fetchall(), [(3, '旧库', 'mysql'), (7, '另一个', 'mysql')])
                made = conn.execute("INSERT INTO data_source(name, kind, host, port, database, username, secret, created_at, updated_at, rest_json) VALUES ('接口', 'rest', 'h', 443, '', '', 's', 't', 't', '{}')").lastrowid
                self.assertEqual(made, 10)
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()
