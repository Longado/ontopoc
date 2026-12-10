"""The rows behind a type follow its edit list (rights.may_write_dataset, follow-up of card edit-rights-custom-roles).

A builder kept off a type's edit list used to be able to overwrite the type's dataset by upload or pull: the list protected the definition, not the rows. Now
writing a dataset (upload, overwrite, update by key, pull, refresh, a pipeline's output, delete) needs rights.may to edit every type the dataset backs; a dataset
that backs no type keeps the builder's rule. Making or changing a schedule that writes such a dataset needs the same right, and a scheduled run is checked
against its maker when it runs: refused, logged and shown on the schedule. Walked through the real service with a fake database and invented orders."""
import base64
import csv
import io
import sqlite3
from datetime import datetime, timedelta, timezone

from ontology_poc_generator import accounts, rights
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_sources import COLUMNS, ORDER_TYPE, FakeDb, SourceCase, orders

EN = {'headers': {'Accept-Language': 'en'}}
ORDER = {**ORDER_TYPE, 'name': 'Order'}
SECOND = {'english_name': 'order_line', 'name': 'Order line', 'dataset': '订单', 'key': ['订单号'], 'properties': [{'column': '订单号'}, {'column': '金额'}]}
COPY_SPEC = {'steps': [{'id': 'o', 'type': 'input', 'dataset': '订单'}, {'id': 'out', 'type': 'output', 'from': 'o', 'name': 'order_copy', 'key': {'columns': ['订单号']}}]}
COPY_TYPE = {'english_name': 'order_copy', 'name': 'Order copy', 'dataset': 'order_copy', 'key': ['订单号'], 'properties': [{'column': '订单号'}, {'column': '金额'}]}
REFUSED = 'The dataset "订单" holds the rows of the type "Order". Only Ann (owner), Bob and admins edit this type.'


def csv_part(name: str, rows: list[dict], **part) -> dict:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return {'filename': f'{name}.csv', 'content_base64': base64.b64encode(out.getvalue().encode('utf-8')).decode(), **part}


NEW_ORDERS = [{c: f'{c}{i}' for c in COLUMNS} for i in range(3)]


class DatasetRightsCase(SourceCase):
    def world(self, base, listed=True):
        """Ann pulls the orders (dataset 订单) and puts the type Order forward on them; Bob, Carl (builders) and Vera (a viewer); a dataset `notes` backs no type.
        With `listed`, Ann sets Order's edit list to Bob: Carl is off it."""
        team = self.people(base, 'ann', 'bob', 'carl', 'vera', roles={'vera': 'viewer'})
        status, body = self.ask(team['admin'], 'post', '/api/workspace/sources', {'name': '订单库', 'kind': self.KIND, 'host': 'localhost', 'port': 15432,
                                                                              'database': 'shop', 'username': 'reader', 'password': 'pw-1'})
        self.assertEqual(status, 200, body)
        self.pull(team['ann'])
        self.ok(team['ann'].post('/api/workspace/types', ORDER))
        self.ok(team['ann'].post('/api/workspace/datasets/upload', {'files': [csv_part('notes', [{'a': '1'}])]}))
        ids = {u['username']: u['id'] for u in team['admin'].get('/api/users')[1]['users']}
        if listed:
            self.listing(team['ann'], 'order', people=[ids['bob']])
        return team, ids

    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def listing(self, client, english, **body):
        version = self.ok(client.get(f'/api/workspace/editors?kind=type&id={english}'))['version']
        return self.ok(client.post('/api/workspace/editors', {'kind': 'type', 'id': english, 'version': version, **body}))

    def refused(self, response, code='list', text=None):
        status, body = response
        self.assertEqual((status, body.get('code')), (403, code), body)
        if text is not None:
            self.assertEqual(body['error'], text)
        return body

    def versions(self, out, name='订单'):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return conn.execute('SELECT COUNT(*) FROM dataset WHERE name = ?', (name,)).fetchone()[0]
        finally:
            conn.close()


class DatasetWriteTests(DatasetRightsCase):
    def test_a_builder_off_the_types_list_writes_its_dataset_by_no_route(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            carl = team['carl']
            before = self.versions(out)
            overwrite = {'files': [csv_part('x', NEW_ORDERS, target='订单', mode='overwrite')]}
            self.refused(carl.post('/api/workspace/datasets/upload', overwrite, **EN), text=REFUSED)
            self.refused(carl.post('/api/workspace/datasets/upload', {'files': [csv_part('x', NEW_ORDERS, target='订单', mode='update_by_key', key_columns=['订单号'])]}, **EN))
            self.refused(carl.post('/api/workspace/datasets/upload', {'files': [csv_part('订单', NEW_ORDERS)]}, **EN))   # by the file's name
            self.refused(carl.post('/api/workspace/datasets/upload/preview', overwrite, **EN))
            self.refused(carl.post('/api/workspace/sources/pull', {'source': '订单库', 'table': 'orders', 'name': '订单'}, **EN), text=REFUSED)
            self.refused(carl.post('/api/workspace/sources/refresh', {'dataset': '订单'}, **EN), text=REFUSED)
            self.refused(carl.post('/api/workspace/datasets/delete', {'name': '订单'}, **EN), text=REFUSED)
            self.assertEqual(self.versions(out), before)   # nothing of it was written
            zh = self.refused(carl.post('/api/workspace/datasets/upload', overwrite))
            self.assertEqual(zh['error'], '数据集“订单”是类型“Order”的数据。只有 Ann（主人）、Bob 和管理员能改这个类型。')
            self.ok(carl.post('/api/workspace/datasets/upload', {'files': [csv_part('notes', [{'a': '2'}], target='notes', mode='overwrite')]}))   # backs no type: a builder's
            self.ok(team['bob'].post('/api/workspace/datasets/upload', overwrite))   # on the list
            self.ok(team['ann'].post('/api/workspace/datasets/upload', {'files': [csv_part('x', [{**r, '金额': '1'} for r in NEW_ORDERS], target='订单', mode='overwrite')]}))   # the owner
            self.db = FakeDb({'orders': (COLUMNS, orders(codes=(1,) * 12))})
            self.assertEqual(self.ok(team['admin'].post('/api/workspace/sources/refresh', {'dataset': '订单'}))['run']['status'], 'success')   # an admin

    def test_a_dataset_backing_two_types_needs_the_right_to_edit_both(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            ann, bob, carl = team['ann'], team['bob'], team['carl']
            self.ok(ann.post('/api/workspace/types', SECOND))
            self.listing(ann, 'order_line', people=[ids['carl']])
            overwrite = {'files': [csv_part('x', NEW_ORDERS, target='订单', mode='overwrite')]}
            self.refused(carl.post('/api/workspace/datasets/upload', overwrite, **EN), text=REFUSED)   # on Order line's list, off Order's
            self.refused(bob.post('/api/workspace/datasets/upload', overwrite, **EN),
                         text='The dataset "订单" holds the rows of the type "Order line". Only Ann (owner), Carl and admins edit this type.')
            self.ok(ann.post('/api/workspace/datasets/upload', overwrite))

    def test_no_list_keeps_todays_rule_and_a_role_without_edit_types_is_refused_with_role(self):
        with self.service() as (base, out):
            team, ids = self.world(base, listed=False)
            carl = team['carl']
            self.ok(carl.post('/api/workspace/datasets/upload', {'files': [csv_part('x', NEW_ORDERS, target='订单', mode='overwrite')]}))
            self.assertEqual(self.ok(carl.post('/api/workspace/sources/refresh', {'dataset': '订单'}))['run']['status'], 'success')
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                for username in ('bob', 'carl', 'root'):   # the built-in roles with no list: as before
                    self.assertTrue(rights.may_write_dataset(conn, accounts.get_user(conn, ids[username]), '订单').ok, username)
                self.assertTrue(rights.may_write_dataset(conn, None, '订单').ok)   # no sign-in: the local admin
            finally:
                conn.close()
            caps = self.ok(team['admin'].get('/api/users/roles'))['caps']['builder']
            loader = self.ok(team['admin'].post('/api/users/roles', {'name': 'Loader', 'base': 'builder', 'caps': [c for c in caps if c != 'edit_types']}))['role']
            self.ok(team['admin'].post('/api/users/update', {'id': ids['carl'], 'custom_role': loader['id']}))
            self.refused(carl.post('/api/workspace/datasets/upload', {'files': [csv_part('x', NEW_ORDERS, target='订单', mode='overwrite')]}, **EN), code='role',
                         text='The dataset "订单" holds the rows of the type "Order". Your role, Loader, does not include editing types.')
            self.ok(carl.post('/api/workspace/datasets/upload', {'files': [csv_part('notes', [{'a': '3'}], target='notes', mode='overwrite')]}))   # backs no type

    def test_a_type_the_writer_cannot_see_is_not_named(self):
        with self.service() as (base, out):
            team, ids = self.world(base, listed=False)
            ann, carl = team['ann'], team['carl']
            self.ok(ann.post('/api/workspace/types', SECOND))
            self.listing(ann, 'order_line', people=[])
            self.ok(team['admin'].post('/api/workspace/permissions', {'type': 'order_line', 'visible_to': [ids['ann']]}))
            status, body = carl.post('/api/workspace/datasets/upload', {'files': [csv_part('x', NEW_ORDERS, target='订单', mode='overwrite')]}, **EN)
            self.assertEqual(status, 400, body)   # the dataset is kept from him (dataset_hidden): not there, as before
            self.assertNotIn('Order line', body['error'])
            conn = open_workspace(out / 'workspace.sqlite')
            try:   # asked directly, past the sight check: the type is not named, nor its editors
                verdict = rights.may_write_dataset(conn, accounts.get_user(conn, ids['carl']), '订单')
                self.assertEqual((verdict.ok, verdict.code), (False, 'list'))
                self.assertNotIn('Order line', verdict.text)
                self.assertNotIn('Ann', verdict.text)
            finally:
                conn.close()


class ScheduleRightsTests(DatasetRightsCase):
    SOURCE_SCHEDULE = {'name': 'orders hourly', 'kind': 'source', 'target': '订单库', 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC'}

    def test_making_changing_or_switching_on_a_schedule_into_the_dataset_needs_the_right(self):
        with self.service() as (base, out):
            team, ids = self.world(base, listed=False)
            ann, carl = team['ann'], team['carl']
            made = self.ok(carl.post('/api/workspace/schedules', self.SOURCE_SCHEDULE))   # no list yet: every builder
            self.listing(ann, 'order', people=[ids['bob']])
            self.refused(carl.post('/api/workspace/schedules', {**self.SOURCE_SCHEDULE, 'name': 'orders daily'}, **EN), text=REFUSED)
            self.refused(carl.post('/api/workspace/schedules/update', {'id': made['id'], 'minute': 5}, **EN), text=REFUSED)
            self.ok(carl.post('/api/workspace/schedules/update', {'id': made['id'], 'enabled': False}))   # switching off writes nothing: his to do
            self.refused(carl.post('/api/workspace/schedules/update', {'id': made['id'], 'enabled': True}, **EN), text=REFUSED)
            self.ok(team['bob'].post('/api/workspace/schedules', {**self.SOURCE_SCHEDULE, 'name': 'orders daily'}))   # on the list
            self.ok(carl.post('/api/workspace/schedules/delete', {'id': made['id']}))

    def test_a_scheduled_run_whose_maker_lost_the_right_is_refused_logged_and_shown(self):
        with self.service() as (base, out):
            team, ids = self.world(base, listed=False)
            ann, carl = team['ann'], team['carl']
            self.ok(carl.post('/api/workspace/schedules', self.SOURCE_SCHEDULE))
            self.listing(ann, 'order', people=[ids['bob']])
            before = self.versions(out)
            self.db = FakeDb({'orders': (COLUMNS, orders(codes=(1,) * 12))})
            this_hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
            runs = self.server.run_schedules(this_hour + timedelta(hours=1, minutes=1))
            self.assertEqual([(r['status'], r['item'], (r['detail'] or {}).get('refused')) for r in runs], [('skipped', 'orders', 'list')])
            self.assertIn('只有 Ann（主人）、Bob 和管理员能改这个类型', runs[0]['error'])
            self.assertEqual(self.versions(out), before)
            latest = self.ok(carl.get('/api/workspace/schedules'))['schedules'][0]['latest_run']
            self.assertEqual((latest['status'], latest['detail']['refused']), ('skipped', 'list'))
            self.assertIn('Ann', latest['error'])
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                lines = conn.execute("SELECT element_id, change, user_id FROM log WHERE change = 'run_refused'").fetchall()
            finally:
                conn.close()
            self.assertEqual(lines, [('schedule:orders hourly', 'run_refused', ids['carl'])])

    def test_a_pipeline_writing_a_listed_types_dataset_is_refused_by_hand_and_on_a_schedule(self):
        with self.service() as (base, out):
            team, ids = self.world(base, listed=False)
            ann, bob, carl = team['ann'], team['bob'], team['carl']
            self.ok(ann.post('/api/workspace/pipelines', {'name': 'order_copy', 'description': 'orders as they are', 'spec': COPY_SPEC}))
            self.assertEqual(self.ok(ann.post('/api/workspace/pipelines/run', {'id': 'order_copy'}))['status'], 'success')
            shown = self.ok(bob.get('/api/workspace/pipelines/order_copy'))
            self.ok(bob.post('/api/workspace/pipelines/confirm', {'id': 'order_copy', 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}}))
            self.ok(carl.post('/api/workspace/schedules', {'name': 'copy after orders', 'kind': 'pipeline', 'target': 'order_copy', 'cadence': 'upstream', 'tz': 'UTC'}))
            self.ok(ann.post('/api/workspace/types', COPY_TYPE))
            self.listing(ann, 'order_copy', people=[ids['bob']])
            copied = 'The dataset "order_copy" holds the rows of the type "Order copy". Only Ann (owner), Bob and admins edit this type.'
            self.refused(carl.post('/api/workspace/pipelines/run', {'id': 'order_copy'}, **EN), text=copied)
            self.refused(carl.post('/api/workspace/schedules', {'name': 'copy again', 'kind': 'pipeline', 'target': 'order_copy', 'cadence': 'upstream', 'tz': 'UTC'}, **EN), text=copied)
            before = self.versions(out, 'order_copy')
            self.db = FakeDb({'orders': (COLUMNS, orders(codes=(1,) * 12))})
            self.ok(ann.post('/api/workspace/sources/refresh', {'dataset': '订单'}))
            runs = self.server.run_schedules()
            self.assertEqual([(r['status'], r['kind'], (r['detail'] or {}).get('refused')) for r in runs], [('skipped', 'pipeline', 'list')])
            self.assertEqual(self.versions(out, 'order_copy'), before)
            self.assertEqual(self.ok(bob.post('/api/workspace/pipelines/run', {'id': 'order_copy'}))['status'], 'success')   # on the list


class NotCoveredTests(DatasetRightsCase):
    def test_what_has_no_edit_list_yet_is_named_and_not_fixed_silently(self):
        """Groups on types and shared definitions have no edit list yet; the rows an approved action writes follow the action's own rules. Named, so taking one
        on is a decision someone makes, with this test changed beside it."""
        self.assertEqual(set(rights.NOT_COVERED), {'type_group', 'shared_definition', 'action_rows'})
        self.assertFalse(set(rights.NOT_COVERED) & set(rights.KINDS))
        with self.service() as (base, out):
            team, ids = self.world(base)
            self.assertEqual(team['carl'].post('/api/workspace/type-groups', {'name': 'Sales', 'types': ['order']})[0], 200)   # off Order's list, he still groups it
