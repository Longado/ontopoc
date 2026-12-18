"""A15: HTTP write-back on an action. A builder sets a method, a URL, headers (a value may be a sealed secret), query values and a JSON body template on an
action; it is confirmed like the action's other settings. Once a change is approved and written, the service's own sender (never the request, never under a
lock) sends the body rendered from the written row to a host on the operator's allow list (ONTOPOC_WRITEBACK_HOSTS), checked after DNS and on every redirect,
with a timeout per attempt, a total deadline and up to 3 tries. Every attempt is recorded: the body sent (secrets masked), the status, the duration, the attempt
number, a reason code and a scrubbed excerpt of the answer. A builder may test-send from a chosen row (it is shown first) and resend; a token may do neither.

Every request goes to a receiver on 127.0.0.1 started here; nothing leaves this machine."""
import base64
import contextlib
import io
import json
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import quote

from ontology_poc_generator import notice_email, notices, object_actions, source_rest, writeback
from ontology_poc_generator.workspace_store import now_text, open_workspace
from tests.test_access import Client
from tests.test_derived_properties import DerivedTestCase, ORDER
from tests.test_explorer import ORDERS
from tests.test_object_types import orders_upload

ENV = 'ONTOPOC_WRITEBACK_HOSTS'
ACTION = {'name': 'set_days', 'type': 'order', 'properties': ['交付天数'], 'description': 'delivery days agreed again with the customer'}
THE_ORDER = ORDERS[0]
OTHER_ORDER = ORDERS[1]
SECRET = 'wb-Plover-7302-never-shown'
BODY = json.dumps({'order': '${row.订单号}', 'days': '${row.交付天数}', 'amount': '${row.金额}', 'action': '${action.name}', 'record': '${action.record}',
                   'run': '${run.id}', 'by': '${person.name}'}, ensure_ascii=False)


class Receiver:
    """An HTTP server on this machine that keeps every request. `statuses`: the status of each answer in turn (the last one repeats); `delay`: seconds before
    answering; `location`: answer 307 with this Location; `echo`: answer with every request header and the body, plain and in base64."""

    def __init__(self, statuses=(200,), delay=0.0, location=None, echo=False, moved=307, once=False, answer=None):
        self.requests, self.statuses, self.delay, self.location, self.echo = [], list(statuses), delay, location, echo
        self.moved, self.once, self.answer = moved, once, answer   # the redirect's status; redirect the first request only; a function of the request's headers -> the answer
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_any(self):
                size = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(size) if size else b''
                receiver.requests.append({'method': self.command, 'path': self.path, 'headers': dict(self.headers.items()), 'body': body})
                if receiver.delay:
                    time.sleep(receiver.delay)
                status = receiver.statuses.pop(0) if len(receiver.statuses) > 1 else receiver.statuses[0]
                moving = receiver.location and not (receiver.once and len(receiver.requests) > 1)
                if moving:
                    status = receiver.moved
                answer = receiver.answer(dict(self.headers.items())) if receiver.answer else b'{"ok": true}'
                if receiver.echo:
                    said = '\n'.join(f'{k}: {v}' for k, v in self.headers.items()) + '\n' + body.decode('utf-8', 'replace')
                    answer = (said + '\n' + base64.b64encode(said.encode()).decode() + '\n'
                              + '\n'.join(base64.b64encode(v.encode()).decode() for v in self.headers.values())).encode()
                try:
                    self.send_response(status)
                    if moving:
                        self.send_header('Location', receiver.location)
                    self.send_header('Content-Length', str(len(answer)))
                    self.end_headers()
                    self.wfile.write(answer)
                except OSError:
                    pass

            do_POST = do_PUT = do_PATCH = do_GET = do_DELETE = handle_any

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.url = f'http://127.0.0.1:{self.port}'

    def __enter__(self):
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def config(url, **more):
    return {'method': 'POST', 'url': url + '/hooks/orders', 'headers': [{'name': 'X-Source', 'value': 'ontopoc'}], 'query': [{'name': 'order', 'value': '${row.订单号}'}],
            'body': BODY, 'tries': 3, 'backoff_seconds': 0, 'timeout_seconds': 2, 'deadline_seconds': 20, **more}


def bearer(token):
    return {'headers': {'Authorization': f'Bearer {token}', 'Accept-Language': 'en'}, 'origin': None}


class WritebackCase(DerivedTestCase):
    def ready(self, base):
        """Orders confirmed (Ann proposes, Bob confirms), and the action, put forward by Ann and confirmed by Bob."""
        team = self.team(base)
        self.foundation(team, types=(ORDER,), relations=[])
        self.assertEqual(team['ann'].post('/api/workspace/actions', ACTION)[0], 200)
        self.confirm_action(team['bob'])
        return team

    def confirm_action(self, client):
        shown = client.get('/api/workspace/actions/' + quote(ACTION['name']))[1]
        status, body = client.post('/api/workspace/actions/confirm', {'id': ACTION['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)

    def save(self, client, wb):
        shown = client.get('/api/workspace/actions/' + quote(ACTION['name']))[1]
        return client.post('/api/workspace/writeback', {'action': ACTION['name'], 'version': shown['version'], 'writeback': wb})

    def set_up(self, team, wb):
        """Ann saves the write-back and Bob confirms the action again."""
        status, body = self.save(team['ann'], wb)
        self.assertEqual(status, 200, body)
        self.confirm_action(team['bob'])

    def submit(self, client, order=THE_ORDER, days='45', **more):
        status, body = client.post('/api/workspace/actions/submit', {'action': ACTION['name'], 'key': {'订单号': order['订单号']}, 'params': {'交付天数': days}, 'reason': 'customer asked'}, **more)
        self.assertEqual(status, 200, body)
        return body['record']

    def approve(self, client, record, **more):
        return client.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}, **more)

    def sends(self, client):
        status, body = client.get('/api/workspace/writeback?action=' + quote(ACTION['name']))
        self.assertEqual(status, 200, body)
        return body['sends']

    def settled(self, out, within=15.0):
        """Wait until the service's sender has dealt with every queued write-back (it sends them after the request, from its own thread)."""
        end = time.monotonic() + within
        while time.monotonic() < end:
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                left = conn.execute("SELECT COUNT(*) FROM writeback_send WHERE state IN ('queued', 'sending')").fetchone()[0]
            except sqlite3.OperationalError:
                left = 0
            finally:
                conn.close()
            if not left:
                return
            time.sleep(0.05)
        self.fail('queued write-backs were not dealt with in time')

    def count_sends(self, out):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return conn.execute('SELECT COUNT(*) FROM writeback_send').fetchone()[0]
        except sqlite3.OperationalError:
            return 0
        finally:
            conn.close()


class SaveChecksTests(WritebackCase):
    def test_an_unknown_reference_is_refused_at_save(self):
        with Receiver() as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            for bad, named in (('${row.no_such_column}', 'no_such_column'), ('${action.colour}', 'colour'), ('${run.when}', 'when'), ('${person.age}', 'age'),
                               ('${weather.today}', 'weather'), ('${row.}', '${row.}')):
                with self.subTest(bad=bad):
                    status, body = self.save(ann, config(hook.url, body=json.dumps({'x': bad})))
                    self.assertEqual(status, 400, body)
                    self.assertIn(named, body['error'])
                    status, body = self.save(ann, config(hook.url, query=[{'name': 'q', 'value': bad}]))
                    self.assertEqual(status, 400, body)
            self.assertEqual(ann.post('/api/workspace/types/privacy', {'id': 'order', 'column': '金额', 'hide_values': True})[0], 200)   # a don't-send column
            status, body = self.save(ann, config(hook.url))
            self.assertEqual(status, 400, body)
            self.assertIn('金额', body['error'])
            self.assertEqual(ann.post('/api/workspace/types/privacy', {'id': 'order', 'column': '金额', 'hide_values': False})[0], 200)
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)   # a hidden column
            status, body = self.save(ann, config(hook.url))
            self.assertEqual(status, 400, body)
            self.assertIn('金额', body['error'])
            body_without = json.dumps({'order': '${row.订单号}', 'days': '${row.交付天数}'}, ensure_ascii=False)
            status, body = self.save(ann, config(hook.url, body=body_without))   # the same, without the hidden column, is taken
            self.assertEqual(status, 200, body)
            self.assertEqual(ann.get('/api/workspace/actions/' + quote(ACTION['name']))[1]['state'], 'checked')   # confirmed like the action's other settings
            self.assertEqual(self.count_sends(out), 0)


class HostTests(WritebackCase):
    def test_an_unlisted_host_is_refused_at_save_and_at_send(self):
        with Receiver() as hook, Receiver() as elsewhere, self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            with mock.patch.dict('os.environ', {ENV: ''}):   # a list that names nothing: write-back is not set up on this server (readiness says so too)
                status, body = self.save(ann, config(hook.url))
                self.assertEqual(status, 400, body)
                self.assertIn('not_set_up', body['error'])
            with mock.patch.dict('os.environ', {ENV: 'hooks.example.test'}):
                status, body = self.save(ann, config(hook.url))
                self.assertEqual(status, 400, body)
                self.assertIn('not_listed', body['error'])
            with mock.patch.dict('os.environ', {ENV: 'hooks.example.test'}), mock.patch.object(source_rest, 'lookup', return_value=['10.0.0.5']):
                status, body = self.save(ann, config('http://hooks.example.test'))
                self.assertEqual(status, 400, body)   # DNS to a private address the list does not name
                self.assertIn('private_address', body['error'])
            with mock.patch.dict('os.environ', {ENV: 'hooks.example.test'}):
                with mock.patch.object(source_rest, 'lookup', return_value=['93.184.216.34']):
                    self.set_up(team, config('http://hooks.example.test'))
                with mock.patch.object(source_rest, 'lookup', return_value=['10.0.0.5']):   # the name now points inside
                    status, answer = self.approve(ann, self.submit(bob))
                    self.assertEqual((status, answer.get('state')), (200, 'approved'), answer)
                    self.settled(out)
            [sent] = self.sends(ann)
            self.assertEqual((sent['state'], sent['reason']), ('failed', 'private_address'))
            self.assertEqual(len(sent['attempts']), 1)   # an address refused is not tried again
            with mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port},127.0.0.1:{elsewhere.port}'}):
                hook.location = elsewhere.url + '/stolen'   # both listed, but a redirect goes only to the same host and port
                self.set_up(team, config(hook.url))
                status, answer = self.approve(ann, self.submit(bob, order=OTHER_ORDER))
                self.assertEqual(status, 200, answer)
                self.settled(out)
            latest = self.sends(ann)[0]
            self.assertEqual((latest['state'], latest['reason']), ('failed', 'redirect_off_host'))
            self.assertEqual(len(hook.requests), 1)
            self.assertEqual(elsewhere.requests, [])


class WhenSentTests(WritebackCase):
    def test_nothing_is_sent_before_approval_and_nothing_if_the_write_fails(self):
        with Receiver() as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            self.set_up(team, config(hook.url))
            record = self.submit(bob)
            time.sleep(0.5)
            self.assertEqual((hook.requests, self.count_sends(out)), ([], 0))   # submitted, not approved
            self.assertEqual(ann.post('/api/workspace/actions/decide', {'id': record, 'decision': 'reject'})[0], 200)
            time.sleep(0.3)
            self.assertEqual((hook.requests, self.count_sends(out)), ([], 0))   # rejected
            record = self.submit(bob)
            with mock.patch.object(object_actions, 'apply_upload', side_effect=ValueError('the disk said no')):
                status, body = self.approve(ann, record)
            self.assertEqual(status, 409, body)   # the write failed: nothing queued with it
            time.sleep(0.5)
            self.assertEqual((hook.requests, self.count_sends(out)), ([], 0))
            record = self.submit(bob, days='46')
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [orders_upload(lambda r, i: {**r, '交付天数': str(int(r['交付天数']) + 7)} if i == 0 else r)]})[0], 200)   # the data moved under the submission
            status, body = self.approve(ann, record)
            self.assertEqual((status, body.get('state')), (200, 'needs_look'), body)
            time.sleep(0.5)
            self.assertEqual((hook.requests, self.count_sends(out)), ([], 0))


class RecordTests(WritebackCase):
    def test_the_record_body_equals_what_the_server_received(self):
        with Receiver() as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            self.set_up(team, config(hook.url))
            record = self.submit(bob)
            status, answer = self.approve(ann, record)
            self.assertEqual((status, answer.get('state')), (200, 'approved'), answer)
            self.settled(out)
            [got] = hook.requests
            [sent] = self.sends(ann)
            self.assertEqual((sent['state'], sent['reason'], sent['status'], sent['test'], sent['record']), ('sent', 'ok', 200, False, record))
            [attempt] = sent['attempts']
            self.assertEqual((attempt['attempt'], attempt['status'], attempt['reason']), (1, 200, 'ok'))
            self.assertIsInstance(attempt['duration_ms'], int)
            self.assertEqual(attempt['body'].encode('utf-8'), got['body'])   # what the record says was sent is what arrived
            self.assertEqual(sent['body'].encode('utf-8'), got['body'])
            self.assertEqual(attempt['excerpt'], '{"ok": true}')
            said = json.loads(got['body'])
            self.assertEqual(said, {'order': THE_ORDER['订单号'], 'days': '45', 'amount': THE_ORDER['金额'], 'action': ACTION['name'], 'record': str(record),
                                    'run': str(sent['id']), 'by': 'Ann'})   # the row as written, by the person who approved
            self.assertEqual((got['method'], got['path']), ('POST', '/hooks/orders?order=' + quote(THE_ORDER['订单号'])))
            self.assertEqual(got['headers']['X-Source'], 'ontopoc')

    def test_a_test_send_shows_the_body_from_a_chosen_row_first_and_is_marked_test(self):
        with Receiver() as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann = team['ann']
            self.assertEqual(self.save(ann, config(hook.url))[0], 200)   # not confirmed yet: a test send is how it is tried before
            status, shown = ann.post('/api/workspace/writeback/preview', {'action': ACTION['name'], 'key': {'订单号': OTHER_ORDER['订单号']}})
            self.assertEqual(status, 200, shown)
            self.assertEqual(json.loads(shown['body'])['order'], OTHER_ORDER['订单号'])
            self.assertEqual(hook.requests, [])   # shown, not sent
            status, body = ann.post('/api/workspace/writeback/test', {'action': ACTION['name'], 'key': {'订单号': OTHER_ORDER['订单号']}, 'digest': 'not what was shown'})
            self.assertEqual(status, 409, body)
            status, body = ann.post('/api/workspace/writeback/test', {'action': ACTION['name'], 'key': {'订单号': OTHER_ORDER['订单号']}, 'digest': shown['digest']})
            self.assertEqual(status, 200, body)
            self.settled(out)
            [got] = hook.requests
            [sent] = self.sends(ann)
            self.assertEqual((sent['test'], sent['state'], sent['record']), (True, 'sent', None))
            self.assertEqual(got['body'], shown['body'].encode('utf-8'))
            self.assertEqual(sent['body'], shown['body'])


class SecretTests(WritebackCase):
    def test_a_secret_never_appears_anywhere_even_when_echoed(self):
        err = io.StringIO()
        with Receiver(echo=True) as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out), contextlib.redirect_stderr(err):
            team = self.ready(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            wb = config(hook.url, headers=[{'name': 'X-Api-Key', 'secret': SECRET}, {'name': 'X-Source', 'value': 'ontopoc'}])
            self.set_up(team, wb)
            status, answer = self.approve(ann, self.submit(bob))
            self.assertEqual(status, 200, answer)
            preview = ann.post('/api/workspace/writeback/preview', {'action': ACTION['name'], 'key': {'订单号': OTHER_ORDER['订单号']}})
            self.assertEqual(preview[0], 200, preview)
            self.settled(out)
            [got] = hook.requests
            self.assertEqual(got['headers']['X-Api-Key'], SECRET)   # it was really sent
            [sent] = self.sends(ann)
            self.assertEqual(sent['state'], 'sent')
            self.assertIn('***', sent['attempts'][0]['excerpt'])
            self.assertLessEqual(len(sent['attempts'][0]['excerpt'].encode('utf-8')), 1024)
            forms = {SECRET, base64.b64encode(SECRET.encode()).decode(), base64.b64encode(SECRET.encode()).decode().rstrip('='),
                     base64.urlsafe_b64encode(SECRET.encode()).decode()}
            seen = [json.dumps(c.get('/api/workspace/writeback?action=' + quote(ACTION['name'])), ensure_ascii=False) for c in (ann, bob, admin)]
            seen += [json.dumps(c.get('/api/workspace/actions/' + quote(ACTION['name'])), ensure_ascii=False) for c in (ann, admin)]
            seen += [json.dumps(preview, ensure_ascii=False), err.getvalue()]
            conn = sqlite3.connect(out / 'workspace.sqlite')
            for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                seen.extend(json.dumps(row, ensure_ascii=False, default=str) for row in conn.execute(f'SELECT * FROM "{table}"'))
            for text in seen:
                for leaked in forms:
                    self.assertNotIn(leaked, text)
                self.assertNotIn('Plover', text)
            status, body = self.save(ann, {**wb, 'headers': [{'name': 'X-Api-Key', 'secret': True}, {'name': 'X-Source', 'value': 'ontopoc'}]})   # kept, unseen
            self.assertEqual(status, 200, body)
            status, body = self.save(ann, {**wb, 'headers': [{'name': 'Authorization', 'value': 'Bearer ' + SECRET}]})   # a key-like header in plain text
            self.assertEqual(status, 400, body)
            self.assertNotIn(SECRET, json.dumps(body))


class LimitTests(WritebackCase):
    def test_a_slow_server_does_not_delay_the_approval_and_the_deadline_holds(self):
        DELAY = 5   # seconds the receiver takes to answer
        with Receiver(delay=DELAY) as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            self.set_up(team, config(hook.url, timeout_seconds=1, deadline_seconds=2, tries=3, backoff_seconds=0))
            record = self.submit(bob)
            started = time.monotonic()
            status, answer = self.approve(ann, record)
            took = time.monotonic() - started
            self.assertEqual((status, answer.get('state')), (200, 'approved'), answer)
            self.assertLess(took, 1.0)   # the approval does not wait on the receiver
            time.sleep(0.2)
            started = time.monotonic()
            self.submit(bob, order=OTHER_ORDER)   # another write goes on while the sender waits
            self.assertLess(time.monotonic() - started, 1.0)
            self.settled(out, within=8)   # a send that waited out 3 tries of 5 s (15 s) is not settled by then, however slow the machine is
            [sent] = self.sends(ann)
            self.assertEqual(sent['state'], 'failed')
            self.assertIn(sent['reason'], ('timeout', 'deadline'))
            self.assertLessEqual(len(sent['attempts']), 2)
            # the time the send spent on the receiver, as the service recorded it (not the test's wall clock, which a loaded machine stretches): every try was cut at its
            # timeout and all of them together stayed inside the deadline plus one timeout, so well under the 5 s the receiver would have taken for even one answer
            spent = sum(a['duration_ms'] for a in sent['attempts']) / 1000
            self.assertTrue(all(a['duration_ms'] / 1000 < DELAY for a in sent['attempts']), sent['attempts'])
            self.assertLess(spent, DELAY, sent['attempts'])   # deadline 2 s + the try that began before it (1 s) = 3 s at most

    def test_three_tries_then_failed_and_a_manual_resend_sends_again_and_is_recorded(self):
        with Receiver(statuses=(503,)) as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            self.set_up(team, config(hook.url))
            record = self.submit(bob)
            self.assertEqual(self.approve(ann, record)[0], 200)
            self.settled(out)
            [failed] = self.sends(ann)
            self.assertEqual((failed['state'], failed['reason'], failed['status']), ('failed', 'http_status', 503))
            self.assertEqual([(a['attempt'], a['status'], a['reason']) for a in failed['attempts']], [(1, 503, 'http_status'), (2, 503, 'http_status'), (3, 503, 'http_status')])
            self.assertEqual(len(hook.requests), 3)
            self.assertTrue(failed['can_resend'])
            hook.statuses = [200]
            status, body = bob.post('/api/workspace/writeback/resend', {'id': failed['id']})
            self.assertEqual(status, 200, body)
            self.settled(out)
            again, first = self.sends(ann)
            self.assertEqual(first['id'], failed['id'])
            self.assertEqual((again['state'], again['resend_of'], again['record'], again['created_by']), ('sent', failed['id'], record, 'Bob'))
            self.assertEqual(len(hook.requests), 4)
            self.assertEqual(hook.requests[3]['body'], hook.requests[0]['body'])   # the same body as was approved
            self.assertEqual(again['attempts'][0]['body'].encode('utf-8'), hook.requests[3]['body'])


class TokenTests(WritebackCase):
    def test_a_token_cannot_configure_test_send_or_resend(self):
        with Receiver(statuses=(500, 500, 500)) as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            token = ann.post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
            agent = Client(base)
            shown = ann.get('/api/workspace/actions/' + quote(ACTION['name']))[1]
            status, body = agent.post('/api/workspace/writeback', {'action': ACTION['name'], 'version': shown['version'], 'writeback': config(hook.url)}, **bearer(token))
            self.assertEqual(status, 403, body)
            self.assertIn('Write-back', body['error'])
            self.assertEqual(ann.get('/api/workspace/writeback?action=' + quote(ACTION['name']))[1]['config'], None)
            self.set_up(team, config(hook.url, tries=1))
            for path, payload in (('/api/workspace/writeback/preview', {'action': ACTION['name'], 'key': {'订单号': THE_ORDER['订单号']}}),
                                  ('/api/workspace/writeback/test', {'action': ACTION['name'], 'key': {'订单号': THE_ORDER['订单号']}, 'digest': 'x'})):
                status, body = agent.post(path, payload, **bearer(token))
                self.assertEqual(status, 403, (path, body))
            record = self.submit(agent, **bearer(token))   # an action a token requests still waits for a person's approval
            time.sleep(0.3)
            self.assertEqual(hook.requests, [])
            self.assertEqual(self.approve(agent, record, **bearer(token))[0], 403)
            self.assertEqual(self.approve(bob, record)[0], 200)
            self.settled(out)
            [sent] = self.sends(ann)
            self.assertEqual(sent['state'], 'failed')
            status, body = agent.post('/api/workspace/writeback/resend', {'id': sent['id']}, **bearer(token))
            self.assertEqual(status, 403, body)
            self.assertEqual(agent.get('/api/workspace/writeback?action=' + quote(ACTION['name']), **bearer(token))[0], 200)   # reading stays open
            time.sleep(0.3)
            self.assertEqual(len(self.sends(ann)), 1)
            self.assertEqual(len(hook.requests), 1)



class ReviewTests(WritebackCase):
    """The fixes after the first review: redirects, a bearer token's bare part, a column hidden after a send, undo, the idempotency key, metadata names."""

    def test_only_307_and_308_are_followed_and_other_redirects_are_final(self):
        for code, followed in ((301, False), (302, False), (303, False), (307, True), (308, True)):
            with self.subTest(code=code), Receiver(location='/done', moved=code, once=True) as hook, \
                    mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
                team = self.ready(base)
                ann, bob = team['ann'], team['bob']
                self.set_up(team, config(hook.url))
                self.assertEqual(self.approve(ann, self.submit(bob))[0], 200)
                self.settled(out)
                [sent] = self.sends(ann)
                if followed:
                    self.assertEqual([(r['method'], r['path'].split('?')[0]) for r in hook.requests], [('POST', '/hooks/orders'), ('POST', '/done')])
                    self.assertEqual(hook.requests[1]['body'], hook.requests[0]['body'])
                    self.assertEqual(sent['state'], 'sent')
                else:
                    self.assertEqual(len(hook.requests), 1)   # the body goes once: a 303 after a write must not write again
                    self.assertEqual((sent['state'], sent['reason'], sent['status']), ('failed', 'redirect_refused', code))
                    self.assertEqual(len(sent['attempts']), 1)   # final, not retried

    def test_the_bare_token_of_a_bearer_secret_is_masked_in_every_form(self):
        token = 'wbtok/Kestrel+5521=bare'
        forms = (token, base64.b64encode(token.encode()).decode(), base64.b64encode(token.encode()).decode().rstrip('='),
                 base64.urlsafe_b64encode(token.encode()).decode(), quote(token, safe=''))

        def answer(headers):
            bare = headers.get('Authorization', '').split(' ', 1)[-1]
            return f'invalid token {bare}; b64 {base64.b64encode(bare.encode()).decode()}; url {quote(bare, safe="")}'.encode()
        with Receiver(statuses=(401,), answer=answer) as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            self.set_up(team, config(hook.url, headers=[{'name': 'Authorization', 'secret': 'Bearer ' + token}]))
            self.assertEqual(self.approve(ann, self.submit(bob))[0], 200)
            self.settled(out)
            self.assertEqual(hook.requests[0]['headers']['Authorization'], 'Bearer ' + token)
            [sent] = self.sends(ann)
            excerpt = sent['attempts'][0]['excerpt']
            self.assertEqual(excerpt.count('***'), 3, excerpt)
            for leaked in forms:
                self.assertNotIn(leaked, json.dumps(self.sends(ann), ensure_ascii=False))
        self.assertIn(token, source_rest.secret_forms('Token ' + token, ''))   # the same rule where A2's REST source scrubs
        self.assertNotIn('Token', source_rest.secret_forms('Token ' + token, ''))   # a short part (8 characters or fewer) is not masked on its own

    def test_a_column_hidden_after_a_send_hides_what_was_sent_from_whoever_it_is_kept_from(self):
        with Receiver() as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.set_up(team, config(hook.url))
            self.assertEqual(self.approve(ann, self.submit(bob))[0], 200)
            self.settled(out)
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann']]})[0], 200)
            [mine] = self.sends(ann)
            self.assertIn(THE_ORDER['金额'], mine['body'])
            [theirs] = self.sends(bob)
            self.assertEqual((theirs['state'], theirs['reason'], theirs['status'], theirs['created_at']), (mine['state'], mine['reason'], mine['status'], mine['created_at']))
            self.assertEqual((theirs['body'], theirs['url']), (None, None))
            self.assertEqual([(a['body'], a['excerpt']) for a in theirs['attempts']], [(None, None)])
            self.assertEqual([(a['status'], a['reason'], a['duration_ms']) for a in theirs['attempts']], [(a['status'], a['reason'], a['duration_ms']) for a in mine['attempts']])
            self.assertFalse(theirs['can_resend'])
            self.assertNotIn(THE_ORDER['金额'], json.dumps(bob.get('/api/workspace/writeback?action=' + quote(ACTION['name'])), ensure_ascii=False))
            self.assertIn(THE_ORDER['金额'], self.sends(admin)[0]['body'])

    def test_an_undo_is_skipped_unless_send_on_undo_is_set_and_a_person_can_resend_it(self):
        with Receiver() as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            self.set_up(team, config(hook.url))
            self.assertFalse(ann.get('/api/workspace/writeback?action=' + quote(ACTION['name']))[1]['config']['send_on_undo'])   # off by default
            record = self.submit(bob)
            self.assertEqual(self.approve(ann, record)[0], 200)
            self.settled(out)
            status, body = bob.post('/api/workspace/actions/undo', {'id': record, 'reason': 'entered twice'})
            self.assertEqual(status, 200, body)
            self.assertEqual(self.approve(ann, body['record'])[1]['state'], 'approved')
            self.settled(out)
            self.assertEqual(len(hook.requests), 1)   # the undo was not sent
            skipped = self.sends(ann)[0]
            self.assertEqual((skipped['state'], skipped['reason'], skipped['record']), ('skipped', 'undo', body['record']))
            self.assertTrue(skipped['can_resend'])
            status, again = bob.post('/api/workspace/writeback/resend', {'id': skipped['id']})
            self.assertEqual(status, 200, again)
            self.settled(out)
            self.assertEqual(len(hook.requests), 2)
            self.assertEqual(hook.requests[1]['body'].decode('utf-8'), skipped['body'])
            self.set_up(team, config(hook.url, send_on_undo=True))
            record = self.submit(bob, order=OTHER_ORDER)
            self.assertEqual(self.approve(ann, record)[0], 200)
            status, body = bob.post('/api/workspace/actions/undo', {'id': record, 'reason': 'entered twice'})
            self.assertEqual(self.approve(ann, body['record'])[1]['state'], 'approved')
            self.settled(out)
            self.assertEqual(len(hook.requests), 4)   # with the setting on, the undo is sent
            self.assertEqual(self.sends(ann)[0]['state'], 'sent')

    def test_an_idempotency_key_is_the_same_across_retries_and_resends_of_one_send(self):
        with Receiver(statuses=(503, 503, 503, 200)) as hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{hook.port}'}), self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            status, body = self.save(ann, config(hook.url, headers=[{'name': 'Idempotency-Key', 'value': 'mine'}]))
            self.assertEqual(status, 400, body)   # the service sets it
            self.set_up(team, config(hook.url))
            self.assertEqual(self.approve(ann, self.submit(bob))[0], 200)
            self.settled(out)
            [failed] = self.sends(ann)
            self.assertEqual(bob.post('/api/workspace/writeback/resend', {'id': failed['id']})[0], 200)
            self.settled(out)
            again = self.sends(ann)[0]
            self.assertEqual(bob.post('/api/workspace/writeback/resend', {'id': again['id']})[0], 200)   # a resend of a resend
            self.settled(out)
            self.assertEqual(self.approve(ann, self.submit(bob, order=OTHER_ORDER))[0], 200)
            self.settled(out)
            keys = [r['headers'].get('Idempotency-Key') for r in hook.requests]
            self.assertEqual(len(keys), 6)
            self.assertTrue(keys[0])
            self.assertEqual(set(keys[:5]), {keys[0]})   # 3 tries, a resend and a resend of it: one key
            self.assertNotEqual(keys[5], keys[0])        # another approved change: another key
            self.assertEqual({s['idempotency_key'] for s in self.sends(ann)[1:]}, {keys[0]})

    def test_a_metadata_name_is_refused_at_save_even_when_listed_and_not_resolving(self):
        import socket
        with self.service() as (base, out):
            team = self.ready(base)
            ann = team['ann']
            for name in ('metadata.google.internal', 'instance-data.ec2.internal', 'metadata'):
                with self.subTest(name=name), mock.patch.dict('os.environ', {ENV: name}), \
                        mock.patch.object(source_rest, 'lookup', side_effect=socket.gaierror('no such name')):
                    status, body = self.save(ann, config(f'http://{name}'))
                    self.assertEqual(status, 400, body)
                    self.assertIn('metadata', body['error'])


# A statement that writes, or asks for the write lock: a CREATE that is not IF NOT EXISTS on a workspace that already has every table, or any other change.
WRITE = re.compile(r'\s*(INSERT|UPDATE|DELETE|REPLACE|ALTER|DROP|BEGIN|SAVEPOINT|CREATE(?!\s+(UNIQUE\s+)?(TABLE|INDEX)\s+IF\s+NOT\s+EXISTS))\b', re.I)


class StartUpTests(unittest.TestCase):
    """The first look of each sender when the service starts (the write-back sender and the notice e-mail sender, each on a connection of its own): a send it
    was making when the last service stopped is marked interrupted; with nothing of the kind and nothing queued it writes nothing, so it never holds the write
    lock that a notice told at start (object_types.tell_safely, BEGIN IMMEDIATE) would wait on."""

    def workspace(self) -> str:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = f'{folder.name}/workspace.sqlite'
        conn = open_workspace(path)
        try:
            conn.execute('BEGIN IMMEDIATE')
            writeback._tables(conn)
            notices.ensure_schema(conn)
            conn.execute('COMMIT')
        finally:
            conn.close()
        return path

    def first_look(self, module, path: str) -> list[str]:
        """Every SQL statement the sender's own connection ran in its first look, opening the workspace included; the look is over when its drain returns."""
        said, looked, real_connect, real_drain = [], threading.Event(), sqlite3.connect, module.drain

        def connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            conn.set_trace_callback(said.append)
            return conn

        def drain(conn, sender=None):
            try:
                return real_drain(conn, sender)
            finally:
                looked.set()
        with mock.patch.object(sqlite3, 'connect', connect), mock.patch.object(module, 'drain', drain):
            sender = module.Sender(path).start()
            try:
                self.assertTrue(looked.wait(20), 'the first look did not end')
            finally:
                sender.stop()
        return said

    def test_an_idle_sender_writes_nothing_at_start_up(self):
        for module in (writeback, notice_email):
            with self.subTest(sender=module.__name__):
                said = self.first_look(module, self.workspace())
                self.assertTrue(any('writeback_send' in s or 'notify_delivery' in s for s in said), said)   # it did look
                self.assertEqual([s for s in said if WRITE.match(s)], [], 'an idle start-up wrote')

    def test_a_send_cut_off_by_the_last_stop_is_marked_interrupted_at_start_up(self):
        path = self.workspace()
        conn = open_workspace(path)
        try:
            conn.execute("INSERT INTO writeback_send (action_id, state, method, url, headers_json, body, columns_json, limits_json, created_at, started_at) "
                         "VALUES ('objaction:set_days', 'sending', 'POST', 'http://127.0.0.1:9/', '{}', '{}', '[]', '{}', ?, ?)", (now_text(), time.time()))
            conn.execute("INSERT INTO notify_delivery (run_id, user_id, channel, outcome, address, subject, text, at) "
                         "VALUES (1, 1, 'email', 'sending', 'ann@example.com', 's', 't', ?)", (now_text(),))
        finally:
            conn.close()
        for module in (writeback, notice_email):
            with self.subTest(sender=module.__name__):
                self.assertTrue([s for s in self.first_look(module, path) if WRITE.match(s)])
        conn = open_workspace(path)
        try:
            self.assertEqual(conn.execute('SELECT state, reason FROM writeback_send').fetchall(), [('failed', 'interrupted')])
            self.assertEqual(conn.execute('SELECT outcome, reason FROM notify_delivery').fetchall(), [('failed', 'interrupted')])
        finally:
            conn.close()
