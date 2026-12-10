"""The Python client in sdk/python (card object-set-api-sdk §2.7), against the service in this process: one method per operation of the golden document, the
object-set calls end to end, refusals as exceptions with their codes, at most 3 retries after Retry-After, no redirect followed with the token, and the
quickstart's output. Kept to one world: the client adds no dependency and the suite's time."""
from __future__ import annotations

import contextlib
import http.server
import importlib.util
import io
import json
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest import mock

from ontology_poc_generator import api_v1
from tests.api_v1_case import ApiCase
from tests.test_object_types import orders_upload
from tests.test_relations_many import table

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'sdk' / 'python'))
import ontopoc_client  # noqa: E402
from ontopoc_client import Client, Refused, RateLimited, SetMoved, Unconfirmed, Unreachable  # noqa: E402

QUICKSTART = ROOT / 'examples' / 'sdk' / 'quickstart.py'
GOLDEN = ROOT / 'tests' / 'golden' / 'sdk_quickstart.txt'


class SdkTests(ApiCase):
    def test_every_operation_of_the_golden_has_a_client_method(self):
        doc = json.loads((ROOT / 'docs' / 'api' / 'openapi-v1.json').read_text(encoding='utf-8'))
        ids = {op['operationId'] for methods in doc['paths'].values() for op in methods.values()}
        self.assertEqual(set(ontopoc_client.OPERATIONS), ids)
        client = Client('http://127.0.0.1:1', token='secret-token-value')
        for name in ontopoc_client.OPERATIONS.values():
            target = client
            for part in name.split('.'):
                target = getattr(target, part)
            self.assertTrue(callable(target), name)
        self.assertNotIn('secret-token-value', repr(client))   # the token is never in what the client says of itself
        self.assertEqual(ontopoc_client.__version__.split('.')[0], '1')

    def test_the_client_reads_pages_aggregates_hops_calls_and_requests_and_raises_refusals_by_code(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            bob_token = self.token(team, base, 'bob', scope='all').token
            c = Client(base, token=bob_token, language='en')
            orders = c.objects('order').where('金额', 'gt', '50000')
            rows = list(orders.iterate(page_size=7))
            old = team['bob'].post('/api/workspace/explore/table', {'query': {'type': 'order', 'filters': [{'field': '金额', 'op': 'gt', 'value': '50000'}]}})[1]
            self.assertEqual(len(rows), old['total'])
            self.assertEqual(len({r['订单号'] for r in rows}), len(rows))   # rows as dicts by property, no row twice
            first = orders.page(page_size=2)
            self.assertEqual((len(first.rows), first.total, first.standing['confirmed']), (2, old['total'], True))
            self.assertIn('订单', first.datasets)
            self.assertEqual(orders.aggregate('count').value, old['total'])
            groups = c.objects('order').view('有效订单').aggregate('sum', measure='金额', group_by='状态码').groups
            self.assertEqual({g['key'] for g in groups}, {'0', '1'})
            customers = c.objects('order').where('金额', 'gt', '50000').linked('order_customer')
            self.assertGreater(len(list(customers.iterate())), 0)
            self.assertEqual(c.types('customer')['type']['id'], 'customer')
            self.assertIn('types', c.ontology()['definitions'])
            self.assertEqual(c.openapi()['info']['title'], api_v1.openapi()['info']['title'])
            with self.assertRaises(Refused) as no:
                c.functions.call('nothing')
            self.assertEqual((no.exception.code, no.exception.status), ('no_function', 404))   # a function call keeps its own code
            with self.assertRaises(Refused) as no:
                c.actions.request('quarantine', key={'订单号': 'x'}, reason='checking')
            self.assertEqual(no.exception.code, 'no_action')
            self.assertIsInstance(c.actions.requests()['requests'], list)
            # a definition put forward and not confirmed: Unconfirmed, with the standing
            self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [table('parts', [{'part': 'P1'}, {'part': 'P2'}])]})[0], 200)
            self.assertEqual(team['ann'].post('/api/workspace/types', {'english_name': 'part', 'name': 'Part', 'dataset': 'parts', 'key': ['part'],
                                                                     'properties': [{'column': 'part'}]})[0], 200)
            bob = Client(base, token=bob_token)
            with self.assertRaises(Unconfirmed) as no:
                bob.objects('part').page()
            self.assertFalse(no.exception.standing['confirmed'])
            self.assertFalse(bob.objects('part').page(confirmed_only=False).standing['confirmed'])   # a builder may read it grey
            # the data moved under a set being read: SetMoved
            pages = c.objects('order').iterate(page_size=50)
            next(pages)
            self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [orders_upload(lambda r, i: {**r, '数量': '99'} if i == 3 else r)]})[0], 200)
            with self.assertRaises(SetMoved):
                list(pages)

    def test_a_busy_or_limited_answer_is_retried_three_times_after_retry_after_then_raised(self):
        with self.service(real_limits=True) as (base, out):
            team = self.api_world(base)
            waits = []
            c = Client(base, token=team['lena_token'].token, sleep=waits.append)
            with mock.patch.object(api_v1, '_clock', lambda: 50.0):
                for _ in range(20):
                    c.types('order')
                with self.assertRaises(RateLimited) as no:
                    c.types('order')
            self.assertEqual(waits, [1.0, 1.0, 1.0])
            self.assertEqual(no.exception.code, 'rate_limited')

    def test_no_redirect_is_followed_and_the_token_goes_nowhere_else(self):
        seen = []

        class Elsewhere(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get('Authorization'))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        class Moving(Elsewhere):
            def do_GET(self):
                self.send_response(302)
                self.send_header('Location', f'http://127.0.0.1:{other.server_port}/api/v1/ontology')
                self.end_headers()

        with _served(Elsewhere) as other, _served(Moving) as moving:
            with self.assertRaises(Refused) as no:
                Client(f'http://127.0.0.1:{moving.server_port}', token='secret-token').ontology()
            self.assertEqual(no.exception.status, 302)
            self.assertEqual(seen, [])

    def test_a_service_that_cannot_be_reached_raises_unreachable(self):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]   # closed when the block ends: nothing listens there
        with self.assertRaises(Unreachable) as no:
            Client(f'http://127.0.0.1:{port}', token='secret-token-value', timeout=5).ontology()
        self.assertIsInstance(no.exception, Refused)
        self.assertEqual((no.exception.status, no.exception.code), (0, 'unreachable'))
        self.assertNotIn('secret-token-value', str(no.exception))

    def test_a_token_goes_over_plain_http_only_to_this_machine(self):
        for base in ('http://ontopoc.example.com', 'http://10.0.0.5:8767', 'http://127.0.0.1.example.com', 'ftp://127.0.0.1', 'http://localhost.example.com:1',
                     'ontopoc.example.com', 'http://[::ffff:10.0.0.5]:1'):
            with self.assertRaises(ValueError, msg=base):
                Client(base, token='secret-token-value')
        for base in ('https://ontopoc.example.com', 'http://127.0.0.1:8767', 'http://127.1.2.3', 'http://localhost:8767', 'http://LOCALHOST', 'http://[::1]:8767'):
            Client(base, token='secret-token-value')
        Client('http://ontopoc.example.com')   # no token, nothing to keep

    def test_the_quickstart_prints_the_golden(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            token = self.token(team, base, 'bob').token
            spec = importlib.util.spec_from_file_location('quickstart', QUICKSTART)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            said = io.StringIO()
            module.main(base, token, out=said)
            self.assertEqual(said.getvalue(), GOLDEN.read_text(encoding='utf-8'))


@contextlib.contextmanager
def _served(handler):
    server = http.server.HTTPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == '__main__':
    unittest.main()
