"""Stage 3.1 and 3.2: scheduled questions, and pausing and resuming them.

A saved question (a turn of a shared thread) or a board is worked out again on a clock and pushed to each subscriber, in the app or by e-mail. Each run is worked out
for each subscriber under their own access, with no model call: a subscriber limited by a row rule gets their own number, never the whole-data one; a column kept from
them is never named; someone who has lost the question is skipped, and the skip says a reason code and nothing that is hidden. The clock is injected (the service's
run_schedules takes the time), the model is the planted-plan fake, and e-mail goes to the fake SMTP sink of the notice tests; nothing leaves this machine."""
import json
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from ontology_poc_generator import accounts, ask_schedules, ontology_server
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_access import GOOD
from tests.test_ask_in_steps import CHAIN, QUESTION, PlanModel, StepsCase, planted_sql, MOTOR_CUSTOMERS_SQL, TICKETS_SQL
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_notify_more import Sink
from tests.test_derived_properties import CANCELLED
from tests.test_object_types import VALID

URL = '/api/workspace/ask-schedules'
UTC = timezone.utc
BASE = datetime(2026, 12, 14, 8, 0, tzinfo=UTC)   # the test's one clock: the service reads it through ask_schedules._now, so a schedule counts its slots from here whatever the wall clock says


def bearer(token):
    return {'headers': {'Authorization': f'Bearer {token}', 'Accept-Language': 'en'}, 'origin': None}


class ClockTests(StepsCase):
    """The clock, with a clock of the test's own: hourly, daily and weekly, in a time zone, and a slot is acted on once."""

    def s(self, **more):
        return {'id': 1, 'cadence': 'daily', 'minute': 30, 'hour': 8, 'weekday': None, 'tz': 'Asia/Shanghai', 'paused': 0, 'last_slot': None, **more}

    def test_a_slot_is_acted_on_once_and_in_the_workspace_time_zone(self):
        with tempfile.TemporaryDirectory() as out:
            conn = open_workspace(Path(out) / 'workspace.sqlite')
            try:
                conn.execute('BEGIN IMMEDIATE')
                ask_schedules.ensure_schema(conn)
                conn.execute('COMMIT')
                at = datetime(2026, 12, 14, 0, 29, tzinfo=UTC)   # 08:29 in Shanghai
                s = self.s(last_slot=datetime(2026, 12, 13, 0, 30, tzinfo=UTC).isoformat())   # yesterday's 08:30 in Shanghai: acted on
                self.assertIsNone(ask_schedules.due(conn, s, at))
                slot = ask_schedules.due(conn, s, at + timedelta(minutes=1))   # 08:30 in Shanghai is 00:30 UTC
                self.assertEqual(slot, datetime(2026, 12, 14, 0, 30, tzinfo=UTC))
            finally:
                conn.close()

    def test_hourly_daily_and_weekly_slots(self):
        now = datetime(2026, 12, 14, 10, 20, tzinfo=UTC)
        self.assertEqual(ask_schedules.slot_at_or_before(self.s(cadence='hourly', hour=None, minute=15, tz='UTC'), now), datetime(2026, 12, 14, 10, 15, tzinfo=UTC))
        self.assertEqual(ask_schedules.next_slot(self.s(cadence='hourly', hour=None, minute=15, tz='UTC'), now), datetime(2026, 12, 14, 11, 15, tzinfo=UTC))
        self.assertEqual(ask_schedules.slot_at_or_before(self.s(tz='UTC'), now), datetime(2026, 12, 14, 8, 30, tzinfo=UTC))
        weekly = self.s(cadence='weekly', hour=9, minute=0, weekday=2, tz='UTC')   # Wednesday 09:00
        self.assertEqual(ask_schedules.slot_at_or_before(weekly, now), datetime(2026, 12, 9, 9, 0, tzinfo=UTC))
        self.assertEqual(ask_schedules.next_slot(weekly, now), datetime(2026, 12, 16, 9, 0, tzinfo=UTC))


class ScheduleCase(StepsCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(ask_schedules, '_now', lambda: BASE)
        patcher.start()
        self.addCleanup(patcher.stop)

    @contextmanager
    def service(self, first_admin=True, gateway=None, **more):
        """The service with its server kept, so a test can run the schedules at a time of its own."""
        with tempfile.TemporaryDirectory() as out:
            out = Path(out)
            server = ontology_server.make_server(port=0, gateway=gateway, output_dir=out, **more)
            conn = open_workspace(out / 'workspace.sqlite')
            accounts.create_user(conn, 'root', '管理员', 'admin', GOOD, 'host', must_change=False)
            conn.close()
            thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
            thread.start()
            self.server = server
            try:
                yield f'http://127.0.0.1:{server.server_port}', out
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def world(self, base, model_question=QUESTION):
        """The planted team with Walt (a viewer) added, row rules on customer (Vera: 宁波, Walt: 苏州; the builders read every row), and Ann's question asked in a thread."""
        team = self.planted_team(base)
        admin, ann = team['admin'], team['ann']
        admin.post('/api/users', {'username': 'walt', 'display_name': 'Walt', 'role': 'viewer', 'password': 'first password 1'})
        walt = self.signed_in_as(base, 'walt')
        users = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        rules = [{'column': '城市', 'value': '宁波', 'user_ids': [users['vera']]}, {'column': '城市', 'value': '苏州', 'user_ids': [users['walt']]},
                 {'column': '', 'value': '', 'user_ids': [users['ann'], users['bob']]}]
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'customer', 'rules': rules})[0], 200)
        status, body = ann.post('/api/workspace/ask', {'question': model_question, 'thread': 'new'})
        self.assertEqual((status, body['status']), (200, 'answered'), body)
        return {**team, 'walt': walt}, users, body['id']

    def signed_in_as(self, base, name):
        from tests.test_access import Client
        person = Client(base)
        person.login(name, 'first password 1')
        person.post('/api/auth/password', {'current': 'first password 1', 'new': GOOD})
        return person

    def make(self, client, target, users=(), **more):
        status, body = client.post(URL, {'kind': 'question', 'target': target, 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC', 'channel': 'in_app', 'subscribers': list(users), **more})
        self.assertEqual(status, 200, body)
        return body

    def run_at(self, when):
        """Every schedule that is due at this moment (the clock is the test's)."""
        return self.server.run_schedules(when)

    def notices(self, client):
        status, body = client.get('/api/workspace/notices', headers={'Accept-Language': 'en'})
        self.assertEqual(status, 200, body)
        return [n for n in body['notices'] if 'schedule' in n]

    def db(self, out):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        self.addCleanup(conn.close)
        return conn

    def drained(self, out, within=15.0):
        import time
        end = time.monotonic() + within
        while time.monotonic() < end:
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                left = conn.execute("SELECT COUNT(*) FROM notify_delivery WHERE outcome IN ('queued', 'sending')").fetchone()[0]
            finally:
                conn.close()
            if not left:
                return
            time.sleep(0.05)
        self.fail('queued e-mails were not dealt with in time')

    def numbers(self, city=None):
        db = planted_sql(customer_city=city)
        return db.execute(TICKETS_SQL).fetchone()[0]


class AnswersTests(ScheduleCase):
    def test_each_subscriber_gets_their_own_answer_under_their_row_rule_and_the_model_is_not_asked_again(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, vera, walt = team['ann'], team['vera'], team['walt']
            whole, ningbo, suzhou = self.numbers(), self.numbers('宁波'), self.numbers('苏州')
            self.assertEqual((whole, ningbo, suzhou), (36, 11, 5))
            made = self.make(ann, question, [users['vera'], users['walt']])
            self.assertEqual((made['state'], made['owner'], sorted(s['name'] for s in made['subscribers'])), ('running', 'Ann', ['Ann', 'Vera', 'Walt']))
            self.assertEqual(self.run_at(BASE), [])   # made, not yet at its next slot: nothing runs
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            for person, number in ((ann, whole), (vera, ningbo), (walt, suzhou)):
                (notice,) = self.notices(person)
                self.assertIn(f'Total: {number}', notice['text'], notice)
                self.assertEqual(notice['schedule']['id'], made['id'])
                others = {whole, ningbo, suzhou} - {number}
                for other in others:
                    self.assertNotIn(f'Total: {other}', notice['text'])
            self.assertEqual(len(model.requests), 1)   # the one call was Ann's asking; no run asks the model
            # the run history: who, when, the channel and the outcome, for each push (the editor's view), and only their own for a subscriber
            status, detail = ann.get(f'{URL}/{made["id"]}')
            self.assertEqual(status, 200, detail)
            (run,) = detail['runs']
            self.assertEqual((run['trigger'], run['outcome']), ('clock', 'sent'))
            self.assertEqual(sorted((p['name'], p['channel'], p['outcome']) for p in run['pushes']), [('Ann', 'in_app', 'sent'), ('Vera', 'in_app', 'sent'), ('Walt', 'in_app', 'sent')])
            self.assertTrue(all(p['at'] for p in run['pushes']) and run['at'].startswith((BASE + timedelta(hours=1, minutes=1)).strftime('%Y-%m-%dT%H:%M')))
            status, mine = vera.get(f'{URL}/{made["id"]}')
            self.assertEqual([[p['name'] for p in r['pushes']] for r in mine['runs']], [['Vera']])
            self.assertEqual(mine['subscribers'], [])   # who else hears is for who may edit it
            # the same slot is not acted on twice
            self.run_at(BASE + timedelta(hours=1, minutes=30))
            self.assertEqual(len(ann.get(f'{URL}/{made["id"]}')[1]['runs']), 1)

    def test_a_column_kept_from_a_subscriber_is_never_named_and_the_skip_is_logged_without_it(self):
        model = PlanModel(AMOUNT)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, ticket_confirmed=False)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            users = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            status, asked = ann.post('/api/workspace/ask', {'question': AMOUNT_QUESTION, 'thread': 'new'})
            self.assertEqual((status, asked['status']), (200, 'answered'), asked)
            made = self.make(ann, asked['id'], [users['vera']])
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.assertEqual(self.notices(vera), [])
            (anns,) = self.notices(ann)
            self.assertIn('金额', anns['text'])   # the asker still reads it
            conn = self.db(out)
            self.assertEqual(conn.execute('SELECT outcome, reason FROM notify_delivery WHERE user_id = ?', (users['vera'],)).fetchall(), [('skipped', 'no_access')])
            logged = ' '.join(f'{c} {a}' for c, a in conn.execute("SELECT change, after_json FROM log WHERE element_id = ?", (f'ask_schedule:{made["id"]}',)))
            self.assertIn('ask_schedule_run', logged)
            self.assertIn('no_access', logged)
            self.assertNotIn('金额', logged)
            seen = json.dumps([vera.get(URL), vera.get(f'{URL}/{made["id"]}'), vera.get('/api/workspace/notices')], ensure_ascii=False)
            self.assertNotIn('金额', seen)

    def test_someone_who_lost_the_question_is_skipped_and_the_skip_names_nothing(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, vera, admin = team['ann'], team['vera'], team['admin']
            made = self.make(ann, question, [users['vera']])
            # the type the question reads is closed to Vera: she may no longer read it
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [users['ann'], users['bob']]})[0], 200)
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.assertEqual(self.notices(vera), [])
            self.assertEqual(len(self.notices(ann)), 1)
            conn = self.db(out)
            self.assertEqual(conn.execute('SELECT outcome, reason FROM notify_delivery WHERE user_id = ?', (users['vera'],)).fetchall(), [('skipped', 'no_access')])
            logged = ' '.join(str(a) for (a,) in conn.execute("SELECT after_json FROM log WHERE element_id = ? AND change = 'ask_schedule_run'", (f'ask_schedule:{made["id"]}',)))
            self.assertIn('no_access', logged)
            for word in ('ticket', '工单', '售后'):
                self.assertNotIn(word, logged)
            self.assertEqual(vera.get(URL)[1]['schedules'], [])   # a schedule of what she cannot read is not there for her
            self.assertEqual(vera.get(f'{URL}/{made["id"]}')[0], 404)

    def test_a_board_is_worked_out_for_each_subscriber(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, _ = self.world(base)
            ann, vera = team['ann'], team['vera']
            spec = {'components': [{'id': 'c1', 'title': 'Customers', 'query': {'type': 'customer'}, 'chart': {'kind': 'number', 'fn': 'count'}}], 'filters': []}
            status, board = ann.post('/api/workspace/dashboards', {'name': 'People', 'spec': spec, 'scope': 'everyone'})
            self.assertEqual(status, 200, board)
            made = self.make(ann, board['id'], [users['vera']], kind='board')
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            whole = ann.post('/api/workspace/dashboards/data', {'id': board['id']})[1]['components'][0]['result']['value']
            hers = vera.post('/api/workspace/dashboards/data', {'id': board['id']})[1]['components'][0]['result']['value']
            self.assertNotEqual(whole, hers)
            (a,), (v,) = self.notices(ann), self.notices(vera)
            self.assertIn(f'Total: {whole}', a['text'])
            self.assertIn(f'Total: {hers}', v['text'])
            self.assertNotIn(f'Total: {whole}', v['text'])
            # the board is taken back from her: skipped
            self.assertEqual(ann.post('/api/workspace/dashboards/update', {'id': board['id'], 'name': 'People', 'spec': spec, 'scope': 'private', 'version': board['version']})[0], 200)
            self.run_at(BASE + timedelta(hours=2, minutes=1))
            self.assertEqual(self.notices(vera), [])   # the one she had is taken away with her access, and no new one came
            conn = self.db(out)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM notify_delivery WHERE user_id = ? AND outcome = 'sent'", (users['vera'],)).fetchone()[0], 1)
            self.assertEqual(conn.execute('SELECT outcome, reason FROM notify_delivery WHERE user_id = ? ORDER BY id DESC LIMIT 1', (users['vera'],)).fetchone(), ('skipped', 'no_access'))
            self.assertEqual(made['kind'], 'board')


class ReviewTests(ScheduleCase):
    def test_a_skipped_subscriber_is_not_told_the_run_sent_something_to_others(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, vera = team['ann'], team['vera']
            made = self.make(ann, question, [users['vera']])
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            conn = self.db(out)   # her push becomes a skip (as an e-mail with no address would be), Ann's stays sent
            conn.execute("UPDATE notify_delivery SET outcome = 'skipped', reason = 'no_address' WHERE user_id = ?", (users['vera'],))
            conn.commit()
            (run,) = ann.get(f'{URL}/{made["id"]}')[1]['runs']
            self.assertEqual(run['outcome'], 'sent')   # Ann was told
            (hers,) = vera.get(f'{URL}/{made["id"]}')[1]['runs']
            self.assertEqual((hers['outcome'], [p['outcome'] for p in hers['pushes']]), ('nobody', ['skipped']))
            self.assertEqual(vera.get(URL)[1]['schedules'][0]['last']['outcome'], 'nobody')

    def test_an_old_notice_goes_when_a_column_it_came_from_is_kept_from_the_reader(self):
        model = PlanModel(AMOUNT)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, ticket_confirmed=False)
            admin, ann = team['admin'], team['ann']
            users = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            status, asked = ann.post('/api/workspace/ask', {'question': AMOUNT_QUESTION, 'thread': 'new'})
            self.make(ann, asked['id'])
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.assertEqual(len(self.notices(ann)), 1)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['bob']]})[0], 200)
            self.assertEqual(self.notices(ann), [])   # the asker no longer reads the column its values came from

    def board(self, ann, tiles, **more):
        spec = {'components': tiles, 'filters': []}
        status, board = ann.post('/api/workspace/dashboards', {'name': 'Two tiles', 'spec': spec, 'scope': 'everyone', **more})
        self.assertEqual(status, 200, board)
        return board, spec

    TILES = [{'id': 'a', 'title': 'Amount', 'query': {'type': 'order'}, 'chart': {'kind': 'number', 'fn': 'sum', 'measure': '金额'}},
             {'id': 'b', 'title': 'Customers', 'query': {'type': 'customer'}, 'chart': {'kind': 'number', 'fn': 'count'}}]

    def test_a_board_notice_goes_when_one_tiles_column_is_kept_from_the_reader_though_the_other_tile_still_works(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, _ = self.world(base)
            ann, admin = team['ann'], team['admin']
            board, _ = self.board(ann, self.TILES)
            self.make(ann, board['id'], kind='board')
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            (notice,) = self.notices(ann)
            self.assertIn('Amount', notice['text'])
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['bob']]})[0], 200)
            self.assertEqual(self.notices(ann), [])   # the customers tile still works for her, but the notice held amounts

    def test_a_board_notice_goes_when_the_board_is_edited_to_drop_a_tile(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, _ = self.world(base)
            ann = team['ann']
            board, spec = self.board(ann, self.TILES)
            self.make(ann, board['id'], kind='board')
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.assertEqual(len(self.notices(ann)), 1)
            status, body = ann.post('/api/workspace/dashboards/update', {'id': board['id'], 'name': 'Two tiles', 'spec': {**spec, 'components': self.TILES[1:]}, 'scope': 'everyone', 'version': board['version']})
            self.assertEqual(status, 200, body)
            self.assertEqual(self.notices(ann), [])

    def test_a_notice_goes_when_the_readers_row_rule_changes(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, vera, admin = team['ann'], team['vera'], team['admin']
            self.make(ann, question, [users['vera']])
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.assertEqual(len(self.notices(vera)), 1)
            rules = [{'column': '城市', 'value': '苏州', 'user_ids': [users['vera']]}, {'column': '城市', 'value': '宁波', 'user_ids': [users['walt']]},
                     {'column': '', 'value': '', 'user_ids': [users['ann'], users['bob']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'customer', 'rules': rules})[0], 200)
            self.assertEqual(self.notices(vera), [])   # her number was worked out under the rule she had

    def test_the_bell_reads_no_data_and_runs_no_query(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, vera = team['ann'], team['vera']
            board, _ = self.board(ann, self.TILES)
            self.make(ann, question, [users['vera']])
            self.make(ann, board['id'], [users['vera']], kind='board', name='B')
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            from ontology_poc_generator import ask_threads, dashboards, workspace_questions as wq
            boom = AssertionError('the notice list worked something out')
            with mock.patch.object(ask_schedules, 'answer_for', side_effect=boom), mock.patch.object(dashboards, 'evaluate', side_effect=boom), \
                    mock.patch.object(wq, 'run_text', side_effect=boom), mock.patch.object(ask_threads, '_again', side_effect=boom), mock.patch.object(wq, '_heavy', side_effect=boom):
                for person in (ann, vera):
                    self.assertEqual(len(self.notices(person)), 2)

    def walked(self, tiles, before=None):
        """A board of these tiles pushed to Ann, whose notice must go when the amount column of orders is kept from her: the tiles read orders only through what they walk."""
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, _ = self.world(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            if before is not None:
                before(ann, bob)
            board, _ = self.board(ann, tiles)
            self.make(ann, board['id'], kind='board')
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.assertEqual(len(self.notices(ann)), 1)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [users['bob']]})[0], 200)
            self.assertEqual(self.notices(ann), [])

    def confirmed_cancelled(self, ann, bob):
        self.assertEqual(ann.post('/api/workspace/types/derived', CANCELLED)[0], 200)
        line = next(d for d in bob.get('/api/workspace/types/customer/derived')[1]['derived'] if d['id'] == CANCELLED['english_name'])
        self.assertEqual(bob.post('/api/workspace/types/derived/confirm', {'type': 'customer', 'english_name': CANCELLED['english_name'], 'version': line['version'], 'seen': line['seen']})[0], 200)

    def test_a_tile_over_a_derived_property_that_walks_orders_goes_when_an_order_column_is_kept(self):
        tile = {'id': 'd', 'title': 'Cancelled', 'query': {'type': 'customer'}, 'chart': {'kind': 'number', 'fn': 'sum', 'measure': 'derived:cancelled_orders'}}
        self.walked([tile], self.confirmed_cancelled)

    def test_a_tile_filtered_on_a_derived_property_goes_when_an_order_column_is_kept(self):
        tile = {'id': 'f', 'title': 'With cancellations', 'query': {'type': 'customer', 'filters': [{'field': 'derived:cancelled_orders', 'op': 'gt', 'value': '0'}]},
                'chart': {'kind': 'number', 'fn': 'count'}}
        self.walked([tile], self.confirmed_cancelled)

    def test_a_tile_with_a_search_goes_when_a_column_of_a_type_its_derived_properties_walk_is_kept(self):
        tile = {'id': 's', 'title': 'Found', 'query': {'type': 'customer', 'search': 'KH'}, 'chart': {'kind': 'number', 'fn': 'count'}}
        self.walked([tile], self.confirmed_cancelled)

    def test_a_tile_over_a_view_goes_when_a_column_of_its_type_is_kept(self):
        def view(ann, bob):
            self.assertEqual(ann.post('/api/workspace/types/views', VALID)[0], 200)
            shown = bob.get('/api/workspace/types/order/views')[1]['views'][0]
            self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': VALID['name'], 'version': shown['version'], 'seen': shown['seen']})[0], 200)
        tile = {'id': 'v', 'title': 'Valid', 'query': {'type': 'order', 'view': VALID['name']}, 'chart': {'kind': 'number', 'fn': 'count'}}
        self.walked([tile], view)

    def test_a_pivot_tile_goes_when_a_column_of_the_type_it_pivots_from_is_kept(self):
        tile = {'id': 'p', 'title': 'Customers with orders', 'query': {'type': 'customer', 'pivot': {'relation': 'order_customer', 'side': 'from', 'source': {'type': 'order'}}},
                'chart': {'kind': 'number', 'fn': 'count'}}
        self.walked([tile])

    def test_a_query_card_standing_on_a_relation_goes_when_an_order_column_is_kept(self):
        card = {'id': 'q', 'title': 'Linked', 'text': "SELECT count(c) FROM (c:客户)<-[:订单属于客户]-(o:订单) WHERE o.状态码 = '已取消'", 'chart': {'kind': 'query'}}
        self.walked([card])

    def test_a_workspace_without_the_read_table_still_runs_deletes_and_lists(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann = team['ann']
            first = self.make(ann, question)
            second = self.make(ann, question, name='Second')
            conn = self.db(out)   # a workspace made before the table that keeps what a push read
            conn.execute('DROP TABLE IF EXISTS ask_schedule_read')
            conn.commit()
            self.assertEqual(self.notices(ann), [])   # the bell does not crash
            self.assertEqual(ann.post(f'{URL}/delete', {'id': first['id']})[0], 200)
            self.run_at(BASE + timedelta(hours=1, minutes=1))   # a run makes the table, and its notice reads
            self.assertEqual(len(self.notices(ann)), 1)
            self.assertEqual(ann.post(f'{URL}/delete', {'id': second['id']})[0], 200)

    def test_a_board_push_records_the_types_a_grouping_through_a_relation_reaches(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, _ = self.world(base)
            ann = team['ann']
            tile = {'id': 'g', 'title': 'By city', 'query': {'type': 'order'}, 'chart': {'kind': 'bar', 'fn': 'count', 'group': 'via:order_customer:城市'}}
            board, _ = self.board(ann, [tile])
            self.make(ann, board['id'], kind='board')
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            conn = self.db(out)
            (reads,) = conn.execute('SELECT reads_json FROM ask_schedule_read').fetchall()
            self.assertEqual(sorted(json.loads(reads[0])['types']), ['customer', 'order'])

    def test_a_board_edited_in_place_keeps_no_old_notice(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, _ = self.world(base)
            ann = team['ann']
            board, spec = self.board(ann, self.TILES)
            self.make(ann, board['id'], kind='board')
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.assertEqual(len(self.notices(ann)), 1)
            changed = [{**self.TILES[0], 'chart': {'kind': 'number', 'fn': 'count'}}, self.TILES[1]]   # the same ids, a different number
            status, body = ann.post('/api/workspace/dashboards/update', {'id': board['id'], 'name': 'Two tiles', 'spec': {**spec, 'components': changed}, 'scope': 'everyone', 'version': board['version']})
            self.assertEqual(status, 200, body)
            self.assertEqual(self.notices(ann), [])

    def test_an_admin_cannot_schedule_what_is_not_there_and_a_disabled_subscriber_can_be_removed(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, admin = team['ann'], team['admin']
            self.assertEqual(admin.post(URL, {'kind': 'question', 'target': 999999, 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC'})[0], 404)
            self.assertEqual(admin.post(URL, {'kind': 'board', 'target': 999999, 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC'})[0], 404)
            made = self.make(ann, question, [users['vera']])
            self.assertEqual(admin.post('/api/users/disable', {'id': users['vera'], 'disabled': True})[0], 200)
            status, body = ann.post(f'{URL}/subscribe', {'id': made['id'], 'on': False, 'user_id': users['vera']})
            self.assertEqual(status, 200, body)
            self.assertNotIn('Vera', [p['name'] for p in body['subscribers']])


class WriteTests(ScheduleCase):
    """The version check and the write are one transaction: a change that loses the race changes nothing and logs nothing. (The service already runs these POSTs under
    runs_lock: use_layer.WRITES lists them and use_route takes the lock for them; this holds without it.)"""

    def made(self, base, out):
        team, users, question = self.world(base)
        made = self.make(team['ann'], question)
        conn = open_workspace(out / 'workspace.sqlite')
        self.addCleanup(conn.close)
        return made, conn

    def lines(self, conn, ident):
        return conn.execute('SELECT COUNT(*) FROM log WHERE element_id = ?', (f'ask_schedule:{ident}',)).fetchone()[0]

    def test_a_change_made_on_an_out_of_date_row_is_refused_and_logs_nothing(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            made, conn = self.made(base, out)
            ident, real = made['id'], ask_schedules._owned
            stale = real(conn, None, {'id': ident})
            conn.execute('UPDATE ask_schedule SET version = version + 1 WHERE id = ?', (ident,))   # another change committed after this one read the row
            conn.commit()
            before = self.lines(conn, ident)
            for call, payload in ((ask_schedules.update, {'id': ident, 'version': stale['version'], 'name': 'Late'}), (ask_schedules.pause, {'id': ident})):
                with mock.patch.object(ask_schedules, '_owned', lambda *a, **k: stale):
                    with self.assertRaises(ask_schedules.TypeRefused) as caught:
                        call(conn, None, payload)
                self.assertEqual(caught.exception.status, 409)
            self.assertEqual((self.lines(conn, ident), conn.execute('SELECT name, paused FROM ask_schedule WHERE id = ?', (ident,)).fetchone()), (before, (made['name'], 0)))

    def test_a_change_made_on_a_row_deleted_meanwhile_is_a_404_and_logs_nothing(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            made, conn = self.made(base, out)
            ident = made['id']
            stale = ask_schedules._owned(conn, None, {'id': ident})
            conn.execute('DELETE FROM ask_schedule WHERE id = ?', (ident,))
            conn.commit()
            for call, payload in ((ask_schedules.update, {'id': ident, 'version': stale['version'], 'name': 'Late'}), (ask_schedules.pause, {'id': ident}),
                                  (ask_schedules.delete, {'id': ident})):
                with mock.patch.object(ask_schedules, '_owned', lambda *a, **k: stale):
                    with self.assertRaises(ask_schedules.TypeRefused) as caught:
                        call(conn, None, payload)
                self.assertEqual(caught.exception.status, 404, call.__name__)
            self.assertEqual(self.lines(conn, ident), 1)   # only the line of its making

    def test_a_write_inside_an_outer_transaction_still_has_its_tables(self):
        with tempfile.TemporaryDirectory() as out:
            conn = open_workspace(Path(out) / 'workspace.sqlite')
            try:
                conn.execute('BEGIN IMMEDIATE')
                ask_schedules._write(conn, lambda: conn.execute('SELECT COUNT(*) FROM ask_schedule_sub').fetchone())
                self.assertTrue(ask_schedules.has_schema(conn) and ask_schedules.has_read_table(conn))
                conn.execute('ROLLBACK')
            finally:
                conn.close()

    def test_a_tile_with_no_result_and_a_reopened_answer_with_no_definitions_do_not_crash(self):
        self.assertEqual(ask_schedules._component_lines({'status': 'ok', 'title': 'T', 'chart': {'kind': 'query'}, 'result': None}), ('T', []))
        self.assertEqual(ask_schedules._component_lines({'status': 'ok', 'title': 'T', 'chart': {'kind': 'number'}, 'result': None}), ('T', []))

    def test_a_reopened_answer_without_definitions_falls_back_to_the_kept_record(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            made = self.make(team['ann'], question)
            conn = open_workspace(out / 'workspace.sqlite')
            self.addCleanup(conn.close)
            ann = {**dict(zip(('id', 'role'), conn.execute("SELECT id, role FROM user WHERE username = 'ann'").fetchone())), 'username': 'ann', 'display_name': 'Ann', 'provider': 'local', 'disabled': 0}
            from ontology_poc_generator import ask_threads, workspace_questions as wq
            seen = []
            real = wq.walked_types
            with mock.patch.object(ask_threads, '_again', lambda *a: {'status': 'answered', 'answer': {'total': 1}}), \
                    mock.patch.object(wq, 'walked_types', lambda c, ids: (seen.append(list(ids)), real(c, ids))[1]):
                got = ask_schedules.answer_for(conn, ann, ask_schedules._one(conn, made['id']))
            self.assertFalse(isinstance(got, str), got)
            self.assertTrue(seen and seen[0], seen)   # walked from the kept record's definitions


class ReviewFiveTests(ScheduleCase):
    def test_a_board_owner_demoted_to_viewer_edits_no_schedule_and_reads_no_one_elses_pushes(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, _ = self.world(base)
            ann, admin, vera = team['ann'], team['admin'], team['vera']
            board, _ = ReviewTests.board(self, ann, ReviewTests.TILES)
            made = self.make(ann, board['id'], [users['vera']], kind='board')
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.assertEqual(admin.post('/api/users/update', {'id': users['ann'], 'role': 'viewer'})[0], 200)
            self.assertEqual(ann.login('ann')[0], 200)   # a role change ends her session
            for route, payload in (('', {'kind': 'board', 'target': board['id'], 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC'}), ('/update', {'id': made['id'], 'version': made['version'], 'name': 'x'}),
                                   ('/pause', {'id': made['id']}), ('/resume', {'id': made['id']}), ('/delete', {'id': made['id']}),
                                   ('/subscribe', {'id': made['id'], 'on': True, 'user_id': users['vera']})):
                self.assertEqual(ann.post(URL + route, payload)[0], 403, route)
            status, seen = ann.get(f'{URL}/{made["id"]}')
            self.assertEqual((status, seen['can_edit'], seen['subscribers']), (200, False, []))
            self.assertEqual([[p['name'] for p in r['pushes']] for r in seen['runs']], [['Ann']])   # only her own push

    def test_a_blank_name_takes_the_questions_words_cleaned_and_clipped_and_a_typed_one_is_still_refused_when_too_long(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            long = QUESTION + '\n' + '，' .join(['再补充一段很长的说明'] * 8)
            status, asked = ann.post('/api/workspace/ask', {'question': long, 'thread': 'new'})
            self.assertEqual(status, 200, asked)
            made = self.make(ann, asked['id'])
            self.assertTrue(len(made['name']) <= ask_schedules.MAX_NAME and made['name'].endswith('…') and '\n' not in made['name'], made['name'])
            status, body = ann.post(URL, {'kind': 'question', 'target': asked['id'], 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC', 'name': 'x' * 61})
            self.assertEqual(status, 400, body)


class PauseTests(ScheduleCase):
    def test_a_paused_schedule_does_not_run_and_resuming_does_not_backfill(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, vera = team['ann'], team['vera']
            first = self.make(ann, question, [users['vera']])
            self.make(ann, question, [], name='Daily', cadence='daily', time='07:00')
            self.assertEqual(ann.get(URL)[1]['counts'], {'all': 2, 'running': 2, 'paused': 0})
            status, paused = ann.post(f'{URL}/pause', {'id': first['id']})
            self.assertEqual((status, paused['state'], paused['next_at']), (200, 'paused', None), paused)
            self.assertEqual(ann.get(URL)[1]['counts'], {'all': 2, 'running': 1, 'paused': 1})
            self.assertEqual(vera.get(URL)[1]['counts'], {'all': 2, 'running': 1, 'paused': 1})
            for hours in range(1, 4):   # three hourly slots pass while it is paused
                self.run_at(BASE + timedelta(hours=hours, minutes=1))
            self.assertEqual(self.notices(vera), [])
            self.assertEqual(ann.get(f'{URL}/{first["id"]}')[1]['runs'], [])
            status, back = ann.post(f'{URL}/resume', {'id': first['id']})
            self.assertEqual((status, back['state']), (200, 'running'), back)
            self.assertEqual(ann.get(URL)[1]['counts'], {'all': 2, 'running': 2, 'paused': 0})
            self.run_at(BASE + timedelta(hours=4, minutes=1))   # the slots of the pause are not run one by one: one run, for the latest slot
            self.assertEqual(len(ann.get(f'{URL}/{first["id"]}')[1]['runs']), 1)
            self.assertEqual(len(self.notices(vera)), 1)

    def test_resume_counts_from_now_with_the_clock_given(self):
        with tempfile.TemporaryDirectory() as out:
            conn = open_workspace(Path(out) / 'workspace.sqlite')
            try:
                conn.execute('BEGIN IMMEDIATE')
                ask_schedules.ensure_schema(conn)
                conn.execute("INSERT INTO ask_schedule(name, kind, target_id, cadence, minute, tz, channel, paused, last_slot, owner, created_at, updated_at) "
                             "VALUES ('x', 'question', 1, 'hourly', 0, 'UTC', 'in_app', 0, ?, 'x', 't', 't')", ((BASE - timedelta(hours=5)).isoformat(),))
                conn.execute('COMMIT')
                ask_schedules.pause(conn, None, {'id': 1}, BASE)
                self.assertIsNone(ask_schedules.due(conn, ask_schedules._one(conn, 1), BASE + timedelta(hours=3)))   # paused: no slot, whatever has passed
                shown = ask_schedules.pause(conn, None, {'id': 1}, BASE + timedelta(hours=3, minutes=30), resume=True)
                self.assertEqual(shown['state'], 'running')
                s = ask_schedules._one(conn, 1)
                self.assertIsNone(ask_schedules.due(conn, s, BASE + timedelta(hours=3, minutes=40)))   # the slots of the pause are not run
                self.assertEqual(ask_schedules.due(conn, s, BASE + timedelta(hours=4, minutes=1)), BASE + timedelta(hours=4))
                self.assertEqual(ask_schedules.counts([ask_schedules._one(conn, 1)]), {'all': 1, 'running': 1, 'paused': 0})
            finally:
                conn.close()


class RightsTests(ScheduleCase):
    def test_readers_subscribe_themselves_and_only_editors_subscribe_others_and_change_it(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, bob, vera, walt, admin = team['ann'], team['bob'], team['vera'], team['walt'], team['admin']
            made = self.make(ann, question)
            ident = made['id']
            self.assertEqual(vera.post(f'{URL}/subscribe', {'id': ident, 'on': True})[0], 200)   # she may read it: her own
            self.assertEqual(sorted(s['name'] for s in ann.get(f'{URL}/{ident}')[1]['subscribers']), ['Ann', 'Vera'])
            status, body = vera.post(f'{URL}/subscribe', {'id': ident, 'on': True, 'user_id': users['walt']})
            self.assertEqual(status, 403, body)   # someone else: the right to edit it
            for route, payload in (('pause', {'id': ident}), ('resume', {'id': ident}), ('delete', {'id': ident}), ('update', {'id': ident, 'version': 1, 'cadence': 'hourly', 'minute': 5, 'tz': 'UTC'})):
                self.assertEqual(vera.post(f'{URL}/{route}', payload)[0], 403, route)
            self.assertEqual(vera.post(URL, {'kind': 'question', 'target': question, 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC'})[0], 403)   # not her question
            status, body = ann.post(f'{URL}/subscribe', {'id': ident, 'on': True, 'user_id': users['walt']})
            self.assertEqual(status, 200, body)
            self.assertEqual(bob.post(f'{URL}/pause', {'id': ident})[0], 403)   # a builder who did not ask it
            self.assertEqual(admin.post(f'{URL}/pause', {'id': ident})[0], 200)   # an admin may
            self.assertEqual(vera.post(f'{URL}/subscribe', {'id': ident, 'on': False})[0], 200)
            self.assertEqual(vera.post(f'{URL}/subscribe', {'id': 9999, 'on': True})[0], 404)
            # a question that is no thread's turn is its asker's alone: nobody else may read it, so nobody else may schedule or subscribe
            status, alone = ann.post('/api/workspace/ask', {'question': QUESTION})
            self.assertEqual(status, 200, alone)
            self.assertEqual(vera.post(URL, {'kind': 'question', 'target': alone['id'], 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC'})[0], 404)
            own = self.make(ann, alone['id'])
            self.assertEqual(vera.post(f'{URL}/subscribe', {'id': own['id'], 'on': True})[0], 404)
            self.assertEqual(ann.post(f'{URL}/subscribe', {'id': own['id'], 'on': True, 'user_id': users['vera']})[0], 200)   # her editor may name her; her own run will skip it
            for bad in ({'cadence': 'minutely'}, {'cadence': 'daily', 'time': '25:00'}, {'cadence': 'weekly', 'time': '08:00', 'weekday': 7}, {'tz': 'Mars/Base'}, {'channel': 'pigeon'}, {'minute': 60}):
                status, body = ann.post(URL, {'kind': 'question', 'target': question, 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC', **bad})
                self.assertEqual(status, 400, (bad, body))

    def test_a_token_cannot_make_change_pause_delete_or_subscribe_a_schedule(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann = team['ann']
            made = self.make(ann, question)
            token = ann.post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]['token']
            agent = ann.__class__(base)
            for route, payload in ((URL, {'kind': 'question', 'target': question, 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC'}), (f'{URL}/update', {'id': made['id'], 'version': 1}),
                                   (f'{URL}/pause', {'id': made['id']}), (f'{URL}/resume', {'id': made['id']}), (f'{URL}/delete', {'id': made['id']}),
                                   (f'{URL}/subscribe', {'id': made['id'], 'on': True})):
                status, body = agent.post(route, payload, **bearer(token))
                self.assertEqual(status, 403, (route, body))
            self.assertEqual(ann.get(f'{URL}/{made["id"]}')[1]['state'], 'running')
            self.assertEqual(agent.get(URL, **bearer(token))[0], 200)   # reading is as it was

    def test_every_change_is_logged_under_the_person_who_made_it(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, vera = team['ann'], team['vera']
            made = self.make(ann, question)
            ident = made['id']
            self.assertEqual(ann.post(f'{URL}/update', {'id': ident, 'version': made['version'], 'name': 'Renamed', 'cadence': 'daily', 'time': '07:30', 'tz': 'Asia/Shanghai'})[0], 200)
            self.assertEqual(ann.post(f'{URL}/pause', {'id': ident})[0], 200)
            self.assertEqual(ann.post(f'{URL}/resume', {'id': ident})[0], 200)
            self.assertEqual(vera.post(f'{URL}/subscribe', {'id': ident, 'on': True})[0], 200)
            self.assertEqual(ann.post(f'{URL}/subscribe', {'id': ident, 'on': True, 'user_id': users['walt']})[0], 200)
            self.assertEqual(ann.post(f'{URL}/delete', {'id': ident})[0], 200)
            conn = self.db(out)
            lines = conn.execute('SELECT change, who, user_id FROM log WHERE element_id = ? ORDER BY rowid', (f'ask_schedule:{ident}',)).fetchall()
            self.assertEqual([c for c, _, _ in lines], ['ask_schedule_created', 'ask_schedule_changed', 'ask_schedule_paused', 'ask_schedule_resumed', 'ask_schedule_subscribed',
                                                        'ask_schedule_subscribed', 'ask_schedule_deleted'])
            self.assertEqual([(w, u) for _, w, u in lines][:4], [('Ann', users['ann'])] * 4)
            self.assertEqual(lines[4][1:], ('Vera', users['vera']))


class MailTests(ScheduleCase):
    def smtp(self, admin, sink):
        status, body = admin.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': sink.port, 'from_address': 'ontopoc@example.test', 'tls': 'none', 'username': 'mailer', 'password': 'pa55-sink'}})
        self.assertEqual(status, 200, body)

    def test_the_push_goes_by_e_mail_in_the_subscribers_own_numbers_and_the_history_says_so(self):
        model = PlanModel(CHAIN)
        with Sink() as sink, self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, vera, admin = team['ann'], team['vera'], team['admin']
            self.assertEqual(admin.post('/api/users/update', {'id': users['vera'], 'attrs': {'email': 'vera@example.test'}})[0], 200)
            self.smtp(admin, sink)
            made = self.make(ann, question, [users['vera'], users['walt']], channel='email')   # Walt has no address; Ann neither
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.drained(out)
            self.assertEqual([m['to'] for m in sink.messages], [['vera@example.test']])
            import email, email.policy
            text = email.message_from_string(sink.messages[0]['data'], policy=email.policy.default).get_content()
            self.assertIn('Total: 11', text)
            self.assertNotIn('Total: 36', text)
            (run,) = ann.get(f'{URL}/{made["id"]}')[1]['runs']
            by_name = {p['name']: p for p in run['pushes']}
            self.assertEqual((by_name['Vera']['channel'], by_name['Vera']['outcome']), ('email', 'sent'))
            self.assertEqual((by_name['Walt']['outcome'], by_name['Walt']['reason']), ('skipped', 'no_address'))
            self.assertEqual(self.notices(vera), [])   # e-mail only: nothing in-app

    def test_a_refused_e_mail_is_a_failed_push_in_the_history(self):
        model = PlanModel(CHAIN)
        with Sink(refuse_rcpt=True) as sink, self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, admin = team['ann'], team['admin']
            self.assertEqual(admin.post('/api/users/update', {'id': users['vera'], 'attrs': {'email': 'vera@example.test'}})[0], 200)
            self.smtp(admin, sink)
            made = self.make(ann, question, [users['vera']], channel='email')
            self.run_at(BASE + timedelta(hours=1, minutes=1))
            self.drained(out)
            (run,) = ann.get(f'{URL}/{made["id"]}')[1]['runs']
            vera = next(p for p in run['pushes'] if p['name'] == 'Vera')
            self.assertEqual((vera['channel'], vera['outcome']), ('email', 'failed'))


class PageShapeTests(ScheduleCase):
    def test_the_list_leads_with_the_persons_own_schedules_and_the_counts_are_of_what_they_may_read(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team, users, question = self.world(base)
            ann, vera = team['ann'], team['vera']
            self.make(ann, question, [users['vera']], name='Mine')
            self.make(ann, question, [], name='Other', cadence='daily', time='07:00', tz='Asia/Shanghai')
            status, listed = vera.get(URL)
            self.assertEqual(status, 200, listed)
            self.assertEqual(listed['counts'], {'all': 2, 'running': 2, 'paused': 0})
            self.assertEqual({s['name']: (s['subscribed'], s['can_edit']) for s in listed['schedules']}, {'Mine': (True, False), 'Other': (False, False)})
            self.assertEqual(listed['can_create'], True)
            self.assertIn('Asia/Shanghai', next(s for s in listed['schedules'] if s['name'] == 'Other')['when'])


if __name__ == '__main__':
    import unittest
    unittest.main()
