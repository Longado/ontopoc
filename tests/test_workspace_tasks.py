"""The task list: modelling jobs the service recorded and dataset uploads, newest first."""
import base64
from datetime import datetime, timedelta, timezone
import itertools
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from urllib.request import urlopen

from ontology_poc_generator import workspace_datasets, workspace_store
from ontology_poc_generator.object_type_suggest import TASK_ELEMENT
from ontology_poc_generator.workspace_datasets import delete_dataset, upload
from ontology_poc_generator.workspace_store import log_line, open_workspace
from ontology_poc_generator.workspace_tasks import job_tasks, list_tasks
from tests.test_document_server import DocumentModel
from tests.test_ontology_ask_server import call
from tests.test_ontology_jobs import wait
from tests.test_ontology_server import CSV, OntologyServerTests
from tests.test_workspace_datasets import part, planted, table_csv, order


def job_file(directory, job_id, state, events, error=None):
    (directory / f'{job_id}.json').write_text(json.dumps({'state': state, 'events': events, 'error': error, 'saved_as': None}), encoding='utf-8')


class JobTaskTests(unittest.TestCase):
    def test_each_job_file_is_a_task_with_its_file_state_and_times(self):
        with tempfile.TemporaryDirectory() as out:
            jobs = Path(out)
            read = lambda at, name: {'stage': 'read', 'detail': {'file': name, 'kind': 'table'}, 'at': at}
            job_file(jobs, 'a' * 12, 'done', [read('2026-11-13T10:00:00+00:00', '订单.xlsx'), {'stage': 'done', 'detail': {}, 'at': '2026-11-13T10:01:30+00:00'}])
            job_file(jobs, 'b' * 12, 'failed', [read('2026-11-13T11:00:00+00:00', '客户.xlsx'), {'stage': 'failed', 'detail': {}, 'at': '2026-11-13T11:00:05+00:00'}], '建模时出错：x')
            job_file(jobs, 'c' * 12, 'running', [read('2026-11-13T12:00:00+00:00', '产品.xlsx')])
            job_file(jobs, 'd' * 12, 'running', [read('2026-11-13T13:00:00+00:00', '库存.xlsx')])
            (jobs / ('e' * 12 + '.json')).write_text('{"state": "do', encoding='utf-8')   # cut short by a crash
            (jobs / ('f' * 12 + '.json.part')).write_text('{}', encoding='utf-8')
            (jobs / ('g' * 12 + '.json')).write_text('[]', encoding='utf-8')   # not the shape the service writes
            (jobs / ('h' * 12 + '.json')).write_text('{"events": []}', encoding='utf-8')   # no state
            found, unreadable = job_tasks(jobs, {'c' * 12})
            got = {t['title']: t for t in found}
        self.assertEqual(sorted(got), ['产品.xlsx', '客户.xlsx', '库存.xlsx', '订单.xlsx'])
        self.assertEqual((got['订单.xlsx']['state'], got['订单.xlsx']['at'], got['订单.xlsx']['ended_at']), ('done', '2026-11-13T10:00:00+00:00', '2026-11-13T10:01:30+00:00'))
        self.assertEqual((got['客户.xlsx']['state'], got['客户.xlsx']['error']), ('failed', '建模时出错：x'))
        self.assertEqual((got['产品.xlsx']['state'], got['产品.xlsx']['ended_at']), ('running', None))
        self.assertEqual(got['库存.xlsx']['state'], 'interrupted')   # running on disk, not in this process
        self.assertEqual(unreadable, 3)   # the cut-short file, the list and the one without a state; the .part file is not a record

    def test_newest_first_by_start_time(self):
        with tempfile.TemporaryDirectory() as out:
            for i, at in enumerate(('2026-11-13T10:00:00+00:00', '2026-11-13T12:00:00+00:00', '2026-11-13T11:00:00+00:00')):
                job_file(Path(out), str(i) * 12, 'done', [{'stage': 'read', 'detail': {'file': f'f{i}'}, 'at': at}])
            conn = open_workspace(':memory:')
            self.addCleanup(conn.close)
            self.assertEqual([t['title'] for t in list_tasks(conn, Path(out), set())[0]], ['f1', 'f2', 'f0'])

    def test_jobs_in_one_second_follow_the_order_they_started(self):
        with tempfile.TemporaryDirectory() as out:
            for i, started in enumerate((300, 100, 200)):   # written in another order than they started
                (Path(out) / f'{i:012d}.json').write_text(json.dumps({'state': 'done', 'events': [{'stage': 'read', 'detail': {'file': f'f{started}'}, 'at': FROZEN}],
                                                                      'error': None, 'saved_as': None, 'started_ns': started}), encoding='utf-8')
            conn = open_workspace(':memory:')
            self.addCleanup(conn.close)
            self.assertEqual([t['title'] for t in list_tasks(conn, Path(out), set())[0]], ['f300', 'f200', 'f100'])

    def test_no_jobs_directory_is_no_jobs(self):
        self.assertEqual(job_tasks(Path('/no/such/dir'), set()), ([], 0))


class UploadTaskTests(unittest.TestCase):
    def test_uploads_and_skipped_updates_are_tasks_but_older_run_imports_are_not(self):
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        from ontology_poc_generator.workspace_store import import_records
        import_records(conn, '旧', [{'a': '1'}], 'run', 'sha-old')   # as a run's build made it: no mode
        upload(conn, [planted('订单')], '小林')
        rows = [order('DD20260001')]
        upload(conn, [part('x.csv', table_csv(rows), target='订单', mode='update_by_key', key_columns=['订单号'])], '小王')   # changes row 1
        upload(conn, [part('x.csv', table_csv(rows), target='订单', mode='update_by_key', key_columns=['订单号'])], '小王')   # the same again: nothing to do
        tasks, _ = list_tasks(conn, Path('/no/such/dir'), set())
        self.assertEqual(sorted((t['mode'], t['created_version']) for t in tasks), [('new', True), ('update_by_key', False), ('update_by_key', True)])
        self.assertEqual(sorted(t['version'] for t in tasks if t['created_version']), [1, 2])
        self.assertNotIn('旧', {t['title'] for t in tasks})

    def test_a_name_the_old_screen_creates_first_is_a_new_dataset_in_tasks(self):
        from ontology_poc_generator.workspace_store import check_bundle
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        check_bundle(conn, {'object_types': []}, {'sources': {'新表': {'records': [{'a': '1'}], 'rows_read': 1, 'dropped_rows': {}}}}, '建模运行', relations=False)
        tasks, _ = list_tasks(conn, Path('/no/such/dir'), set())
        self.assertEqual([(t['title'], t['mode'], t['version']) for t in tasks], [('新表', 'new', 1)])



FROZEN = '2026-12-08T10:00:00+00:00'


def ticking():
    """A clock that moves on a second at each reading: every task lands in a second of its own."""
    start, count = datetime(2026, 12, 8, 10, tzinfo=timezone.utc), itertools.count()
    return lambda: (start + timedelta(seconds=next(count))).isoformat(timespec='seconds')


class SameSecondOrderTests(unittest.TestCase):
    """Times are stamped to the second, and many tasks fall in one second (one upload stores its datasets one after another). Newest first holds inside a
    second too: the same actions list in the same order whether the clock stood still or moved on between them."""

    def made(self, clock) -> list[tuple]:
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        with mock.patch.object(workspace_store, '_now', clock), mock.patch.object(workspace_datasets, '_now_text', clock):
            upload(conn, [planted('订单'), planted('客户'), planted('产品')], '小林')   # one upload, three datasets: three versions
            rows = [order('DD20260001')]
            again = part('x.csv', table_csv(rows), target='订单', mode='update_by_key', key_columns=['订单号'])
            upload(conn, [again], '小王')   # a second version of 订单
            upload(conn, [again], '小王')   # the same again: no version, a log line
            upload(conn, [planted('库存快照')], '小林')
            delete_dataset(conn, '库存快照', '小林', [])   # its version goes, a log line of the removal stays
            log_line(conn, '小林', f'{TASK_ELEMENT}:{clock()}', 'suggest',
                     after={'at': FROZEN, 'datasets': ['客户'], 'purpose': '', 'error': None, 'proposed': [], 'rejected': [], 'model': 'test'})
            upload(conn, [planted('售后工单')], '小林')
        return [(t['kind'], t['title'], t.get('mode'), t.get('version')) for t in list_tasks(conn, Path('/no/such/dir'), set())[0]]

    def test_tasks_in_one_second_are_newest_first_as_when_each_has_a_second_of_its_own(self):
        expected = [('upload', '售后工单', 'new', 1), ('suggest', '客户', None, None), ('upload', '库存快照', 'deleted', None), ('upload', '订单', 'update_by_key', None),
                    ('upload', '订单', 'update_by_key', 2), ('upload', '产品', 'new', 1), ('upload', '客户', 'new', 1), ('upload', '订单', 'new', 1)]
        self.assertEqual(self.made(ticking()), expected)
        self.assertEqual(self.made(lambda: FROZEN), expected)


class OtherSameSecondListsTests(unittest.TestCase):
    """The other lists ordered by a time stamped to the second: in one second they keep the order things were written, as when the clock moved on between."""

    def test_no_change_updates_of_a_dataset_are_newest_first_within_a_second(self):
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        again = part('x.csv', table_csv([order('DD20260001')]), target='订单', mode='update_by_key', key_columns=['订单号'])
        with mock.patch.object(workspace_store, '_now', lambda: FROZEN):
            upload(conn, [planted('订单')], '小林')
            for who in ('小王', '小李', '小张'):   # the first changes a row; the other two change nothing
                upload(conn, [again], who)
        self.assertEqual([u['who'] for u in workspace_datasets.dataset_detail(conn, '订单')['no_change_updates']], ['小张', '小李'])

    def test_removed_documents_are_newest_first_within_a_second(self):
        from ontology_poc_generator import document_answers
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        conn.executescript(document_answers._SCHEMA)
        for element_id in ('document:a', 'document:c', 'document:b'):   # removed in this order, in one second
            conn.execute('INSERT INTO doc_removed(element_id, name, removed_by, removed_at, reason) VALUES (?, ?, ?, ?, ?)', (element_id, element_id, '小林', FROZEN, 'x'))
        self.assertEqual([d['id'] for d in document_answers._removed(conn)], ['document:b', 'document:c', 'document:a'])

    def test_labels_of_one_second_keep_the_order_they_were_written(self):
        from ontology_poc_generator.pipeline_llm_review import labels_of
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        for h in ('z', 'a', 'm'):
            conn.execute("INSERT INTO llm_label(pipeline_id, step_id, row_hash, fields_json, expected_json, who, at) VALUES ('p', 's', ?, '{}', '{}', '小林', ?)", (h, FROZEN))
        self.assertEqual([l['row_hash'] for l in labels_of(conn, 'p', 's')], ['z', 'a', 'm'])


class TaskEndpointTests(unittest.TestCase):
    def test_a_modelling_job_and_an_upload_appear_in_one_list(self):
        with OntologyServerTests().server(gateway=DocumentModel()) as (base, _):
            _, started = call(base, '/api/ontology/jobs', {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode()})
            wait(base, started['job_id'])
            status, body = call(base, '/api/workspace/datasets/upload', {'who': '小林', 'files': [planted('客户')]})
            self.assertEqual(status, 200, body)
            with urlopen(base + '/api/workspace/tasks') as response:
                tasks = json.load(response)['tasks']
        by_kind = {t['kind']: t for t in tasks if t['title'] != 'orders' or t['kind'] == 'draft'}   # all land in the same second, so their order is not asserted here
        self.assertEqual(sorted((t['kind'], t['title'], t['state']) for t in tasks), [('draft', 'orders.csv', 'done'), ('upload', 'orders', 'done'), ('upload', '客户', 'done')])   # orders: the dataset the job's build made first
        self.assertEqual((by_kind['upload']['who'], by_kind['draft']['id']), ('小林', started['job_id']))


if __name__ == '__main__':
    unittest.main()
