"""A14: notices that match a commercial ontology platform's, plus trust. An action's notice may go in-app, by e-mail or both, and fires only when its condition
over the changed object holds (the actions' own condition vocabulary, or an aggregate over one relation, worked out by the derived statistics' relation walk). A
watcher recomputes a confirmed number when the data refreshes and tells the people who watch it; it never acts, and over a definition that waits it says so
instead of giving a number. Each notice reaches only a person who may read what it quotes, and every delivery is recorded per person.

E-mail goes to a fake SMTP sink on this machine (a socket server speaking enough SMTP for smtplib); nothing leaves it."""
import base64
import contextlib
import email
import email.policy
import io
import json
import socketserver
import sqlite3
import threading
from unittest import mock
from urllib.parse import quote

from tests.test_derived_properties import DerivedTestCase, ORDER, RELATIONS
from tests.test_explorer import CUSTOMERS, ORDERS
from tests.test_object_relations import CUSTOMER
from tests.test_object_types import VALID, orders_upload

ACTION = {'name': '改交付天数', 'type': 'order', 'properties': ['交付天数'], 'description': '客户改了交付时间'}
ACTION_URL = '/api/workspace/actions/' + quote(ACTION['name'])
CUSTOMER_ACTION = {'name': '改客户等级', 'type': 'customer', 'properties': ['客户等级'], 'description': '客户等级调整'}
CUSTOMER_URL = '/api/workspace/actions/' + quote(CUSTOMER_ACTION['name'])
THE_ORDER = next(r for r in ORDERS if r['客户编号'] == 'KH001')
THE_CUSTOMER = next(c for c in CUSTOMERS if c['客户编号'] == 'KH001')
OTHER_TIER = next(c['客户等级'] for c in CUSTOMERS if c['客户等级'] != THE_CUSTOMER['客户等级'])
SECRET = 'pa55-Kestrel-9431-never-shown'


# --- a fake SMTP sink ---------------------------------------------------------------------------------------------------------------------------------

class Sink:
    """A local SMTP server that keeps what it is sent. `refuse_rcpt`: answer 550 to every recipient (a delivery that fails)."""

    def __init__(self, refuse_rcpt=False):
        self.messages, self.logins, self.refuse_rcpt = [], [], refuse_rcpt
        sink = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                say = lambda text: (self.wfile.write(text.encode() + b'\r\n'), self.wfile.flush())
                say('220 sink ready')
                sender, rcpts = None, []
                while True:
                    line = self.rfile.readline()
                    if not line:
                        return
                    cmd = line.decode('utf-8', 'replace').rstrip('\r\n')
                    word = cmd.split(' ', 1)[0].upper()
                    if word == 'EHLO':
                        self.wfile.write(b'250-sink\r\n250-AUTH PLAIN\r\n250 OK\r\n')
                        self.wfile.flush()
                    elif word == 'HELO':
                        say('250 sink')
                    elif word == 'AUTH':
                        raw = cmd.split(' ')[2] if len(cmd.split(' ')) > 2 else ''
                        sink.logins.append(base64.b64decode(raw).decode('utf-8', 'replace').split('\0')[1:])
                        say('235 OK')
                    elif word == 'MAIL':
                        sender, rcpts = cmd, []
                        say('250 OK')
                    elif word == 'RCPT':
                        if sink.refuse_rcpt:
                            say('550 no such mailbox here')
                        else:
                            rcpts.append(cmd.split(':', 1)[1].strip().strip('<>'))
                            say('250 OK')
                    elif word == 'DATA':
                        say('354 go on')
                        body = []
                        while True:
                            part = self.rfile.readline()
                            if not part or part in (b'.\r\n', b'.\n'):
                                break
                            body.append(part)
                        sink.messages.append({'to': list(rcpts), 'data': b''.join(body).decode('utf-8', 'replace')})
                        say('250 kept')
                    elif word == 'RSET':
                        say('250 OK')
                    elif word == 'NOOP':
                        say('250 OK')
                    elif word == 'QUIT':
                        say('221 bye')
                        return
                    else:
                        say('502 not here')

        self.server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]

    def __enter__(self):
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


# --- the world ----------------------------------------------------------------------------------------------------------------------------------------

class NotifyCase(DerivedTestCase):
    def ids(self, admin):
        return {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}

    def ready(self, team, action=ACTION, url=ACTION_URL):
        """Orders and customers with their relation, confirmed; the action put forward by Ann and confirmed by Bob."""
        self.foundation(team, types=(ORDER, CUSTOMER), relations=[r for r in RELATIONS if r['english_name'] == 'order_customer'])
        self.action(team, action, url)

    def action(self, team, action, url):
        ann, bob = team['ann'], team['bob']
        self.assertEqual(ann.post('/api/workspace/actions', action)[0], 200)
        shown = bob.get(url)[1]
        status, body = bob.post('/api/workspace/actions/confirm', {'id': action['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)

    def change(self, submitter, approver, order=THE_ORDER, days='45'):
        status, body = submitter.post('/api/workspace/actions/submit', {'action': ACTION['name'], 'key': {'订单号': order['订单号']}, 'params': {'交付天数': days}, 'reason': '客户要求'})
        self.assertEqual(status, 200, body)
        status, body = approver.post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})
        self.assertEqual((status, body.get('state')), (200, 'approved'), body)
        return body

    def notify(self, client, recipients, channel='in_app', conditions=(), action=ACTION):
        status, body = client.post('/api/workspace/actions/notify', {'action': action['name'], 'recipients': recipients, 'channel': channel, 'conditions': list(conditions)})
        self.assertEqual(status, 200, body)
        return body

    def notices(self, client):
        status, body = client.get('/api/workspace/notices')
        self.assertEqual(status, 200, body)
        return body['notices']

    def runs(self, client, url=ACTION_URL):
        status, body = client.get(url)
        self.assertEqual(status, 200, body)
        return body['notify']['runs']

    def db(self, out):
        return sqlite3.connect(out / 'workspace.sqlite')


class ConditionTests(NotifyCase):
    def test_a_false_condition_sends_nothing_and_the_run_record_says_condition_false(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            said = self.notify(ann, [{'kind': 'people', 'user_ids': [ids['vera'], ids['root']]}], conditions=[{'column': '金额', 'op': 'gt', 'value': '999999999'}])
            self.assertEqual(said['conditions'], [{'column': '金额', 'op': 'gt', 'value': '999999999'}])
            self.assertEqual(len(said['condition_lines']), 1)
            self.change(bob, ann)
            self.assertEqual(self.notices(vera), [])
            self.assertEqual(self.notices(admin), [])
            run = self.runs(ann)[0]
            self.assertEqual(run['outcome'], 'condition_false')
            self.assertEqual(sum(run['counts'].values()), 0)
            log = [e for e in ann.get(ACTION_URL)[1]['log'] if e['change'] == 'action_notified']
            self.assertEqual(len(log), 1)   # the run is in the audit log
            # a condition that holds: told
            self.notify(ann, [{'kind': 'people', 'user_ids': [ids['vera'], ids['root']]}], conditions=[{'column': '交付天数', 'op': 'ge', 'value': '50'}])
            self.change(bob, ann, days='60')
            self.assertEqual(len(self.notices(vera)), 1)
            self.assertEqual(self.runs(ann)[0]['outcome'], 'sent')
            self.assertEqual(self.runs(ann)[0]['counts']['in_app_sent'], 2)

    def test_conditions_are_checked_when_they_are_set(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, admin = team['ann'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            people = [{'kind': 'people', 'user_ids': [ids['vera']]}]
            for bad in ([{'column': '不存在', 'op': 'eq', 'value': '1'}], [{'column': '金额', 'op': 'nope', 'value': '1'}],
                        [{'aggregate': {'relation': 'nothing', 'fn': 'count', 'column': None}, 'op': 'gt', 'value': 1}],
                        [{'aggregate': {'relation': 'order_customer', 'fn': 'median', 'column': '客户名称'}, 'op': 'gt', 'value': 1}],
                        [{'aggregate': {'relation': 'order_customer', 'fn': 'count', 'column': None}, 'op': 'gt', 'value': 'many'}]):
                status, body = ann.post('/api/workspace/actions/notify', {'action': ACTION['name'], 'recipients': people, 'conditions': bad})
                self.assertEqual(status, 400, (bad, body))
            status, body = ann.post('/api/workspace/actions/notify', {'action': ACTION['name'], 'recipients': people, 'channel': 'pigeon'})
            self.assertEqual(status, 400, body)

    def test_an_aggregate_over_a_relation_is_the_number_hand_written_sql_gives(self):
        from ontology_poc_generator import notices
        from ontology_poc_generator.workspace_store import current_dataset, open_workspace
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.foundation(team, types=(ORDER, CUSTOMER), relations=[r for r in RELATIONS if r['english_name'] == 'order_customer'])
            self.action(team, CUSTOMER_ACTION, CUSTOMER_URL)
            ids = self.ids(admin)
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                table = current_dataset(conn, '订单')['table_name']
                count, total = conn.execute(f'SELECT COUNT(*), SUM(CAST("金额" AS REAL)) FROM "{table}" WHERE TRIM("客户编号") = ?', (THE_CUSTOMER['客户编号'],)).fetchone()
                biggest = conn.execute(f'SELECT MAX(CAST("金额" AS REAL)) FROM "{table}" WHERE TRIM("客户编号") = ?', (THE_CUSTOMER['客户编号'],)).fetchone()[0]
                self.assertGreater(count, 1)
                row = {**THE_CUSTOMER}
                self.assertEqual(notices.aggregate_of(conn, 'customer', {'relation': 'order_customer', 'fn': 'count', 'column': None}, row), (count, None))
                got, problem = notices.aggregate_of(conn, 'customer', {'relation': 'order_customer', 'fn': 'sum', 'column': '金额'}, row)
                self.assertIsNone(problem)
                self.assertAlmostEqual(float(got), total)
                got, problem = notices.aggregate_of(conn, 'customer', {'relation': 'order_customer', 'fn': 'max', 'column': '金额'}, row)
                self.assertAlmostEqual(float(got), biggest)
            finally:
                conn.close()
            people = [{'kind': 'people', 'user_ids': [ids['vera']]}]
            key = {'客户编号': THE_CUSTOMER['客户编号'], '城市': THE_CUSTOMER['城市']}

            def change(tier):
                status, body = bob.post('/api/workspace/actions/submit', {'action': CUSTOMER_ACTION['name'], 'key': key, 'params': {'客户等级': tier}, 'reason': '调整'})
                self.assertEqual(status, 200, body)
                status, body = ann.post('/api/workspace/actions/decide', {'id': body['record'], 'decision': 'approve'})
                self.assertEqual((status, body.get('state')), (200, 'approved'), body)

            self.notify(ann, people, action=CUSTOMER_ACTION, conditions=[{'aggregate': {'relation': 'order_customer', 'fn': 'count', 'column': None}, 'op': 'gt', 'value': count}])
            change(OTHER_TIER)
            self.assertEqual(self.notices(vera), [])   # count > count is false
            self.assertEqual(self.runs(ann, CUSTOMER_URL)[0]['outcome'], 'condition_false')
            self.notify(ann, people, action=CUSTOMER_ACTION, conditions=[{'aggregate': {'relation': 'order_customer', 'fn': 'count', 'column': None}, 'op': 'ge', 'value': count},
                                                                          {'aggregate': {'relation': 'order_customer', 'fn': 'sum', 'column': '金额'}, 'op': 'ge', 'value': total - 0.5}])
            change(THE_CUSTOMER['客户等级'])
            self.assertEqual(len(self.notices(vera)), 1)
            self.assertEqual(self.runs(ann, CUSTOMER_URL)[0]['outcome'], 'sent')


class TrustTests(NotifyCase):
    def test_a_row_limited_person_gets_nothing_on_a_row_they_cannot_read_and_is_counted_as_skipped(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            rule = [{'column': '客户编号', 'value': 'KH002', 'user_ids': [ids['vera']]}, {'user_ids': [ids['ann'], ids['bob']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rule})[0], 200)
            self.notify(ann, [{'kind': 'people', 'user_ids': [ids['vera'], ids['root']]}])
            self.change(bob, ann)   # an order of KH001: kept from Vera
            self.assertEqual(self.notices(vera), [])
            self.assertEqual(len(self.notices(admin)), 1)
            counts = self.runs(ann)[0]['counts']
            self.assertEqual((counts['skipped_no_access'], counts['in_app_sent']), (1, 1))
            conn = self.db(out)
            self.assertEqual(conn.execute("SELECT outcome, reason FROM notify_delivery WHERE user_id = ?", (ids['vera'],)).fetchall(), [('skipped', 'no_access')])
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM notice WHERE user_id = ?', (ids['vera'],)).fetchone()[0], 0)

    def test_a_column_kept_from_a_person_is_never_in_their_notice(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)
            people = [{'kind': 'people', 'user_ids': [ids['vera']]}]
            self.notify(ann, people, conditions=[{'column': '金额', 'op': 'ge', 'value': '0'}])   # the condition reads 金额: telling her would say something of it
            self.change(bob, ann)
            self.assertEqual(self.notices(vera), [])
            self.assertEqual(self.runs(ann)[0]['counts']['skipped_no_access'], 1)
            self.notify(ann, people)
            self.change(bob, ann, days='47')
            told = self.notices(vera)
            self.assertEqual(len(told), 1)
            conn = self.db(out)
            stored = [t for (t,) in conn.execute('SELECT text FROM notice WHERE user_id = ?', (ids['vera'],))]
            self.assertEqual(len(stored), 1)
            for text in [*stored, told[0]['text']]:
                self.assertNotIn('金额', text)
                self.assertNotIn(THE_ORDER['金额'], text)
                self.assertIn('47', text)


# --- e-mail -------------------------------------------------------------------------------------------------------------------------------------------

class EmailTests(NotifyCase):
    def smtp(self, admin, sink, **more):
        status, body = admin.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': sink.port, 'from_address': 'ontopoc@example.test', 'tls': 'none',
                                                             'username': 'mailer', 'password': SECRET, **more}})
        self.assertEqual(status, 200, body)
        return body

    def test_email_delivery_is_recorded_per_recipient(self):
        with Sink() as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.assertEqual(admin.post('/api/users/update', {'id': ids['root'], 'attrs': {'email': 'root@example.test'}})[0], 200)
            shown = self.smtp(admin, sink)
            self.assertEqual(shown['smtp']['configured'], True)
            self.notify(ann, [{'kind': 'people', 'user_ids': [ids['vera'], ids['root']]}], channel='both')
            self.change(bob, ann)
            self.assertEqual([m['to'] for m in sink.messages], [['root@example.test']])
            mail = email.message_from_string(sink.messages[0]['data'], policy=email.policy.default)
            self.assertIn(THE_ORDER['订单号'], mail.get_content())
            self.assertEqual(mail['To'], 'root@example.test')
            self.assertEqual(sink.logins, [['mailer', SECRET]])   # the password is used, on the wire to the mail server only
            conn = self.db(out)
            rows = conn.execute('SELECT user_id, channel, outcome, reason FROM notify_delivery ORDER BY id').fetchall()
            self.assertEqual(sorted(rows), sorted([(ids['vera'], 'in_app', 'sent', None), (ids['vera'], 'email', 'skipped', 'no_address'),
                                                   (ids['root'], 'in_app', 'sent', None), (ids['root'], 'email', 'sent', None)]))
            counts = self.runs(ann)[0]['counts']
            self.assertEqual((counts['in_app_sent'], counts['email_sent'], counts['skipped_no_address']), (2, 1, 1))
            self.assertEqual(len(self.notices(vera)), 1)

    def test_a_mail_server_that_refuses_is_recorded_as_failed_with_its_reason(self):
        with Sink(refuse_rcpt=True) as sink, self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.assertEqual(admin.post('/api/users/update', {'id': ids['vera'], 'attrs': {'email': 'vera@example.test'}})[0], 200)
            self.smtp(admin, sink)
            self.notify(ann, [{'kind': 'people', 'user_ids': [ids['vera']]}], channel='email')
            self.change(bob, ann)
            self.assertEqual(sink.messages, [])
            conn = self.db(out)
            (outcome, reason), = conn.execute("SELECT outcome, reason FROM notify_delivery WHERE channel = 'email'").fetchall()
            self.assertEqual(outcome, 'failed')
            self.assertIn('550', reason)
            self.assertEqual(self.runs(ann)[0]['counts']['email_failed'], 1)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM notice').fetchone()[0], 0)   # e-mail only: nothing in-app

    def test_the_smtp_password_never_appears_in_a_response_or_a_log(self):
        err = io.StringIO()
        with Sink(refuse_rcpt=True) as sink, self.service() as (base, out), contextlib.redirect_stderr(err):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            self.assertEqual(admin.post('/api/users/update', {'id': ids['vera'], 'attrs': {'email': 'vera@example.test'}})[0], 200)
            answers = [self.smtp(admin, sink)]
            answers.append(admin.get('/api/settings')[1])
            self.assertEqual(answers[-1]['smtp']['has_password'], True)
            answers.append(self.smtp(admin, sink, password=''))   # blank keeps it
            self.assertEqual(answers[-1]['smtp']['has_password'], True)
            for bad in ({'host': 'mail.example.test', 'port': 25, 'from_address': 'a@example.test', 'tls': 'none', 'username': 'u', 'password': SECRET},   # in clear text off this machine
                        {'host': '127.0.0.1', 'port': 70000, 'from_address': 'a@example.test', 'tls': 'none', 'password': SECRET},
                        {'host': '127.0.0.1', 'port': 25, 'from_address': 'not an address', 'tls': 'none', 'password': SECRET}):
                status, body = admin.post('/api/settings', {'smtp': bad})
                self.assertEqual(status, 400, body)
                answers.append(body)
            self.assertEqual(bob.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': 25, 'from_address': 'a@example.test', 'tls': 'none'}})[0], 403)
            self.notify(ann, [{'kind': 'people', 'user_ids': [ids['vera']]}], channel='both')
            self.change(bob, ann)   # the mail server refuses: the failure is recorded with its reason
            for client in (ann, bob, vera, admin):
                for path in ('/api/workspace/notices', ACTION_URL, '/api/settings', '/api/auth/me', '/api/workspace/watches'):
                    answers.append(client.get(path))
            text = json.dumps(answers, ensure_ascii=False)
            self.assertNotIn(SECRET, text)
            conn = self.db(out)
            for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                for row in conn.execute(f'SELECT * FROM "{table}"'):
                    self.assertNotIn(SECRET, json.dumps(row, ensure_ascii=False, default=str), table)
            self.assertNotIn(SECRET, err.getvalue())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM log WHERE element_id = 'setting:smtp'").fetchone()[0] >= 2, True)   # the changes are logged, without it
            self.assertEqual(sink.logins[0], ['mailer', SECRET])


# --- watchers -----------------------------------------------------------------------------------------------------------------------------------------

def dump(conn, skip=('notify_run', 'notify_delivery', 'notice', 'log')) -> dict:
    """Every table but the watcher's own records, as rows."""
    out = {}
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall():
        if table not in skip and not table.startswith('sqlite_'):
            out[table] = conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
    return out


class WatchTests(NotifyCase):
    def view(self, team):
        ann, bob = team['ann'], team['bob']
        self.assertEqual(ann.post('/api/workspace/types/views', VALID)[0], 200)
        view = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == VALID['name'])
        status, body = bob.post('/api/workspace/types/views/confirm', {'id': VALID['name'], 'version': view['version'], 'seen': view['seen']})
        self.assertEqual(status, 200, body)

    def watch(self, client, ids, **more):
        spec = {'name': '有效订单金额', 'type': 'order', 'view': VALID['name'], 'measure': '金额', 'fn': 'sum', 'when': {'op': 'changed', 'by': 0},
                'channel': 'in_app', 'recipients': [ids['bob'], ids['vera']], **more}
        status, body = client.post('/api/workspace/watches', spec)
        self.assertEqual(status, 200, body)
        return body

    def test_a_watcher_writes_nothing_but_its_own_record(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            self.view(team)
            ids = self.ids(admin)
            self.assertEqual(vera.post('/api/workspace/watches', {'name': 'x', 'type': 'order', 'fn': 'count', 'when': {'op': 'gt', 'value': 1}})[0], 403)   # builders create
            made = self.watch(ann, ids, when={'op': 'gt', 'value': 0})
            conn = self.db(out)
            before, log_before = dump(conn), conn.execute('SELECT COUNT(*) FROM log').fetchone()[0]
            status, body = ann.post('/api/workspace/watches/run', {'id': made['id']})
            self.assertEqual(status, 200, body)
            self.assertEqual(dump(conn), before)
            added = conn.execute('SELECT element_id, change FROM log ORDER BY rowid').fetchall()[log_before:]
            self.assertEqual(added, [(f'watch:{made["id"]}', 'watch_run')])   # its run, in the audit log
            told = self.notices(bob)
            self.assertEqual(len(told), 1)
            self.assertEqual(told[0]['watch']['id'], made['id'])
            self.assertEqual(len(self.notices(vera)), 1)
            self.assertEqual(self.notices(ann), [])   # she made it but did not name herself
            # the threshold held already: a second run with the same number tells nobody again
            self.assertEqual(ann.post('/api/workspace/watches/run', {'id': made['id']})[0], 200)
            self.assertEqual(len(self.notices(bob)), 1)

    def test_new_data_runs_the_watcher_and_a_change_is_told(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            made = self.watch(ann, ids, view=None, recipients=[ids['bob']])   # every order: changed by more than 0
            self.assertEqual(ann.post('/api/workspace/watches/run', {'id': made['id']})[0], 200)   # the first number: nothing to compare with
            self.assertEqual(self.notices(bob), [])
            self.change(bob, ann)   # an approved change is a new version of 订单, but 金额 did not move
            self.assertEqual(self.notices(bob), [])
            detail = ann.get(f'/api/workspace/watches/{made["id"]}')[1]
            self.assertEqual(detail['runs'][0]['trigger'], 'new_version')
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [orders_upload(lambda r, i: {**r, '金额': str(int(float(r['金额'])) + 10)} if i == 0 else r)]})[0], 200)
            runs = ann.get(f'/api/workspace/watches/{made["id"]}')[1]['runs']
            self.assertEqual((runs[0]['trigger'], runs[0]['outcome']), ('new_version', 'sent'))   # 金额 moved by 10: more than 0
            told = self.notices(bob)
            self.assertEqual(len(told), 1)
            self.assertIn('+10', told[0]['text'])

    def test_a_watcher_over_a_definition_that_waits_tells_it_waits_and_gives_no_number(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            self.view(team)
            ids = self.ids(admin)
            made = self.watch(ann, ids, when={'op': 'gt', 'value': 0})
            view = next(v for v in ann.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == VALID['name'])
            status, body = ann.post('/api/workspace/types/views/update', {**VALID, 'id': VALID['name'], 'version': view['version'], 'description': '只看没取消的'})   # sent back for another look
            self.assertEqual(status, 200, body)
            status, body = ann.post('/api/workspace/watches/run', {'id': made['id']})
            self.assertEqual(status, 200, body)
            conn = self.db(out)
            table = conn.execute("SELECT d.table_name FROM current_dataset c JOIN dataset d ON d.id = c.dataset_id WHERE c.name = '订单'").fetchone()[0]
            total = conn.execute(f'SELECT SUM(CAST("金额" AS REAL)) FROM "{table}"').fetchone()[0]
            for person in (bob, vera):
                told = self.notices(person)
                self.assertEqual(len(told), 1, person)
                self.assertNotIn(str(int(total)), told[0]['text'])
                self.assertNotIn(f'{total:,.0f}', told[0]['text'])
            self.assertIn('Bob', self.notices(bob)[0]['text'])   # a builder is told who can confirm it
            detail = ann.get(f'/api/workspace/watches/{made["id"]}')[1]
            self.assertEqual(detail['runs'][0]['outcome'], 'waiting')
            self.assertEqual(detail['state'], 'waiting')
            values = json.loads(conn.execute('SELECT detail_json FROM notify_run ORDER BY id DESC LIMIT 1').fetchone()[0]).get('values')
            self.assertFalse(values)   # no number was worked out

    def test_viewers_subscribe_only_to_watches_they_can_read_and_a_token_cannot_write_one(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.ready(team)
            ids = self.ids(admin)
            made = self.watch(ann, ids, view=None, recipients=[ids['bob']])
            listed = vera.get('/api/workspace/watches')[1]
            self.assertEqual([w['id'] for w in listed['watches']], [made['id']])
            self.assertEqual(listed['watches'][0]['recipients'], [])   # a viewer is not told who else hears
            status, body = vera.post('/api/workspace/watches/subscribe', {'id': made['id'], 'on': True})
            self.assertEqual((status, body.get('subscribed')), (200, True), body)
            self.assertEqual(vera.post('/api/workspace/watches/update', {**made, 'name': 'mine now'})[0], 403)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [ids['ann'], ids['bob']]})[0], 200)   # order kept from Vera
            self.assertEqual(vera.get('/api/workspace/watches')[1]['watches'], [])
            self.assertEqual(vera.post('/api/workspace/watches/subscribe', {'id': made['id'], 'on': True})[0], 404)
            status, body = ann.post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})
            self.assertEqual(status, 200, body)
            from tests.test_access import Client
            agent = Client(base)
            status, body = agent.post('/api/workspace/watches', {'name': 'from a token', 'type': 'order', 'fn': 'count', 'when': {'op': 'gt', 'value': 1}},
                                      headers={'Authorization': f'Bearer {body["token"]}'}, origin=None)
            self.assertEqual(status, 403, body)
            self.assertTrue(body.get('needs_person'))
