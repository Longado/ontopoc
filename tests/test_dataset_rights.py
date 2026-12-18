"""The rows behind a type follow its edit list (rights.may_write_dataset, follow-up of card edit-rights-custom-roles).

A builder kept off a type's edit list used to be able to overwrite the type's dataset by upload or pull: the list protected the definition, not the rows. Now
writing a dataset (upload, overwrite, update by key, pull, refresh, a pipeline's output, delete) needs rights.may to edit every type the dataset backs; a dataset
that backs no type keeps the builder's rule. Making or changing a schedule that writes such a dataset needs the same right, and a scheduled run is checked
against its maker when it runs: refused, logged and shown on the schedule. Walked through the real service with a fake database and invented orders."""
import ast
import base64
import csv
import io
import json
import re
import sqlite3
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ontology_poc_generator import accounts, rights
from ontology_poc_generator.workspace_store import open_workspace
from tests import test_case_drafter as drafting   # the module, so its test classes are not collected a second time here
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

    def test_no_list_keeps_todays_rule_and_a_role_without_edit_types_still_writes_rows(self):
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
            # the upload's own capability (manage_sources) gates it; the rows add Order's list, and it has none (review agy, exact head 605194cb, item 1)
            self.ok(carl.post('/api/workspace/datasets/upload', {'files': [csv_part('x', NEW_ORDERS, target='订单', mode='overwrite')]}, **EN))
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
            try:   # asked directly, past the sight check: a type he may not see is as one that is not there (review agy, item 4), so its list says nothing
                verdict = rights.may_write_dataset(conn, accounts.get_user(conn, ids['carl']), '订单')
                self.assertEqual((verdict.ok, verdict.code), (True, None))
            finally:
                conn.close()


class HeldColumnTests(DatasetRightsCase):
    """A column name the dataset already holds is let through again on an upload or pull only for someone who may write that dataset (workspace_datasets._held):
    a person who may not write it, or to whom it is hidden, is held to the header rule, and what they are told holds only a position and a code."""
    BAD = 'a\u200bb'

    def legacy(self, out):
        """The dataset 订单 as it was stored before the rule: one column named with a zero-width space."""
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            conn.execute('UPDATE "column" SET name = ? WHERE name = ? AND dataset_id IN (SELECT id FROM dataset WHERE name = ?)', (self.BAD, '金额', '订单'))
            conn.commit()
        finally:
            conn.close()

    def upload(self, client, **more):
        rows = [{'订单号': f'N{i}', self.BAD: str(i)} for i in range(3)]
        return client.post('/api/workspace/datasets/upload', {'files': [csv_part('x', rows, target='订单', mode='overwrite', **more)]}, **EN)

    def held(self, out, ids, who):
        from ontology_poc_generator import workspace_datasets
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            return workspace_datasets._held(conn, {'target': '订单'}, accounts.get_user(conn, ids[who]))
        finally:
            conn.close()

    def test_the_held_header_passes_for_the_writer_and_is_refused_to_one_who_may_not_write_it(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            self.legacy(out)
            self.assertIn(self.BAD, self.held(out, ids, 'ann'))   # the owner may write it
            self.assertIn(self.BAD, self.held(out, ids, 'bob'))   # on the list
            self.assertEqual(self.held(out, ids, 'carl'), [])      # a builder off the list reads it but may not write it: nothing is kept for them
            status, body = self.upload(team['carl'])
            self.assertNotEqual(status, 200, body)
            self.assertNotIn(self.BAD, json.dumps(body, ensure_ascii=False))
            self.assertEqual(self.upload(team['bob'])[0], 200)   # the writer: the header it already holds passes

    def test_a_dataset_hidden_from_someone_keeps_nothing_for_them_and_names_no_column(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            self.legacy(out)
            self.ok(team['admin'].post('/api/workspace/permissions', {'type': 'order', 'visible_to': [ids['ann'], ids['bob']]}))
            self.assertEqual(self.held(out, ids, 'carl'), [])
            status, body = self.upload(team['carl'])
            self.assertNotEqual(status, 200, body)
            text = json.dumps(body, ensure_ascii=False)
            self.assertNotIn(self.BAD, text)
            self.assertNotIn('订单号', text)   # none of the dataset's columns
            self.assertIn(self.BAD, self.held(out, ids, 'bob'))

    def test_a_pull_into_another_dataset_does_not_take_the_held_header(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            self.legacy(out)
            self.db = FakeDb({'orders': (['订单号', self.BAD], [('N1', '1')]), 'extra': (['订单号', self.BAD], [('N2', '2')])})
            run = self.ok(team['ann'].post('/api/workspace/sources/pull', {'source': '订单库', 'table': 'extra', 'name': '另一个'}))['run']
            self.assertNotEqual(run['status'], 'success', run)   # a new dataset holds no such column: the rule applies
            self.assertIn('U+200B', json.dumps(run, ensure_ascii=False))
            self.assertNotIn(self.BAD, json.dumps(run, ensure_ascii=False))
            run = self.ok(team['ann'].post('/api/workspace/sources/refresh', {'dataset': '订单'}))['run']
            self.assertEqual(run['status'], 'success', run)   # its own dataset: the header it holds passes

    def pulled_by(self, out, ids, who):
        """refresh_table (the pull's own function: the places that call it refuse a writer-less caller earlier, rights.refuse_dataset in pull_table, so no route reaches the held-column
        line with one) run for `who` into the existing dataset 订单, whose stored column holds BAD. Returns the run as the log holds it."""
        from ontology_poc_generator import workspace_sources
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            source = workspace_sources._row(conn, '订单库')
            binding = workspace_sources._binding(conn, source['id'], 'orders')
            return workspace_sources.refresh_table(conn, source, 'orders', '订单', binding['mode'], binding['key_columns'], who, 'manual', threading.Lock(), user=accounts.get_user(conn, ids[who]))
        finally:
            conn.close()

    def test_a_pull_by_one_who_may_not_write_the_dataset_is_held_to_the_header_rule_not_the_held_column(self):
        for hide in (False, True):   # a builder off the list; then the dataset kept from him
            with self.subTest(hidden=hide), self.service() as (base, out):
                self.db = FakeDb({'orders': (COLUMNS, orders())})   # the world pulls the plain orders first
                team, ids = self.world(base)
                self.legacy(out)
                if hide:
                    self.ok(team['admin'].post('/api/workspace/permissions', {'type': 'order', 'visible_to': [ids['ann'], ids['bob']]}))
                self.db = FakeDb({'orders': (['订单号', self.BAD], [('N1', '1')])})
                before = self.versions(out)
                run = self.pulled_by(out, ids, 'carl')
                text = json.dumps(run, ensure_ascii=False)
                self.assertEqual(run['status'], 'failed', run)
                self.assertIn('U+200B', text)   # stopped by the header rule, saying where and what, before anything was staged: not by the rights check under the lock
                self.assertNotIn(self.BAD, text)
                self.assertEqual(self.versions(out), before)
                run = self.pulled_by(out, ids, 'bob')   # the writer: the header the dataset holds passes
                self.assertEqual(run['status'], 'success', run)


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


class SecondRoundTests(DatasetRightsCase):
    """The security review of ceb9e6cc: two people off a type's list rewrite its rows through a pipeline or an approved action; a refusal that names a dataset
    kept from the writer; a right taken away while a run computes."""
    ACTION = {'name': 'set amount', 'type': 'order', 'properties': ['金额'], 'description': 'the amount the customer agreed'}

    def copy_world(self, base):
        """Ann's pipeline order_copy, run once and confirmed by Bob; the type Order copy on its output, whose list names nobody but Ann (and admins)."""
        team, ids = self.world(base, listed=False)
        ann, bob = team['ann'], team['bob']
        self.ok(ann.post('/api/workspace/pipelines', {'name': 'order_copy', 'description': 'orders as they are', 'spec': COPY_SPEC}))
        self.assertEqual(self.ok(ann.post('/api/workspace/pipelines/run', {'id': 'order_copy'}))['status'], 'success')
        shown = self.ok(bob.get('/api/workspace/pipelines/order_copy'))
        self.ok(bob.post('/api/workspace/pipelines/confirm', {'id': 'order_copy', 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}}))
        self.ok(ann.post('/api/workspace/types', COPY_TYPE))
        self.listing(ann, 'order_copy', people=[])
        return team, ids

    def test_an_off_list_pair_cannot_edit_and_confirm_a_pipeline_that_writes_a_listed_types_rows(self):
        copied = 'The dataset "order_copy" holds the rows of the type "Order copy". Only Ann (owner) and admins edit this type.'
        with self.service() as (base, out):
            team, ids = self.copy_world(base)
            ann, bob, carl, admin = team['ann'], team['bob'], team['carl'], team['admin']
            shown = self.ok(carl.get('/api/workspace/pipelines/order_copy'))
            self.refused(carl.post('/api/workspace/pipelines/update', {'id': 'order_copy', 'version': shown['version'], 'description': 'only one order'}, **EN), text=copied)
            self.ok(ann.post('/api/workspace/pipelines/update', {'id': 'order_copy', 'version': shown['version'], 'description': 'orders, copied'}))   # the owner
            shown = self.ok(bob.get('/api/workspace/pipelines/order_copy'))
            confirm = {'id': 'order_copy', 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}}
            self.refused(bob.post('/api/workspace/pipelines/confirm', confirm, **EN), text=copied)
            self.refused(carl.post('/api/workspace/pipelines/confirm', confirm, **EN), text=copied)
            self.ok(admin.post('/api/workspace/pipelines/confirm', confirm))
            self.listing(ann, 'order', people=[ids['bob']])   # a new pipeline that takes over Order's dataset: refused to Carl too
            take = {'name': 'take_orders', 'description': 'notes over orders', 'spec': {'steps': [{'id': 'n', 'type': 'input', 'dataset': 'notes'},
                                                                                                     {'id': 'out', 'type': 'output', 'from': 'n', 'name': '订单', 'mode': 'new_version'}]}}
            self.refused(carl.post('/api/workspace/pipelines', take, **EN), text=REFUSED)

    def test_an_approver_off_the_list_cannot_approve_an_action_that_writes_the_types_rows(self):
        with self.service() as (base, out):
            team, ids = self.world(base)   # Order's list: Bob
            ann, bob, carl = team['ann'], team['bob'], team['carl']
            for column in ('状态码', None):
                status, body = self.confirm(bob, column)
                self.assertEqual(status, 200, body)
            self.ok(ann.post('/api/workspace/actions', self.ACTION))
            shown = self.ok(bob.get('/api/workspace/actions/set%20amount'))
            self.ok(bob.post('/api/workspace/actions/confirm', {'id': self.ACTION['name'], 'version': shown['version']}))
            submit = {'action': self.ACTION['name'], 'key': {'订单号': 'A000'}, 'params': {'金额': '999.50'}, 'reason': 'agreed'}
            record = self.ok(carl.post('/api/workspace/actions/submit', submit))['record']   # the submitter: as today
            before = self.versions(out)
            self.assertEqual(carl.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'})[0], 403)   # his own: the two-person rule, as before
            mine = self.ok(bob.post('/api/workspace/actions/submit', submit))['record']
            self.refused(carl.post('/api/workspace/actions/decide', {'id': mine, 'decision': 'approve'}, **EN), text=REFUSED)
            self.assertEqual(self.versions(out), before)
            self.assertEqual(self.ok(ann.post('/api/workspace/actions/decide', {'id': mine, 'decision': 'approve'}))['state'], 'approved')   # the owner

    def test_an_approver_off_the_list_cannot_approve_a_batch_that_writes_the_types_rows(self):
        """action_batches (batch 4 of main): one approval writes a new version of the type's dataset, so the approver is held to its edit list like a single one."""
        with self.service() as (base, out):
            team, ids = self.world(base)   # Order's list: Bob
            ann, bob, carl = team['ann'], team['bob'], team['carl']
            for column in ('状态码', None):
                status, body = self.confirm(bob, column)
                self.assertEqual(status, 200, body)
            self.ok(ann.post('/api/workspace/actions', self.ACTION))
            shown = self.ok(bob.get('/api/workspace/actions/set%20amount'))
            self.ok(bob.post('/api/workspace/actions/confirm', {'id': self.ACTION['name'], 'version': shown['version']}))
            batch = {'action': self.ACTION['name'], 'object_set': {'type': 'order', 'filters': [{'field': '订单号', 'op': 'eq', 'value': 'A000'}]},
                     'params': {'金额': '999.50'}, 'reason': 'agreed', 'mode': 'all'}
            mine = self.ok(bob.post('/api/workspace/actions/batch', batch, **EN))['id']
            before = self.versions(out)
            self.refused(carl.post('/api/workspace/actions/batch/decide', {'id': mine, 'decision': 'approve'}, **EN), text=REFUSED)
            self.assertEqual(self.versions(out), before)
            self.assertEqual(self.ok(carl.post('/api/workspace/actions/batch/decide', {'id': mine, 'decision': 'reject'}))['state'], 'rejected')   # rejecting writes no row
            again = self.ok(bob.post('/api/workspace/actions/batch', {**batch, 'reason': 'agreed again'}, **EN))['id']
            self.assertEqual(self.ok(ann.post('/api/workspace/actions/batch/decide', {'id': again, 'decision': 'approve'}))['state'], 'approved')   # the owner
            self.assertEqual(self.versions(out), before + 1)

    def test_a_type_kept_from_the_approver_on_the_same_dataset_reads_the_same_with_or_without_its_list(self):
        """Review (agy) part 1, item 4: a second type on 订单 that Carl may not see showed through its edit list (403, code list, "a type you may not edit")
        where without the list he approved. A type he may not see is as one that is not there: its list does not change his answer."""
        with self.service() as (base, out):
            team, ids = self.world(base, listed=False)
            ann, bob, carl, admin = team['ann'], team['bob'], team['carl'], team['admin']
            for column in ('状态码', None):
                status, body = self.confirm(bob, column)
                self.assertEqual(status, 200, body)
            self.ok(ann.post('/api/workspace/actions', self.ACTION))
            shown = self.ok(bob.get('/api/workspace/actions/set%20amount'))
            self.ok(bob.post('/api/workspace/actions/confirm', {'id': self.ACTION['name'], 'version': shown['version']}))
            self.ok(admin.post('/api/workspace/types', SECOND))
            self.ok(admin.post('/api/workspace/permissions', {'type': 'order_line', 'visible_to': [ids['ann'], ids['bob']]}))
            said = []
            for listed, amount in ((False, '101.00'), (True, '102.00')):
                if listed:
                    self.listing(admin, 'order_line', people=[])
                record = self.ok(bob.post('/api/workspace/actions/submit', {'action': self.ACTION['name'], 'key': {'订单号': 'A000'}, 'params': {'金额': amount}, 'reason': 'agreed'}))['record']
                status, body = carl.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}, **EN)
                said.append((status, body.get('state'), body.get('code')))
            self.assertEqual(said[0], said[1])

    def test_the_act_s_own_capability_gates_it_and_the_rows_follow_only_the_edit_lists(self):
        """Review (agy), exact head 605194cb, item 1: a custom role with decide_actions and confirm but not edit_types was refused (code role) every approval and
        every confirmation of a pipeline whose output backs a type: the rows asked for edit_types on top. The act's own capability gates it; the rows follow
        the edit lists only, and a person off one is still refused."""
        with self.service() as (base, out):
            team, ids = self.copy_world(base)   # order_copy: Ann's pipeline, confirmed by Bob; the type Order copy on its output, listed to nobody but Ann
            ann, bob, carl, admin = team['ann'], team['bob'], team['carl'], team['admin']
            self.listing(ann, 'order_copy', people=[ids['carl']])   # Carl is on Order copy's list; Order has none
            caps = self.ok(admin.get('/api/users/roles'))['caps']['builder']
            approver = self.ok(admin.post('/api/users/roles', {'name': 'Approver', 'base': 'builder', 'caps': [c for c in caps if c != 'edit_types']}))['role']
            self.ok(admin.post('/api/users/update', {'id': ids['carl'], 'custom_role': approver['id']}))
            for column in ('状态码', None):
                status, body = self.confirm(bob, column)
                self.assertEqual(status, 200, body)
            self.ok(ann.post('/api/workspace/actions', self.ACTION))
            shown = self.ok(bob.get('/api/workspace/actions/set%20amount'))
            self.ok(bob.post('/api/workspace/actions/confirm', {'id': self.ACTION['name'], 'version': shown['version']}))
            record = self.ok(bob.post('/api/workspace/actions/submit', {'action': self.ACTION['name'], 'key': {'订单号': 'A000'}, 'params': {'金额': '201.00'}, 'reason': 'agreed'}))['record']
            self.assertEqual(self.ok(carl.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}, **EN))['state'], 'approved')
            batch = {'action': self.ACTION['name'], 'object_set': {'type': 'order', 'filters': [{'field': '订单号', 'op': 'eq', 'value': 'A001'}]},
                     'params': {'金额': '202.00'}, 'reason': 'agreed', 'mode': 'all'}
            made = self.ok(bob.post('/api/workspace/actions/batch', batch, **EN))['id']
            self.assertEqual(self.ok(carl.post('/api/workspace/actions/batch/decide', {'id': made, 'decision': 'approve'}, **EN))['state'], 'approved')
            self.ok(ann.post('/api/workspace/pipelines/update', {'id': 'order_copy', 'version': self.ok(ann.get('/api/workspace/pipelines/order_copy'))['version'],
                                                                 'description': 'orders, copied again'}))
            shown = self.ok(carl.get('/api/workspace/pipelines/order_copy'))
            self.ok(carl.post('/api/workspace/pipelines/confirm', {'id': 'order_copy', 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}}, **EN))
            self.listing(ann, 'order', people=[ids['bob']])   # off a list: still refused, with the list's words
            record = self.ok(bob.post('/api/workspace/actions/submit', {'action': self.ACTION['name'], 'key': {'订单号': 'A000'}, 'params': {'金额': '203.00'}, 'reason': 'agreed'}))['record']
            self.refused(carl.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}, **EN), text=REFUSED)

    def test_a_refusal_names_no_dataset_kept_from_the_writer_and_reads_the_same_without_it(self):
        with self.service() as (base, out):
            self.db = FakeDb({'orders': (COLUMNS, orders()), 'secret': (['code', 'v'], [('S1', 'x'), ('S2', 'y')])})
            team, ids = self.world(base, listed=False)
            admin, ann, carl = team['admin'], team['ann'], team['carl']
            self.ok(admin.post('/api/workspace/sources/pull', {'source': '订单库', 'table': 'secret', 'name': '机密'}))
            self.ok(admin.post('/api/workspace/types', {'english_name': 'secret_thing', 'name': 'Secret thing', 'dataset': '机密', 'key': ['code'],
                                                         'properties': [{'column': 'code'}, {'column': 'v'}]}))
            self.ok(admin.post('/api/workspace/permissions', {'type': 'secret_thing', 'visible_to': [ids['ann']]}))
            self.listing(admin, 'secret_thing', people=[])
            made = self.ok(carl.post('/api/workspace/schedules', ScheduleRightsTests.SOURCE_SCHEDULE))   # what he may write he may schedule; 机密 is not his to see
            self.listing(ann, 'order', people=[ids['bob']])
            for body in ({**ScheduleRightsTests.SOURCE_SCHEDULE, 'name': 'orders daily'}, {'id': made['id'], 'minute': 5}):
                status, said = carl.post('/api/workspace/schedules' + ('/update' if 'id' in body else ''), body, **EN)
                self.assertEqual((status, said.get('code'), said.get('error')), (403, 'list', REFUSED), said)   # as in a workspace without 机密
                self.assertNotIn('机密', said['error'])

    def test_a_run_of_a_schedule_over_a_source_with_a_hidden_dataset_neither_writes_nor_names_it(self):
        """Review (agy) part 2, item 2: Carl's schedule over 订单库, run while Order has no list: 订单 is refreshed, 机密 (kept from him) is neither written nor named
        to him."""
        with self.service() as (base, out):
            self.db = FakeDb({'orders': (COLUMNS, orders()), 'secret': (['code', 'v'], [('S1', 'x'), ('S2', 'y')])})
            team, ids = self.world(base, listed=False)
            admin, carl = team['admin'], team['carl']
            self.ok(admin.post('/api/workspace/sources/pull', {'source': '订单库', 'table': 'secret', 'name': '机密'}))
            self.ok(admin.post('/api/workspace/types', {'english_name': 'secret_thing', 'name': 'Secret thing', 'dataset': '机密', 'key': ['code'],
                                                         'properties': [{'column': 'code'}, {'column': 'v'}]}))
            self.ok(admin.post('/api/workspace/permissions', {'type': 'secret_thing', 'visible_to': [ids['ann']]}))
            self.listing(admin, 'secret_thing', people=[])
            self.ok(carl.post('/api/workspace/schedules', ScheduleRightsTests.SOURCE_SCHEDULE))
            secret, ordered = self.versions(out, '机密'), self.versions(out)
            self.db = FakeDb({'orders': (COLUMNS, orders(codes=(1,) * 12)), 'secret': (['code', 'v'], [('S1', 'changed'), ('S3', 'z')])})
            this_hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
            self.server.run_schedules(this_hour + timedelta(hours=1, minutes=1))
            self.assertEqual(self.versions(out, '机密'), secret)
            self.assertEqual(self.versions(out), ordered + 1)
            for path in ('/api/workspace/schedules', '/api/workspace/sources'):
                for headers in ({}, EN):
                    self.assertNotIn('机密', json.dumps(self.ok(carl.get(path, **headers)), ensure_ascii=False), path)

    def test_a_right_taken_away_while_the_run_computes_stops_its_write(self):
        from unittest import mock
        from ontology_poc_generator import workspace_pipelines
        with self.service() as (base, out):
            team, ids = self.world(base, listed=False)
            ann, carl = team['ann'], team['carl']
            self.ok(ann.post('/api/workspace/pipelines', {'name': 'order_copy', 'description': 'orders as they are', 'spec': COPY_SPEC}))
            self.assertEqual(self.ok(ann.post('/api/workspace/pipelines/run', {'id': 'order_copy'}))['status'], 'success')
            self.ok(ann.post('/api/workspace/types', COPY_TYPE))
            before = self.versions(out, 'order_copy')
            real = workspace_pipelines._execute

            def revoked(*args, **kwargs):   # Ann takes Carl off while his run computes: after the check before the run, before its write
                done = real(*args, **kwargs)
                conn = open_workspace(out / 'workspace.sqlite')
                try:
                    rights._store(conn, 'type', 'order_copy', {'people': [], 'roles': []}, 'Ann')
                finally:
                    conn.close()
                return done

            self.db = FakeDb({'orders': (COLUMNS, orders(codes=(1,) * 12))})
            self.ok(ann.post('/api/workspace/sources/refresh', {'dataset': '订单'}))
            with mock.patch.object(workspace_pipelines, '_execute', revoked):
                run = self.ok(carl.post('/api/workspace/pipelines/run', {'id': 'order_copy'}, **EN))
            self.assertEqual(run['status'], 'failed', run)
            self.assertIn('Only Ann (owner) and admins edit this type.', run['error'])
            self.assertEqual(self.versions(out, 'order_copy'), before)


    def test_an_output_hidden_and_listed_away_while_the_run_computes_is_not_written(self):
        """Review (agy) part 1, item 1: the re-check in the write left out an output hidden from the runner, so a type hidden from him and listed away from him
        while his run computed was still written."""
        from unittest import mock
        from ontology_poc_generator import type_access, workspace_pipelines
        with self.service() as (base, out):
            team, ids = self.world(base, listed=False)
            ann, carl = team['ann'], team['carl']
            self.ok(ann.post('/api/workspace/pipelines', {'name': 'order_copy', 'description': 'orders as they are', 'spec': COPY_SPEC}))
            self.assertEqual(self.ok(ann.post('/api/workspace/pipelines/run', {'id': 'order_copy'}))['status'], 'success')
            self.ok(ann.post('/api/workspace/types', COPY_TYPE))
            before = self.versions(out, 'order_copy')
            real = workspace_pipelines._execute

            def hidden(*args, **kwargs):   # while Carl's run computes: Order copy is kept from him and its list names nobody but Ann
                done = real(*args, **kwargs)
                conn = open_workspace(out / 'workspace.sqlite')
                try:
                    type_access.set_access(conn, 'order_copy', [ids['ann']], 'Admin')
                    rights._store(conn, 'type', 'order_copy', {'people': [], 'roles': []}, 'Ann')
                finally:
                    conn.close()
                return done

            self.db = FakeDb({'orders': (COLUMNS, orders(codes=(1,) * 12))})
            self.ok(ann.post('/api/workspace/sources/refresh', {'dataset': '订单'}))
            with mock.patch.object(workspace_pipelines, '_execute', hidden):
                status, run = carl.post('/api/workspace/pipelines/run', {'id': 'order_copy'}, **EN)
            self.assertEqual(self.versions(out, 'order_copy'), before, run)
            self.assertNotIn('Order copy', json.dumps(run, ensure_ascii=False))   # the type kept from him is not named


    def test_with_two_outputs_one_hidden_mid_run_the_write_says_what_it_says_without_it(self):
        """Review (agy) round 2, item 3: inside the write, a hidden output (409, naming it) was looked at before the edit lists (403), the reverse of the check
        before the run, so with two outputs the answer told a hidden one from one that is not. The edit lists first, as before the run."""
        from unittest import mock
        from ontology_poc_generator import type_access, workspace_pipelines
        spec = {'steps': [*COPY_SPEC['steps'], {'id': 'out2', 'type': 'output', 'from': 'o', 'name': 'order_copy2', 'key': {'columns': ['订单号']}}]}
        with self.service() as (base, out):
            team, ids = self.world(base, listed=False)
            ann, carl = team['ann'], team['carl']
            self.ok(ann.post('/api/workspace/pipelines', {'name': 'order_copy', 'description': 'orders as they are, twice', 'spec': spec}))
            self.assertEqual(self.ok(ann.post('/api/workspace/pipelines/run', {'id': 'order_copy'}))['status'], 'success')
            self.ok(ann.post('/api/workspace/types', COPY_TYPE))
            self.ok(ann.post('/api/workspace/types', {**COPY_TYPE, 'english_name': 'order_copy2', 'name': 'Second copy', 'dataset': 'order_copy2'}))
            before = (self.versions(out, 'order_copy'), self.versions(out, 'order_copy2'))
            real = workspace_pipelines._execute

            def changed(*args, **kwargs):   # while Carl's run computes: the second output kept from him, the first listed away from him
                done = real(*args, **kwargs)
                conn = open_workspace(out / 'workspace.sqlite')
                try:
                    type_access.set_access(conn, 'order_copy2', [ids['ann']], 'Admin')
                    rights._store(conn, 'type', 'order_copy', {'people': [], 'roles': []}, 'Ann')
                finally:
                    conn.close()
                return done

            self.db = FakeDb({'orders': (COLUMNS, orders(codes=(1,) * 12))})
            self.ok(ann.post('/api/workspace/sources/refresh', {'dataset': '订单'}))
            with mock.patch.object(workspace_pipelines, '_execute', changed):
                status, run = carl.post('/api/workspace/pipelines/run', {'id': 'order_copy'}, **EN)
            self.assertEqual((self.versions(out, 'order_copy'), self.versions(out, 'order_copy2')), before, run)
            said = json.dumps(run, ensure_ascii=False)
            self.assertIn('Only Ann (owner) and admins edit this type.', said)   # the first output's list, as if the second were not kept from him
            self.assertNotIn('order_copy2', said)

class CaseDraftRightsTests(drafting.Case):
    """The case drafter writes a new current version of drafted-cases-<document>: a type on that set follows its list there too."""

    def test_a_drafter_off_the_list_of_a_type_on_the_set_drafts_nothing_into_it(self):
        model = self.begin({'R1.1': [drafting.R11_POSITIVE]})
        made = self.draft(['R1.1'])['set']
        name = made['dataset']
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'drafted_case', 'name': 'Drafted case', 'dataset': name, 'key': ['id'],
                                                       'properties': [{'column': 'id'}, {'column': 'purpose'}]}))
        version = self.ok(self.ann.get('/api/workspace/editors?kind=type&id=drafted_case'))['version']
        bob = next(u['id'] for u in self.admin.get('/api/users')[1]['users'] if u['username'] == 'bob')
        self.ok(self.ann.post('/api/workspace/editors', {'kind': 'type', 'id': 'drafted_case', 'version': version, 'people': [bob]}))
        calls = model.calls
        said = self.draft(['R1.1'], who=self.carl, status=403, headers=drafting.EN)
        self.assertEqual(said.get('code'), 'list', said)
        self.assertIn('Only Ann (owner), Bob and admins edit this type.', said['error'])
        self.assertEqual(model.calls, calls)   # refused before the model is asked
        self.assertEqual(self.ok(self.ann.get(f'/api/workspace/datasets/{name}'))['current_version'], 1)

    def test_a_type_kept_from_the_drafter_reads_the_same_with_or_without_its_list(self):
        """Review (agy) part 1, item 4: a type on the set that the drafter may not see must not show through its edit list (403, code list, "a type you may
        not edit"). With or without a list, the drafter is told the same, and nothing is drafted (case_check._may refuses anyone a type list limits, first)."""
        model = self.begin({'R1.1': [drafting.R11_POSITIVE]})
        name = self.draft(['R1.1'])['set']['dataset']
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'drafted_case', 'name': 'Drafted case', 'dataset': name, 'key': ['id'],
                                                       'properties': [{'column': 'id'}, {'column': 'purpose'}]}))
        users = {u['username']: u['id'] for u in self.admin.get('/api/users')[1]['users']}
        self.ok(self.admin.post('/api/workspace/permissions', {'type': 'drafted_case', 'visible_to': [users['ann']]}))
        calls = model.calls
        said = []
        for listed in (False, True):
            if listed:
                version = self.ok(self.ann.get('/api/workspace/editors?kind=type&id=drafted_case'))['version']
                self.ok(self.ann.post('/api/workspace/editors', {'kind': 'type', 'id': 'drafted_case', 'version': version, 'people': [users['bob']]}))
            status, body = self.carl.post(drafting.DRAFT_URL, {'document': self.doc['id'], 'records': 'executed-records', 'clauses': ['R1.1']}, headers=drafting.EN)
            said.append((status, body))
        self.assertEqual(said[0], said[1])
        self.assertNotIn('code', said[1][1])
        self.assertNotIn('Drafted case', said[1][1].get('error', ''))
        self.assertEqual(model.calls, calls)
        self.assertEqual(self.ok(self.ann.get(f'/api/workspace/datasets/{name}'))['current_version'], 1)


    def test_a_type_hidden_and_listed_away_while_the_model_answers_stops_the_draft(self):
        """Review (agy) round 2, item 2: the drafter's gate and sight were checked only before the model call; under the lock only the edit list was, and it
        leaves out a type the drafter may not see. A type on the set kept from Carl and listed away from him while the model answered must stop the write."""
        from ontology_poc_generator import type_access
        model = self.begin({'R1.1': [drafting.R11_POSITIVE]})
        name = self.draft(['R1.1'])['set']['dataset']
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'drafted_case', 'name': 'Drafted case', 'dataset': name, 'key': ['id'],
                                                       'properties': [{'column': 'id'}, {'column': 'purpose'}]}))
        ann = next(u['id'] for u in self.admin.get('/api/users')[1]['users'] if u['username'] == 'ann')
        real = model.complete_json

        def answering(**kwargs):   # while the model answers, with no lock held: Drafted case kept from Carl, its list naming nobody but Ann
            conn = open_workspace(self.out / 'workspace.sqlite')
            try:
                type_access.set_access(conn, 'drafted_case', [ann], 'Admin')
                rights._store(conn, 'type', 'drafted_case', {'people': [], 'roles': []}, 'Ann')
            finally:
                conn.close()
            return real(**kwargs)

        model.complete_json = answering
        status, said = self.carl.post(drafting.DRAFT_URL, {'document': self.doc['id'], 'records': 'executed-records', 'clauses': ['R1.1']}, headers=drafting.EN)
        self.assertEqual(status, 403, said)
        self.assertNotIn('Drafted case', said.get('error', ''))
        conn = open_workspace(self.out / 'workspace.sqlite')
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM dataset WHERE name = ?', (name,)).fetchone()[0], 1)
        finally:
            conn.close()

WRITERS = ('import_records', 'apply_upload', '_set_current', 'carry_model_marks', 'set_own_request', 'delete_dataset')   # the calls that store a dataset version, make it current, change what it keeps (changes_json) or remove it
# SQL that stores, changes or removes a version, its columns, its marks, or which is current: the tables of workspace_store, by name (f-strings and + read with their holes)
DATASET_SQL = re.compile(r'\b(INSERT(\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(\s+OR\s+\w+)?|DELETE\s+FROM)\s+(main\.)?("?(current_dataset|dataset|column|column_mark)"?)(\s|\(|$)',
                         re.IGNORECASE)
PRIMITIVES = {   # the writers themselves, and the migration: what calls them is what the sweep holds to a check
    'workspace_store.import_records': 'stores a version; its callers are listed',
    'workspace_store.apply_upload': 'stores a planned upload through import_records; its callers are listed',
    'workspace_store._set_current': 'import_records making an earlier version with the same content current again',
    'workspace_store.legacy_open': 'a file made before current_dataset: the latest version of each name, once, on opening (step 1 of schema_version)',
    'workspace_store.carry_model_marks': "a version's model-written marks carried from the one it was written over; its callers are listed",
    'workspace_store.set_own_request': "a version's waiting request to own its model-written words; its callers are listed",
    'workspace_datasets.delete_dataset': 'removes a dataset with every version; its callers are listed',
}


def _text(node) -> str | None:
    """A string constant, an f-string, or strings joined with +, with each hole read as ?: what the SQL says around what is filled in."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return ''.join(v.value if isinstance(v, ast.Constant) else '?' for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left), _text(node.right)
        return None if left is None and right is None else (left or '?') + (right or '?')
    return None


def _writes(text: str | None) -> bool:
    return text is not None and DATASET_SQL.search(text) is not None


def dataset_writers(root: Path | None = None) -> set[str]:
    """module.function of every place in the product (subpackages too) that calls a writer, under any name it was imported as, bound to or handed on as a
    value, or whose SQL writes the dataset tables, written there or in a module-level constant it reads (the innermost function around it)."""
    found = set()
    root = root or Path(rights.__file__).parent
    for path in sorted(root.rglob('*.py')):
        module = '.'.join(path.relative_to(root).with_suffix('').parts)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        names = set(WRITERS) | {a.asname for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names if a.name in WRITERS and a.asname}
        names |= {t.id for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None and _writes(_text(n.value))
                  for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}   # SQL kept in a constant, annotated or not
        grown = True
        while grown:   # fn = import_records, at any depth, and aliases of aliases
            more = {t.id for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, (ast.Name, ast.Attribute))
                    and (getattr(n.value, 'id', None) in names or getattr(n.value, 'attr', None) in WRITERS)
                    for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
            grown = not more <= names
            names |= more

        def visit(node, where):
            for child in ast.iter_child_nodes(node):
                inner = f'{module}.{child.name}' if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
                if where and isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load) and child.id in names:   # called, read, or handed on (a callback)
                    found.add(where)
                if where and isinstance(child, ast.Attribute) and child.attr in WRITERS:
                    found.add(where)
                if where and _writes(_text(child)):
                    found.add(where)
                visit(child, inner)
        visit(tree, None)
    return found


class WriterSweepTests(unittest.TestCase):
    def test_every_writer_of_a_current_dataset_version_is_held_to_the_rights_or_named_as_not_covered(self):
        """A new place that stores a dataset version (or changes which is current) fails here until it is listed in rights.DATASET_WRITERS, with the check
        that holds it to may_write_dataset, or in rights.NOT_COVERED, with why not."""
        found = dataset_writers() - set(PRIMITIVES)
        listed = set(rights.DATASET_WRITERS) | {k for k in rights.NOT_COVERED if '.' in k}
        self.assertEqual(sorted(found - listed), [], 'a writer with no rights check and no NOT_COVERED entry')
        self.assertEqual(sorted(listed - found), [], 'a listed writer that is no longer there')
        self.assertLessEqual(set(PRIMITIVES), dataset_writers())

    def test_the_sweep_sees_each_way_a_writer_is_reached(self):
        """Review (agy) rounds 2 and 3: a module-level SQL constant (annotated too), SQL formatted with % or inside arithmetic or an f-string, SQL built with +, a plain alias (fn = import_records), a write to column_mark, a
        subpackage, an import alias, and delete_dataset as a writer."""
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'sub').mkdir()
            (root / 'a.py').write_text(
                "from ontology_poc_generator.workspace_store import import_records as stored\n"
                "from ontology_poc_generator.workspace_datasets import delete_dataset\n"
                "fn = stored\n"
                "SQL = 'DELETE FROM current_dataset WHERE name = ?'\n"
                "def plain(conn):\n    return fn(conn)\n"
                "def constant(conn):\n    conn.execute(SQL)\n"
                "def added(conn, n):\n    conn.execute('INSERT INTO ' + 'dataset' + ' (id) VALUES (' + n + ')')\n"
                "def marks(conn):\n    conn.execute(\"DELETE FROM column_mark WHERE mark = 'ai'\")\n"
                "def removed(conn):\n    delete_dataset(conn, 'x', None, [])\n"
                "def reads(conn):\n    conn.execute('SELECT * FROM dataset')\n"
                "SQL2: str = 'DELETE FROM dataset'\n"
                "def annotated(conn):\n    conn.execute(SQL2)\n"
                "def formatted(conn, x):\n    conn.execute('DELETE FROM dataset WHERE id = %s' % x)\n"
                "def counted(conn):\n    return 0 + conn.execute('DELETE FROM dataset').rowcount\n"
                "def told(conn):\n    return f\"{conn.execute('DELETE FROM dataset').rowcount}\"\n", encoding='utf-8')
            (root / 'sub' / 'b.py').write_text("def nested(conn):\n    stored = None\n    import_records(conn)\n", encoding='utf-8')
            self.assertEqual(sorted(dataset_writers(root)), ['a.added', 'a.annotated', 'a.constant', 'a.counted', 'a.formatted', 'a.marks', 'a.plain', 'a.removed',
                                                              'a.told', 'sub.b.nested'])


class NotCoveredTests(DatasetRightsCase):
    def test_what_has_no_edit_list_yet_is_named_and_not_fixed_silently(self):
        """Groups on types and shared definitions have no edit list yet; the early screen's build stores its tables without moving a current version. Named,
        so taking one on is a decision someone makes, with this test changed beside it."""
        self.assertEqual(set(rights.NOT_COVERED), {'type_group', 'shared_definition', 'workspace_store.check_bundle', 'workspace_datasets.own_words', 'workspace_datasets.confirm_own'})
        self.assertFalse(set(rights.NOT_COVERED) & set(rights.KINDS))
        with self.service() as (base, out):
            team, ids = self.world(base)
            self.assertEqual(team['carl'].post('/api/workspace/type-groups', {'name': 'Sales', 'types': ['order']})[0], 200)   # off Order's list, he still groups it
