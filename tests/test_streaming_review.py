"""What the reviews of the streaming import (G6 step 4) found, each held: a wide CSV staged below the old caps is stored as base64 stores it, and one above them
is stored or refused in words, never a dropped connection; a copy in pieces leaves no table behind when the upload makes no version; staged files are swept when
one is staged, capped per person and refused at use after their hour; the drain has one deadline; a client cannot hand the server a parsed file; the settings
refuse values past their bound; a small pull needs disk for what it counted, not for the byte cap; the cell setting holds for base64 uploads too."""
import base64
import io
import json
import os
import select
import socket
import sqlite3
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from ontology_poc_generator import company_sources, import_limits, import_staging, ontology_server, workspace_datasets, workspace_store
from ontology_poc_generator.lang import use
from tests.test_access import GateTestCase
from tests.test_import_limits import environment
from tests.test_streaming_pull import MIXED, Fixture, Rows, mixed
from tests.test_streaming_upload import Workspaces, b64


def wide(columns: int, rows: int = 3) -> bytes:
    return (','.join(f'h{j}' for j in range(columns)) + '\n' + ''.join(','.join(f'{i}-{j}' for j in range(columns)) + '\n' for i in range(rows))).encode()


SPARSE = ('a,b\n1,2\n3' + ',' * 2500 + '\n').encode()


class Big:
    """The old caps patched small and the setting above them: what a self-hosted install that raised its limits gets."""

    def big(self, cells='10000000', **more):
        scope = environment(ONTOPOC_UPLOAD_MAX_CELLS=cells, **more)
        return [mock.patch.object(company_sources, 'MAX_CELLS', 100), scope]

    def enter(self, patchers):
        for patcher in patchers:
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)


class WideTests(Workspaces, Big):
    def staged_left(self, conn):
        return sorted(p.name for p in import_staging.directory_of(conn).glob('*') if p.suffix in ('.upload', '.json'))

    def plain(self, conn, parts):
        """(the reply, every stored table's cells): stored() selects two values a column, past SQLite's result limit at this width."""
        said = json.dumps(workspace_datasets.upload(conn, parts, 'ann', None), ensure_ascii=False)
        tables = [conn.execute(f'SELECT * FROM {workspace_store._quote(t)} ORDER BY 1').fetchall() for (t,) in conn.execute('SELECT table_name FROM dataset ORDER BY id')]
        columns = conn.execute('SELECT name, position, inferred_type, distinct_count, missing_count FROM "column" ORDER BY dataset_id, position').fetchall()
        return said, tables, columns

    def test_a_wide_or_sparse_csv_below_the_old_caps_is_stored_as_base64_stores_it(self):
        for label, data in (('1,999 columns', wide(1999)), ('2,500 trailing commas', SPARSE)):
            with self.subTest(label):
                conn, oracle = self.workspace(f'staged-{len(data)}'), self.workspace(f'oracle-{len(data)}')
                staged = self.plain(conn, [{'staged': self.stage(conn, 't.csv', data)}])
                self.assertEqual(staged, self.plain(oracle, [b64('t.csv', data)]))
                self.assertTrue(staged[1][0])
                self.assertEqual(self.staged_left(conn), [])

    def test_above_the_old_caps_trailing_empty_cells_are_stored_and_too_many_columns_are_refused_in_words(self):
        self.enter(self.big())
        conn = self.workspace('big')
        rows = SPARSE + b''.join(f'{i},{i}\n'.encode() for i in range(200))
        said, _ = self.outcome(conn, [{'staged': self.stage(conn, 't.csv', rows)}])
        self.assertEqual(json.loads(said)[0]['rows'], 202, said)
        with mock.patch.object(company_sources, 'MAX_CELLS', 10 ** 9):
            oracle = self.workspace('oracle')
            self.outcome(oracle, [b64('t.csv', rows)])
        self.assertEqual(self.stored(conn), self.stored(oracle))
        for language, words in (('zh', '列'), ('en', 'columns')):
            use(language)
            said, _ = self.outcome(conn, [{'staged': self.stage(conn, 'w.csv', wide(2100, 40))}])
            self.assertEqual(said[0], 'refused', said)
            self.assertIn(words, said[1])
            self.assertIn('2,100' if language == 'en' else '2,100', said[1])
            self.assertEqual(self.staged_left(conn), [])

    def test_the_route_answers_a_wide_file_above_the_old_caps_in_words(self):
        self.enter(self.big())
        conn = self.workspace('route')
        with self.assertRaises(workspace_datasets.UploadRefused):
            workspace_datasets.upload(conn, [{'staged': self.stage(conn, 'w.csv', wide(2100, 40))}], 'ann', None)


class StrayCopyTests(Workspaces, Big):
    def test_an_unchanged_big_upload_in_pieces_leaves_no_staging_table(self):
        self.enter(self.big(ONTOPOC_IMPORT_COPY_ROWS='50'))
        conn = self.workspace('stray')
        data = ('k,a\n' + ''.join(f'K{i},{i}\n' for i in range(300))).encode()
        for part in ({}, {'target': 't', 'mode': 'overwrite'}, {'target': 't', 'mode': 'overwrite'}):
            done = workspace_datasets.upload(conn, [{'staged': self.stage(conn, 't.csv', data), **part}], 'ann', None)
            self.assertEqual(done[0]['rows'], 300)
            self.assertEqual([n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ontopoc_staged%'")], [])


class StagedFileTests(Workspaces):
    def files(self, conn):
        return sorted(p.name for p in import_staging.directory_of(conn).glob('*.upload'))

    def test_staging_sweeps_files_past_their_hour(self):
        conn = self.workspace('sweep')
        old = self.stage(conn, 'a.csv', b'a\n1\n')
        folder = import_staging.directory_of(conn)
        past = time.time() - import_staging.KEEP_SECONDS - 60
        for suffix in ('.upload', '.json'):
            os.utime(folder / f'{old}{suffix}', (past, past))
        self.stage(conn, 'b.csv', b'a\n1\n')
        self.assertNotIn(f'{old}.upload', self.files(conn))
        self.assertFalse((folder / f'{old}.json').exists())

    def test_a_staged_id_past_its_hour_is_refused_at_use(self):
        conn = self.workspace('age')
        staged = self.stage(conn, 'a.csv', b'a\n1\n')
        meta = import_staging.directory_of(conn) / f'{staged}.json'
        meta.write_text(json.dumps({**json.loads(meta.read_text()), 'at': time.time() - import_staging.KEEP_SECONDS - 1}))
        for language, words in (('zh', '一小时'), ('en', 'an hour')):
            use(language)
            with self.assertRaises(ValueError) as caught:
                workspace_datasets.upload(conn, [{'staged': staged}], 'ann', None)
            self.assertIn(words, str(caught.exception))

    def test_each_person_keeps_at_most_the_files_and_bytes_set_and_their_oldest_go_first(self):
        conn = self.workspace('quota')
        ann, bob = {'id': 1, 'role': 'builder', 'username': 'ann'}, {'id': 2, 'role': 'builder', 'username': 'bob'}
        with environment(ONTOPOC_STAGED_FILES='3', ONTOPOC_STAGED_BYTES='1000'):
            ids = [self.stage(conn, 'a.csv', b'a\n' + b'1\n' * 50, ann) for _ in range(4)]
            theirs = self.stage(conn, 'b.csv', b'a\n1\n', bob)
            self.assertEqual(self.files(conn), sorted(f'{i}.upload' for i in [*ids[1:], theirs]))
            big = [self.stage(conn, 'a.csv', b'a\n' + b'1\n' * 200, ann) for _ in range(3)]   # 402 bytes each: two fit in 1,000
            self.assertEqual(self.files(conn), sorted(f'{i}.upload' for i in [*big[1:], theirs]))
            with self.assertRaises(workspace_datasets.StageRefused) as caught:
                self.stage(conn, 'a.csv', b'a\n' + b'1\n' * 600, ann)
            self.assertEqual(caught.exception.status, 413)
            with self.assertRaises(ValueError):
                workspace_datasets.upload(conn, [{'staged': ids[0]}], 'ann', ann)
            self.assertEqual(workspace_datasets.upload(conn, [{'staged': big[2]}], 'ann', ann)[0]['rows'], 200)


class ClientPartTests(Workspaces):
    def test_a_parsed_key_sent_by_a_client_is_ignored(self):
        conn, plain = self.workspace('sent'), self.workspace('plain')
        data = b'a,b\n1,2\n'
        self.assertEqual(self.outcome(conn, [{**b64('t.csv', data), '_parsed': 'x'}]), self.outcome(plain, [b64('t.csv', data)]))


class CellSettingTests(Workspaces, Big):
    def test_a_base64_upload_is_refused_past_a_lowered_cell_setting(self):
        conn = self.workspace('low')
        with environment(ONTOPOC_UPLOAD_MAX_CELLS='5'):
            said, _ = self.outcome(conn, [b64('t.csv', b'a,b\n1,2\n3,4\n')])
        self.assertEqual(said[0], 'refused')
        self.assertIn('5', said[1])

    def test_a_base64_upload_past_the_old_cap_is_stored_when_the_setting_allows_it(self):
        self.enter(self.big())
        data = ('k,a,b\n' + ''.join(f'K{i},{i % 7},v{i}\n' for i in range(300))).encode()
        conn, staged = self.workspace('b64'), self.workspace('staged')
        said, stored = self.outcome(conn, [b64('t.csv', data)])
        self.assertEqual(json.loads(said)[0]['rows'], 300, said)
        self.assertEqual(stored, self.outcome(staged, [{'staged': self.stage(staged, 't.csv', data)}])[1])


class SettingBoundTests(unittest.TestCase):
    def test_a_value_past_a_setting_s_bound_is_not_used_and_the_log_says_so(self):
        for name, raw in (('ONTOPOC_STATEMENT_SECONDS', '1' + '0' * 20), ('ONTOPOC_UPLOAD_MAX_BYTES', str(2 ** 63)), ('ONTOPOC_PULL_MAX_ROWS', '9' * 30)):
            with self.subTest(name), self.assertLogs(import_limits.LOG, 'WARNING'):
                self.assertNotIn(name, import_limits.from_environment({name: raw}))

    def test_the_new_settings_have_defaults(self):
        with environment():
            self.assertGreater(import_limits.staged_files(), 0)
            self.assertGreaterEqual(import_limits.staged_bytes(), import_limits.upload_max_bytes())


class PullDiskTests(Fixture):
    def test_a_small_pull_needs_room_for_what_it_counted_and_a_big_one_is_still_refused(self):
        with mock.patch.object(import_staging, 'free_bytes', return_value=50 * 1024 * 1024):
            self.assertEqual(self.pull(Rows(MIXED, list(mixed(30))))['status'], 'success')
        with mock.patch.object(import_staging, 'free_bytes', return_value=1024 * 1024):
            run = self.pull(Rows(MIXED, list(mixed(30_000))))
        self.assertEqual(run['status'], 'failed', run)
        self.assertEqual(self.staging_left(), [])


class DrainDeadlineTests(GateTestCase):
    def test_a_body_sent_a_byte_at_a_time_is_drained_for_one_deadline_in_all(self):
        with mock.patch.object(ontology_server, 'DRAIN_SECONDS', 1), self.service() as (base, _):
            where = urlsplit(base)
            sock = socket.create_connection((where.hostname, where.port), timeout=5)
            try:
                sock.sendall(f'POST /api/workspace/datasets/upload HTTP/1.1\r\nHost: x\r\nOrigin: {base}\r\nContent-Type: application/json\r\n'
                             f'Content-Length: 1000000\r\n\r\n'.encode())
                started, closed = time.monotonic(), None
                while time.monotonic() - started < 6:
                    try:
                        sock.send(b'x')
                    except OSError:
                        closed = time.monotonic() - started
                        break
                    ready, _, _ = select.select([sock], [], [], 0.3)
                    if ready:
                        try:
                            got = sock.recv(65536)
                        except OSError:
                            got = b''
                        if not got:
                            closed = time.monotonic() - started
                            break
            finally:
                sock.close()
        self.assertIsNotNone(closed, 'the server held the connection for 6 s')
        self.assertLess(closed, 3)


if __name__ == '__main__':
    unittest.main()


class BigPreviewRouteTests(GateTestCase, Big):
    """The page asks for a preview before an overwrite. Above the old caps the answer says, in a field the page reads, that a preview is not available at this
    size, so the page can say so and still let the person go on; an update by key is refused in words there, as the upload would refuse it."""

    def test_a_big_overwrite_preview_is_marked_unavailable_and_an_update_by_key_is_refused_in_words(self):
        from urllib.parse import quote
        from tests.test_streaming_upload import STAGE, post_raw
        self.enter(self.big())
        data = ('k,a\n' + ''.join(f'K{i},{i}\n' for i in range(300))).encode()
        with self.service() as (base, _):
            builder = self.team(base)['builder']
            cookie = {'Cookie': f'{builder.cookie_name}={builder.cookie}'}

            def staged():
                status, body = post_raw(base, STAGE, data, {**cookie, 'Content-Type': 'application/octet-stream', 'X-Filename': quote('t.csv')})
                self.assertEqual(status, 200, body)
                return body['staged']
            self.assertEqual(builder.post('/api/workspace/datasets/upload', {'files': [{'staged': staged()}]})[0], 200)
            for language, words, key_words in (('en', 'Preview is not available', 'update by key'), ('zh-CN', '不能预览', '按主键更新')):
                headers = {'Accept-Language': language}
                status, body = builder.post('/api/workspace/datasets/upload/preview', {'files': [{'staged': staged(), 'target': 't', 'mode': 'overwrite'}]}, headers=headers)
                self.assertEqual((status, body.get('preview_unavailable')), (400, True), body)
                self.assertIn(words, body['error'])
                status, body = builder.post('/api/workspace/datasets/upload/preview',
                                            {'files': [{'staged': staged(), 'target': 't', 'mode': 'update_by_key', 'key_columns': ['k']}]}, headers=headers)
                self.assertEqual(status, 400, body)
                self.assertNotIn('preview_unavailable', body)
                self.assertIn(key_words, body['error'])
