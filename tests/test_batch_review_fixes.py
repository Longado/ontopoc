"""Findings of the full-diff review of #217 (parts 2 to 8), each checked with a failing test before its fix."""
import json
import unittest

from ontology_poc_generator.workspace_store import open_workspace
from tests.test_every_route_twice import must
from tests.test_measures import EN, MEASURES, ORDER_COUNT, PER_ORDER, VALID_AMOUNT, VALID_COUNT, MeasureCase
from tests.test_action_batch import BATCH, EVERY, BatchCase
from tests.test_row_rule_leaks import ORDERS
from tests.test_agent_action_requests import PROFILE, bearer
from tests.test_row_rule_leaks_undo import SET_AMOUNT


class ProfileScopeTests(BatchCase):
    def test_2_2_a_batch_through_a_profile_may_not_read_through_a_type_outside_its_scope(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            made = ann.post('/api/workspace/profiles', PROFILE)[1]
            self.assertEqual(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            token = ann.post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]['token']
            agent = ann.__class__(base)
            through = {'type': 'order', 'filters': [], 'pivot': {'relation': 'order_customer', 'side': 'to', 'source': {'type': 'customer', 'filters': []}}}
            status, body = agent.post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': through, 'params': {'amount': '500'}, 'reason': 'agent', 'profile': 'desk'}, **bearer(token))
            self.assertEqual((status, body.get('code')), (403, 'profile_scope'), body)
            wide = {**PROFILE, 'english_name': 'wide', 'scope': {'types': ['order', 'customer'], 'relations': ['order_customer']}}
            made = ann.post('/api/workspace/profiles', wide)[1]
            self.assertEqual(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            status, body = agent.post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': through, 'params': {'amount': '500'}, 'reason': 'agent', 'profile': 'wide'}, **bearer(token))
            self.assertEqual(status, 200, body)
            status, body = agent.post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': EVERY, 'params': {'amount': '500'}, 'reason': 'agent', 'profile': 'desk'}, **bearer(token))
            self.assertEqual(status, 200, body)

    def test_2_2_derived_filters_and_search_do_not_reach_past_the_profile_scope(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob = team['ann'], team['bob']
            walks = {'type': 'order', 'english_name': 'its_customers', 'name': 'ItsCustomers', 'kind': 'statistic', 'path': ['order_customer'], 'measure': {'column': 'name'}, 'fn': 'value'}
            status, body = ann.post('/api/workspace/types/derived', walks)
            confirmed = self.confirm(team['admin'], walks)
            self.assertEqual((status, confirmed[0]), (200, 200), confirmed)
            made = ann.post('/api/workspace/profiles', PROFILE)[1]
            self.assertEqual(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            token = ann.post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]['token']
            agent = ann.__class__(base)
            for what, query in (('derived filter', {'type': 'order', 'filters': [{'field': 'derived:its_customers', 'op': 'eq', 'value': 'Customer C4'}]}),
                                ('search', {'type': 'order', 'filters': [], 'search': 'C4'})):
                status, body = agent.post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': query, 'params': {'amount': '500'}, 'reason': 'agent', 'profile': 'desk'}, **bearer(token))
                self.assertEqual((status, body.get('code')), (403, 'profile_scope'), (what, body))

    def test_2_2_a_derived_property_kept_from_the_caller_reads_as_one_that_is_not_there(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            walks = {'type': 'order', 'english_name': 'its_customers', 'name': 'ItsCustomers', 'kind': 'statistic', 'path': ['order_customer'], 'measure': {'column': 'name'}, 'fn': 'value'}
            self.assertEqual(ann.post('/api/workspace/types/derived', walks)[0], 200)
            self.assertEqual(self.confirm(admin, walks)[0], 200)
            made = ann.post('/api/workspace/profiles', PROFILE)[1]
            self.assertEqual(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            token = ann.post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]['token']
            others = [self.ids[n] for n in ('bob', 'lim')]
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'customer', 'column': 'name', 'visible_to': others})[0], 200)   # the property reads a column kept from Ann
            agent = ann.__class__(base)

            def ask(query):
                return agent.post(BATCH, {'action': SET_AMOUNT['name'], 'object_set': query, 'params': {'amount': '500'}, 'reason': 'agent', 'profile': 'desk'}, **bearer(token))
            hidden = ask({'type': 'order', 'filters': [{'field': 'derived:its_customers', 'op': 'eq', 'value': 'x'}]})
            missing = ask({'type': 'order', 'filters': [{'field': 'derived:no_such', 'op': 'eq', 'value': 'x'}]})
            self.assertEqual((hidden[0], hidden[1].get('code')), (missing[0], missing[1].get('code')), (hidden, missing))
            self.assertNotEqual(hidden[1].get('code'), 'profile_scope')
            status, body = ask({'type': 'order', 'filters': [], 'search': 'x'})
            self.assertNotEqual(body.get('code'), 'profile_scope', body)


class HeldTests(BatchCase):
    def confirmed_again(self, out):
        """A duplicate key sends the model to another look; these tests are about what the approval says, so put it back as it was confirmed."""
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            conn.execute("UPDATE element_state SET state = 'confirmed' WHERE state = 'needs_look'")
        finally:
            conn.close()

    def test_a_limited_delete_approver_is_not_told_about_an_unreadable_duplicate(self):
        from tests.test_row_rule_leaks_undo import DROP
        rows = [*ORDERS, {'order_id': 'O2', 'customer_id': 'C5', 'region': 'south', 'amount': '77', 'status': '0', 'placed': '2026-01-02'}]
        with self.service() as (base, out):
            team = self.ready(base, rows)
            self.assertEqual(team['admin'].post('/api/settings', {'two_person': False})[0], 200)
            self.confirmed_again(out)
            status, made = self.batch(team['lim'], EVERY, action=DROP)
            self.assertEqual(status, 200, made)
            status, body = self.decide(team['lim'], made['id'])
            self.assertEqual(status, 403, body)
            self.assertNotIn('O2', str(body))
            self.assertEqual(self.decide(team['admin'], made['id'])[0], 409)

    def test_2_5_a_held_batch_is_logged_against_the_object_that_held_it(self):
        rows = [*ORDERS, {'order_id': 'O2', 'customer_id': 'C5', 'region': 'south', 'amount': '77', 'status': '0', 'placed': '2026-01-02'}]
        with self.service() as (base, out):
            team = self.ready(base, rows)
            self.assertEqual(team['admin'].post('/api/settings', {'two_person': False})[0], 200)
            self.confirmed_again(out)
            status, made = self.batch(team['lim'], {'type': 'order', 'filters': []})   # her north orders: O1, O2 and O4
            self.assertEqual(status, 200, made)
            second = next(o['record'] for o in made['objects'] if o['key'] == {'order_id': 'O2'})
            status, body = self.decide(team['admin'], made['id'])
            self.assertEqual(status, 409, body)
            held = [json.loads(a) for c, a in self.rows(out, "SELECT change, after_json FROM log WHERE change = 'action_held'")]
            self.assertEqual([h['record'] for h in held], [second])


class StagingSweepTests(unittest.TestCase):
    def test_3_1_a_staging_file_of_an_import_still_running_is_not_swept(self):
        import os
        import tempfile
        import time
        from pathlib import Path
        from ontology_poc_generator import import_staging
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            running = import_staging.Staged(folder, 1)   # a pull whose query is still running
            old = time.time() - 2 * import_staging.KEEP_SECONDS
            os.utime(running.path, (old, old))
            other = import_staging.Staged(folder, 1)   # another import starts: it sweeps
            try:
                self.assertTrue(running.path.exists())
            finally:
                other.close()
                running.close()
            left = folder / 'left.sqlite'   # one no import holds any more is still swept
            left.write_bytes(b'')
            os.utime(left, (old, old))
            import_staging.Staged(folder, 1).close()
            self.assertFalse(left.exists())

    def test_3_1_a_staging_file_that_could_not_be_set_up_is_not_left_among_the_live_ones(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from ontology_poc_generator import import_staging
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(import_staging.os, 'chmod', side_effect=OSError('no')):
                with self.assertRaises(OSError):
                    import_staging.Staged(Path(tmp), 1)
            self.assertEqual(import_staging._LIVE, set())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_3_2_a_full_disk_is_said_as_full_not_as_a_rollback_with_nothing_to_roll_back(self):
        import tempfile
        from pathlib import Path
        from ontology_poc_generator import import_staging
        with tempfile.TemporaryDirectory() as tmp:
            staged = import_staging.Staged(Path(tmp), 1)
            staged.db.execute('PRAGMA max_page_count = 6')   # SQLite rolls the write back itself when the file cannot grow
            try:
                with self.assertRaisesRegex(Exception, 'full'):
                    for _ in range(200):
                        staged.add([['x' * 2000]] * 50)
            finally:
                staged.close()


class NoRoomKeepsTheFileTests(unittest.TestCase):
    def test_7_3_no_room_to_read_a_staged_file_leaves_it_staged_to_try_again(self):
        import tempfile
        import time
        from pathlib import Path
        from unittest import mock
        from ontology_poc_generator import company_sources, import_staging, workspace_datasets
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'a1.upload').write_bytes(b'a,b\n1,2\n3,4\n5,6\n')
            (folder / 'a1.json').write_text(json.dumps({'filename': 'o.csv', 'bytes': 18, 'user': 'u', 'at': time.time()}))
            parsed = workspace_datasets._Parsed(folder, 'a1', {'filename': 'o.csv', 'bytes': 18})
            with (mock.patch.object(company_sources, 'MAX_CELLS', 4), mock.patch.object(workspace_datasets.import_limits, 'upload_max_cells', lambda: 1000),
                  mock.patch.object(import_staging, 'directory_of', lambda conn: folder),
                  mock.patch.object(import_staging, 'stage_csv', side_effect=import_staging.NoRoom('no room'))):
                parsed.parse(None, False)
            self.assertEqual(parsed.error, 'no room')   # said, as before
            self.assertTrue((folder / 'a1.upload').exists() and (folder / 'a1.json').exists())


class MeasureReviewTests(MeasureCase):
    def test_4_1_a_sum_on_a_latest_view_of_a_snapshot_type_is_allowed_and_on_the_type_itself_refused(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            must(ann.post('/api/workspace/types/views', {'name': 'Latest stock', 'type': 'stock', 'latest': {'key': ['product_id'], 'order': 'snapshot_month'}}), 'view')
            view = next(v for v in must(bob.get('/api/workspace/types/stock/views'), 'views')['views'] if v['name'] == 'Latest stock')
            must(bob.post('/api/workspace/types/views/confirm', {'id': 'Latest stock', 'version': view['version'], 'seen': view['seen']}), 'confirm view')
            stock = {'english_name': 'StockQty', 'name': 'Stock quantity', 'type': 'stock', 'agg': 'sum', 'column': 'qty'}
            self.assertEqual(ann.post(MEASURES, stock, headers=EN)[0], 400)
            status, body = ann.post(MEASURES, {**stock, 'view': 'Latest stock'}, headers=EN)
            self.assertEqual(status, 200, body)

    def test_4_3_a_measure_cannot_be_edited_into_a_ratio_of_itself(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann = team['ann']
            made = must(ann.post(MEASURES, ORDER_COUNT), 'count')
            other = must(ann.post(MEASURES, {**ORDER_COUNT, 'english_name': 'Other', 'name': 'Other count'}), 'other')
            status, body = ann.post(MEASURES + '/update', {**ORDER_COUNT, 'id': made['id'], 'version': made['version'], 'agg': 'ratio', 'by': [], 'time': ORDER_COUNT['time'],
                                                           'ratio': {'numerator': 'OrderCount', 'denominator': 'Other'}}, headers=EN)
            self.assertEqual(status, 400, body)

    def test_4_5_a_dimension_joined_through_a_column_kept_from_a_reader_is_not_shown_to_them(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob, hal, admin = team['ann'], team['bob'], team['hal'], team['admin']
            self.put(ann, bob, ORDER_COUNT)
            kept = [team['ids'][n] for n in ('ann', 'bob', 'lena', 'vera')]
            must(admin.post('/api/workspace/column-access', {'type': 'order', 'column': 'customer_id', 'visible_to': kept}), 'hide the join column')
            said = {who: json.dumps(must(team[who].get(MEASURES + '/measure:OrderCount'), who).get('by')) for who in ('bob', 'hal')}
            self.assertIn('city', said['bob'])
            self.assertNotIn('city', said['hal'], said['hal'])

    def test_4_5_the_refusal_to_delete_a_measure_counts_none_that_the_reader_cannot_see(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob, hal = team['ann'], team['bob'], team['hal']
            for m in (VALID_AMOUNT, VALID_COUNT, PER_ORDER):
                self.put(ann, bob, m)
            made = must(hal.get(MEASURES + '/measure:ValidCount'), 'read')
            status, body = hal.post(MEASURES + '/delete', {'id': 'measure:ValidCount', 'version': made['version']}, headers=EN)   # the ratio over it reads the amount, kept from him
            self.assertEqual(status, 409, body)
            self.assertNotIn('other', body['error'])
            self.assertNotIn('Value per', body['error'])

    def test_4_6_an_unhashable_grain_is_refused_not_a_crash(self):
        with self.service() as (base, _):
            team = self.world(base)
            status, body = team['ann'].post(MEASURES, {**ORDER_COUNT, 'time': {'column': 'order_date', 'grains': [{}]}}, headers=EN)
            self.assertEqual(status, 400, body)

    def test_4_1_a_latest_view_of_another_type_is_refused_as_a_view_that_is_not_there(self):
        from tests.test_every_route_twice import csv_part
        from tests.test_measures import STOCK
        with self.service() as (base, _):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            must(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('stock2.csv', STOCK)]}), 'upload')
            must(ann.post('/api/workspace/types', {'english_name': 'stock2', 'name': 'Stock two', 'dataset': 'stock2', 'key': ['product_id', 'snapshot_month'],
                                                   'properties': [{'column': c} for c in ('product_id', 'snapshot_month', 'qty')]}), 'type')
            shown = must(bob.get('/api/workspace/types/stock2'), 'type page')
            must(bob.post('/api/workspace/types/confirm', {'id': 'stock2', 'version': shown['version'], 'seen': shown['seen']}), 'confirm type')
            must(ann.post('/api/workspace/types/views', {'name': 'Other latest', 'type': 'stock2', 'latest': {'key': ['product_id'], 'order': 'snapshot_month'}}), 'view')
            stock = {'english_name': 'StockQty', 'name': 'Stock quantity', 'type': 'stock', 'agg': 'sum', 'column': 'qty'}
            said = [ann.post(MEASURES, {**stock, 'view': v}, headers=EN) for v in ('Other latest', 'NoSuchView')]
            self.assertEqual([s for s, _ in said], [400, 400], said)
            self.assertEqual(said[0][1], said[1][1])

    def test_4_5_a_measure_written_through_a_relation_to_a_type_kept_from_the_writer_names_nothing_of_it(self):
        with self.service() as (base, _):
            team = self.world(base)
            ann, admin = team['ann'], team['admin']
            others = [team['ids'][n] for n in ('bob', 'lena', 'vera', 'hal')]
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'customer', 'visible_to': others})[0], 200)   # Ann may not open customers
            said = [ann.post(MEASURES, {**ORDER_COUNT, 'by': [{'via': [via], 'column': 'zzz'}]}, headers=EN) for via in ('order_customer', 'no_such_relation')]
            self.assertEqual([s for s, _ in said], [400, 400], said)
            self.assertEqual(said[0][1]['error'].replace('order_customer', 'X'), said[1][1]['error'].replace('no_such_relation', 'X'))
            self.assertNotIn('ustomer', said[0][1]['error'].replace('order_customer', ''))


class OrderByMeasureTests(unittest.TestCase):
    def test_6_2_order_by_a_measure_written_by_its_english_name(self):
        from ontology_poc_generator import ontopoc_query
        catalog = {'types': {'order': {'name': 'Order', 'properties': ['order_id', 'order_date', 'amount', 'status_code']}},
                   'relations': {}, 'views': {},
                   'measures': {'Valid amount': {'id': 'measure:ValidAmount', 'name': 'Valid amount', 'english_name': 'ValidAmount', 'version': 3, 'type': 'order', 'agg': 'sum',
                                                 'column': 'amount', 'time': {'column': 'order_date', 'grains': ['month', 'year']}, 'by': [{'via': [], 'column': 'status_code'}]}}}
        for written in ('ValidAmount',):
            compiled = ontopoc_query.compile_query(f'SELECT o.status_code, measure(ValidAmount) FROM (o:order) GROUP BY o.status_code ORDER BY measure({written}) DESC', catalog)
            self.assertEqual(compiled['order'], 'largest', written)


class HiddenDatasetPullTests(unittest.TestCase):
    def test_8_1_a_pull_into_a_name_kept_from_the_builder_reads_as_one_into_a_name_not_there(self):
        from unittest import mock
        from ontology_poc_generator import import_limits, source_connect, workspace_sources
        from tests.test_streaming_pull import Fixture, Rows

        class Case(Fixture):
            def runTest(self):
                pass
        told = []
        for exists in (True, False):
            case = Case()
            case.setUp()
            try:
                if exists:
                    case.pull(Rows(['id', 'v'], [('a', '1')]), dataset='d')
                with mock.patch.object(source_connect, 'MAX_PULL_ROWS', 3), mock.patch.object(import_limits, 'pull_max_rows', lambda: 10), \
                        mock.patch.object(workspace_sources, 'dataset_hidden', lambda conn, name, user: True):
                    run = case.pull(Rows(['id', 'v'], [(f'k{i}', str(i)) for i in range(5)]), dataset='d', mode='update_by_key', keys=['id'])
                told.append(run.get('error'))
            finally:
                case.doCleanups()
        self.assertEqual(told[0], told[1], told)


class RacingUploadPullTests(unittest.TestCase):
    def test_8_2_a_dataset_made_while_a_pull_streams_does_not_turn_it_into_an_update_by_key(self):
        from unittest import mock
        from ontology_poc_generator import import_staging, workspace_store
        from tests.test_streaming_pull import Fixture, Rows

        class Case(Fixture):
            def runTest(self):
                pass
        case = Case()
        case.setUp()
        try:
            real = import_staging.Staged.precopy

            def raced(staged, conn):
                real(staged, conn)
                other = workspace_store.open_workspace(case.tmp / 'workspace.sqlite')   # an upload makes the dataset while the pull is between its stream and its write
                try:
                    workspace_store.apply_upload(other, workspace_store.plan_upload(other, 'd', [{'id': 'z', 'v': '0'}]), 'bob', origin='upload')
                finally:
                    other.close()
            with mock.patch.dict('os.environ', {'ONTOPOC_IMPORT_COPY_ROWS': '2'}), mock.patch.object(import_staging.Staged, 'precopy', raced):
                from ontology_poc_generator import import_limits
                import_limits.reset()
                try:
                    run = case.pull(Rows(['id', 'v'], [(f'k{i}', str(i)) for i in range(5)]), dataset='d', mode='update_by_key', keys=['id'])
                finally:
                    import_limits.reset()
            self.assertEqual(run['status'], 'failed', run)   # it is not written as an update it was not read for; the pull can be run again
            tables = [n for (n,) in case.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE ?", (import_staging.TABLE_PREFIX + '%',))]
            self.assertEqual(tables, [], run)
        finally:
            case.doCleanups()


class DiskFullKeepsTheFileTests(unittest.TestCase):
    def test_7_3_a_disk_that_fills_while_a_staged_file_is_read_leaves_it_staged(self):
        import errno
        import sqlite3
        import tempfile
        import time
        from pathlib import Path
        from unittest import mock
        from ontology_poc_generator import company_sources, import_staging, workspace_datasets
        for failure in (sqlite3.OperationalError('database or disk is full'), OSError(errno.ENOSPC, 'No space left on device')):
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder / 'a1.upload').write_bytes(b'a,b\n1,2\n3,4\n5,6\n')
                (folder / 'a1.json').write_text(json.dumps({'filename': 'o.csv', 'bytes': 18, 'user': 'u', 'at': time.time()}))
                parsed = workspace_datasets._Parsed(folder, 'a1', {'filename': 'o.csv', 'bytes': 18})
                with (mock.patch.object(company_sources, 'MAX_CELLS', 4), mock.patch.object(workspace_datasets.import_limits, 'upload_max_cells', lambda: 1000),
                      mock.patch.object(import_staging, 'directory_of', lambda conn: folder), mock.patch.object(import_staging, 'stage_csv', side_effect=failure)):
                    with self.assertRaises(type(failure)):
                        parsed.parse(None, False)
                self.assertTrue((folder / 'a1.upload').exists() and (folder / 'a1.json').exists(), failure)


if __name__ == '__main__':
    unittest.main()
